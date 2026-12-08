"""Registered iOS devices for APNs push (#483).

A tiny table in the EMS SQLite file: one row per device token, owned by the user who registered
it. EMS writes it (register / unregister / drop dead tokens); the external watchdog only READS it
(`mode=ro`), exactly like it reads the settings table, so it never takes the EMS writer lock.

Tokens are not passwords, but they address one person's phone: never log them.
"""
from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from ems.apns import Device

TABLE = "push_devices"
_DDL = (
    f"CREATE TABLE IF NOT EXISTS {TABLE} ("
    "token TEXT PRIMARY KEY, env TEXT NOT NULL, topic TEXT NOT NULL, user TEXT, "
    "created_at TEXT NOT NULL, last_seen TEXT NOT NULL)"
)
MAX_DEVICES = 20  # a household, not a fleet: refuse runaway registrations
MAX_PER_USER = 5  # one account can't crowd out the others
# A token re-registered by another user moves to that user: whoever holds the token IS that phone
# (e.g. the app signed in to EMS with a different account).


def _connect(db_path: str) -> sqlite3.Connection:
    return sqlite3.connect(db_path, timeout=5.0)


def init(db_path: str) -> None:
    conn = _connect(db_path)
    try:
        conn.execute(_DDL)
        conn.commit()
    finally:
        conn.close()


def upsert(db_path: str, device: Device, *, now: datetime | None = None) -> bool:
    """Register or refresh a device. False when the household limit is reached."""
    ts = (now or datetime.now(UTC)).isoformat()
    conn = _connect(db_path)
    try:
        conn.execute(_DDL)
        exists = conn.execute(f"SELECT 1 FROM {TABLE} WHERE token = ?",
                              (device.token,)).fetchone()
        if not exists:
            (count,) = conn.execute(f"SELECT COUNT(*) FROM {TABLE}").fetchone()
            (mine,) = conn.execute(f"SELECT COUNT(*) FROM {TABLE} WHERE user IS ?",
                                   (device.user,)).fetchone()
            if count >= MAX_DEVICES or mine >= MAX_PER_USER:
                return False
        conn.execute(
            f"INSERT INTO {TABLE} (token, env, topic, user, created_at, last_seen) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(token) DO UPDATE SET "
            "env = excluded.env, topic = excluded.topic, user = excluded.user, "
            "last_seen = excluded.last_seen",
            (device.token, device.env, device.topic, device.user, ts, ts),
        )
        conn.commit()
        return True
    finally:
        conn.close()


def delete(db_path: str, token: str, *, user: str | None = None) -> bool:
    """Remove one token. With `user`, only that user's own registration (no cross-user removal)."""
    conn = _connect(db_path)
    try:
        conn.execute(_DDL)
        if user is None:
            cur = conn.execute(f"DELETE FROM {TABLE} WHERE token = ?", (token,))
        else:
            cur = conn.execute(f"DELETE FROM {TABLE} WHERE token = ? AND user IS ?",
                               (token, user))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def delete_many(db_path: str, tokens: list[str]) -> int:
    if not tokens:
        return 0
    conn = _connect(db_path)
    try:
        conn.execute(_DDL)
        marks = ",".join("?" for _ in tokens)
        cur = conn.execute(f"DELETE FROM {TABLE} WHERE token IN ({marks})", tuple(tokens))
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def list_devices(db_path: str, *, readonly: bool = False, user: str | None = None
                 ) -> list[Device]:
    """All devices (or one user's). `readonly` opens `mode=ro` (watchdog).
    A missing DB or table gives []."""
    if not Path(db_path).is_file():
        return []
    try:
        conn = (sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
                if readonly else _connect(db_path))
    except sqlite3.Error:
        return []
    try:
        sql = f"SELECT token, env, topic, user FROM {TABLE}"
        rows = (conn.execute(sql + " WHERE user IS ?", (user,)).fetchall() if user is not None
                else conn.execute(sql).fetchall())
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    return [Device(token=t, env=e, topic=tp, user=u) for t, e, tp, u in rows]


__all__ = ["MAX_DEVICES", "MAX_PER_USER", "TABLE", "delete", "delete_many", "init",
           "list_devices", "upsert"]
