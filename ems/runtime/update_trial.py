"""One-shot, networkless container. Source is a stopped, read-only generation."""

import asyncio
import os
import shutil
import sqlite3
import sys
import tempfile
from contextlib import closing
from importlib.metadata import version
from pathlib import Path

from ems.runtime.supervisor_probe import check_copy, probe
from ems.storage.history import LATEST_SCHEMA_VERSION, HistoryStore


async def migrate(database: Path):
    store = HistoryStore(str(database))
    try:
        await store.init()
    finally:
        await store.close()


def clone(source: Path, target: Path, config: Path) -> None:
    db = source / "ems.sqlite"
    if not db.is_file() or (source / "ems.sqlite.restore").exists() or any(target.iterdir()):
        raise RuntimeError("invalid generation")
    size = 0
    for entry in source.rglob("*"):
        if entry.is_symlink() or not (entry.is_file() or entry.is_dir()):
            raise RuntimeError("unexpected storage entry")
        size += entry.stat().st_size
    if shutil.disk_usage(target).free < size + 2 * db.stat().st_size + 64 * 1024**2:
        raise RuntimeError("insufficient free space")
    # Include the stopped WAL. Recover it on writable storage, never on A.
    shutil.copytree(
        source,
        target,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("ems.sqlite-shm", "ems.sqlite.owner"),
    )
    database = target / "ems.sqlite"
    snapshot = target / ".verified.sqlite"
    with closing(sqlite3.connect(database)) as src, closing(sqlite3.connect(snapshot)) as dst:
        if src.execute("PRAGMA user_version").fetchone()[0] > LATEST_SCHEMA_VERSION:
            raise RuntimeError("schema downgrade")
        src.execute("SELECT 1 FROM raw_samples LIMIT 1")
        src.backup(dst)
        if dst.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise RuntimeError("snapshot invalid")
    for suffix in ("-wal", "-shm"):
        Path(str(database) + suffix).unlink(missing_ok=True)
    os.replace(snapshot, database)
    asyncio.run(migrate(database))
    with closing(sqlite3.connect(database)) as migrated:
        if migrated.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise RuntimeError("migration failed")
    check_copy(target, config)


def main():
    if version("ems") != sys.argv[1]:
        raise RuntimeError("unexpected candidate version")
    os.environ.pop("EMS_DB_PATH", None)
    os.environ.pop("EMS_CONTAINER_MANAGED", None)
    clone(Path("/source"), Path("/var/lib/ems"), Path("/app/scripts/pilot.yaml"))
    # Never boot real account data during the trial, even in watch-only mode.
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["EMS_DB_PATH"] = str(Path(tmp) / "trial.sqlite")
        probe()


if __name__ == "__main__":
    main()
