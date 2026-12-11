"""Azure Table Storage store (production).

The relay VM reaches the account with its managed identity; shared-key access is off on the
account. Tables are created by the Bicep stack (relay/infra): ``minis``, ``invites``, ``nonces``,
``audit``, ``pushhandles`` (partition = the Mini, row = the handle) and ``accounts`` (portal logins:
partition ``account`` keyed by id, plus partition ``email`` keyed by the address's SHA-256, which
makes an address unique through insert-if-absent).

Atomicity without cross-table transactions:
- an invite is claimed with an ETag-conditional update, so only one concurrent claim wins;
- the Mini row is then inserted; if that fails the claim is rolled back (same ETag rule);
- a nonce is an insert-if-absent: a replay conflicts.
"""

from __future__ import annotations

import contextlib
import hashlib
import secrets
from collections.abc import Callable
from typing import Any

from azure.core import MatchConditions
from azure.core.exceptions import (
    AzureError,
    ResourceExistsError,
    ResourceModifiedError,
    ResourceNotFoundError,
)
from azure.data.tables import UpdateMode
from azure.data.tables.aio import TableServiceClient

from . import Account, AccountExists, AuditEvent, Invite, Mini, MiniIdTaken, PushHandle, StoreError

_INVITE_PK = "invite"
_MINI_PK = "mini"
_AUDIT_PK = "audit"
_ACCOUNT_PK = "account"
_EMAIL_PK = "email"


def _clean(entity: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in entity.items() if v is not None}


def _invite(e: Any) -> Invite:
    return Invite(
        code_hash=e["RowKey"], created_at=e["created_at"], expires_at=e["expires_at"],
        note=e.get("note", ""), created_by=e.get("created_by", ""), used_at=e.get("used_at"),
        used_by=e.get("used_by"), revoked_at=e.get("revoked_at"),
        account_id=e.get("account_id", ""),
    )


def _mini(e: Any) -> Mini:
    return Mini(
        mini_id=e["RowKey"], public_key=e["public_key"], created_at=e["created_at"],
        note=e.get("note", ""), invite_hash=e.get("invite_hash", ""),
        revoked_at=e.get("revoked_at"), last_seen_at=e.get("last_seen_at"),
        offline_alert_at=e.get("offline_alert_at") or None,  # 0 = cleared
    )


def _account(e: Any) -> Account:
    return Account(
        account_id=e["RowKey"], email=e["email"], role=e["role"],
        password_hash=e["password_hash"], created_at=e["created_at"], status=e["status"],
        name=e.get("name", ""), totp_secret=e.get("totp_secret", ""),
        approved_at=e.get("approved_at") or None,  # 0 = none (MERGE cannot drop a property)
        disabled_at=e.get("disabled_at") or None,
    )


def _email_key(email: str) -> str:
    # An address may hold characters a RowKey may not ('/', '#', '?'): key on its hash.
    return hashlib.sha256(email.encode("utf-8")).hexdigest()


def _handle(e: Any) -> PushHandle:
    return PushHandle(handle=e["RowKey"], mini_id=e["PartitionKey"], token=e["token"],
                      env=e["env"], topic=e["topic"], created_at=e["created_at"])


# Table Storage returns at most 1000 entities per page; a larger page size is a 400.
MAX_PAGE = 1000


class TableStore:
    def __init__(self, service: TableServiceClient, on_close: Callable[[], Any] | None = None):
        self._svc = service
        self._on_close = on_close
        self._t = {n: service.get_table_client(n)
                   for n in ("minis", "invites", "nonces", "audit", "pushhandles", "accounts")}

    @classmethod
    def with_managed_identity(cls, endpoint: str) -> TableStore:
        from azure.identity.aio import ManagedIdentityCredential

        cred = ManagedIdentityCredential()
        return cls(TableServiceClient(endpoint=endpoint, credential=cred), on_close=cred.close)

    @classmethod
    def from_connection_string(cls, conn: str) -> TableStore:
        """Azurite / tests only."""
        return cls(TableServiceClient.from_connection_string(conn))

    async def open(self) -> None:
        return None

    async def create_tables(self) -> None:
        """Tests/Azurite: production tables come from Bicep."""
        for name in self._t:
            await self._svc.create_table_if_not_exists(name)

    async def close(self) -> None:
        for t in self._t.values():
            await t.close()
        await self._svc.close()
        if self._on_close:
            await self._on_close()

    async def _call(self, coro):
        try:
            return await coro
        except (ResourceExistsError, ResourceNotFoundError, ResourceModifiedError):
            raise  # expected outcomes; each caller handles the ones it can get
        except AzureError as exc:
            raise StoreError(type(exc).__name__) from exc
        except (OSError, TimeoutError) as exc:
            raise StoreError(type(exc).__name__) from exc

    async def _list(self, table: str, query: str | None = None, **params) -> list[Any]:
        try:
            t = self._t[table]
            it = t.query_entities(query, parameters=params) if query else t.list_entities()
            return [e async for e in it]
        except AzureError as exc:
            raise StoreError(type(exc).__name__) from exc

    # invites ------------------------------------------------------------------------------

    async def create_invite(self, invite: Invite) -> None:
        await self._call(self._t["invites"].create_entity(_clean({
            "PartitionKey": _INVITE_PK, "RowKey": invite.code_hash,
            "created_at": invite.created_at, "expires_at": invite.expires_at,
            "note": invite.note, "created_by": invite.created_by,
            "account_id": invite.account_id,
        })))

    async def list_invites(self) -> list[Invite]:
        rows = await self._list("invites", "PartitionKey eq @pk", pk=_INVITE_PK)
        return sorted((_invite(e) for e in rows), key=lambda i: i.created_at, reverse=True)

    async def _get_invite(self, code_hash: str) -> Any | None:
        try:
            return await self._call(self._t["invites"].get_entity(_INVITE_PK, code_hash))
        except ResourceNotFoundError:
            return None

    async def revoke_invite(self, code_hash: str, now: float) -> bool:
        e = await self._get_invite(code_hash)
        if e is None or e.get("used_at") is not None or e.get("revoked_at") is not None:
            return False
        try:
            await self._call(self._t["invites"].update_entity(
                {"PartitionKey": _INVITE_PK, "RowKey": code_hash, "revoked_at": now},
                mode=UpdateMode.MERGE, etag=e.metadata["etag"],
                match_condition=MatchConditions.IfNotModified,
            ))
        except ResourceModifiedError:
            return False
        return True

    async def claim_invite(self, code_hash: str, mini: Mini, now: float) -> bool:
        e = await self._get_invite(code_hash)
        if e is None or not _invite(e).usable(now):
            return False
        try:
            claimed = await self._call(self._t["invites"].update_entity(
                {"PartitionKey": _INVITE_PK, "RowKey": code_hash,
                 "used_at": now, "used_by": mini.mini_id},
                mode=UpdateMode.MERGE, etag=e.metadata["etag"],
                match_condition=MatchConditions.IfNotModified,
            ))
        except (ResourceModifiedError, ResourceNotFoundError):
            return False  # another claim won the race, or the invite is gone
        try:
            await self._call(self._t["minis"].create_entity(_clean({
                "PartitionKey": _MINI_PK, "RowKey": mini.mini_id,
                "public_key": mini.public_key, "created_at": mini.created_at,
                "note": mini.note, "invite_hash": code_hash,
            })))
        except BaseException as exc:
            if isinstance(exc, ResourceExistsError):
                existing = await self.get_mini(mini.mini_id)
                if existing is not None and existing.public_key == mini.public_key \
                        and existing.invite_hash == code_hash:
                    return True  # our own insert committed before an ambiguous failure
            elif isinstance(exc, StoreError):
                try:
                    if await self.get_mini(mini.mini_id) is not None:
                        return True  # the insert did commit; keep the claim
                except StoreError:
                    raise exc from None  # unknown outcome: keep the invite burned, fail closed
            # Undo the claim so the code stays usable; only if nobody touched it since.
            try:
                # REPLACE with the row as it was before the claim (no used_at/used_by).
                await self._t["invites"].update_entity(
                    dict(e), mode=UpdateMode.REPLACE,
                    etag=claimed["etag"], match_condition=MatchConditions.IfNotModified,
                )
            except AzureError:
                pass
            if isinstance(exc, ResourceExistsError):
                raise MiniIdTaken(mini.mini_id) from exc
            raise
        return True

    # minis --------------------------------------------------------------------------------

    async def get_mini(self, mini_id: str) -> Mini | None:
        try:
            return _mini(await self._call(self._t["minis"].get_entity(_MINI_PK, mini_id)))
        except ResourceNotFoundError:
            return None

    async def list_minis(self) -> list[Mini]:
        rows = await self._list("minis", "PartitionKey eq @pk", pk=_MINI_PK)
        return sorted((_mini(e) for e in rows), key=lambda m: m.created_at)

    async def revoke_mini(self, mini_id: str, now: float) -> bool:
        try:
            e = await self._call(self._t["minis"].get_entity(_MINI_PK, mini_id))
        except ResourceNotFoundError:
            return False
        if e.get("revoked_at") is not None:
            return False
        await self._call(self._t["minis"].update_entity(
            {"PartitionKey": _MINI_PK, "RowKey": mini_id, "revoked_at": now},
            mode=UpdateMode.MERGE,
        ))
        return True

    async def set_last_seen(self, seen: dict[str, float]) -> None:
        for mini_id, ts in seen.items():
            try:
                await self._call(self._t["minis"].update_entity(
                    {"PartitionKey": _MINI_PK, "RowKey": mini_id, "last_seen_at": ts},
                    mode=UpdateMode.MERGE,
                ))
            except ResourceNotFoundError:
                continue

    async def set_offline_alert(self, mini_id: str, at: float | None) -> None:
        # Table Storage drops a property only on REPLACE; MERGE with a sentinel 0 means "none".
        try:
            await self._call(self._t["minis"].update_entity(
                {"PartitionKey": _MINI_PK, "RowKey": mini_id, "offline_alert_at": at or 0.0},
                mode=UpdateMode.MERGE,
            ))
        except ResourceNotFoundError:
            pass

    # push handles -------------------------------------------------------------------------

    async def put_handle(self, handle: PushHandle) -> PushHandle:
        for h in await self.list_handles(handle.mini_id):
            if h.token == handle.token:
                if (h.env, h.topic) != (handle.env, handle.topic):
                    await self._call(self._t["pushhandles"].update_entity(
                        {"PartitionKey": h.mini_id, "RowKey": h.handle, "env": handle.env,
                         "topic": handle.topic}, mode=UpdateMode.MERGE))
                return PushHandle(h.handle, h.mini_id, h.token, handle.env, handle.topic,
                                  h.created_at)
        await self._call(self._t["pushhandles"].create_entity({
            "PartitionKey": handle.mini_id, "RowKey": handle.handle, "token": handle.token,
            "env": handle.env, "topic": handle.topic, "created_at": handle.created_at,
        }))
        # Table Storage has no unique index: two racing registrations of one token converge on
        # the oldest handle, and the other is removed.
        same = sorted((h for h in await self.list_handles(handle.mini_id)
                       if h.token == handle.token), key=lambda h: (h.created_at, h.handle))
        for extra in same[1:]:
            with contextlib.suppress(ResourceNotFoundError):
                await self._call(self._t["pushhandles"].delete_entity(extra.mini_id,
                                                                      extra.handle))
        return same[0] if same else handle

    async def get_handle(self, mini_id: str, handle: str) -> PushHandle | None:
        try:
            return _handle(await self._call(self._t["pushhandles"].get_entity(mini_id, handle)))
        except ResourceNotFoundError:
            return None

    async def list_handles(self, mini_id: str) -> list[PushHandle]:
        rows = await self._list("pushhandles", "PartitionKey eq @pk", pk=mini_id)
        return sorted((_handle(e) for e in rows), key=lambda h: h.created_at)

    async def delete_handle(self, mini_id: str, handle: str) -> bool:
        if await self.get_handle(mini_id, handle) is None:
            return False
        try:
            await self._call(self._t["pushhandles"].delete_entity(mini_id, handle))
        except ResourceNotFoundError:
            return False
        return True

    # nonces -------------------------------------------------------------------------------

    async def use_nonce(self, scope: str, nonce: str, expires_at: float) -> bool:
        try:
            await self._call(self._t["nonces"].create_entity(
                {"PartitionKey": scope, "RowKey": nonce, "expires_at": expires_at}
            ))
        except ResourceExistsError:
            return False
        return True

    async def purge_nonces(self, now: float) -> int:
        rows = await self._list("nonces", "expires_at lt @now", now=now)
        for e in rows:
            try:
                await self._call(self._t["nonces"].delete_entity(e["PartitionKey"], e["RowKey"]))
            except ResourceNotFoundError:
                pass
        return len(rows)

    # accounts -----------------------------------------------------------------------------

    def _account_row(self, a: Account) -> dict[str, Any]:
        return {"PartitionKey": _ACCOUNT_PK, "RowKey": a.account_id, "email": a.email,
                "role": a.role, "password_hash": a.password_hash, "created_at": a.created_at,
                "status": a.status, "name": a.name, "totp_secret": a.totp_secret,
                "approved_at": a.approved_at or 0.0, "disabled_at": a.disabled_at or 0.0}

    async def create_account(self, account: Account) -> None:
        t = self._t["accounts"]
        try:
            await self._call(t.create_entity({"PartitionKey": _EMAIL_PK,
                                              "RowKey": _email_key(account.email),
                                              "account_id": account.account_id}))
        except ResourceExistsError as exc:
            raise AccountExists(account.email) from exc
        try:
            await self._call(t.create_entity(self._account_row(account)))
        except BaseException as exc:
            with contextlib.suppress(AzureError):  # free the address again
                await t.delete_entity(_EMAIL_PK, _email_key(account.email))
            if isinstance(exc, ResourceExistsError):
                raise AccountExists(account.account_id) from exc
            raise

    async def get_account(self, account_id: str) -> Account | None:
        try:
            return _account(await self._call(
                self._t["accounts"].get_entity(_ACCOUNT_PK, account_id)))
        except ResourceNotFoundError:
            return None

    async def get_account_by_email(self, email: str) -> Account | None:
        try:
            e = await self._call(self._t["accounts"].get_entity(_EMAIL_PK, _email_key(email)))
        except ResourceNotFoundError:
            return None
        account = await self.get_account(e["account_id"])
        return account if account is not None and account.email == email else None

    async def list_accounts(self) -> list[Account]:
        rows = await self._list("accounts", "PartitionKey eq @pk", pk=_ACCOUNT_PK)
        return sorted((_account(e) for e in rows), key=lambda a: a.created_at)

    async def update_account(self, account: Account) -> None:
        row = self._account_row(account)
        for fixed in ("email", "created_at"):
            row.pop(fixed)
        try:
            await self._call(self._t["accounts"].update_entity(row, mode=UpdateMode.MERGE))
        except ResourceNotFoundError:
            pass

    # audit --------------------------------------------------------------------------------

    async def append_audit(self, event: AuditEvent) -> None:
        # Inverted millisecond timestamp: newest rows sort first.
        row = f"{10**13 - int(event.ts * 1000):013d}-{secrets.token_hex(4)}"
        await self._call(self._t["audit"].create_entity({
            "PartitionKey": _AUDIT_PK, "RowKey": row, "ts": event.ts, "actor": event.actor,
            "action": event.action, "target": event.target, "detail": event.detail,
        }))

    async def list_audit(self, limit: int = 100) -> list[AuditEvent]:
        out: list[AuditEvent] = []
        try:
            async for e in self._t["audit"].query_entities(
                "PartitionKey eq @pk", parameters={"pk": _AUDIT_PK},
                results_per_page=min(limit, MAX_PAGE),
            ):
                out.append(AuditEvent(ts=e["ts"], actor=e["actor"], action=e["action"],
                                      target=e.get("target", ""), detail=e.get("detail", "")))
                if len(out) >= limit:
                    break
        except AzureError as exc:
            raise StoreError(type(exc).__name__) from exc
        return out
