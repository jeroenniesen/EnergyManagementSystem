# Remote access

How to reach the EMS web UI and the iOS app from **outside** your home network, safely.

> **TL;DR** — the EMS port is **never** exposed to the public internet. Remote access is your LAN
> reached over a **VPN**. Before you connect from outside, set a **web access token** and turn on
> **`web.require_auth`** so every read (not just control) needs that token.

## Supported model: VPN to the LAN (v1)

The one supported remote-access mode is a **VPN into your home network** — in this deployment the
**UniFi / Ubiquiti VPN** (WireGuard). Your phone joins the home LAN over the tunnel and then talks
to the EMS exactly as it would at home: the same `http://<lan-ip>:8080` URL, plus a bearer token.

Why this and not a public tunnel/proxy:

- **No public attack surface.** The EMS port stays bound to the LAN; nothing is published to the
  internet. This matches SPEC §12 ("do not expose the EMS port to the internet").
- **No proxy-header trust.** Because there is no reverse proxy in front of the app, the EMS trusts
  **no** forwarded headers (`X-Forwarded-For/Proto/Host`, `X-Real-IP`). Authentication is the
  bearer token only — a spoofed forwarded header cannot authorise anything (tested in
  `ems/tests/test_remote_auth.py::test_forwarded_headers_cannot_bypass_auth`).
- **Fits the app as built.** The iOS app already connects to a "LAN or VPN URL" with a separately
  entered token (`ios/EMSControl/README.md`), and sends `Authorization: Bearer <token>` on every
  request — reads included.

### Planned: the EMS relay (#505)

A second path is **being built**: a self-hosted relay (`ems-relay`) that the Mini
dials out to. TLS ends on the Mini, the relay only routes on the hostname and never sees data, and
remote requests reach EMS on a separate loopback listener. It will be **off by default** and
**read-only** remotely at first; the app pins the Mini's key, and browser access is a separate
opt-in. Design, trust boundaries and threat model:
[`adr/2026-12-08-ems-relay.md`](adr/2026-12-08-ems-relay.md). Until it ships, VPN is the only
supported remote path.

**Push through the relay (#502, [`relay-push.md`](relay-push.md)):** a Mini without its own APNs
key pushes to its paired phones through the relay. Each phone registers an X25519 key at home;
every notification is HPKE-encrypted for that phone, so the relay and Apple see only an opaque
handle and ciphertext. The relay also sends one neutral "your EMS is offline" push after 20 minutes
without contact, and "back online" after 10 minutes of steady contact.

**Built so far (#501):** the remote listener and its policy (`ems/remote/gate.py`). Requests that
arrive on the loopback listener (127.0.0.1:8081, only the Mini's own Caddy connects) are:

- **off by default**: every request is 404 until an admin turns remote access on;
- **allowlisted**: only `GET` on an explicit list of read routes; every other route and method —
  writes, settings, users, tokens, invites, export, restart, login, the SPA — is 404.
  `ems/tests/test_remote_gate.py` walks the whole route table against the list;
- **paired phones only** (#503, [`remote-pairing.md`](remote-pairing.md)): the credential is a
  device token from pairing the iOS app by QR on the LAN, VIEW-scoped and bound to a Secure
  Enclave key: every request is signed (method, path, query, time, a one-time nonce). 90 days
  absolute (the app renews on the LAN), 14 days idle, at most 5 phones per user. Sessions and
  access tokens of every tier are refused remotely; legacy shared-token installs get nothing;
- **VIEW for everyone**: the allowlist holds reads only, and the app itself caps remote requests at
  VIEW as a second layer;
- **liveness only** on `/health/live`; failing credentials are throttled after a burst while valid
  tokens always pass (nobody can lock the owner out); each token is rate limited; forwarded headers
  are dropped before the app sees them.

**Enrolment, tunnel and certificate (#501, backend):** no configuration on the Mini beyond the
invite code. An admin, signed in with a password on the LAN, opens **Settings → Remote access**
(`#manage/settings/remote`), follows the three steps there (with a link to the relay), enters the code and is done: enrolling switches remote access on at
once. The same screen shows the address, the tunnel state (with what to do for `clock_wrong` and
`revoked`), the certificate's expiry, a warning if it does not match the pinned key, and lets the
admin switch it off or disconnect. An access token gets a "sign in with your password" hint, with a button that forgets the token
in this browser only (it never calls logout, which would revoke a token that scripts may share)
instead. The screen uses the admin-only and session-only `/api/remote` routes:

| Route | What |
|---|---|
| `GET /api/remote` | enrolment, tunnel state, certificate expiry and SPKI, the app's pins |
| `POST /api/remote/enroll` `{code}` | enrol with the invite code from the relay admin |
| `POST /api/remote/enabled` `{enabled}` | switch remote access on or off (off after enrolment) |
| `DELETE /api/remote` | forget the enrolment on this Mini (revoke it on the relay too) |

**Phones (#503):** once connected, the same screen has **Pair a phone**: a QR with a one-time code
(10 minutes, single use) plus this page's LAN address, the remote address and the TLS pins. The
app scans it at home and claims its device token over the LAN. The list below shows every paired
phone (name, user, last use, expired) with **Remove**. Every other user pairs their own phone the
same way from **Settings → Remote access** (a password session; the code is minted for them, so the phone
is theirs) and sees and removes only their own phones there. The flow, the signature format, the error
states and shared test vectors are in [`remote-pairing.md`](remote-pairing.md).

- **Keys** live in `<data dir>/secrets/remote/` (0700, files 0600) and are in EMS backups: the
  Ed25519 relay key (the relay stores only its public half), the long-lived TLS key the app pins,
  and a backup pin key that is never used online. Leaving the relay drops the relay key and the
  enrolment but keeps the TLS keys, so the app's pins survive a re-enrolment.
- **Caddy** is the only downloaded binary: EMS fetches it itself to `<data dir>/remote/bin/`, a
  pinned version (`ems/remote/binaries.py`), verified against the recorded upstream checksum
  before extraction and re-verified before every start. No installer, LaunchAgent or port
  forwarding.
- **Caddy** listens on 127.0.0.1:18444 only, has no admin API, and obtains its certificate with
  TLS-ALPN-01 through the relay's SNI passthrough, always for the Mini's own TLS key
  (pre-seeded into its storage, `reuse_private_keys`), so renewals keep the pinned SPKI.
  `GET /api/remote` reports `pin_ok`.
- **The tunnel** is EMS's own code (`ems/remote/tunnel.py`, ADR
  [`2026-12-10-own-tunnel`](adr/2026-12-10-own-tunnel.md)); no third-party tunnel binary. It runs
  in its own thread and event loop, so it cannot slow down the control loop or the web UI. It
  dials out over wss to the relay on 443 (TLS trusting only the Let's Encrypt roots, never a
  system proxy), signs every login afresh with the Ed25519 key, and splices each client
  connection to Caddy without reading it. Drops reconnect with backoff and jitter. A clock that
  is more than 4 minutes off shows as `clock_wrong`; a Mini the relay has removed shows as
  `revoked`, keeps its keys and asks again every 6 hours. If the thread itself ever dies, the
  supervisor starts it again.
- **Fail-safe:** nothing here blocks start-up or touches control. Problems show up in the status
  and the log; local EMS keeps working. `EMS_REMOTE_PORT=off` removes the listener entirely.
- Overrides for tests only: `EMS_RELAY_HOST`, `EMS_REMOTE_ACME_CA`, `EMS_REMOTE_CADDY_PORT`.

### Explicitly out of scope for v1

Cloudflare Tunnel/Access, Tailscale, and any public reverse proxy / hosted proxy are **not**
supported paths in v1 (the planned EMS relay above is the one reviewed exception: it does not
terminate TLS). They add a public hostname, third-party trust, and forwarded-header handling
that this design deliberately avoids. If one is ever adopted, it needs its own review: proxy-header
trust list, the proxy's own auth (SSO / service token), and TLS termination.

## Trust boundaries

| Boundary | Trusted? | Control |
|---|---|---|
| Home LAN (physical / Wi-Fi) | Yes (transport) | Reads open by default; writes always need the token |
| VPN peer (phone over WireGuard) | Same as LAN | It joins the LAN; still needs the token once `require_auth` is on |
| Public internet | No | EMS port not reachable; nothing published |
| Anything presenting the **token** | Authorised | Full read **and** control (single-token model) |

The VPN authenticates the *device onto the network*; the **token** authenticates the *request to the
EMS*. Both layers are required for safe remote use — the VPN is not a substitute for the token.

## Turn this on before connecting remotely

1. **Set a token.** Settings → Access → *Web access token* (`web.auth_token`). Use a long random
   value. Enter the same token in the app and in the browser's Access box.
2. **Require it for reads too.** Settings → Access → *Require the token to view too*
   (`web.require_auth` = ON). With this on, **every** `/api/*` read returns `401` without the token,
   not just control actions. Leave it **off** only for an open, LAN-only dashboard.
3. **Connect over the VPN**, using the LAN URL. That's it.

Auth posture summary:

| `web.require_auth` | Reads (`GET /api/*`) | Control/writes (`POST …`) |
|---|---|---|
| **off** (default, LAN) | open | require the token |
| **on** (for VPN/remote) | require the token | require the token |

Always open regardless: `GET /api/auth` (so the app can discover a token is needed) and
`/health/live` · `/health/ready` (liveness/readiness probes). `/health/ready` returns only
`{"status":"ready"|"starting"}` — no `dry_run` / `dev_mode` and no readiness layers that encode
armed-vs-watching (those stay on authenticated operator surfaces). The SPA shell and static assets
load without a token so the browser can show its Access box — but every datum it renders comes from
a gated `/api/*` read.

> With **no** token configured, `require_auth` cannot lock anything — you can't require a credential
> that doesn't exist. Set a token first.

## Outbound URL guards (#232)

Settings that make the EMS host open an HTTP connection are SSRF-hardened:

- **`notify.ntfy_url`** / **`explainer.base_url`**: http(s) only; no credentials/query/fragment;
  link-local and cloud-metadata hosts always rejected (including alternate IPv4 encodings and
  DNS names that resolve to those ranges — checked again at connect time). Private/LAN targets
  are rejected for ntfy
  unless **Allow LAN ntfy server** (`notify.allow_lan_url`) is on; the AI endpoint never allows
  private targets.
- **Meter / battery IP fields**: IP or hostname only — not a full URL with a path.
- **`notify.ntfy_topic`**: no `/`, `?`, or `#` (topic is appended as a path segment).

## Control permissions

- **Single token** for both reading and control (manual override, settings, mode changes). There is
  no separate read-only credential in v1.
- **Control is always gated** — the four write endpoints (`/api/override`, `/api/settings`,
  `/api/ai/validate`, `/api/chat`) require the token whether or not `require_auth` is on.
- **Every control action is audited.** Manual overrides are written to the audit log
  (`manual_override`), and settings changes record which keys changed (`config_change`, keys only —
  never secret values). View them in the app's **Activity** tab or `GET /api/audit`.

## Token rotation, logging, secrets

- **Rotation:** see [`operator-runbook.md`](operator-runbook.md) → *Rotate a token*. In short: set a
  new token in the secret source / UI, re-enter it in the app and browser, then retire the old one.
- **Secrets never leak:** the token is a secret setting — masked in `GET /api/settings`, never
  echoed back, never written to the audit log or app log (SPEC §12).
- **Logging:** control actions → audit log; app logs are size-rotated with tokens redacted
  (`operator-runbook.md`).

## Enforcement (implementation)

Auth is a single pure-ASGI middleware (`_AccessMiddleware` in `ems/web/api.py`) — one choke point in
front of the whole JSON API, rather than a per-endpoint guard. It is deliberately **not** a Starlette
`BaseHTTPMiddleware`, because that wraps each request in an anyio task group that starves the
override endpoint's background control cycle. The behavior matrix above is covered by
`ems/tests/test_remote_auth.py`.
