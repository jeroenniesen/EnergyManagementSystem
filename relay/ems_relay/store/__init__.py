"""Relay state behind one async interface.

Two implementations: :mod:`.sqlite` (local development, tests, hosting outside Azure) and
:mod:`.tables` (Azure Table Storage via managed identity, production). Both must pass
``tests/test_store_contract.py``.

The store holds no energy data: Minis (public keys, status), hashed invites, nonces, the audit
log, push handles (#502: a phone's APNs token, bound to one Mini) and portal accounts (admins and
households that signed up; passwords only as scrypt hashes).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass
class Invite:
    code_hash: str
    created_at: float
    expires_at: float
    note: str = ""
    created_by: str = ""
    used_at: float | None = None
    used_by: str | None = None
    revoked_at: float | None = None
    account_id: str = ""  # the household account that made it ("" = made by an admin or the CLI)

    def usable(self, now: float) -> bool:
        return self.used_at is None and self.revoked_at is None and now < self.expires_at


@dataclass
class Mini:
    mini_id: str
    public_key: str
    created_at: float
    note: str = ""
    invite_hash: str = ""
    revoked_at: float | None = None
    last_seen_at: float | None = None
    # #502: when the relay told this Mini's phones it was offline; cleared by "back online".
    offline_alert_at: float | None = None

    @property
    def active(self) -> bool:
        return self.revoked_at is None


@dataclass
class PushHandle:
    """A phone's APNs token, registered by one Mini. Only that Mini can push to it."""

    handle: str
    mini_id: str
    token: str
    env: str  # "sandbox" | "production"
    topic: str
    created_at: float


@dataclass
class Account:
    """A portal login: an admin, or a household that signed up (portal, self sign-up)."""

    account_id: str
    email: str  # lower-cased; unique
    role: str  # "admin" | "user"
    password_hash: str
    created_at: float
    status: str = "pending"  # "pending" (awaits approval) | "active" | "disabled"
    name: str = ""
    totp_secret: str = ""  # base32; admins always have one
    approved_at: float | None = None
    disabled_at: float | None = None

    @property
    def active(self) -> bool:
        return self.status == "active"


@dataclass
class AuditEvent:
    ts: float
    actor: str
    action: str
    target: str = ""
    detail: str = ""


class StoreError(Exception):
    """The backend failed (unreachable, throttled, …). Callers fail closed."""


class MiniIdTaken(StoreError):
    """The pre-generated mini id already exists; retry with a new one."""


class AccountExists(Exception):
    """An account with that e-mail address (or id) already exists."""


class Store(Protocol):
    async def open(self) -> None: ...
    async def close(self) -> None: ...

    async def create_invite(self, invite: Invite) -> None: ...
    async def list_invites(self) -> list[Invite]: ...
    async def revoke_invite(self, code_hash: str, now: float) -> bool: ...

    async def claim_invite(self, code_hash: str, mini: Mini, now: float) -> bool:
        """Atomically mark the invite used by ``mini`` and create the Mini.

        Returns False when the invite is unknown, used, revoked or expired — one answer for all
        four. Exactly one of several concurrent claims for the same code can succeed.
        """
        ...

    async def get_mini(self, mini_id: str) -> Mini | None: ...
    async def list_minis(self) -> list[Mini]: ...
    async def revoke_mini(self, mini_id: str, now: float) -> bool: ...
    async def set_last_seen(self, seen: dict[str, float]) -> None: ...
    async def set_offline_alert(self, mini_id: str, at: float | None) -> None: ...

    async def put_handle(self, handle: PushHandle) -> PushHandle:
        """Store ``handle``; if this Mini already registered the same token, update that one's env
        and topic and return it instead (one handle per token per Mini)."""
        ...

    async def get_handle(self, mini_id: str, handle: str) -> PushHandle | None: ...
    async def list_handles(self, mini_id: str) -> list[PushHandle]: ...
    async def delete_handle(self, mini_id: str, handle: str) -> bool: ...

    async def use_nonce(self, scope: str, nonce: str, expires_at: float) -> bool:
        """Record a nonce; False if it was already used (a replay)."""
        ...

    async def purge_nonces(self, now: float) -> int: ...

    async def create_account(self, account: Account) -> None:
        """Insert; ``AccountExists`` when the e-mail address or id is taken."""
        ...

    async def get_account(self, account_id: str) -> Account | None: ...
    async def get_account_by_email(self, email: str) -> Account | None: ...
    async def list_accounts(self) -> list[Account]: ...

    async def update_account(self, account: Account) -> None:
        """Overwrite the mutable fields (all but id, e-mail and created_at)."""
        ...

    async def append_audit(self, event: AuditEvent) -> None: ...
    async def list_audit(self, limit: int = 100) -> list[AuditEvent]: ...


def open_store(url: str) -> Store:
    """``sqlite:///path/relay.db`` or ``azure-tables:https://<account>.table.core.windows.net``."""
    if url.startswith("sqlite:///"):
        from .sqlite import SqliteStore

        return SqliteStore(url.removeprefix("sqlite:///") or ":memory:")
    if url == "sqlite::memory:":
        from .sqlite import SqliteStore

        return SqliteStore(":memory:")
    if url.startswith("azure-tables:"):
        from .tables import TableStore

        return TableStore.with_managed_identity(url.removeprefix("azure-tables:"))
    raise ValueError("RELAY_STORE must start with sqlite:/// or azure-tables:")
