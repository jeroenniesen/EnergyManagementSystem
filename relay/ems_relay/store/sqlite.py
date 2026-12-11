"""SQLite store: local development, tests and hosting outside Azure."""

from __future__ import annotations

import asyncio
import sqlite3
import threading
from pathlib import Path

from . import Account, AccountExists, AuditEvent, Invite, Mini, MiniIdTaken, PushHandle, StoreError

_SCHEMA = """
CREATE TABLE IF NOT EXISTS invites (
    code_hash TEXT PRIMARY KEY, created_at REAL NOT NULL, expires_at REAL NOT NULL,
    note TEXT NOT NULL DEFAULT '', created_by TEXT NOT NULL DEFAULT '',
    used_at REAL, used_by TEXT, revoked_at REAL, account_id TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS accounts (
    account_id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE, role TEXT NOT NULL,
    password_hash TEXT NOT NULL, created_at REAL NOT NULL, status TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '', totp_secret TEXT NOT NULL DEFAULT '',
    approved_at REAL, disabled_at REAL
);
CREATE TABLE IF NOT EXISTS minis (
    mini_id TEXT PRIMARY KEY, public_key TEXT NOT NULL, created_at REAL NOT NULL,
    note TEXT NOT NULL DEFAULT '', invite_hash TEXT NOT NULL DEFAULT '',
    revoked_at REAL, last_seen_at REAL, offline_alert_at REAL
);
CREATE TABLE IF NOT EXISTS push_handles (
    mini_id TEXT NOT NULL, handle TEXT NOT NULL, token TEXT NOT NULL, env TEXT NOT NULL,
    topic TEXT NOT NULL, created_at REAL NOT NULL,
    PRIMARY KEY (mini_id, handle), UNIQUE (mini_id, token)
);
CREATE TABLE IF NOT EXISTS nonces (
    scope TEXT NOT NULL, nonce TEXT NOT NULL, expires_at REAL NOT NULL,
    PRIMARY KEY (scope, nonce)
);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, actor TEXT NOT NULL,
    action TEXT NOT NULL, target TEXT NOT NULL DEFAULT '', detail TEXT NOT NULL DEFAULT ''
);
"""


class SqliteStore:
    def __init__(self, path: str) -> None:
        self._path = path
        self._conn: sqlite3.Connection | None = None
        self._lock = threading.Lock()

    async def open(self) -> None:
        if self._path != ":memory:":
            Path(self._path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self._path, check_same_thread=False, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.executescript(_SCHEMA)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(minis)")}
        if "offline_alert_at" not in cols:  # databases from before #502
            conn.execute("ALTER TABLE minis ADD COLUMN offline_alert_at REAL")
        cols = {r[1] for r in conn.execute("PRAGMA table_info(invites)")}
        if "account_id" not in cols:  # databases from before the portal
            conn.execute("ALTER TABLE invites ADD COLUMN account_id TEXT NOT NULL DEFAULT ''")
        self._conn = conn

    async def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    async def _run(self, fn):
        def locked():
            if self._conn is None:
                raise StoreError("store not open")
            with self._lock:
                try:
                    return fn(self._conn)
                except sqlite3.IntegrityError:
                    raise
                except sqlite3.Error as exc:
                    raise StoreError(str(exc)) from exc

        return await asyncio.to_thread(locked)

    # invites ------------------------------------------------------------------------------

    async def create_invite(self, invite: Invite) -> None:
        await self._run(
            lambda c: c.execute(
                "INSERT INTO invites (code_hash, created_at, expires_at, note, created_by,"
                " account_id) VALUES (?, ?, ?, ?, ?, ?)",
                (invite.code_hash, invite.created_at, invite.expires_at, invite.note,
                 invite.created_by, invite.account_id),
            )
        )

    async def list_invites(self) -> list[Invite]:
        rows = await self._run(
            lambda c: c.execute("SELECT * FROM invites ORDER BY created_at DESC").fetchall()
        )
        return [Invite(**dict(r)) for r in rows]

    async def revoke_invite(self, code_hash: str, now: float) -> bool:
        cur = await self._run(
            lambda c: c.execute(
                "UPDATE invites SET revoked_at = ? WHERE code_hash = ?"
                " AND used_at IS NULL AND revoked_at IS NULL",
                (now, code_hash),
            )
        )
        return cur.rowcount == 1

    async def claim_invite(self, code_hash: str, mini: Mini, now: float) -> bool:
        def tx(c: sqlite3.Connection) -> bool:
            c.execute("BEGIN IMMEDIATE")
            try:
                cur = c.execute(
                    "UPDATE invites SET used_at = ?, used_by = ? WHERE code_hash = ?"
                    " AND used_at IS NULL AND revoked_at IS NULL AND expires_at > ?",
                    (now, mini.mini_id, code_hash, now),
                )
                if cur.rowcount != 1:
                    c.execute("ROLLBACK")
                    return False
                c.execute(
                    "INSERT INTO minis (mini_id, public_key, created_at, note, invite_hash)"
                    " VALUES (?, ?, ?, ?, ?)",
                    (mini.mini_id, mini.public_key, mini.created_at, mini.note, code_hash),
                )
                c.execute("COMMIT")
                return True
            except sqlite3.IntegrityError as exc:
                c.execute("ROLLBACK")
                raise MiniIdTaken(mini.mini_id) from exc
            except BaseException:
                c.execute("ROLLBACK")
                raise

        return await self._run(tx)

    # minis --------------------------------------------------------------------------------

    async def get_mini(self, mini_id: str) -> Mini | None:
        row = await self._run(
            lambda c: c.execute("SELECT * FROM minis WHERE mini_id = ?", (mini_id,)).fetchone()
        )
        return Mini(**dict(row)) if row else None

    async def list_minis(self) -> list[Mini]:
        rows = await self._run(
            lambda c: c.execute("SELECT * FROM minis ORDER BY created_at").fetchall()
        )
        return [Mini(**dict(r)) for r in rows]

    async def revoke_mini(self, mini_id: str, now: float) -> bool:
        cur = await self._run(
            lambda c: c.execute(
                "UPDATE minis SET revoked_at = ? WHERE mini_id = ? AND revoked_at IS NULL",
                (now, mini_id),
            )
        )
        return cur.rowcount == 1

    async def set_last_seen(self, seen: dict[str, float]) -> None:
        if seen:
            await self._run(
                lambda c: c.executemany(
                    "UPDATE minis SET last_seen_at = ? WHERE mini_id = ?",
                    [(ts, mid) for mid, ts in seen.items()],
                )
            )

    async def set_offline_alert(self, mini_id: str, at: float | None) -> None:
        await self._run(lambda c: c.execute(
            "UPDATE minis SET offline_alert_at = ? WHERE mini_id = ?", (at, mini_id)))

    # push handles -------------------------------------------------------------------------

    async def put_handle(self, handle: PushHandle) -> PushHandle:
        def tx(c: sqlite3.Connection) -> PushHandle:
            c.execute("BEGIN IMMEDIATE")
            try:
                row = c.execute("SELECT * FROM push_handles WHERE mini_id = ? AND token = ?",
                                (handle.mini_id, handle.token)).fetchone()
                if row is not None:
                    c.execute("UPDATE push_handles SET env = ?, topic = ? WHERE mini_id = ? AND"
                              " handle = ?", (handle.env, handle.topic, handle.mini_id,
                                              row["handle"]))
                    out = PushHandle(**{**dict(row), "env": handle.env, "topic": handle.topic})
                else:
                    c.execute("INSERT INTO push_handles (mini_id, handle, token, env, topic,"
                              " created_at) VALUES (?, ?, ?, ?, ?, ?)",
                              (handle.mini_id, handle.handle, handle.token, handle.env,
                               handle.topic, handle.created_at))
                    out = handle
                c.execute("COMMIT")
                return out
            except BaseException:
                c.execute("ROLLBACK")
                raise

        return await self._run(tx)

    async def get_handle(self, mini_id: str, handle: str) -> PushHandle | None:
        row = await self._run(lambda c: c.execute(
            "SELECT * FROM push_handles WHERE mini_id = ? AND handle = ?",
            (mini_id, handle)).fetchone())
        return PushHandle(**dict(row)) if row else None

    async def list_handles(self, mini_id: str) -> list[PushHandle]:
        rows = await self._run(lambda c: c.execute(
            "SELECT * FROM push_handles WHERE mini_id = ? ORDER BY created_at",
            (mini_id,)).fetchall())
        return [PushHandle(**dict(r)) for r in rows]

    async def delete_handle(self, mini_id: str, handle: str) -> bool:
        cur = await self._run(lambda c: c.execute(
            "DELETE FROM push_handles WHERE mini_id = ? AND handle = ?", (mini_id, handle)))
        return cur.rowcount == 1

    # nonces -------------------------------------------------------------------------------

    async def use_nonce(self, scope: str, nonce: str, expires_at: float) -> bool:
        def ins(c: sqlite3.Connection) -> bool:
            try:
                c.execute(
                    "INSERT INTO nonces (scope, nonce, expires_at) VALUES (?, ?, ?)",
                    (scope, nonce, expires_at),
                )
                return True
            except sqlite3.IntegrityError:
                return False

        return await self._run(ins)

    async def purge_nonces(self, now: float) -> int:
        cur = await self._run(
            lambda c: c.execute("DELETE FROM nonces WHERE expires_at < ?", (now,))
        )
        return cur.rowcount

    # accounts -----------------------------------------------------------------------------

    async def create_account(self, account: Account) -> None:
        def ins(c: sqlite3.Connection) -> None:
            try:
                c.execute(
                    "INSERT INTO accounts (account_id, email, role, password_hash, created_at,"
                    " status, name, totp_secret, approved_at, disabled_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (account.account_id, account.email, account.role, account.password_hash,
                     account.created_at, account.status, account.name, account.totp_secret,
                     account.approved_at, account.disabled_at))
            except sqlite3.IntegrityError as exc:
                raise AccountExists(account.email) from exc

        await self._run(ins)

    async def get_account(self, account_id: str) -> Account | None:
        row = await self._run(lambda c: c.execute(
            "SELECT * FROM accounts WHERE account_id = ?", (account_id,)).fetchone())
        return Account(**dict(row)) if row else None

    async def get_account_by_email(self, email: str) -> Account | None:
        row = await self._run(lambda c: c.execute(
            "SELECT * FROM accounts WHERE email = ?", (email,)).fetchone())
        return Account(**dict(row)) if row else None

    async def list_accounts(self) -> list[Account]:
        rows = await self._run(lambda c: c.execute(
            "SELECT * FROM accounts ORDER BY created_at").fetchall())
        return [Account(**dict(r)) for r in rows]

    async def update_account(self, account: Account) -> None:
        await self._run(lambda c: c.execute(
            "UPDATE accounts SET role = ?, password_hash = ?, status = ?, name = ?,"
            " totp_secret = ?, approved_at = ?, disabled_at = ? WHERE account_id = ?",
            (account.role, account.password_hash, account.status, account.name,
             account.totp_secret, account.approved_at, account.disabled_at,
             account.account_id)))

    # audit --------------------------------------------------------------------------------

    async def append_audit(self, event: AuditEvent) -> None:
        await self._run(
            lambda c: c.execute(
                "INSERT INTO audit (ts, actor, action, target, detail) VALUES (?, ?, ?, ?, ?)",
                (event.ts, event.actor, event.action, event.target, event.detail),
            )
        )

    async def list_audit(self, limit: int = 100) -> list[AuditEvent]:
        rows = await self._run(
            lambda c: c.execute(
                "SELECT ts, actor, action, target, detail FROM audit ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        )
        return [AuditEvent(**dict(r)) for r in rows]
