"""JSON key→value store on the shared SQLite DB (WAL + busy timeout). Backs both the runtime
settings (SPEC §9.4) and other runtime state (e.g. the manual override). Persistence only:
validation/defaults/schema for settings live in `ems.settings`.

The `table` is a fixed, code-supplied identifier (never user input) — guarded with `isidentifier`
so it can be interpolated into DDL/queries without an injection surface.
"""
from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

import aiosqlite

from ems.perf import atimed
from ems.storage import secret_box
from ems.storage.history import _connection_is_dead, _log, self_healing
from ems.storage.sqlite_guard import (
    hold_db_writer,
    run_async_write,
    run_pragma,
    short_busy_connection,
)

_BUSY_TIMEOUT_MS = 5000  # see ems/storage/history.py for the WAL/synchronous/timeout rationale


class SettingsConflict(Exception):
    """A non-secret row changed after the caller last read it."""


@self_healing
class SettingsStore:
    def __init__(self, db_path: str, *, table: str = "settings") -> None:
        if not table.isidentifier():
            raise ValueError(f"unsafe table name: {table!r}")
        self.db_path = db_path
        self.table = table
        # Long-lived connection (perf: BACKLOG B-49), mirroring HistoryStore — see its `__init__`
        # docstring for the full rationale (lazy-open, write-lock-serialized, reads share freely).
        self._db: aiosqlite.Connection | None = None
        self._connect_lock = asyncio.Lock()
        self._write_lock = asyncio.Lock()
        self._last_reheal_at: datetime | None = None  # see HistoryStore for the self-heal rationale
        # #231: secret-typed settings are encrypted at rest — only in the real settings table
        # (runtime_state / overrides never hold secrets).
        self._encrypt_secrets = table == "settings"

    async def _connection(self) -> aiosqlite.Connection:
        db = self._db
        if db is not None and _connection_is_dead(db):  # proactive self-heal (see HistoryStore)
            await self._discard_connection(db, reason="worker thread stopped / connection gone")
        if self._db is None:
            async with self._connect_lock:
                if self._db is None:
                    conn = aiosqlite.connect(self.db_path)
                    conn._thread.daemon = True  # see HistoryStore._connection() for rationale
                    db = await conn
                    await run_pragma(db, f"PRAGMA busy_timeout={_BUSY_TIMEOUT_MS}")
                    await run_pragma(db, "PRAGMA synchronous=NORMAL")  # WAL-safe; see HistoryStore
                    self._db = db
        return self._db

    async def _note_dead_connection(self, exc: BaseException, dead_conn) -> None:
        # Called by the `self_healing` retry wrapper — see HistoryStore for the full rationale
        # (including why the discard targets the connection the failing call was using).
        await self._discard_connection(dead_conn, reason=f"{type(exc).__name__}: {exc}")

    async def reset_connection(self) -> None:
        """Force the shared connection to be discarded + reopened on the next call (best-effort)."""
        await self._discard_connection(self._db, reason="watchdog reset")

    async def _discard_connection(self, dead_conn, *, reason: str) -> None:
        # See HistoryStore._discard_connection for the sibling-race rationale (a stale caller must
        # not close a connection a sibling already healed).
        async with self._connect_lock:
            db = self._db
            if db is None:
                return
            if dead_conn is not None and db is not dead_conn:
                _log.debug("%s: shared connection already healed by a sibling (%s) — skipping "
                           "discard", type(self).__name__, reason)
                return
            self._db = None
            self._last_reheal_at = datetime.now(UTC)
            _log.warning("%s: shared connection unusable (%s) — discarding; reopening on next call",
                         type(self).__name__, reason)
            try:
                await db.close()
            except Exception:
                pass

    def reheal_stats(self) -> dict:
        at = self._last_reheal_at
        return {"last_reheal_iso": at.isoformat() if at else None}

    @asynccontextmanager
    async def _conn(self):
        yield await self._connection()

    @asynccontextmanager
    async def _write_conn(self):
        async with self._write_lock:
            async with hold_db_writer(self.db_path):
                db = await self._connection()
                async with short_busy_connection(db, default_ms=_BUSY_TIMEOUT_MS):
                    try:
                        yield db
                    except Exception:
                        try:
                            await db.rollback()
                        except Exception:
                            _log.debug("settings rollback after write error failed", exc_info=True)
                        raise

    async def close(self) -> None:
        async with self._connect_lock:
            if self._db is not None:
                await self._db.close()
                self._db = None

    def __del__(self) -> None:
        # Synchronous cleanup for a discarded-without-close() store — see HistoryStore.__del__
        # for the full rationale (avoids an indeterminate deferred file-close on aiosqlite's
        # background worker thread).
        db = self._db
        if db is None:
            return
        conn = getattr(db, "_connection", None)
        if conn is not None:
            db._connection = None
            try:
                conn.close()
            except Exception:
                pass

    async def init(self) -> None:
        async with self._write_conn() as db:
            await run_pragma(db, "PRAGMA journal_mode=WAL")
            await db.execute(
                f"CREATE TABLE IF NOT EXISTS {self.table} "
                "(key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            await db.commit()
            if self._encrypt_secrets:
                await self._encrypt_legacy_plaintext(db)
        if self._encrypt_secrets:
            try:
                await asyncio.to_thread(secret_box.scrub_backups, self.db_path)
            except Exception:
                _log.warning("secrets: backup scrub failed (non-fatal)", exc_info=True)

    async def _encrypt_legacy_plaintext(self, db: aiosqlite.Connection) -> None:
        """#231 migration: re-encrypt any secret row still stored as plaintext (installs from
        before encryption at rest, or a row seeded by an older build). Idempotent; runs on every
        init and is a no-op once all secrets are ciphertext. A failure is logged, never fatal —
        the plaintext keeps working and the next boot retries."""
        keys = sorted(secret_box.secret_keys())
        if not keys:
            return
        marks = ",".join("?" for _ in keys)
        cur = await db.execute(
            f"SELECT key, value FROM {self.table} WHERE key IN ({marks})", keys)
        rows = await cur.fetchall()
        updates: list[tuple[str, str]] = []
        for key, raw in rows:
            try:
                value = json.loads(raw)
            except (ValueError, TypeError):
                continue
            if secret_box.needs_encryption(key, value):
                try:
                    updates.append((secret_box.encode_for_store(self.db_path, key, value), key))
                except Exception:
                    _log.warning("secrets: could not encrypt stored %s — left as is; retrying "
                                 "next boot", key, exc_info=True)
                    return
        if not updates:
            return
        await db.executemany(f"UPDATE {self.table} SET value = ? WHERE key = ?", updates)
        await db.commit()
        _log.info("secrets: encrypted %d plaintext secret setting(s) at rest", len(updates))

    async def configured_limits(self) -> list[str]:
        """Only report which installation limits were set. No credential reads."""
        async with self._conn() as db:
            cursor = await db.execute(
                f"SELECT key FROM {self.table} WHERE key IN "
                "('control.grid_fuse','control.grid_limit_w','ev.circuit_a','ev.charger_kw',"
                "'house.charger_load_balancing') ORDER BY key"
            )
            return [row[0] for row in await cursor.fetchall()]

    async def all(self) -> dict[str, Any]:
        """Every stored key → decoded JSON value. A corrupt row is skipped, not fatal."""
        async with atimed("store.settings.read"):
            async with self._conn() as db:
                db.row_factory = aiosqlite.Row
                cur = await db.execute(f"SELECT key, value FROM {self.table}")
                rows = await cur.fetchall()
        out: dict[str, Any] = {}
        for r in rows:
            if self._encrypt_secrets:
                ok, value = secret_box.decode_from_store(self.db_path, r["key"], r["value"])
                if ok:
                    out[r["key"]] = value
                continue
            try:
                out[r["key"]] = json.loads(r["value"])
            except (ValueError, TypeError):
                continue
        return out

    async def set_many(
        self, items: dict[str, Any], *, remove: tuple[str, ...] = (),
        expected: dict[str, Any] | None = None,
    ) -> None:
        """Upsert the given key→value pairs in a single transaction. No-op for an empty dict.

        Settings are not a battery command, but a lost write must stay visible: a lock that
        survives the retry budget is re-raised (F-45), not swallowed.
        """
        if not items:
            return
        # Encode (and encrypt secrets, #231) before taking the write lock: a key-file problem
        # fails the save loudly instead of silently persisting plaintext.
        encoded = [
            (key, secret_box.encode_for_store(self.db_path, key, value)
             if self._encrypt_secrets else json.dumps(value))
            for key, value in items.items()
        ]

        async def _body() -> None:
            async with atimed("store.settings.write"):
                async with self._write_conn() as db:
                    if expected:
                        # Compare non-secret JSON rows in the same transaction as the write.
                        # None denotes an absent row. Existing callers skip this check.
                        await db.execute("BEGIN IMMEDIATE")
                        for key, value in expected.items():
                            async with db.execute(
                                f"SELECT value FROM {self.table} WHERE key = ?", (key,)
                            ) as cursor:
                                row = await cursor.fetchone()
                            if (row is None) != (value is None) or (
                                row is not None and json.loads(row[0]) != value
                            ):
                                raise SettingsConflict
                    if remove:
                        await db.executemany(
                            f"DELETE FROM {self.table} WHERE key = ?", [(k,) for k in remove]
                        )
                    for key, raw in encoded:
                        await db.execute(
                            f"INSERT INTO {self.table} (key, value) VALUES (?, ?) "
                            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                            (key, raw),
                        )
                    await db.commit()

        await run_async_write(
            self.db_path, "settings", "settings", _body, swallow=False)

    async def delete(self, *keys: str) -> None:
        """Remove the given keys (used to clear runtime state such as a manual override)."""
        if not keys:
            return

        async def _body() -> None:
            async with atimed("store.settings.write"):
                async with self._write_conn() as db:
                    await db.executemany(
                        f"DELETE FROM {self.table} WHERE key = ?", [(k,) for k in keys]
                    )
                    await db.commit()

        await run_async_write(
            self.db_path, "settings", "settings", _body, swallow=False)
