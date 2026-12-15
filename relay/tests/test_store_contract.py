"""Both stores must behave the same. The Table Storage run needs Azurite (CI sets
RELAY_TEST_AZURITE); locally it is skipped."""

from __future__ import annotations

import asyncio
import uuid

import pytest

from ems_relay.store import AuditEvent, Invite, Mini, MiniIdTaken, PushHandle
from ems_relay.store.sqlite import SqliteStore

from .conftest import AZURITE


def _sqlite():
    return SqliteStore(":memory:")


def _tables():
    from ems_relay.store.tables import TableStore

    # Unique table names per run, so tests don't see each other's rows.
    store = TableStore.from_connection_string(AZURITE)
    suffix = uuid.uuid4().hex[:8]
    store._t = {n: store._svc.get_table_client(f"{n}{suffix}") for n in store._t}

    async def create():
        for t in store._t.values():
            await store._svc.create_table_if_not_exists(t.table_name)

    store.open = create  # type: ignore[method-assign]
    return store


BACKENDS = [pytest.param(_sqlite, id="sqlite")]
BACKENDS.append(pytest.param(_tables, id="tables", marks=pytest.mark.skipif(
    not AZURITE, reason="RELAY_TEST_AZURITE not set")))


@pytest.fixture(params=BACKENDS)
def make(request):
    return request.param


def scenario(make, body):
    async def go():
        s = make()
        await s.open()
        try:
            await body(s)
        finally:
            await s.close()

    asyncio.run(go())


def test_invite_claim_once_and_uniform(make):
    async def body(s):
        now = 1_000_000.0
        await s.create_invite(Invite("h1", now, now + 3600, note="for Anna"))
        assert await s.claim_invite("h1", Mini("aaaaaaaaaaaa", "pk", now), now) is True
        # used, unknown, expired and revoked all give the same False
        assert await s.claim_invite("h1", Mini("bbbbbbbbbbbb", "pk", now), now) is False
        assert await s.claim_invite("nope", Mini("cccccccccccc", "pk", now), now) is False
        await s.create_invite(Invite("h2", now, now + 10))
        assert await s.claim_invite("h2", Mini("dddddddddddd", "pk", now), now + 11) is False
        await s.create_invite(Invite("h3", now, now + 3600))
        assert await s.revoke_invite("h3", now) is True
        assert await s.claim_invite("h3", Mini("eeeeeeeeeeee", "pk", now), now) is False
        minis = await s.list_minis()
        assert [m.mini_id for m in minis] == ["aaaaaaaaaaaa"]
        inv = {i.code_hash: i for i in await s.list_invites()}
        assert inv["h1"].used_by == "aaaaaaaaaaaa"
        assert inv["h3"].revoked_at == now

    scenario(make, body)


def test_concurrent_claims_have_one_winner(make):
    async def body(s):
        now = 1_000_000.0
        await s.create_invite(Invite("race", now, now + 3600))
        results = await asyncio.gather(*(
            s.claim_invite("race", Mini(f"{c * 12}", "pk", now), now) for c in "abcdefgh"
        ))
        assert sum(results) == 1
        assert len(await s.list_minis()) == 1

    scenario(make, body)


def test_mini_id_collision_keeps_invite_usable(make):
    async def body(s):
        now = 1_000_000.0
        await s.create_invite(Invite("h1", now, now + 3600))
        await s.create_invite(Invite("h2", now, now + 3600))
        assert await s.claim_invite("h1", Mini("aaaaaaaaaaaa", "pk", now), now)
        with pytest.raises(MiniIdTaken):
            await s.claim_invite("h2", Mini("aaaaaaaaaaaa", "pk2", now), now)
        assert await s.claim_invite("h2", Mini("bbbbbbbbbbbb", "pk2", now), now)

    scenario(make, body)


def test_revoke_mini_and_last_seen(make):
    async def body(s):
        now = 1_000_000.0
        await s.create_invite(Invite("h1", now, now + 3600))
        await s.claim_invite("h1", Mini("aaaaaaaaaaaa", "pk", now), now)
        await s.set_last_seen({"aaaaaaaaaaaa": now + 5, "zzzzzzzzzzzz": now})
        m = await s.get_mini("aaaaaaaaaaaa")
        assert m.last_seen_at == now + 5 and m.active
        assert await s.revoke_mini("aaaaaaaaaaaa", now + 6) is True
        assert await s.revoke_mini("aaaaaaaaaaaa", now + 7) is False
        assert not (await s.get_mini("aaaaaaaaaaaa")).active
        assert await s.get_mini("nope") is None

    scenario(make, body)


def test_nonce_single_use_and_purge(make):
    async def body(s):
        assert await s.use_nonce("m1", "n" * 20, 100.0) is True
        assert await s.use_nonce("m1", "n" * 20, 100.0) is False
        assert await s.use_nonce("m2", "n" * 20, 100.0) is True  # scoped per Mini
        assert await s.use_nonce("m1", "x" * 20, 500.0) is True
        assert await s.purge_nonces(200.0) == 2
        assert await s.use_nonce("m1", "n" * 20, 100.0) is True

    scenario(make, body)


def test_audit_newest_first(make):
    async def body(s):
        for i in range(3):
            await s.append_audit(AuditEvent(1000.0 + i, "cli", f"a{i}", "t"))
        got = await s.list_audit(2)
        assert [e.action for e in got] == ["a2", "a1"]

    scenario(make, body)


def test_audit_large_limit(make):
    async def body(s):
        await s.append_audit(AuditEvent(1000.0, "cli", "a0", "t"))
        assert [e.action for e in await s.list_audit(10_000)] == ["a0"]

    scenario(make, body)


def test_tables_audit_page_size_is_capped():
    """Table Storage rejects a page size above 1000 (HTTP 400): the export asks for 10 000."""
    from ems_relay.store.tables import MAX_PAGE, TableStore

    seen = {}

    class FakeTable:
        def query_entities(self, query, parameters=None, results_per_page=None):
            seen["page"] = results_per_page

            async def it():
                if False:
                    yield {}

            return it()

    class FakeService:
        def get_table_client(self, name):
            return FakeTable()

    store = TableStore(FakeService())
    assert asyncio.run(store.list_audit(10_000)) == []
    assert seen["page"] == MAX_PAGE == 1000


def test_push_handles_are_per_mini_and_one_per_token(make):
    async def body(s):
        a = await s.put_handle(PushHandle("A" * 22, "aaaaaaaaaaaa", "t1", "sandbox", "x.y", 1.0))
        again = await s.put_handle(PushHandle("B" * 22, "aaaaaaaaaaaa", "t1", "production",
                                              "x.y", 2.0))
        assert again.handle == a.handle and again.env == "production"
        other = await s.put_handle(PushHandle("C" * 22, "bbbbbbbbbbbb", "t1", "sandbox", "x.y",
                                              3.0))
        assert other.handle == "C" * 22  # the same token at another Mini is its own handle
        assert await s.get_handle("bbbbbbbbbbbb", a.handle) is None
        got = await s.get_handle("aaaaaaaaaaaa", a.handle)
        assert got is not None and got.env == "production" and got.token == "t1"
        assert [h.handle for h in await s.list_handles("aaaaaaaaaaaa")] == [a.handle]
        assert not await s.delete_handle("bbbbbbbbbbbb", a.handle)
        assert await s.delete_handle("aaaaaaaaaaaa", a.handle)
        assert await s.list_handles("aaaaaaaaaaaa") == []

    scenario(make, body)


def test_the_offline_alert_flag(make):
    async def body(s):
        await s.create_invite(Invite("i" * 64, 0.0, 1e10))
        assert await s.claim_invite("i" * 64, Mini("cccccccccccc", "k", 1.0), 1.0)
        assert (await s.get_mini("cccccccccccc")).offline_alert_at is None
        await s.set_offline_alert("cccccccccccc", 123.0)
        assert (await s.get_mini("cccccccccccc")).offline_alert_at == 123.0
        await s.set_offline_alert("cccccccccccc", None)
        assert (await s.get_mini("cccccccccccc")).offline_alert_at is None

    scenario(make, body)


def test_accounts(make):
    from ems_relay.store import Account, AccountExists

    async def body(s):
        a = Account("acc1", "anna@example.test", "user", "scrypt$x", 1.0, "pending", name="Anna")
        await s.create_account(a)
        with pytest.raises(AccountExists):  # the address is unique
            await s.create_account(Account("acc2", "anna@example.test", "user", "h", 2.0))
        assert (await s.get_account_by_email("anna@example.test")).account_id == "acc1"
        assert await s.get_account_by_email("bob@example.test") is None
        assert await s.get_account("nope") is None
        a.status, a.approved_at, a.password_hash = "active", 5.0, "scrypt$y"
        await s.update_account(a)
        got = await s.get_account("acc1")
        assert (got.status, got.approved_at, got.password_hash, got.name) == \
            ("active", 5.0, "scrypt$y", "Anna")
        a.status, a.approved_at = "disabled", None
        await s.update_account(a)
        assert (await s.get_account("acc1")).approved_at is None
        await s.create_account(Account("acc3", "bob@example.test", "admin", "h", 3.0, "active",
                                       totp_secret="ABC"))
        assert [x.account_id for x in await s.list_accounts()] == ["acc1", "acc3"]
        await s.create_invite(Invite("h9", 1.0, 99.0, account_id="acc1"))
        assert (await s.list_invites())[0].account_id == "acc1"

    scenario(make, body)
