from __future__ import annotations

import time

import pytest

from ems_relay import crypto
from ems_relay.service import EnrollError, RateLimited, parse_tunnel_auth
from ems_relay.tunnel import TunnelDenied

from .conftest import MiniKey, run


def enroll(service, key: MiniKey, invite: str, ip: str = "198.51.100.1", **over):
    b = key.enroll_body(invite, **over)
    return run(service.enroll(invite=b["invite"], public_key=b["public_key"], ts=b["ts"],
                              nonce=b["nonce"], signature=b["signature"], client_ip=ip))


def new_mini(service, key: MiniKey) -> str:
    code, _ = run(service.create_invite("test"))
    return enroll(service, key, code)["mini_id"]


# enrolment -------------------------------------------------------------------------------

def test_enroll_returns_identity_and_no_secret(service, mini_key):
    code, _ = run(service.create_invite("for Anna"))
    out = enroll(service, mini_key, code)
    assert crypto.MINI_ID_RE.fullmatch(out["mini_id"])
    assert out["hostname"] == f"{out['mini_id']}.home.example.test"
    assert out["relay"] == {"hostname": "relay.example.test"}
    stored = run(service.store.get_mini(out["mini_id"]))
    assert stored.public_key == mini_key.public  # public key only; no secret exists


def test_invite_codes_are_long_and_hashed(service):
    code, inv = run(service.create_invite())
    assert len(crypto.normalize_invite(code)) == 26
    assert inv.code_hash == crypto.invite_hash(code.lower().replace("-", " "))
    assert code not in str(run(service.store.list_invites()))


def test_enroll_errors_are_uniform(service, mini_key):
    code, _ = run(service.create_invite())
    enroll(service, mini_key, code)
    other = MiniKey()
    expired_code, _ = run(service.create_invite(hours=1))
    service.clock = lambda: time.time() + 2 * 3600
    for bad in (code, "AAAAA-BBBBB", expired_code):
        with pytest.raises(EnrollError):
            enroll(service, other, bad, ip=f"198.51.100.{len(bad)}")


def test_enroll_needs_proof_of_key(service, mini_key):
    code, _ = run(service.create_invite())
    with pytest.raises(EnrollError):
        enroll(service, mini_key, code, public_key=MiniKey().public)
    # The code was not consumed by the failed attempt.
    assert enroll(service, mini_key, code)["mini_id"]


def test_enroll_proof_is_bound_to_the_invite(service, mini_key):
    code1, _ = run(service.create_invite())
    code2, _ = run(service.create_invite())
    body = mini_key.enroll_body(code1)
    with pytest.raises(EnrollError):
        run(service.enroll(invite=code2, public_key=body["public_key"], ts=body["ts"],
                           nonce=body["nonce"], signature=body["signature"], client_ip="x"))


def test_enroll_rate_limits_and_lockout(service, mini_key):
    for i in range(5):
        with pytest.raises(EnrollError):
            enroll(service, mini_key, f"WRONG{i}", ip="198.51.100.9")
    code, _ = run(service.create_invite())
    with pytest.raises(RateLimited):
        enroll(service, mini_key, code, ip="198.51.100.9")
    assert enroll(service, mini_key, code, ip="198.51.100.10")


def test_max_minis(service, cfg):
    object.__setattr__(cfg, "max_minis", 1)
    new_mini(service, MiniKey())
    code, _ = run(service.create_invite())
    with pytest.raises(EnrollError):
        enroll(service, MiniKey(), code)


# tunnel login ----------------------------------------------------------------------------

def login(service, key: MiniKey, mid: str, ip: str = "203.0.113.7", **kw) -> str:
    return run(service.authenticate_tunnel(key.tunnel_auth(mid, **kw), ip))


def denied(service, header: str, ip: str = "203.0.113.7") -> TunnelDenied:
    with pytest.raises(TunnelDenied) as exc:
        run(service.authenticate_tunnel(header, ip))
    return exc.value


def test_tunnel_login(service, mini_key):
    mid = new_mini(service, mini_key)
    assert login(service, mini_key, mid) == mid


def test_tunnel_login_rejects_wrong_key_replay_stale_and_purpose(service, mini_key):
    mid = new_mini(service, mini_key)
    assert denied(service, MiniKey().tunnel_auth(mid)).status == 401
    header = mini_key.tunnel_auth(mid)
    run(service.authenticate_tunnel(header, "203.0.113.7"))
    assert denied(service, header).status == 401  # nonce replay
    stale = denied(service, mini_key.tunnel_auth(mid, ts=int(time.time()) - 900))
    assert stale.status == 401 and stale.error == "bad_signature"
    assert abs(stale.extra["relay_time"] - time.time()) < 5  # lets the Mini spot its clock
    assert denied(service, mini_key.tunnel_auth(mid, purpose="frp-login")).status == 401
    assert denied(service, mini_key.tunnel_auth("zzzzzzzzzzzz")).status == 401  # unknown


@pytest.mark.parametrize("header", [
    "", "Bearer x", "EMS-Ed25519", "EMS-Ed25519 mini_id=a",
    "EMS-Ed25519 mini_id=a, mini_id=a, ts=1, nonce=n, sig=s",
    "EMS-Ed25519 mini_id=a, ts=1, nonce=n, sig=s, extra=x",
    "EMS-Ed25519 mini_id=a b, ts=1, nonce=n, sig=s",
    "EMS-Ed25519 " + "x" * 600,
])
def test_malformed_tunnel_headers(header):
    assert parse_tunnel_auth(header) is None


def test_revoked_answer_needs_the_minis_own_signature(service, mini_key):
    mid = new_mini(service, mini_key)
    run(service.revoke_mini(mid))
    assert denied(service, MiniKey().tunnel_auth(mid)).status == 401  # anyone else: no hint
    d = denied(service, mini_key.tunnel_auth(mid))
    assert (d.status, d.error) == (403, "revoked")


def test_forged_logins_lock_out_the_sender_not_the_mini(service, mini_key):
    mid = new_mini(service, mini_key)
    for _ in range(30):
        denied(service, MiniKey().tunnel_auth(mid), ip="198.51.100.77")
    assert denied(service, mini_key.tunnel_auth(mid), ip="198.51.100.77").status == 429
    assert login(service, mini_key, mid, ip="198.51.100.78") == mid


def test_store_outage_is_503(service, store, mini_key):
    from ems_relay.store import StoreError

    mid = new_mini(service, mini_key)

    async def broken(*a, **k):
        raise StoreError("down")

    store.use_nonce = broken
    assert denied(service, mini_key.tunnel_auth(mid)).status == 503


class FakeHub:
    def __init__(self, connected):
        self._connected, self.dropped = list(connected), []

    def connected(self):
        return self._connected

    def known(self):
        return set(self._connected)

    def drop(self, mini_id):
        self.dropped.append(mini_id)


def test_revocation_closes_the_tunnel(service, mini_key):
    mid = new_mini(service, mini_key)
    service.hub = FakeHub([mid])
    assert run(service.revoke_mini(mid)) is True
    assert service.hub.dropped == [mid]


def test_cli_revocation_closes_the_tunnel_on_refresh(service, store, mini_key):
    a, b = new_mini(service, mini_key), new_mini(service, MiniKey())
    service.hub = FakeHub([a, b])
    run(store.revoke_mini(a, time.time()))  # as the CLI would, in another process
    run(service.refresh_minis())
    assert service.hub.dropped == [a]


def test_last_seen_is_batched_and_kept_fresh_while_connected(service, store, mini_key):
    mid = new_mini(service, mini_key)
    login(service, mini_key, mid)
    assert run(store.get_mini(mid)).last_seen_at is None
    run(service.flush_last_seen())
    first = run(store.get_mini(mid)).last_seen_at
    assert first is not None
    service.hub = FakeHub([mid])
    service.clock = lambda: time.time() + 3600
    run(service.flush_last_seen())
    assert run(store.get_mini(mid)).last_seen_at > first + 3000


def test_ip_keys_group_ipv6_by_64():
    from ems_relay.ratelimit import ip_key

    assert ip_key("203.0.113.7:51000") == "203.0.113.7"
    assert ip_key("[2001:db8:1:2::5]:51000") == ip_key("2001:db8:1:2:ffff::9") \
        == "2001:db8:1:2::/64"
    assert ip_key("::ffff:203.0.113.7") == "203.0.113.7"
