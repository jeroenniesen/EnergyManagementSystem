from __future__ import annotations

import time

import pytest

from ems_relay import crypto
from ems_relay.service import EnrollError, RateLimited

from .conftest import MiniKey, run


def enroll(service, key: MiniKey, invite: str, ip: str = "198.51.100.1", **over):
    b = key.enroll_body(invite, **over)
    return run(service.enroll(invite=b["invite"], public_key=b["public_key"], ts=b["ts"],
                              nonce=b["nonce"], signature=b["signature"], client_ip=ip))


def new_mini(service, key: MiniKey) -> str:
    code, _ = run(service.create_invite("test"))
    return enroll(service, key, code)["mini_id"]


# enrolment -------------------------------------------------------------------------------

def test_enroll_returns_identity_and_no_secret(service, mini_key, cfg):
    code, _ = run(service.create_invite("for Anna"))
    out = enroll(service, mini_key, code)
    assert crypto.MINI_ID_RE.fullmatch(out["mini_id"])
    assert out["hostname"] == f"{out['mini_id']}.home.example.test"
    assert out["relay"] == {"hostname": "relay.example.test", "frp_port": 7000,
                            "frp_token": cfg.frp_token}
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


# frp plugin ------------------------------------------------------------------------------

def proxy(mini_id: str, run_id: str, **over) -> dict:
    c = {"user": {"user": mini_id, "run_id": run_id, "metas": {}}, "proxy_name": f"{mini_id}.ems",
         "proxy_type": "https", "subdomain": mini_id, "custom_domains": None, "locations": None,
         "group": "", "group_key": "", "http_user": "", "http_pwd": "",
         "host_header_rewrite": "", "headers": None}
    c.update(over)
    return c


def ping(mini_id: str, run_id: str) -> dict:
    return {"user": {"user": mini_id, "run_id": run_id, "metas": {}}, "timestamp": 1}


def ok(resp) -> bool:
    return resp.get("reject") is False


def login(service, key: MiniKey, mid: str, **kw) -> str:
    """Log in like frps does on a first connect (no run_id); returns the run_id we assigned."""
    resp = run(service.plugin("Login", key.login(mid, **kw)))
    assert ok(resp), resp
    return resp["content"]["run_id"] if not resp.get("unchange") else kw["run_id"]


def test_first_login_gets_a_run_id_then_proxy_and_ping(service, mini_key):
    mid = new_mini(service, mini_key)
    resp = run(service.plugin("Login", mini_key.login(mid)))  # run_id "" as frps sends it
    assert ok(resp) and resp["unchange"] is False
    rid = resp["content"]["run_id"]
    assert len(rid) == 32 and resp["content"]["metas"]["mini_id"] == mid
    resp = run(service.plugin("NewProxy", proxy(mid, rid)))
    assert ok(resp)
    assert resp["content"]["bandwidth_limit"] == "2MB"
    assert ok(run(service.plugin("Ping", ping(mid, rid))))


def test_reconnect_keeps_its_run_id(service, mini_key):
    mid = new_mini(service, mini_key)
    rid = login(service, mini_key, mid)
    resp = run(service.plugin("Login", mini_key.login(mid, run_id=rid)))
    assert resp == {"reject": False, "unchange": True}


def test_run_id_cannot_move_to_another_mini(service):
    a, b = MiniKey(), MiniKey()
    mid_a, mid_b = new_mini(service, a), new_mini(service, b)
    rid_a = login(service, a, mid_a)
    assert not ok(run(service.plugin("Login", b.login(mid_b, run_id=rid_a))))
    assert ok(run(service.plugin("Ping", ping(mid_a, rid_a))))
    assert not ok(run(service.plugin("Login", b.login(mid_b, run_id="not-hex!"))))


@pytest.mark.parametrize("change", [
    {"subdomain": "someoneelse1"},
    {"subdomain": "relay"},
    {"proxy_type": "tcp"},
    {"proxy_type": "http"},
    {"proxy_type": "tcpmux"},
    {"custom_domains": ["relay.example.test"]},
    {"custom_domains": ["evil.example.com"]},
    {"locations": ["/"]},
    {"group": "shared"},
    {"group_key": "k"},
    {"http_user": "u"},
    {"host_header_rewrite": "relay.example.test"},
    {"headers": {"Host": "x"}},
    {"remote_port": 443},
    {"subdomain": ""},
    {"proxy_name": ""},
])
def test_proxy_claims_are_restricted(service, mini_key, change):
    mid = new_mini(service, mini_key)
    rid = login(service, mini_key, mid)
    assert not ok(run(service.plugin("NewProxy", proxy(mid, rid, **change))))


def test_one_proxy_per_mini(service, mini_key):
    mid = new_mini(service, mini_key)
    rid = login(service, mini_key, mid)
    assert ok(run(service.plugin("NewProxy", proxy(mid, rid))))
    assert not ok(run(service.plugin("NewProxy", proxy(mid, rid, proxy_name="second"))))


def test_cannot_claim_another_minis_subdomain(service):
    a, b = MiniKey(), MiniKey()
    mid_a, mid_b = new_mini(service, a), new_mini(service, b)
    rid_a = login(service, a, mid_a)
    assert not ok(run(service.plugin("NewProxy", proxy(mid_b, rid_a))))
    c = proxy(mid_b, rid_a)
    c["user"]["user"] = mid_b  # pretend to be b inside a's session
    assert not ok(run(service.plugin("NewProxy", c)))


def test_login_rejects_wrong_key_replay_and_stale(service, mini_key):
    mid = new_mini(service, mini_key)
    assert not ok(run(service.plugin("Login", MiniKey().login(mid))))
    good = mini_key.login(mid)
    assert ok(run(service.plugin("Login", good)))
    assert not ok(run(service.plugin("Login", good)))  # same nonce
    ts, nonce, sig = mini_key.sign("frp-login", mid, ts=int(time.time()) - 600)
    stale = mini_key.login(mid, ts=str(ts), nonce=nonce, sig=sig)
    assert not ok(run(service.plugin("Login", stale)))
    other_user = mini_key.login(mid)
    other_user["user"] = "admin"
    assert not ok(run(service.plugin("Login", other_user)))


@pytest.mark.parametrize("bad_ts", ["9" * 400, "-5", "+17", " 1", "1_000", "", "abc"])
def test_login_rejects_odd_timestamps_without_error(service, mini_key, bad_ts):
    mid = new_mini(service, mini_key)
    assert not ok(run(service.plugin("Login", mini_key.login(mid, ts=bad_ts))))


def test_nonce_with_trailing_newline_is_rejected(service, mini_key):
    mid = new_mini(service, mini_key)
    nonce = "A" * 16 + "\n"
    ts, _, sig = mini_key.sign("frp-login", mid, nonce=nonce)
    assert not ok(run(service.plugin("Login", mini_key.login(mid, ts=str(ts), nonce=nonce,
                                                             sig=sig))))


def test_login_signature_is_bound_to_purpose(service, mini_key):
    mid = new_mini(service, mini_key)
    ts, nonce, sig = mini_key.sign("api POST /v1/push", mid)
    assert not ok(run(service.plugin("Login", mini_key.login(mid, ts=str(ts), nonce=nonce,
                                                             sig=sig))))


def test_unknown_session_and_malformed_are_rejected(service, mini_key):
    mid = new_mini(service, mini_key)
    assert not ok(run(service.plugin("NewProxy", proxy(mid, "f" * 32))))
    assert not ok(run(service.plugin("Ping", ping(mid, "f" * 32))))
    assert not ok(run(service.plugin("Login", {"metas": "nope"})))
    assert not ok(run(service.plugin("Login", {"metas": {"mini_id": ["x"]}, "user": ["x"]})))
    assert not ok(run(service.plugin("NewUserConn", {})))


def test_sessions_are_bounded_per_mini(service, mini_key):
    mid = new_mini(service, mini_key)
    for _ in range(10):
        login(service, mini_key, mid)
    assert sum(1 for s in service.sessions.values() if s.mini_id == mid) <= 4


def test_idle_sessions_are_pruned(service, mini_key):
    mid = new_mini(service, mini_key)
    rid = login(service, mini_key, mid)
    service.clock = lambda: time.time() + 600
    run(service.refresh_minis())
    assert rid not in service.sessions


def test_revocation_drops_session_and_map(service, mini_key, cfg):
    mid = new_mini(service, mini_key)
    rid = login(service, mini_key, mid)
    assert f"{mid}.home.example.test frps;" in cfg.nginx_map_path.read_text()
    assert run(service.revoke_mini(mid)) is True
    assert not ok(run(service.plugin("Ping", ping(mid, rid))))
    assert not ok(run(service.plugin("Login", mini_key.login(mid))))
    assert mid not in cfg.nginx_map_path.read_text()


def test_cli_revocation_is_picked_up_on_refresh(service, store, mini_key, cfg):
    mid = new_mini(service, mini_key)
    rid = login(service, mini_key, mid)
    run(store.revoke_mini(mid, time.time()))  # as the CLI would, in another process
    run(service.refresh_minis())
    assert not ok(run(service.plugin("Ping", ping(mid, rid))))
    assert mid not in cfg.nginx_map_path.read_text()


def test_cli_service_never_touches_the_map(cfg, store, service, tmp_path):
    from ems_relay.nginx_map import MapWriter
    from ems_relay.service import RelayService

    a, b = MiniKey(), MiniKey()
    mid_a, _ = new_mini(service, a), new_mini(service, b)
    before = cfg.nginx_map_path.read_text()
    cli = RelayService(cfg, store, MapWriter(None))
    assert run(cli.revoke_mini(mid_a))
    assert cfg.nginx_map_path.read_text() == before  # b is still routed


def test_map_lists_only_relay_and_active_minis(service, cfg):
    a, b = MiniKey(), MiniKey()
    mid_a, mid_b = new_mini(service, a), new_mini(service, b)
    run(service.revoke_mini(mid_b))
    lines = [line for line in cfg.nginx_map_path.read_text().splitlines()
             if not line.startswith("#")]
    assert lines == ["relay.example.test relay;", f"{mid_a}.home.example.test frps;"]


def test_failed_reload_is_retried_and_never_raises(cfg, store, tmp_path):
    from ems_relay.nginx_map import MapWriter
    from ems_relay.service import RelayService

    writer = MapWriter(cfg.nginx_map_path, ("/nonexistent/nginx", "-s", "reload"))
    svc = RelayService(cfg, store, writer)
    code, _ = run(svc.create_invite())
    assert enroll(svc, MiniKey(), code)["mini_id"]  # enrolment survives a broken reload
    assert writer._last is None  # not marked done, so the next refresh retries


def test_last_seen_is_batched(service, store, mini_key):
    mid = new_mini(service, mini_key)
    login(service, mini_key, mid)
    assert run(store.get_mini(mid)).last_seen_at is None
    run(service.flush_last_seen())
    assert run(store.get_mini(mid)).last_seen_at is not None


def test_ip_keys_group_ipv6_by_64():
    from ems_relay.service import ip_key

    assert ip_key("203.0.113.7:51000") == "203.0.113.7"
    assert ip_key("[2001:db8:1:2::5]:51000") == ip_key("2001:db8:1:2:ffff::9") \
        == "2001:db8:1:2::/64"
    assert ip_key("::ffff:203.0.113.7") == "203.0.113.7"
