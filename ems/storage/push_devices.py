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
_PREFS_DDL = (
    "CREATE TABLE IF NOT EXISTS push_preferences ("
    "token TEXT PRIMARY KEY, user TEXT, alerts INTEGER NOT NULL, tips INTEGER NOT NULL)"
)
_TIPS = {
    "appliance_tip", "weekly_digest", "low_solar_tomorrow", "price_opportunity",
    "ev_charging_expensive",  # advice only: EMS never stops the charger
}
TIP_KEYS = frozenset(_TIPS)  # the "tips" category; every other pushed key is an "alert"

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
        conn.execute(_PREFS_DDL)
        conn.commit()
    finally:
        conn.close()


def upsert(db_path: str, device: Device, *, now: datetime | None = None,
           preferences: tuple[bool, bool] | None = None) -> bool:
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
        conn.execute(_PREFS_DDL)
        conn.execute("DELETE FROM push_preferences WHERE token = ? AND user IS NOT ?",
                     (device.token, device.user))
        if preferences is not None:
            conn.execute(
                "INSERT INTO push_preferences (token, user, alerts, tips) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(token) DO UPDATE SET user=excluded.user, alerts=excluded.alerts, "
                "tips=excluded.tips",
                (device.token, device.user, int(preferences[0]), int(preferences[1])),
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
        if cur.rowcount:
            conn.execute(_PREFS_DDL)
            conn.execute("DELETE FROM push_preferences WHERE token = ?", (token,))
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
        conn.execute(_PREFS_DDL)
        conn.execute(f"DELETE FROM push_preferences WHERE token IN ({marks})", tuple(tokens))
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def list_devices(db_path: str, *, readonly: bool = False, user: str | None = None,
                 notification_key: str | None = None) -> list[Device]:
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
        sql = f"SELECT d.token, d.env, d.topic, d.user FROM {TABLE} d"
        params = ()
        filters = []
        has_preferences = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='push_preferences'"
        ).fetchone()
        if notification_key is not None and has_preferences:
            sql += " LEFT JOIN push_preferences p ON d.token = p.token AND d.user IS p.user"
            column = "tips" if notification_key in _TIPS else "alerts"
            default_enabled = 0 if notification_key == "weekly_digest" else 1
            filters.append(f"COALESCE(p.{column}, {default_enabled}) = 1")
        elif notification_key == "weekly_digest":
            return []  # weekly APNs requires explicit opt-in
        if user is not None:
            params = (user,)
            filters.append("d.user IS ?")
        if filters:
            sql += " WHERE " + " AND ".join(filters)
        rows = conn.execute(sql, params).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    return [Device(token=t, env=e, topic=tp, user=u) for t, e, tp, u in rows]


def preference_allows(db_path: str, token: str, notification_key: str) -> bool:
    """A phone's alert/tip choice for one notification, by APNs token (also for phones that push
    through the relay, #502). Without a saved choice: alerts and tips on, the weekly digest off."""
    column = "tips" if notification_key in _TIPS else "alerts"
    default = notification_key != "weekly_digest"
    if not Path(db_path).is_file():
        return default
    try:
        conn = _connect(db_path)
    except sqlite3.Error:
        return default
    try:
        row = conn.execute(f"SELECT {column} FROM push_preferences WHERE token = ?",
                           (token,)).fetchone()
    except sqlite3.Error:
        return default
    finally:
        conn.close()
    return default if row is None else bool(row[0])


__all__ = ["MAX_DEVICES", "MAX_PER_USER", "TABLE", "delete", "delete_many", "init",
           "TIP_KEYS", "list_devices", "preference_allows", "upsert"]
