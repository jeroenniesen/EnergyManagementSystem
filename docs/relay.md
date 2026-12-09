# EMS relay (`relay/`)

The relay lets Minis in other households be reached from anywhere without opening a port and
without the relay being able to read their traffic. Design and threat model:
[`docs/adr/2026-12-08-ems-relay.md`](adr/2026-12-08-ems-relay.md). Azure hosting:
[`relay/infra/README.md`](../relay/infra/README.md).

**Status:** relay core and container image. The admin portal follows in the last #499 PR; the
host deployment (quadlet, auto-update) in #500; push in #502.

## Pieces

```
:443  nginx stream (ssl_preread) ── relay.<domain> ──► Caddy (TLS for the relay) ──► public app :8000
                                 └─ <id>.<mini-zone> (active Minis only) ──► frps vhost ──► Mini
:7000 frps control (TLS) ── Login / NewProxy / Ping ──► plugin app :7400 (loopback only)
```

| Module | Role |
|---|---|
| `ems_relay/crypto.py` | ids, invite codes, Ed25519 signed messages |
| `ems_relay/service.py` | enrolment, invites, revocation, frp plugin decisions |
| `ems_relay/api.py` | public app (`/health`, `/v1/enroll`, `/v1/session`) and plugin app (`/frp/handler`) |
| `ems_relay/nginx_map.py` | the SNI map: relay name + active Minis; default drop |
| `ems_relay/store/` | `sqlite` (dev, tests, non-Azure) and `tables` (Azure Table Storage) |
| `ems_relay/cli.py` | `ems-relay serve` and the emergency admin CLI |

## Mini authentication

The Mini owns an **Ed25519 key pair**; the relay only ever sees the public key.

Signed message (UTF-8, `\n`-separated): `ems-relay/v1`, purpose, mini id (`-` before enrolment),
unix timestamp, nonce (16–64 base64url chars), body SHA-256 hex or `-`. Signatures are
base64url without padding. Timestamps must be within ±5 min; each nonce is accepted once.

| Purpose | Mini id | Digest |
|---|---|---|
| `enroll` | `-` | SHA-256 hex of the normalised invite code |
| `frp-login` | own id | `-` |
| `api <METHOD> <path>` (#502) | own id | SHA-256 hex of the body |
| `session` | own id | `-` |

### Enrolment

`POST https://relay.<domain>/v1/enroll`

```json
{"invite": "ABCDE-FGHJK-…", "public_key": "<32-byte raw key, base64url>",
 "ts": 1765300000, "nonce": "…", "signature": "…"}
```

`201` → `{"mini_id", "hostname", "relay": {"hostname", "frp_port", "frp_token"}}`.
`403 enrollment_failed` for a wrong, used, expired or revoked code or a bad proof (one answer for
all), `429` when rate-limited (10/h per IP, 100/h overall, 5 failures/h per IP), `503` when the
store is down. The `frp_token` is the relay-wide first gate for frps, not a per-Mini secret.

### Session (current frp token)

`POST https://relay.<domain>/v1/session` with `{"mini_id", "ts", "nonce", "signature"}`, signed
with the Mini's key (purpose `session`). `200` → the same shape as enrolment. The frp token can
change (a rebuilt relay host makes a new one); a Mini whose login is rejected asks here instead of
enrolling again. `403 unauthorized` for unknown, revoked, unsigned, stale or replayed requests (one
answer for all), `429` after 20 failures per IP per 10 min or 30 requests per Mini per hour.

**frpc reconnects:** frpc re-sends the same login metas when it reconnects, which the plugin
rejects as a replay. The Mini therefore restarts frpc with fresh metas whenever the connection
drops.

### frpc

```toml
serverAddr = "relay.<domain>"
serverPort = 7000
user = "<mini_id>"
auth.token = "<frp_token>"
transport.tls.enable = true
transport.tls.serverName = "relay.<domain>"
transport.tls.trustedCaFile = "<Let's Encrypt roots only>"
metadatas.mini_id = "<mini_id>"
metadatas.ts = "<unix time>"
metadatas.nonce = "<fresh nonce>"
metadatas.sig = "<Ed25519 signature, purpose frp-login>"

[[proxies]]
name = "ems"
type = "https"
subdomain = "<mini_id>"
localIP = "127.0.0.1"
localPort = 8443   # Caddy on the Mini, which terminates TLS
```

The plugin allows exactly one `https` proxy whose `subdomain` is the Mini's own id. Custom
domains, locations, groups, HTTP auth, host rewrites, headers and ports must all be empty. It
sets a per-Mini bandwidth limit (`2MB`, server side). Every rejection is the same opaque
`unauthorized`; the reason is only in the relay log.

- **run_id:** frps calls `Login` before it assigns a run_id. The plugin assigns one itself
  (returned as modified Login content) and keys the session on it; a reconnect that brings a
  run_id of another Mini is refused. At most 4 sessions per Mini; sessions without a `Ping` for
  5 minutes are pruned.
- **Fresh metas per login:** the signature carries a timestamp and a single-use nonce, so a
  reconnect with the same metas is refused, and so is a relay restart's re-login. On the Mini
  (#501) EMS itself runs frpc with `loginFailExit = true` as a supervised child process and
  writes fresh metas before every start. The resident never sees or edits this config: they only
  enter the invite code.
- **Only listed ops:** enable exactly `Login`, `NewProxy`, `CloseProxy` and `Ping` for the plugin in
  `frps.toml`. Any other op is rejected, which would break tunnels (e.g. `NewWorkConn`).
- **Pin the frps version** in the image: the NewProxy fields checked above follow frp's schema.

## Revocation

`ems-relay mini revoke <id>` (or the portal) marks the Mini revoked, removes its name from the
nginx map — new connections to it are dropped at once — and makes its next `Ping` fail, which
makes a well-behaved frpc disconnect. Its login is refused from then on. A running relay picks up
a revocation made from the CLI within 30 s; the CLI never writes the map itself.

**Limit:** a modified frpc can ignore the failed `Ping` and keep its control connection, and
connections that were already open through nginx run until they close. No new connection reaches
it. The container PR sets nginx `worker_shutdown_timeout` so old streams end after a reload.

## Client addresses and rate limits

Rate limits key on the client IP (IPv6 by /64). nginx `stream` forwards raw TCP to Caddy, so
without help every request would come from 127.0.0.1. The container PR therefore uses the
**PROXY protocol** from nginx to Caddy; Caddy sets `X-Forwarded-For`, and the relay trusts only
its last hop and only from a loopback peer.

## Container

One image, `ghcr.io/jeroenniesen/ems-relay` (linux/amd64 + linux/arm64), built from
`relay/Dockerfile`. `ems-relay container` is the main process: it runs the app and supervises
nginx, Caddy and frps (restart with backoff; frps starts once the relay certificate exists and
restarts when it is renewed).

| Port (container) | Publish as | What |
|---|---|---|
| 8443 | 443 | nginx SNI router (relay name → Caddy, active Minis → frps, rest dropped) |
| 7000 | 7000 | frps control channel, TLS with the relay's Let's Encrypt certificate |

Internal, loopback only: Caddy 8444, relay app 8000, plugin 7400, frps vhost 8445, PROXY hop 8446.

```sh
docker run -d --name ems-relay --read-only \
  --tmpfs /run/ems-relay:uid=10001,gid=10001 --tmpfs /tmp \
  -v ems-relay-data:/data -p 443:8443 -p 7000:7000 \
  -e RELAY_HOSTNAME=relay.smart-energy-manager.com \
  -e RELAY_MINI_ZONE=home.smart-energy-manager.com \
  -e RELAY_STORE=azure-tables:https://<account>.table.core.windows.net \
  -e RELAY_FRP_TOKEN_FILE=/run/secrets/frp_token -e RELAY_ACME_EMAIL=<owner> \
  ghcr.io/jeroenniesen/ems-relay:stable
```

- **Runs as uid 10001** with a read-only root filesystem; writable are `/data` (Caddy's
  certificates and ACME account, and the SQLite store if used) and the two tmpfs mounts.
- **Base image:** `python:3.12-slim-bookworm` with Debian's nginx. That is not shell-less as #499
  first asked; nginx, Caddy, frps and Python in one image make a distroless base impractical. The
  read-only rootfs, non-root user and the absence of any inbound shell access cover most of it.
- **Pinned:** frps 0.72.0 and Caddy 2.11.9, verified against upstream checksums at build time.
- **Real client IPs:** nginx speaks the PROXY protocol to Caddy, which sets `X-Forwarded-For`.
- **`RELAY_TLS_MODE=internal`** uses Caddy's own CA instead of Let's Encrypt — tests only.
- **Health:** `ems-relay healthcheck`: the app answers, nginx and Caddy listen, and frps listens
  once a certificate exists, so a first issuance or a Let's Encrypt outage does not fail it. A
  supervisor task that dies stops the container (non-zero) so the host restarts it.
- **CI** (`.github/workflows/relay-image.yml`): build, Trivy scan (fails on fixable critical) and
  the integration test on every PR; on main a multi-arch build with SBOM and provenance and a
  keyless cosign signature, then the *published* digest is scanned and integration-tested on
  amd64 and arm64 runners before it gets the `stable` tag. A weekly rebuild picks up base-image
  fixes. Actions are pinned by commit SHA.

### Notes for the host deployment (#500)

- **Updates with rollback:** Podman 4.9 (Ubuntu 24.04) has no `--sdnotify=healthy`, so
  `podman auto-update` cannot roll back on a failed health check. The host runs its own updater
  instead: verify the signature, pull by digest, restart, wait for healthy, else roll back.
  Stop timeout 30 s.
- **Secrets:** pass the frp token as a Podman secret file (`RELAY_FRP_TOKEN_FILE`, `uid=10001`,
  `mode=0400`), not with `-e` (visible in `inspect`). nginx, Caddy and frps only get an
  allow-listed environment, never the relay's secrets.
- **Image:** GHCR packages start private; make `ems-relay` public once, or give the host a
  `read:packages` token. Verify signatures against the keyless identity of
  `.github/workflows/relay-image.yml` on `refs/heads/main`.
- **First certificate:** the TLS-ALPN-01 path through nginx is designed for, not yet exercised by
  a test. Start once with `RELAY_ACME_CA=https://acme-staging-v02.api.letsencrypt.org/directory`,
  then switch to production; the supervisor only uses certificates from the configured issuer.
- **Logs:** nginx's access log (IP + SNI) is printed by the supervisor; opening `/dev/stdout`
  from nginx would fail under the journald log driver.
- **Client IP on the Mini:** traffic for a Mini reaches its Caddy from frps, so the Mini sees
  127.0.0.1, not the caller.

### Integration test

`cd relay && uv run python integration/run_integration.py --image ems-relay:dev` starts the image
and drives a real frpc and a fake Mini. It checks that the Mini's own certificate reaches the
client (TLS unopened, so the relay cannot decrypt), that another Mini or a wrong key cannot claim
the name, that unknown names are dropped, that the real client IP arrives and that revocation
takes the name off the router.

## Configuration (environment)

| Variable | Example / default |
|---|---|
| `RELAY_HOSTNAME` | `relay.smart-energy-manager.com` |
| `RELAY_MINI_ZONE` | `home.smart-energy-manager.com` |
| `RELAY_STORE` | `azure-tables:https://<account>.table.core.windows.net` or `sqlite:///data/relay.db` |
| `RELAY_FRP_TOKEN` / `RELAY_FRP_TOKEN_FILE` | ≥ 32 characters |
| `RELAY_FRP_PUBLIC_PORT` | `7000` |
| `RELAY_PUBLIC_BIND` / `RELAY_PLUGIN_BIND` | `127.0.0.1:8000` / `127.0.0.1:7400` |
| `RELAY_NGINX_MAP`, `RELAY_NGINX_RELOAD_CMD` | `/run/ems-relay/minis.map`, `nginx -s reload` |
| `RELAY_INVITE_TTL_HOURS` | `24` (1–168) |
| `RELAY_MAX_MINIS` | `100` |
| `RELAY_TLS_MODE` | `acme` (default) or `internal` (tests) |
| `RELAY_ACME_EMAIL`, `RELAY_ACME_CA` | contact for Let's Encrypt; CA directory (default production) |

## Admin CLI

Inside the container (`podman exec -it ems-relay …`):

```sh
ems-relay invite create --note "Anna" [--hours 24]   # prints the code once
ems-relay invite list
ems-relay invite revoke <id-prefix>
ems-relay mini list
ems-relay mini revoke <mini-id>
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
