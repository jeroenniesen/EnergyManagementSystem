"""Private subprocess entrypoint for the same-version admission test.

Never boot a copy of the user's database: even in watch-only that could refresh an
OAuth grant, send a notification or reconnect a relay. Only inspect the copy read-only.
"""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path


def check_copy(path: Path, config: Path | None = None) -> None:
    from ems.config import load_config
    from ems.storage import secret_box
    from ems.storage.history import LATEST_SCHEMA_VERSION

    database = path / "ems.sqlite"
    cfg = load_config(config or path / "config.yaml")
    if cfg.db_path != "ems/data/ems.sqlite":
        raise RuntimeError("nonstandard database location")
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        if db.execute("PRAGMA user_version").fetchone()[0] != LATEST_SCHEMA_VERSION:
            raise RuntimeError("same-schema handover required")
        db.execute("SELECT 1 FROM raw_samples LIMIT 1")
        for name, raw in db.execute("SELECT key, value FROM settings"):
            stored = json.loads(raw)
            if secret_box.is_encrypted(stored):
                if not secret_box.key_path_for(str(database)).is_file():
                    raise RuntimeError("settings key missing")
                key = secret_box.load_key(str(database))
                if secret_box.decrypt_value(key, name, stored) is None:
                    raise RuntimeError("unreadable setting")


def probe() -> None:
    # Defence in depth, not a sandbox for running untrusted packages.
    def deny_network(event, _args):
        if event in {
            "socket.connect",
            "socket.bind",
            "socket.sendto",
            "socket.getaddrinfo",
            "subprocess.Popen",
            "os.system",
        }:
            raise RuntimeError("external effect during trial")

    sys.addaudithook(deny_network)
    import httpx

    from ems.main import app

    async def run():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://localhost",
            ) as client:
                live = await client.get("/health/live")
                ready = await client.get("/health/ready")
                if not live.json().get("boot_id") or ready.json()["status"] != "ready":
                    raise RuntimeError("trial failed")

    asyncio.run(run())


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--original":
        root = Path(sys.argv[2])
        check_copy(root / "ems/data", root / "config.yaml")
    elif len(sys.argv) == 2:
        check_copy(Path(sys.argv[1]))
    elif os.environ.get("EMS_DB_PATH") == str(Path.cwd() / "trial.sqlite"):
        probe()
    else:
        raise SystemExit(2)
