from __future__ import annotations

import datetime as dt
import json

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from ems_relay import export
from ems_relay.store import AuditEvent, Invite, Mini
from ems_relay.store.sqlite import SqliteStore

from .conftest import run

NOW = dt.datetime(2026, 12, 9, 3, 30, tzinfo=dt.UTC)


async def _store() -> SqliteStore:
    s = SqliteStore(":memory:")
    await s.open()
    t = NOW.timestamp()
    await s.create_invite(Invite(code_hash="h" * 64, created_at=t, expires_at=t + 3600, note="n"))
    await s.claim_invite("h" * 64, Mini(mini_id="abc123", public_key="pk", created_at=t), t)
    await s.append_audit(AuditEvent(ts=t, actor="cli", action="invite.create"))
    return s


def test_snapshot_has_minis_invites_audit_but_no_nonces():
    async def go():
        s = await _store()
        await s.use_nonce("enroll", "n1", NOW.timestamp() + 60)
        doc = json.loads(export.encode(await export.snapshot(s, NOW)))
        await s.close()
        return doc

    doc = run(go())
    assert doc["format"] == "ems-relay-export/v1"
    assert [m["mini_id"] for m in doc["minis"]] == ["abc123"]
    assert doc["invites"][0]["used_by"] == "abc123"
    assert doc["audit"][0]["action"] == "invite.create"
    assert "nonces" not in doc


def test_blob_name_is_daily_utc():
    local = NOW.astimezone(dt.timezone(dt.timedelta(hours=-5)))
    assert export.blob_name(local) == "relay-2026-12-09.json"


@pytest.mark.parametrize("status", [201, 403])
def test_upload_puts_block_blob_with_bearer(status):
    seen: dict = {}

    async def handler(request: web.Request) -> web.Response:
        seen.update(path=request.path, headers=dict(request.headers), body=await request.read())
        return web.Response(status=status, text="" if status == 201 else "AuthorizationFailure")

    async def token() -> str:
        return "tok"

    async def go():
        app = web.Application()
        app.router.add_put("/exports/{name}", handler)
        async with TestServer(app) as srv:
            await export.upload(str(srv.make_url("/exports/")), "relay-x.json", b"{}", token)

    if status == 201:
        run(go())
        assert seen["path"] == "/exports/relay-x.json"
        assert seen["headers"]["Authorization"] == "Bearer tok"
        assert seen["headers"]["x-ms-blob-type"] == "BlockBlob"
        assert seen["body"] == b"{}"
    else:
        with pytest.raises(RuntimeError, match="HTTP 403"):
            run(go())
