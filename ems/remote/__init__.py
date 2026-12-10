"""Remote access through the EMS relay (#501, design: docs/adr/2026-12-08-ems-relay.md).

- :mod:`.gate` — the policy for requests that arrive on the remote listener;
- :mod:`.listener` — the loopback listener (127.0.0.1:8081) that only the Mini's Caddy reaches.
- :mod:`.tunnel` — the tunnel client: the Mini's connection to the relay
  (docs/adr/2026-12-10-own-tunnel.md).
"""
