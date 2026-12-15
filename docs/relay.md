# EMS relay (`relay/`)

The relay lets Minis in other households be reached from anywhere without opening a port and
without the relay being able to read their traffic. Design and threat model:
[`docs/adr/2026-12-08-ems-relay.md`](adr/2026-12-08-ems-relay.md). Azure hosting:
[`relay/infra/README.md`](../relay/infra/README.md).

**Status:** relay core, container image, host deployment (#500) and the tunnel
([ADR 2026-12-10](adr/2026-12-10-own-tunnel.md), replacing frp), push (#502), and the web portal:
self sign-up for households and the admin portal (#499).

## Pieces

```
:443  nginx stream (ssl_preread) ── relay.<domain> ──► Caddy (TLS for the relay) ──► app :8000 (API)
                                 │                                               └─► app :8002 (tunnel WS)
                                 └─ *.<mini-zone> ──► app :8445 SNI listener ──► that Mini's tunnel
```

Everything except nginx's 8443 listens on loopback only. One process (`ems-relay serve`, one
worker) holds the API, the tunnel WebSockets and the SNI listener, which share the tunnel state.

| Module | Role |
|---|---|
| `ems_relay/crypto.py` | ids, invite codes, Ed25519 signed messages |
| `ems_relay/service.py` | enrolment, invites, revocation, tunnel login |
| `ems_relay/tunnel.py` | SNI and PROXY parsers, control/data WebSockets, tickets, limits, splice |
| `ems_relay/api.py` | public app (`/health`, `/v1/enroll`, push API, portal pages) |
| `ems_relay/portal/` | sign-up, household accounts and the admin portal (`accounts.py` logic, `web.py` pages, `auth.py` passwords/TOTP/sessions) |
| `ems_relay/nginx_map.py` | the fixed SNI map: relay name, Mini zone, default drop |
| `ems_relay/store/` | `sqlite` (dev, tests, non-Azure) and `tables` (Azure Table Storage) |
| `ems_relay/cli.py` | `ems-relay serve` and the emergency admin CLI |

The Mini's side is `ems/remote/tunnel.py` in the EMS repo root; the relay's tests run it against
this server.

## Mini authentication

The Mini owns an **Ed25519 key pair**; the relay only ever sees the public key.

Signed message (UTF-8, `\n`-separated): `ems-relay/v1`, purpose, mini id (`-` before enrolment),
unix timestamp, nonce (16–64 base64url chars), body SHA-256 hex or `-`. Signatures are
base64url without padding. Timestamps must be within ±5 min; each nonce is accepted once.

| Purpose | Mini id | Digest |
|---|---|---|
| `enroll` | `-` | SHA-256 hex of the normalised invite code |
| `tunnel` | own id | `-` |
| `api <METHOD> <path>` (#502) | own id | SHA-256 hex of the body |

### Enrolment

`POST https://relay.<domain>/v1/enroll`

```json
{"invite": "ABCDE-FGHJK-…", "public_key": "<32-byte raw key, base64url>",
 "ts": 1765300000, "nonce": "…", "signature": "…"}
```

`201` → `{"mini_id", "hostname", "relay": {"hostname"}}`. No secret is returned: the Mini signs
with its own key. `403 enrollment_failed` for a wrong, used, expired or revoked code or a bad
proof (one answer for all), `429` when rate-limited (10/h per IP, 100/h overall, 5 failures/h per
IP), `503` when the store is down.

## Tunnel

Design and threat model: [ADR 2026-12-10](adr/2026-12-10-own-tunnel.md).

**Control:** `wss://relay.<domain>/v1/tunnel` with
`Authorization: EMS-Ed25519 mini_id=…, ts=…, nonce=…, sig=…` (purpose `tunnel`). The relay
checks it before the upgrade and answers with plain HTTP when it refuses:

| Status | Body | Meaning for the Mini |
|---|---|---|
| `101` | | connected |
| `401` | `{"error": "bad_signature", "relay_time": …}` | key or clock problem (compare `relay_time`); back off |
| `403` | `{"error": "revoked"}` | sent only after a **valid** signature of a revoked Mini |
| `429` / `503` | `rate_limited` / `unavailable` | back off |

One control connection per Mini: a new one replaces the old (closed with 4409), whose tickets and
parked clients are dropped. The relay sends `{"t": "open", "ticket": "…"}` for each waiting
client; the Mini sends nothing. Pings every 30 s, closed after 60 s more without a pong.
Revocation closes it with 4403.

**Data:** `wss://relay.<domain>/v1/tunnel/data` with `Authorization: EMS-Ticket <ticket>`. The
ticket is single use, bound to the Mini and its current control connection, valid 10 s, and held
in memory only. Binary frames are bytes; `{"t":"eof"}` is a half-close; close 1000 is a clean end,
4000 a reset.

**Clients:** nginx sends `*.<mini-zone>` with the PROXY protocol to the SNI listener, which reads
the ClientHello (≤ 16 KiB, ≤ 5 s, strict parser, never decrypts), exact-matches the name to an
active, connected Mini, parks the client and asks that Mini for a data connection (≤ 10 s). The
bytes it already read are replayed first.

| Limit (per Mini) | Value |
|---|---|
| Control connections | 1 |
| Streams | 32, of which 8 per client IP and 8 waiting for the Mini |
| Idle stream | 10 min |
| Bandwidth | 1 MB/s sustained, 4 MB burst (`RELAY_TUNNEL_RATE_BPS`) |
| WebSocket frame | 64 KiB, no compression |

Tunnel logins count failures per IP (30 per 10 min, then 429). The per-Mini login limit (20 per
10 min) counts only valid signatures, so nobody can lock a Mini out by forging logins for it.

## Portal: self sign-up and admin

Server-rendered pages on `https://relay.<domain>` (no JavaScript), in Dutch or English after the
browser's language; the admin pages are English.

**Households** (`/signup`, `/login`, `/account`):

1. Sign up with an e-mail address and a password (≥ 12 characters). With `RELAY_SIGNUP=approval`
   (default) the account waits for an admin; with `open` it is active at once; `off` hides the
   page. An address that already has an account gets the same answer as a new one.
2. Once active, the household makes a **connection code** on `/account`: an ordinary single-use
   invite code (same 128-bit format, expiry and rate limits as the CLI's), tied to the account.
   It is shown once. The household pastes it in the EMS at home (Settings → Remote access; before
   this EMS version: Settings → Access & security → Remote access), which enrols that Mini as before.
3. `/account` shows the three steps from account to connected home, the account's homes
   (online/offline, "never connected yet", address) and open codes, and lets the household remove
   a home (behind a second "Yes, remove" click; revokes the Mini at once) or revoke a code. The
   code is shown once in a read-only field, so one tap selects it. `/account/password` changes the
   password (current password, then the new one twice; other sessions end). An account holds at most `RELAY_MINIS_PER_ACCOUNT` homes, enrolled plus open codes.

**Admins** (`/admin`), one page per task with a menu (the Requests item counts sign-ups waiting):
Overview (figures, waiting sign-ups, a quick invite form), Requests, Accounts and Homes (both
searchable), Invites, Log (last 200 actions) and Your login. Every destructive action (reject,
disable, reset a password, revoke) asks for a second click; a POST returns to the page it came
from (`back`, only these paths). Rejecting a sign-up stores it as a disabled account that was
never approved (no new status value), shown as "rejected"; Approve lets it in after all. Tables
stack into labelled rows on a phone. The actions: approve or reject sign-ups; list accounts (disable, enable, reset a
password); list every home with its owner, state and last seen, and revoke one; create and revoke
invite codes by hand (for someone without an account); read the audit log; change their own
password (same form as households, plus a current authenticator code). Disabling an account
ends its sessions, revokes its open codes and revokes all its homes.

**First admin:** set `RELAY_ADMIN_SETUP_TOKEN` (≥ 32 random characters, or
`RELAY_ADMIN_SETUP_TOKEN_FILE`), open `/admin/setup`, add the shown key to an authenticator app
and enter the token, address, password and the app's code. The page closes for good once an admin
exists; remove the token afterwards. `ems-relay admin create <e-mail>` does the same from the CLI.

**Protection:**

- passwords as scrypt hashes; admins log in with password **and** TOTP (each code works once);
- a wrong current password (or, for admins, code) on "change password" counts as a failed login
  for the account, so a stolen session cannot guess it; an admin's change also needs a code, so a
  stolen admin session plus a leaked password cannot take the account over;
- uniform login errors (unknown address and wrong password take the same time and answer);
  lockout after 5 failures per address or 20 per IP in 15 minutes; sign-ups 5/h per IP, 50/day;
- session cookie `__Host-relay_session` (`Secure`, `HttpOnly`, `SameSite=Strict`), held in the
  relay's memory only: a restart signs everyone out. Admin sessions: 12 h, 30 min idle; household
  sessions: 30 days, 7 days idle;
- every POST must carry the relay's own `Origin`, and a signed-in POST its session's CSRF token;
- CSP `default-src 'none'; style-src 'self'; form-action 'self'; frame-ancestors 'none'`;
- `RELAY_ADMIN_ALLOW` (IPs or CIDRs) limits `/admin` and admin logins; others get 404;
- the portal never sees a Mini's traffic; it shows only what the store holds.

**Not yet:** e-mail (verification, password reset by mail, notices), passkeys, payments. Until
the relay sends e-mail, a forgotten password is reset by an admin (portal or
`ems-relay account reset-password`), who passes the new one on.

## Revocation

`ems-relay mini revoke <id>` (or the portal) marks the Mini revoked and closes, at once, its
control connection, its tickets, its waiting clients and its open streams. Its next login gets
`403 revoked`. A running relay picks up a revocation made from the CLI within 30 s. nginx is never
reloaded for this: the SNI listener checks the Mini on every connection.

## Client addresses and rate limits

Rate limits key on the client IP (IPv6 by /64). nginx `stream` forwards raw TCP, so without help
every connection would come from 127.0.0.1. nginx therefore speaks the **PROXY protocol** to both
Caddy and the SNI listener. Caddy sets `X-Forwarded-For`, and the relay trusts only its last hop
and only from a loopback peer.

## Container

One image, `ghcr.io/jeroenniesen/ems-relay` (linux/amd64 + linux/arm64), built from
`relay/Dockerfile`. `ems-relay container` is the main process: it runs the app (API, tunnel) and
supervises nginx and Caddy (restart with backoff).

| Port (container) | Publish as | What |
|---|---|---|
| 8443 | 443 | nginx SNI router (relay name → Caddy, Mini zone → SNI listener, rest dropped) |

Internal, loopback only: Caddy 8444, relay API 8000, tunnel WebSockets 8002, SNI listener 8445.

```sh
docker run -d --name ems-relay --read-only \
  --tmpfs /run/ems-relay:uid=10001,gid=10001 --tmpfs /tmp \
  -v ems-relay-data:/data -p 443:8443 \
  -e RELAY_HOSTNAME=relay.smart-energy-manager.com \
  -e RELAY_MINI_ZONE=home.smart-energy-manager.com \
  -e RELAY_STORE=azure-tables:https://<account>.table.core.windows.net \
  -e RELAY_ACME_EMAIL=<owner> \
  ghcr.io/jeroenniesen/ems-relay:stable
```

- **Runs as uid 10001** with a read-only root filesystem; writable are `/data` (Caddy's
  certificates and ACME account, and the SQLite store if used) and the two tmpfs mounts.
- **Base image:** `python:3.12-slim-trixie` (Debian 13) with Debian's nginx. That is not shell-less as #499
  first asked; nginx, Caddy and Python in one image make a distroless base impractical. The
  read-only rootfs, non-root user and the absence of any inbound shell access cover most of it.
- **Pinned:** Caddy 2.11.9, verified against the upstream checksum at build time.
- **Real client IPs:** nginx speaks the PROXY protocol to Caddy and to the SNI listener.
- **`RELAY_TLS_MODE=internal`** uses Caddy's own CA instead of Let's Encrypt — tests only.
- **Health:** `ems-relay healthcheck`: the app answers, and nginx, Caddy, the tunnel WebSockets
  and the SNI listener accept connections. A supervisor task that dies stops the container
  (non-zero) so the host restarts it.
- **CI** (`.github/workflows/relay-image.yml`): build, Trivy scan (fails on fixable critical) and
  the integration test on every PR; on main a multi-arch build with SBOM and provenance and a
  keyless cosign signature, then the *published* digest is scanned and integration-tested on
  amd64 and arm64 runners. It gets the `stable` tag only with a release (`relay-deploy.yml`,
  called by `release.yml`, which also installs it on the host at once). A weekly rebuild of the
  latest release picks up base-image fixes. Actions are pinned by commit SHA.

### Notes for the host deployment (#500)

- **Updates with rollback:** Podman 4.9 (Ubuntu 24.04) has no `--sdnotify=healthy`, so
  `podman auto-update` cannot roll back on a failed health check. The host runs its own updater
  instead: verify the signature, pull by digest, restart, wait for healthy, else roll back.
  Stop timeout 30 s.
- **No secrets in the container:** Minis sign with their own keys and the APNs key stays in Key
  Vault. nginx and Caddy only get an allow-listed environment.
- **Image:** GHCR packages start private; make `ems-relay` public once, or give the host a
  `read:packages` token. Verify signatures against the keyless identity of
  `.github/workflows/relay-image.yml` on `refs/heads/main`.
- **First certificate:** the TLS-ALPN-01 path through nginx is designed for, not yet exercised by
  a test. Start once with `RELAY_ACME_CA=https://acme-staging-v02.api.letsencrypt.org/directory`,
  then switch to production; the supervisor only uses certificates from the configured issuer.
- **Logs:** nginx's access log (IP + SNI) is printed by the supervisor; opening `/dev/stdout`
  from nginx would fail under the journald log driver.
- **Client IP on the Mini:** traffic for a Mini reaches its Caddy from the tunnel client, so the
  Mini sees 127.0.0.1, not the caller.
- **Caddy and long-lived connections:** `stream_close_delay 30m` keeps the tunnel WebSockets open
  through a Caddy reload or certificate renewal.

### Integration test

`cd relay && uv run python integration/run_integration.py --image ems-relay:dev` starts the image
and drives the Mini's real tunnel client (`ems/remote/tunnel.py`) and two fake Minis. It checks
that the Mini's own certificate reaches the client (TLS unopened, so the relay cannot decrypt),
that another Mini's key cannot connect as this Mini, that unknown names are dropped, that the
real client IP arrives and that revocation closes the tunnel and tells the Mini. It downloads
nothing. `relay/tests/test_tunnel.py` runs the same client in-process on every CI run.

## Configuration (environment)

| Variable | Example / default |
|---|---|
| `RELAY_HOSTNAME` | `relay.smart-energy-manager.com` |
| `RELAY_MINI_ZONE` | `home.smart-energy-manager.com` |
| `RELAY_STORE` | `azure-tables:https://<account>.table.core.windows.net` or `sqlite:///data/relay.db` |
| `RELAY_PUBLIC_BIND` | `127.0.0.1:8000` |
| `RELAY_TUNNEL_BIND` / `RELAY_SNI_BIND` | `127.0.0.1:8002` / `127.0.0.1:8445` |
| `RELAY_TUNNEL_RATE_BPS` | `1000000` per Mini (burst 4×) |
| `RELAY_NGINX_MAP` | `/run/ems-relay/minis.map` (written at start) |
| `RELAY_INVITE_TTL_HOURS` | `24` (1–168) |
| `RELAY_MAX_MINIS` | `100` |
| `RELAY_SIGNUP` | `approval` (default), `open` or `off` |
| `RELAY_MINIS_PER_ACCOUNT` | `2` (1–20) homes per household account |
| `RELAY_ADMIN_SETUP_TOKEN` / `…_FILE` | one-time token for `/admin/setup` (≥ 32 chars); unset = setup off |
| `RELAY_ADMIN_ALLOW` | e.g. `203.0.113.7,2001:db8::/48`; empty = any IP |
| `RELAY_TLS_MODE` | `acme` (default) or `internal` (tests) |
| `RELAY_ACME_EMAIL`, `RELAY_ACME_CA` | contact for Let's Encrypt; CA directory (default production) |

## Admin CLI

The emergency way in when the portal is unreachable. Inside the container (`podman exec -it ems-relay …`):

```sh
ems-relay invite create --note "Anna" [--hours 24]   # prints the code once
ems-relay invite list
ems-relay invite revoke <id-prefix>
ems-relay mini list
ems-relay mini revoke <mini-id>
ems-relay account list
ems-relay account approve|disable|enable|reset-password <e-mail>
ems-relay admin create <e-mail>        # asks for a password, prints the TOTP key
ems-relay admin reset-totp <e-mail>    # an admin lost their authenticator
ems-relay audit [--limit 50]
ems-relay purge-nonces
```

## Development

```sh
cd relay
uv sync --extra dev
uv run ruff check . && uv run pytest
```

The Table Storage store runs the same contract tests as SQLite when `RELAY_TEST_AZURITE` holds an
Azurite connection string (CI does this).
