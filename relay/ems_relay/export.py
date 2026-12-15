"""Daily export of the relay state to blob storage (#500).

Table Storage has no point-in-time restore. Once a day the host runs ``ems-relay export``,
which writes one JSON document with all Minis, invites (hashes only), portal accounts and the
recent audit log
to the ``exports`` container (lifecycle: 30 days, plus blob soft delete). Nonces are not
exported: they expire within minutes.

Authentication is the VM's managed identity (Storage Blob Data Contributor on ``exports``
only). No SDK: one PUT Blob over the REST API.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import email.utils
import json
from collections.abc import Awaitable, Callable
from typing import Any

from .store import Store

AUDIT_LIMIT = 10_000
STORAGE_SCOPE = "https://storage.azure.com/.default"
API_VERSION = "2023-11-03"


async def snapshot(store: Store, now: dt.datetime) -> dict[str, Any]:
    return {
        "format": "ems-relay-export/v1",
        "exported_at": now.isoformat(),
        "minis": [dataclasses.asdict(m) for m in await store.list_minis()],
        "invites": [dataclasses.asdict(i) for i in await store.list_invites()],
        # Portal logins, with their scrypt hashes and TOTP secrets: a restore needs them, and
        # the export container is private to the relay's identity.
        "accounts": [dataclasses.asdict(a) for a in await store.list_accounts()],
        "audit": [dataclasses.asdict(e) for e in await store.list_audit(AUDIT_LIMIT)],
    }


def blob_name(now: dt.datetime) -> str:
    return f"relay-{now.astimezone(dt.UTC):%Y-%m-%d}.json"


async def upload(container_url: str, name: str, body: bytes,
                 token: Callable[[], Awaitable[str]]) -> None:
    import aiohttp

    headers = {
        "Authorization": f"Bearer {await token()}",
        "x-ms-version": API_VERSION,
        "x-ms-date": email.utils.formatdate(usegmt=True),
        "x-ms-blob-type": "BlockBlob",
        "Content-Type": "application/json",
    }
    url = f"{container_url.rstrip('/')}/{name}"
    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(timeout=timeout) as s, s.put(
            url, data=body, headers=headers) as r:
        if r.status != 201:
            detail = (await r.text())[:300]
            raise RuntimeError(f"export upload failed: HTTP {r.status} {detail}")


async def managed_identity_token() -> str:
    from azure.identity.aio import ManagedIdentityCredential

    async with ManagedIdentityCredential() as cred:
        return (await cred.get_token(STORAGE_SCOPE)).token


def encode(doc: dict[str, Any]) -> bytes:
    return json.dumps(doc, indent=1, sort_keys=True).encode()
