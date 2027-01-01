"""Restore a database backup from the app: check, stage, and swap at the next start.

EMS keeps the database open in many places, so a restore never replaces it while running. `stage`
prepares the backup next to the live file as `<db>.restore`; `apply_pending`, the first thing a boot
does, swaps it in and keeps the replaced database.

A restore brings back measurements and settings. Two things deliberately do NOT come back:

* control: the restored EMS always starts in watch-only without a go-live stamp (SPEC §13), because
  its settings and plan state are from another moment;
* access: accounts, sessions, tokens and paired phones stay as they are now, so a restore can
  neither lock the owner out nor bring back an account or phone that was removed since.
"""
from __future__ import annotations

import logging
import os
import sqlite3
import time
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from ems import roles
from ems.control.go_live import (
    GO_LIVE_STAMP_KEY,
    LIVE_WATCH_SINCE_KEY,
    OPERATIONAL_KEY,
    WATCH_ONLY_KEY,
)
from ems.domain import PhysicalMode
from ems.storage.control_state import ControlStateStore
from ems.storage.history import LATEST_SCHEMA_VERSION

_log = logging.getLogger("ems.storage")

# A staged restore belongs to the restart right after it. A forgotten one must not replace weeks of
# newer data at some later start.
MAX_STAGED_SECONDS = 3600
_ACCESS_TABLES = (
    "users", "auth_tokens", "invites", "remote_devices", "remote_pairing_codes",
    "push_devices", "push_preferences", "push_deferred",
)
_SHARED_TOKEN_KEY = "web.auth_token"


class NotRestorable(Exception):
    """The file is not a backup this version can restore. `reason` is a stable code for the UI."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _staged(db_path: str) -> Path:
    return Path(f"{db_path}.restore")


def prepared(db_path: str) -> bool:
    """Whether a restore waits for the next start."""
    try:
        return time.time() - _staged(db_path).stat().st_mtime <= MAX_STAGED_SECONDS
    except OSError:
        return False


def cancel(db_path: str) -> None:
    _staged(db_path).unlink(missing_ok=True)


def _battery_left_on_automatic(db_path: str) -> bool:
    """Whether EMS stopped with the battery on automatic. After a hard exit it can still be charging
    or discharging, and the restored EMS only watches: nothing would ever end that."""
    state = ControlStateStore(db_path).load()
    # An unreadable state proves nothing, so it counts as "not on automatic".
    return isinstance(state, dict) and state.get("last_confirmed_action") in (
        None, PhysicalMode.AUTO.value)


def check(path: str | Path) -> None:
    """Raise `NotRestorable` unless `path` is an intact EMS database of a known schema."""
    try:
        with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5.0)) as db:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"settings", "raw_samples"} <= tables:
                raise NotRestorable("not_ems")
            if db.execute("PRAGMA user_version").fetchone()[0] > LATEST_SCHEMA_VERSION:
                raise NotRestorable("newer_version")
            if db.execute("PRAGMA integrity_check(1)").fetchone()[0] != "ok":
                raise NotRestorable("damaged")
            # A trigger or view would run as SQL of the file's author on our first write.
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE type IN ('trigger', 'view')"
            ).fetchone():
                raise NotRestorable("not_ems")
    except sqlite3.DatabaseError as exc:
        raise NotRestorable("damaged") from exc


def _keep_access(db: sqlite3.Connection, live_path: str) -> None:
    db.isolation_level = None  # ATTACH cannot run inside a transaction
    db.execute("ATTACH DATABASE ? AS live", (f"file:{live_path}?mode=rw",))
    db.execute("BEGIN")
    live = dict(db.execute("SELECT name, sql FROM live.sqlite_master WHERE type='table'"))
    for table in _ACCESS_TABLES:
        db.execute(f"DROP TABLE IF EXISTS main.{table}")
        if table not in live:
            continue
        db.execute(live[table])
        db.execute(f"INSERT INTO main.{table} SELECT * FROM live.{table}")
        for (sql,) in db.execute(
            "SELECT sql FROM live.sqlite_master WHERE type='index' AND tbl_name=? AND sql NOTNULL",
            (table,),
        ).fetchall():
            db.execute(sql)
    db.execute("DELETE FROM main.settings WHERE key = ?", (_SHARED_TOKEN_KEY,))
    db.execute("INSERT INTO main.settings SELECT * FROM live.settings WHERE key = ?",
               (_SHARED_TOKEN_KEY,))
    db.execute("COMMIT")


def stage(backup: str | Path, db_path: str) -> None:
    """Prepare `backup` to replace `db_path` at the next start. Blocking; `backup` is not changed.
    Raises `NotRestorable`, `OSError` or `sqlite3.Error`, and then leaves nothing staged."""
    check(backup)
    target = _staged(db_path)
    part = Path(f"{target}.part")
    try:
        part.unlink(missing_ok=True)
        with closing(sqlite3.connect(f"file:{backup}?mode=ro", uri=True, timeout=30.0)) as source:
            source.execute("VACUUM INTO ?", (str(part),))
        with closing(sqlite3.connect(f"file:{part}", uri=True, timeout=30.0)) as db:
            db.execute("PRAGMA journal_mode=DELETE")
            with db:
                db.execute("CREATE TABLE IF NOT EXISTS runtime_state "
                           "(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
                db.executemany(
                    "INSERT INTO settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    [(WATCH_ONLY_KEY, "true"), (OPERATIONAL_KEY, "false")])
                db.executemany("DELETE FROM runtime_state WHERE key = ?",
                               [(GO_LIVE_STAMP_KEY,), (LIVE_WATCH_SINCE_KEY,),
                                (roles.EVIDENCE_KEY,)])
            _keep_access(db, db_path)
        os.replace(part, target)
    except BaseException:
        part.unlink(missing_ok=True)
        raise


def apply_pending(db_path: str) -> bool:
    """Swap in a staged restore. Call before anything opens the database. Never raises: when the
    swap fails, the current database stays."""
    target = _staged(db_path)
    try:
        Path(f"{target}.part").unlink(missing_ok=True)
        if not target.exists():
            return False
        if time.time() - target.stat().st_mtime > MAX_STAGED_SECONDS:
            _log.warning("restore: ignored a backup that was prepared over an hour ago")
            target.unlink()
            return False
        if not _battery_left_on_automatic(db_path):
            _log.warning("restore: cancelled, EMS stopped before the battery was on automatic")
            target.unlink()
            return False
        # Again, now that nothing else writes: access may have been revoked since `stage`.
        with closing(sqlite3.connect(f"file:{target}", uri=True, timeout=30.0)) as db:
            _keep_access(db, db_path)
        backups = Path(db_path).parent / "backups"
        backups.mkdir(exist_ok=True)
        earlier = list(backups.glob("before-restore-*"))
        kept = backups / f"before-restore-{datetime.now(UTC):%Y%m%dT%H%M%S}.sqlite"
        moved: list[tuple[str, str]] = []
        try:
            for suffix in ("-wal", "-shm", ""):
                if os.path.exists(db_path + suffix):
                    os.replace(db_path + suffix, f"{kept}{suffix}")
                    moved.append((db_path + suffix, f"{kept}{suffix}"))
            os.replace(target, db_path)
        except OSError:
            for original, copy in moved:
                os.replace(copy, original)
            raise
        for old in earlier:
            old.unlink(missing_ok=True)
        _log.warning("restore: backup restored; the replaced database is %s", kept)
        return True
    except Exception:
        _log.exception("restore: could not swap in the prepared backup; keeping the current data")
        return False
