# EMS relay (`relay/`)

The relay lets Minis in other households be reached from anywhere without opening a port and
without the relay being able to read their traffic. Design and threat model:
[`docs/adr/2026-12-08-ems-relay.md`](adr/2026-12-08-ems-relay.md). Azure hosting:
[`relay/infra/README.md`](../relay/infra/README.md).

**Status:** relay core (this document). The container image, the nginx/frps/Caddy wiring and the
admin portal follow in the next #499 PRs; push in #502.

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
| `ems_relay/api.py` | public app (`/health`, `/v1/enroll`) and plugin app (`/frp/handler`) |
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
