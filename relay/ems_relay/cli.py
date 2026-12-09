"""``ems-relay``: the server and the emergency admin CLI (run inside the container).

    ems-relay serve
    ems-relay container          (the image's main process: app + nginx + Caddy + frps)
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
its next refresh (≤ 30 s); the nginx map follows.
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
from .nginx_map import MapWriter
from .service import RelayService
from .store import open_store

log = logging.getLogger("ems_relay")

REFRESH_S = 30
FLUSH_S = 300
PURGE_S = 3600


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

    from .api import plugin_app, public_app

    store = open_store(cfg.store_url)
    await store.open()
    service = RelayService(cfg, store)
    await service.refresh_minis()

    async def purge() -> None:
        await store.purge_nonces(time.time())

    servers = [
        uvicorn.Server(uvicorn.Config(
            app, host=host, port=port, log_config=None, access_log=False,
            server_header=False, proxy_headers=False, lifespan="off",
        ))
        for app, (host, port) in (
            (public_app(service), cfg.public_bind),
            (plugin_app(service), cfg.plugin_bind),
        )
    ]
    tasks = [
        asyncio.create_task(_periodic(REFRESH_S, service.refresh_minis)),
        asyncio.create_task(_periodic(FLUSH_S, service.flush_last_seen)),
        asyncio.create_task(_periodic(PURGE_S, purge)),
    ]
    log.info("relay started", extra={"relay": cfg.relay_hostname, "zone": cfg.mini_zone})
    try:
        await asyncio.gather(*(s.serve() for s in servers))
    finally:
        for t in tasks:
            t.cancel()
        with contextlib.suppress(Exception):
            await service.flush_last_seen()
        await store.close()


async def _admin(cfg: RelayConfig, args: argparse.Namespace) -> int:
    store = open_store(cfg.store_url)
    await store.open()
    try:
        # The CLI only changes the store; the running server owns the nginx map and picks the
        # change up on its next refresh. Writing the map here would race with the server.
        svc = RelayService(cfg, store, MapWriter(None))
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
