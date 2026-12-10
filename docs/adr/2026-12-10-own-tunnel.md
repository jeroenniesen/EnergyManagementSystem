# ADR: our own tunnel between the Mini and the relay, replacing frp (#501)

- **Status:** accepted; relay side and the Mini's tunnel client built (`relay/ems_relay/tunnel.py`,
  `ems/remote/tunnel.py`). EMS still has to run the client (#516 rework).
- **Date:** 2026-12-10
- **Amends:** [`2026-12-08-ems-relay.md`](2026-12-08-ems-relay.md). Everything there stays, except
  the parts about frp (the frps control channel, the server plugin, the shared frp token and frpc on
  the Mini) and the per-Mini nginx map. TLS still ends on the Mini. Caddy, pinning, enrolment, push
  and the remote session policy are unchanged.

## Context

The relay design used frp (frps on the relay, frpc on the Mini) for the tunnel. During #501, the
frp release archive was downloaded on a managed work Mac. Endpoint protection blocked it, and the
owner's SOC flagged it as malicious. frp is legitimate, but it is a standard attacker tool, so
security products label it a hacktool on sight.

That rules frp out for this product. Households run EMS on their own Macs, and some of those Macs
are managed or run endpoint protection. If frpc gets quarantined, remote access fails with no clear
reason, or the household gets a security alert. Either way "only enter the code" (decided
2026-12-09) no longer holds.

The off-the-shelf reverse tunnels are in the same category: chisel, rathole, bore, ngrok agents,
cloudflared and `ssh -R` all appear on hacktool or "tunnelling tool" lists.

## Decision

Build a small tunnel of our own in Python, on both sides:

- **On the Mini:** a tunnel client inside the EMS process. Nothing is downloaded for it.
- **On the relay:** a tunnel server inside the relay app. It replaces frps, its plugin and port 7000.

The tunnel speaks only WebSocket over HTTPS to `relay.<domain>:443`.

```
iPhone ──TLS (SNI <id>.home…)──► relay :443 nginx (ssl_preread: relay name / *.home / drop)
        ──PROXY protocol──► relay app: SNI listener (loopback) ── finds the Mini, parks the client ─┐
                                                                                                    │
Mini (EMS) ──wss://relay.<domain>/v1/tunnel (control, signed)──► relay app ── "open, ticket T" ──►  │
Mini (EMS) ──wss://relay.<domain>/v1/tunnel/data (ticket T)────► relay app ◄── paired, spliced ────┘
Mini (EMS): data connection ◄──► 127.0.0.1:<caddy port> (Caddy ends TLS) ──► EMS remote listener
```

### Shape: a control connection plus one data connection per stream

There is no multiplexing.

- **Control connection.** The Mini keeps one WebSocket open to `/v1/tunnel`. It carries:
  - the relay's "a client is waiting, connect with ticket T";
  - heartbeats;
  - the close on revocation.
- **Data connection.** For each client connection the relay receives for a Mini:
  1. The relay **parks the client** (its bytes so far are buffered, at most the ClientHello).
  2. It sends `open T` over the control connection.
  3. The Mini opens a WebSocket to `/v1/tunnel/data` with ticket T.
  4. The relay replays the buffered bytes, then splices in both directions. The bytes are still
     TLS for the Mini, so the relay cannot read them.
  5. On the Mini, the client splices the frames into a plain TCP connection to Caddy on
     `127.0.0.1`.
- **Who waits for whom:** the client waits at most 10 s for its data connection, then it is
  closed. Without a control connection, the client is closed at once.

**Why no multiplexing:**
- With one stream per connection, TCP does the flow control and backpressure.
- Each stream fails on its own, and there is no head-of-line blocking.
- A multiplexed connection (yamux, HTTP/2 framing) needs our own windowing code. That is the part
  most likely to hang or leak.

**No warm pool in v1.** The cost is an extra TLS and WebSocket handshake from the Mini to the relay
per new client connection: 2–3 round trips, about 30–60 ms within Western Europe.
- Apps and browsers reuse their connections (keep-alive, HTTP/2), so new connections are rare.
- A pool of pre-opened data connections needs its own tickets, keepalives and a retry when a pooled
  socket turns out dead. It is only worth building if the live run shows the latency matters.
- If it is built, its tickets are bound to the control session, they die with it, and the relay
  falls back to `open T`.

### Data connection protocol

- **Binary frames** carry bytes.
- **Text frames** are control messages, as JSON. Only one is defined: `{"t":"eof"}`.
- **Half-close.** WebSocket has no half-close, but TLS clients do half-close.
  - When one side's TCP peer sends FIN, that side sends `eof`.
  - The receiver then calls `write_eof()` on its own TCP peer and keeps reading the other way.
  - When both directions have seen `eof`, the WebSocket closes normally (1000). It also closes
    after a 30 s linger following the first `eof`.
- **Reset.** A TCP reset or error on either end closes the WebSocket with code 4000. The other side
  then aborts its TCP peer instead of closing it cleanly.
- **WebSocket settings, both ends:**
  - permessage-deflate off (the bytes are TLS and don't compress, and deflate costs CPU and memory);
  - `max_size` 64 KiB and a small `max_queue`;
  - WebSocket pings every 30 s on every connection, data connections included, so NAT and
    idle-timeout paths stay open;
  - one ping policy: the relay serves the tunnel with the `websockets` library directly (not
    through uvicorn), pinging every 30 s and closing after 60 s more without a pong.
- **Backpressure.** Every splice awaits `drain()` before reading more. The per-Mini bandwidth limit
  delays reads; it never buffers.

### Authentication

- **Control connection.**
  - The upgrade request carries `Authorization: EMS-Ed25519 mini_id=…, ts=…, nonce=…, sig=…`.
  - It is signed with the Mini's enrolment key, using the existing message format: `ems-relay/v1`,
    purpose **`tunnel`**, mini id, ts, nonce, digest `-`.
  - The relay checks it **before** the upgrade: ±5 min window, nonce used once, Mini known.
    Unauthenticated clients never get a WebSocket.
- **Definite answers instead of the frp heuristic.** The relay refuses an upgrade with a normal
  HTTP response, from the `websockets` server's `process_request` hook. A test pins that these
  exact statuses and bodies reach the client:
  - `401 bad_signature`. The body includes the relay's time, so the Mini can tell a clock problem
    (shown in the UI as "the clock on this Mac is wrong") from a key problem. The Mini retries with
    backoff.
  - `403 revoked`, sent only after a **valid** signature from a Mini whose record is revoked. Only
    that Mini's own key can trigger it.
  - `429` or `503`: retry with backoff.
- **When the Mini hears `revoked`:**
  - It stops the tunnel and Caddy and shows "this Mini was removed from the relay".
  - It **keeps its keys and enrolment** until the resident chooses "leave" or enrols again.
  - It checks once every 6 h whether that is still true, so a relay bug or restore mistake heals
    itself.
- **One control connection per Mini.** A newly authenticated connection replaces the old one. The
  old one is closed, together with its pending tickets and parked clients (see Cleanup).
- **Data connections.** `Authorization: EMS-Ticket <ticket>`.
  - The ticket is 128-bit random, made by the relay and sent only over that Mini's authenticated
    control connection.
  - It is single use, expires after 10 s, and is bound to the Mini and the control session.
  - Tickets live in memory, at most 64 per Mini, swept every second. An unknown, expired or
    foreign ticket gets `401`, and nothing is spliced.
  - The relay's Caddy access log does not record the `Authorization` header.
- **Trust in the relay.** The Mini connects with the Let's Encrypt roots only (ISRG X1 and X2) and
  checks the relay's hostname, the same as for enrolment.
  - It connects **directly** (`proxy=None`), never through a system proxy.
  - A network that intercepts TLS (corporate inspection) therefore fails. The UI says the relay is
    unreachable and suggests TLS interception as one cause. This is intended: the pin is the point.
- **Login needs the store.** Nonces go to Table Storage, so a storage outage blocks
  **re**connections. Connected Minis stay connected, because the list of active Minis is cached.
  This trade-off is the same as with frp.
- **The shared frp token is gone:** from enrolment responses, from the Podman secret and from the
  Mini's state.

### Routing on the relay: the app owns the name → Mini lookup

- **nginx stays the front door on 443, with a fixed map:**
  - `relay.<domain>` goes to Caddy;
  - `*.home.<domain>` goes to the app's SNI listener;
  - everything else is dropped.
- **No per-Mini map, so no reloads.** The per-Mini map is dropped. nginx no longer reloads on
  enrolment or revocation. Each reload ended every open stream of every Mini 30 s later
  (`worker_shutdown_timeout`).
- **The SNI listener** is the authority on which Mini a connection belongs to:
  - It reads the PROXY header nginx sends (v1, at most 107 bytes) for the real client IP.
  - It reads the ClientHello: at most 16 KiB, possibly over several TLS records and TCP segments,
    within 5 s.
  - It extracts the SNI with a strict parser. It drops the connection on any ambiguity: no SNI, more
    than one name, a trailing dot, or a malformed or oversized record.
  - It **exact-matches** the lowercased name against `<mini-id>.home.<domain>` for an active Mini
    that is connected. Anything else is closed.
  - It never decrypts.
- **A Mini never claims a name.** In frp, the Mini asked for a subdomain and the plugin refused
  others. Here the relay derives the target from the name the client asked for, using its own exact
  lookup. A Mini cannot take another Mini's name or the relay's name.
- **One process.** The SNI listener, the WebSocket endpoints and the ticket table share in-memory
  state, so they run in one relay-app process (one worker). That is fine at this scale,
  and it is stated in `docs/relay.md`.

### Cleanup

| Event | What the relay does |
|---|---|
| Control connection drops or is replaced | Purge its tickets; close its parked clients; keep established streams until they end (they don't depend on control) |
| Revocation | Close control, purge tickets, close parked clients **and** established streams of that Mini at once |
| Ticket expires (10 s) | Close the parked client |
| Data WebSocket closes | Close the client TCP (normal or abort, per close code) |
| Client TCP closes | `eof` or close code on the data WebSocket |

### Liveness

- The relay sends a WebSocket ping every 30 s. A control connection with no pong for 90 s is
  closed.
- The control connection updates the Mini's `last_seen`, throttled to once per 5 min to storage.
  #502's offline push ("Je EMS is offline" after 20 min) uses that.
- **On the Mini:** backoff from 2 s to 5 min with ±20 % jitter, reset after 60 s connected. This is
  #516's policy without the frp log parsing. The jitter keeps a relay restart from turning into a
  reconnect storm.
- **The relay's Caddy** gets `stream_close_delay 30m`. A config reload or certificate renewal then
  does not drop every WebSocket at once. Connections still close after a relay restart, and the
  Minis reconnect with jitter.

### Limits (relay)

| Limit | Value |
|---|---|
| Control connections per Mini | 1 (newest wins) |
| Concurrent streams per Mini | 32 |
| Concurrent streams per client IP per Mini | 8 |
| Parked clients per Mini | 8 (more are closed at once) |
| Client waits for a data connection | 10 s, then closed |
| ClientHello | 16 KiB, within 5 s |
| Idle stream timeout | 10 min (same as nginx `proxy_timeout`) |
| Bandwidth per Mini | token bucket, 4 MB/s burst, 1 MB/s sustained (configurable) |
| WebSocket frame | 64 KiB |
| Upgrade requests | per-IP rate limit (existing limiter); auth before upgrade |

**Residual risk.** Mini hostnames are public (CT logs). Many IPs together can still fill one Mini's
32 streams. The per-IP-per-Mini cap and the short parking time make that cost more than one host,
but they don't stop a distributed attack. That only affects that household's remote access, never
local control. It is the same residual risk as with frp.

### On the Mini

- **`ems/remote/tunnel.py`:** the control loop, the data streams and the backoff.
  - It runs in its **own thread with its own event loop**, so a busy or buggy tunnel cannot delay
    EMS's control loop or web UI.
  - `RemoteSupervisor` starts and stops it, as it did frpc.
- **Caddy stays:** still downloaded (pinned, SHA-256 checked) and supervised as in #516. See the
  residual risk below.
- **Kept from #516:** enrolment, keys, state, Caddy rendering, the certificate pin, the manager and
  `/api/remote`.
- **Removed from #516:** the frpc download, `render_frpc`, the frp log parsing and the "3 refusals
  in 10 min" revocation heuristic.

### Dependencies

- **`websockets` (BSD-3-Clause), pinned to a minor version, on both sides.**
  - On the Mini it is already installed through `uvicorn[standard]`; it becomes a direct dependency.
  - On the relay it is new: it serves the tunnel's WebSockets directly, on its own loopback port
    behind Caddy.

### Testing

Both ends are Python, so CI tests the whole path with no external binaries:

- **Relay and Mini in one test:**
  - the relay app runs on the SQLite store, and the real tunnel client runs against it;
  - a small TLS server stands in for Caddy, and a client sends a real ClientHello to the SNI
    listener.
  - **The tests cover:**
    - bytes in both directions;
    - half-close: the client sends its request, shuts down writing, and still receives the full
      response;
    - aborts;
    - revocation closes everything;
    - `401` and `403` reach the client as specified;
    - a replayed nonce, a reused ticket and a foreign ticket are refused;
    - the stream, per-IP and parking limits;
    - control replacement purges pending state.
- **SNI and PROXY parsers:** unit tests plus property-based fuzzing (Hypothesis) on truncated,
  fragmented and oversized records, no SNI or several SNIs, and non-TLS bytes. The parsers never
  raise and never read past a limit.
- **Relay container:** `relay/integration/run_integration.py` runs nginx, Caddy and the relay app
  for real, with the tunnel client.
- **Live:** one end-to-end run on the real Mini, which downloads only Caddy. **No tunnel tool is
  downloaded on any development machine.**

## Threat model changes

| Threat | Before (frp) | Now |
|---|---|---|
| A Mini claims another Mini's or the relay's name | The plugin refused claims; frp's routing remained trusted | The relay maps the SNI to a Mini by exact lookup; a Mini sends no name |
| Code reached by anonymous internet clients | nginx (443) and frps (7000) | nginx (443); the relay app's upgrade check (via Caddy) and its SNI/PROXY parsers. frps and port 7000 are gone |
| Our own protocol code | None (frp) | **New attack surface:** the WebSocket handlers, the ticket table, the SNI and PROXY parsers. Kept small; auth before upgrade; strict limits; fuzzed parsers |
| Revocation | nginx map plus a failed `Ping`; a modified frpc could keep its control connection | The relay closes control, tickets, parked clients and streams of the Mini at once; nothing reconnects |
| Relay change disrupts every household | Every enrolment or revocation reloaded nginx and ended all streams | No nginx reloads for Minis; Caddy keeps WebSockets through reloads |
| Shared token | Relay-wide frp token on every Mini | None |
| Endpoint protection on household Macs | frpc is flagged as a hacktool by signature | No tunnel binary to match by signature. **Not ruled out:** behaviour-based detection of "a process splicing TCP over a long-lived outbound WebSocket". That is what tunnel heuristics look for, so this lowers the risk without removing it |
| Supply chain | frp on both sides | One fewer binary on both sides; `websockets` is a mainstream library |

**Residual: Caddy.** Caddy is still a downloaded binary, and the original incident was a download.
It is a mainstream web server with no tunnelling function, so a hacktool signature is unlikely,
but not impossible. If it happens, the fallback is terminating TLS inside EMS:
- an ACME TLS-ALPN-01 client in Python;
- TLS on the remote listener with the same pinned key.

That fallback is not built now.

## Rejected options

| Option | Why not |
|---|---|
| Keep frp | Hacktool detection, confirmed by a SOC on the first download. |
| chisel, rathole, bore, ngrok agent, cloudflared | The same category as frp; the last two also add a third-party account. |
| `ssh -R` with the Mac's own ssh | Reverse SSH tunnels are a classic attacker technique, and EDRs flag the behaviour. It also needs an sshd on the relay. |
| WireGuard / Tailscale | Needs a network extension or admin rights on macOS, so not "only enter the code". |
| One multiplexed connection (yamux, HTTP/2) | Needs our own flow control; see "Why no multiplexing". |
| A warm pool of data connections in v1 | Its own tickets, keepalives and dead-socket retries; built only if the live run shows the latency matters. |
| A raw TLS protocol on its own port | An extra port to open and firewall. WebSocket on 443 looks like normal app traffic. |
| Keep the per-Mini nginx map | Every enrolment or revocation reloads nginx and ends all streams 30 s later; the app has to look the Mini up anyway. |

## Consequences and order

1. **This ADR.**
2. **Relay PR:**
   - the tunnel server: `/v1/tunnel`, `/v1/tunnel/data`, the SNI listener, limits and cleanup;
   - a fixed nginx map (relay name, `*.home`, drop), with no per-Mini reload;
   - Caddy `stream_close_delay`;
   - removes frps, the plugin app, the PROXY-stripping hop, port 7000 (container, quadlet, NSG rule
     in `main.bicep`), the frp token secret and `relay.frp_*` in the enrolment response;
   - a new health check;
   - docs: `docs/relay.md`, `docs/relay-deploy.md` and this ADR's status.
   - No households are enrolled, so nothing needs migrating. The test Mini was revoked on
     2026-12-10.
3. **Mini PR (#516 reworked):** replaces frpc with `ems/remote/tunnel.py`, with the end-to-end tests
   in CI.
4. **Live end-to-end run** on the Mini.
5. Then the UI (Settings → Toegang op afstand), #502 push and #503 iOS, as planned.
