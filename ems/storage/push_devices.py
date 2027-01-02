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
    "negative_hour", "ev_departure_risk",
    "appliance_tip", "weekly_digest", "low_solar_tomorrow", "price_opportunity",
    "ev_charging_expensive",  # advice only: EMS never stops the charger
}
TIP_KEYS = frozenset(_TIPS)  # the "tips" category; every other pushed key is an "alert"

# Homeowner review gap 4: finer choices per phone. Old apps only know alerts/tips, so each new
# category falls back to the tips choice when the phone never set it.
CAR_KEYS = frozenset({"ev_charging_expensive", "ev_departure_risk"})
WEEKLY_KEYS = frozenset({"weekly_digest"})
# Always delivered, also in quiet hours: something is down, data is at risk, the battery ignores
# EMS, or the resident must act now (plug the car in, a planned charge is blocked).
URGENT_KEYS = frozenset({
    "battery_down", "battery_up", "p1_down", "p1_up", "store_unhealthy", "backup_failed",
    "device_down", "device_up",  # the resident asked for this message per device
    "battery_not_following", "battery_following_again", "ev_plug_in", "charge_blocked_by_cap",
    "watchdog_disk_low", "watchdog_control_silent", "watchdog_control_back",
})  # recoveries too: an outage push at night must not wait for its all-clear until morning
# Only true while it happens: in quiet hours these are skipped (the in-app copy stays), not held.
SKIP_IN_QUIET_KEYS = frozenset({
    "negative_hour", "ev_departure_risk",
    "ev_charging_expensive", "charge_goal_risk", "charge_goal_reached",
})
_EXTRA_COLUMNS = (("car", "INTEGER"), ("weekly", "INTEGER"), ("quiet_start", "TEXT"),
                  ("quiet_end", "TEXT"))
_DEFERRED_DDL = (
    "CREATE TABLE IF NOT EXISTS push_deferred ("
    "token TEXT NOT NULL, key TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL, "
    "created_at TEXT NOT NULL, PRIMARY KEY (token, key))"
)


def category(key: str) -> str:
    """alerts / tips / car / weekly — the phone choice that governs one notification key."""
    if key in CAR_KEYS:
        return "car"
    if key in WEEKLY_KEYS:
        return "weekly"
    return "tips" if key in _TIPS else "alerts"


def _choice_sql(key: str, *, new_columns: bool = True) -> str:
    """SQL for 'this phone wants `key`' over push_preferences alias p (NULL row = defaults)."""
    cat = category(key)
    if not new_columns:  # a table from before the car/weekly columns (read-only readers)
        cat = "tips" if cat in ("car", "weekly") and key not in WEEKLY_KEYS else cat
    if cat == "alerts":
        return "COALESCE(p.alerts, 1) = 1"
    if cat == "tips":
        return "COALESCE(p.tips, 1) = 1"
    if cat == "weekly":
        if not new_columns:
            return "COALESCE(p.tips, 0) = 1"
        return "COALESCE(p.weekly, p.tips, 0) = 1"  # weekly push is opt-in (as before)
    return "COALESCE(p.car, p.tips, 1) = 1"


def _columns(conn: sqlite3.Connection) -> set[str]:
    return {r[1] for r in conn.execute("PRAGMA table_info(push_preferences)").fetchall()}


def _ensure_columns(conn: sqlite3.Connection) -> None:
    """Writers only (init at boot, upsert). Readers check `_columns` and fall back."""
    conn.execute(_PREFS_DDL)
    have = _columns(conn)
    for name, kind in _EXTRA_COLUMNS:
        if name not in have:
            try:
                conn.execute(f"ALTER TABLE push_preferences ADD COLUMN {name} {kind}")
            except sqlite3.OperationalError as exc:  # another writer added it first
                if "duplicate column" not in str(exc):
                    raise


def valid_hhmm(value: object) -> bool:
    if not isinstance(value, str) or len(value) != 5 or value[2] != ":":
        return False
    hh, mm = value[:2], value[3:]
    return hh.isdigit() and mm.isdigit() and int(hh) < 24 and int(mm) < 60


def in_quiet_hours(start: str | None, end: str | None, local_hhmm: str) -> bool:
    """True when local time HH:MM falls in [start, end), wrapping past midnight (22:00–07:00).
    Equal or missing bounds mean no quiet hours."""
    if not (valid_hhmm(start) and valid_hhmm(end)) or start == end:
        return False
    assert start is not None and end is not None
    if start < end:
        return start <= local_hhmm < end
    return local_hhmm >= start or local_hhmm < end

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
        _ensure_columns(conn)
        conn.execute(_DEFERRED_DDL)
        conn.commit()
    finally:
        conn.close()


def upsert(db_path: str, device: Device, *, now: datetime | None = None,
           preferences: tuple[bool, bool] | None = None,
           extra: dict | None = None) -> bool:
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
        if extra and preferences is not None:
            # Newer apps: car / weekly choices and quiet hours. Only keys that were sent change.
            _ensure_columns(conn)
            sets, vals = [], []
            for name in ("car", "weekly"):
                if name in extra:
                    sets.append(f"{name} = ?")
                    vals.append(None if extra[name] is None else int(bool(extra[name])))
            if "quiet_start" in extra or "quiet_end" in extra:
                sets += ["quiet_start = ?", "quiet_end = ?"]
                vals += [extra.get("quiet_start"), extra.get("quiet_end")]
            if sets:
                conn.execute(f"UPDATE push_preferences SET {', '.join(sets)} WHERE token = ?",
                             (*vals, device.token))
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
            conn.execute(_DEFERRED_DDL)
            conn.execute("DELETE FROM push_deferred WHERE token = ?", (token,))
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
        conn.execute(_DEFERRED_DDL)
        conn.execute(f"DELETE FROM push_deferred WHERE token IN ({marks})", tuple(tokens))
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
        return routing_snapshot(db_path, notification_key, readonly=readonly, user=user)[1]
    except sqlite3.Error:
        return []


def routing_snapshot(db_path: str, notification_key: str | None, *,
                     readonly: bool = True,
                     user: str | None = None) -> tuple[set[str], list[Device]]:
    """Read all direct registrations and allowed recipients together.

    Keep opted-out tokens in the first set so they cannot be reached through a second
    route. Propagate database errors to the dispatcher rather than assuming no opt-outs.
    """
    conn = (sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro",
                            uri=True, timeout=2.0) if readonly else _connect(db_path))
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if TABLE not in tables:
            return set(), []
        join = ""
        allowed = "0" if notification_key == "weekly_digest" else "1"
        if notification_key is not None and "push_preferences" in tables:
            join = " LEFT JOIN push_preferences p ON d.token = p.token AND d.user IS p.user"
            allowed = _choice_sql(notification_key, new_columns=_has_new_columns(conn, readonly))
        sql = f"SELECT d.token, d.env, d.topic, d.user, {allowed} FROM {TABLE} d{join}"
        if user is not None:
            sql += " WHERE d.user IS ?"
        rows = conn.execute(sql, (user,) if user is not None else ()).fetchall()
    finally:
        conn.close()
    return {r[0] for r in rows}, [
        Device(token=t, env=e, topic=tp, user=u) for t, e, tp, u, ok in rows if ok
    ]


def _has_new_columns(conn: sqlite3.Connection, readonly: bool = True) -> bool:
    """`init` adds the new columns at boot; until then (or for the read-only watchdog on an old
    table) readers fall back to the alerts/tips choice."""
    return {"car", "weekly"} <= _columns(conn)


def preference_allows(db_path: str, token: str, notification_key: str) -> bool:
    """A phone's choice for one notification, by APNs token (also for phones that push through
    the relay, #502). Without a saved choice: alerts and tips on, the weekly digest off; car and
    weekly follow the tips choice until the phone sets them."""
    default = notification_key != "weekly_digest"
    if not Path(db_path).is_file():
        return default
    try:
        conn = _connect(db_path)
    except sqlite3.Error:
        return default
    try:
        if not _columns(conn):
            return default
        sql = _choice_sql(notification_key, new_columns=_has_new_columns(conn))
        row = conn.execute(f"SELECT {sql} FROM push_preferences p WHERE token = ?",
                           (token,)).fetchone()
    except sqlite3.Error:
        return default
    finally:
        conn.close()
    return default if row is None else bool(row[0])


def preferences(db_path: str, token: str) -> dict | None:
    """The saved choices of one phone (for the app to show), or None."""
    if not Path(db_path).is_file():
        return None
    try:
        conn = _connect(db_path)
        try:
            if not _has_new_columns(conn) or "quiet_end" not in _columns(conn):
                return None
            row = conn.execute(
                "SELECT alerts, tips, car, weekly, quiet_start, quiet_end FROM push_preferences "
                "WHERE token = ?", (token,)).fetchone()
        finally:
            conn.close()
    except sqlite3.Error:
        return None
    if row is None:
        return None
    alerts, tips, car, weekly, qs, qe = row
    return {"alerts": bool(alerts), "tips": bool(tips),
            "car": bool(tips) if car is None else bool(car),
            "weekly": bool(tips) if weekly is None else bool(weekly),
            "quiet_start": qs, "quiet_end": qe}


def explicit_choice(db_path: str, token: str, key: str) -> bool | None:
    """The phone's own car/weekly choice when it set one (newer apps), else None."""
    cat = category(key)
    if cat not in ("car", "weekly") or not Path(db_path).is_file():
        return None
    try:
        conn = _connect(db_path)
        try:
            if not _has_new_columns(conn):
                return None
            row = conn.execute(f"SELECT {cat} FROM push_preferences WHERE token = ?",
                               (token,)).fetchone()
        finally:
            conn.close()
    except sqlite3.Error:
        return None
    return None if row is None or row[0] is None else bool(row[0])


def quiet_window(db_path: str, token: str) -> tuple[str, str] | None:
    p = preferences(db_path, token)
    if not p or not (valid_hhmm(p["quiet_start"]) and valid_hhmm(p["quiet_end"])):
        return None
    return p["quiet_start"], p["quiet_end"]


def defer(db_path: str, token: str, key: str, title: str, body: str, *,
          now: datetime | None = None) -> None:
    """Hold one push for a phone in quiet hours; a newer one of the same key replaces it."""
    conn = _connect(db_path)
    try:
        conn.execute(_DEFERRED_DDL)
        conn.execute(
            "INSERT INTO push_deferred (token, key, title, body, created_at) VALUES (?,?,?,?,?) "
            "ON CONFLICT(token, key) DO UPDATE SET title=excluded.title, body=CASE "
            # Several appliances can be done in one night. Name them all in one push.
            "WHEN excluded.key != 'appliance_done' OR push_deferred.title = excluded.title "
            "THEN excluded.body WHEN instr(push_deferred.body, excluded.title) > 0 "
            "THEN push_deferred.title || '. ' || push_deferred.body "
            "ELSE excluded.body || ' ' || push_deferred.title || '.' END, "
            "created_at=excluded.created_at",
            (token, key, title, body, (now or datetime.now(UTC)).isoformat()))
        conn.commit()
    finally:
        conn.close()


def deferred(db_path: str) -> list[dict]:
    if not Path(db_path).is_file():
        return []
    conn = _connect(db_path)
    try:
        conn.execute(_DEFERRED_DDL)
        rows = conn.execute(
            "SELECT token, key, title, body, created_at FROM push_deferred ORDER BY created_at"
        ).fetchall()
    finally:
        conn.close()
    return [dict(zip(("token", "key", "title", "body", "created_at"), r, strict=True))
            for r in rows]


def drop_deferred(db_path: str, token: str, key: str) -> None:
    conn = _connect(db_path)
    try:
        conn.execute(_DEFERRED_DDL)
        conn.execute("DELETE FROM push_deferred WHERE token = ? AND key = ?", (token, key))
        conn.commit()
    finally:
        conn.close()


__all__ = ["CAR_KEYS", "MAX_DEVICES", "MAX_PER_USER", "SKIP_IN_QUIET_KEYS", "TABLE",
           "URGENT_KEYS", "WEEKLY_KEYS",
           "category", "defer", "deferred", "delete", "delete_many", "drop_deferred",
           "explicit_choice",
           "in_quiet_hours", "init", "TIP_KEYS", "list_devices", "preference_allows",
           "preferences", "quiet_window", "upsert", "valid_hhmm"]
