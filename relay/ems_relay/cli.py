"""``ems-relay``: the server and the emergency admin CLI (run inside the container).

    ems-relay serve
    ems-relay container          (the image's main process: app + nginx + Caddy)
    ems-relay healthcheck
    ems-relay invite create [--note TEXT] [--hours N]
    ems-relay invite list
    ems-relay invite revoke <id-prefix>
    ems-relay mini list
    ems-relay mini revoke <mini-id>
    ems-relay audit [--limit N]
    ems-relay purge-nonces
    ems-relay export [--out FILE]   (default: blob container $RELAY_EXPORT_URL, managed identity)

The CLI writes to the same store as the server. A running server picks up CLI revocations on
its next refresh (≤ 30 s) and closes that Mini's tunnel.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import sys
import time
from pathlib import Path

from . import logs
from .config import ConfigError, RelayConfig
from .service import RelayService
from .store import open_store

log = logging.getLogger("ems_relay")

REFRESH_S = 30
FLUSH_S = 300
PURGE_S = 3600
PRESENCE_S = 60


def _fmt_ts(ts: float | None) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else "-"


async def _periodic(every: float, fn) -> None:
    while True:
        await asyncio.sleep(every)
        try:
            await fn()
        except Exception:
            log.exception("background task failed", extra={"task": fn.__name__})


async def serve(cfg: RelayConfig) -> None:
    import uvicorn
    from websockets.asyncio.server import serve as ws_serve

    from .api import public_app
    from .tunnel import SNI_READ_LIMIT, Limits, TunnelHub, ws_server_options

    store = open_store(cfg.store_url)
    await store.open()
    service = RelayService(cfg, store)
    hub = TunnelHub(service, Limits(rate_bps=cfg.tunnel_rate_bps,
                                    burst_bytes=4 * cfg.tunnel_rate_bps))
    service.hub = hub
    await service.refresh_minis()
    service.apns = _apns(cfg)

    async def purge() -> None:
        await store.purge_nonces(time.time())

    server = uvicorn.Server(uvicorn.Config(
        public_app(service), host=cfg.public_bind[0], port=cfg.public_bind[1], log_config=None,
        access_log=False, server_header=False, proxy_headers=False, lifespan="off",
    ))
    tunnel_ws = await ws_serve(hub.ws_handler, *cfg.tunnel_bind,
                               process_request=hub.process_request, **ws_server_options())
    sni = await asyncio.start_server(hub.handle_client, *cfg.sni_bind, limit=SNI_READ_LIMIT)
    tasks = [
        asyncio.create_task(_periodic(REFRESH_S, service.refresh_minis)),
        asyncio.create_task(_periodic(FLUSH_S, service.flush_last_seen)),
        asyncio.create_task(_periodic(PURGE_S, purge)),
        asyncio.create_task(_periodic(PRESENCE_S, service.check_presence)),
    ]
    log.info("relay started", extra={"relay": cfg.relay_hostname, "zone": cfg.mini_zone})
    try:
        await server.serve()
    finally:
        sni.close()
        tunnel_ws.close()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(tunnel_ws.wait_closed(), 10)
        for t in tasks:
            t.cancel()
        with contextlib.suppress(Exception):
            await service.flush_last_seen()
        if service.apns is not None:
            with contextlib.suppress(Exception):
                await service.apns.close()
        await store.close()


def _apns(cfg: RelayConfig):
    """The APNs sender (#502), or None when push is not configured (the push API then says 503).
    Production signs in Key Vault; a key file is for development only."""
    if not cfg.push_configured:
        log.warning("push is not configured; the push API answers 503")
        return None
    from .apns import Apns, KeyVaultSigner, LocalSigner

    if cfg.keyvault_url:
        signer = KeyVaultSigner(cfg.keyvault_url, cfg.apns_key_name, cfg.apns_key_id)
    else:
        assert cfg.apns_key_file is not None
        signer = LocalSigner(cfg.apns_key_file.read_bytes(), cfg.apns_key_id)
    return Apns(signer, cfg.apns_team_id)


async def _admin(cfg: RelayConfig, args: argparse.Namespace) -> int:
    store = open_store(cfg.store_url)
    await store.open()
    try:
        # The CLI only changes the store; the running server picks the change up on its next
        # refresh and closes a revoked Mini's tunnel.
        svc = RelayService(cfg, store)
        if args.cmd == "invite" and args.action == "create":
            code, inv = await svc.create_invite(args.note or "", args.hours, actor="cli")
            print(f"Invite code (shown once): {code}")
            print(f"id {inv.code_hash[:12]}  expires {_fmt_ts(inv.expires_at)}")
        elif args.cmd == "invite" and args.action == "list":
            now = time.time()
            for i in await store.list_invites():
                state = ("used by " + (i.used_by or "?")) if i.used_at else \
                    "revoked" if i.revoked_at else "expired" if now >= i.expires_at else "open"
                print(f"{i.code_hash[:12]}  {state:<24} expires {_fmt_ts(i.expires_at)}  {i.note}")
        elif args.cmd == "invite" and args.action == "revoke":
            if not await svc.revoke_invite(args.target, actor="cli"):
                print("no single open invite matches", file=sys.stderr)
                return 1
            print("revoked")
        elif args.cmd == "mini" and args.action == "list":
            for m in await store.list_minis():
                state = "revoked" if m.revoked_at else "active"
                print(f"{m.mini_id}  {state:<8} enrolled {_fmt_ts(m.created_at)}"
                      f"  last seen {_fmt_ts(m.last_seen_at)}  {m.note}")
        elif args.cmd == "mini" and args.action == "revoke":
            if not await svc.revoke_mini(args.target, actor="cli"):
                print("no active mini with that id", file=sys.stderr)
                return 1
            print(f"revoked; the running relay drops it within {REFRESH_S} s")
        elif args.cmd == "audit":
            for e in await store.list_audit(args.limit):
                print(f"{_fmt_ts(e.ts)}  {e.actor:<8} {e.action:<16} {e.target}  {e.detail}")
        elif args.cmd == "purge-nonces":
            print(f"purged {await store.purge_nonces(time.time())}")
        elif args.cmd == "export":
            return await _export(store, args)
        return 0
    finally:
        await store.close()


async def _export(store, args: argparse.Namespace) -> int:
    import datetime as dt
    import os

    from . import export

    now = dt.datetime.now(dt.UTC)
    doc = await export.snapshot(store, now)
    body = export.encode(doc)
    counts = f"{len(doc['minis'])} minis, {len(doc['invites'])} invites, {len(doc['audit'])} audit"
    if args.out:
        await asyncio.to_thread(Path(args.out).write_bytes, body)
        print(f"exported {counts} to {args.out}")
        return 0
    url = os.environ.get("RELAY_EXPORT_URL", "")
    if not url.startswith("https://"):
        print("set RELAY_EXPORT_URL (https://<account>.blob.core.windows.net/exports) "
              "or pass --out", file=sys.stderr)
        return 2
    name = export.blob_name(now)
    try:
        await export.upload(url, name, body, export.managed_identity_token)
    except Exception as exc:  # noqa: BLE001 - one line for the journal, non-zero for systemd
        print(f"export failed: {exc}", file=sys.stderr)
        return 1
    print(f"exported {counts} to {name}")
    return 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ems-relay")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve")
    sub.add_parser("container")
    sub.add_parser("healthcheck")
    inv = sub.add_parser("invite").add_subparsers(dest="action", required=True)
    c = inv.add_parser("create")
    c.add_argument("--note", default="")
    c.add_argument("--hours", type=int, default=None)
    inv.add_parser("list")
    inv.add_parser("revoke").add_argument("target")
    mini = sub.add_parser("mini").add_subparsers(dest="action", required=True)
    mini.add_parser("list")
    mini.add_parser("revoke").add_argument("target")
    sub.add_parser("audit").add_argument("--limit", type=int, default=50)
    sub.add_parser("purge-nonces")
    sub.add_parser("export").add_argument("--out", default=None)
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        cfg = RelayConfig.from_env()
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    if args.cmd == "serve":
        logs.setup()
        asyncio.run(serve(cfg))
        return 0
    if args.cmd == "container":
        from .container import run_container

        logs.setup()
        try:
            return asyncio.run(run_container(cfg))
        except ConfigError as exc:
            print(f"config error: {exc}", file=sys.stderr)
            return 2
    if args.cmd == "healthcheck":
        from .container import healthcheck

        return healthcheck(cfg)
    return asyncio.run(_admin(cfg, args))


if __name__ == "__main__":
    sys.exit(main())
