"""Paired phones (#503, docs/remote-pairing.md): pairing codes, device tokens, signed requests,
and the routes around them. The signature format is checked against the vectors the iOS app is
tested with (docs/test-vectors/remote-pairing-v1.json)."""
from __future__ import annotations

import asyncio
import base64
import json
import secrets
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from ems.authn import hash_password
from ems.remote import devices as dev
from ems.remote.devices import DeviceAuthError, DeviceStore, PairingError
from ems.sources.mock import MockSource
from ems.storage.auth import AuthStore
from ems.storage.settings import SettingsStore
from ems.tests.test_remote_gate import DeviceAuth
from ems.web.api import create_app

VECTORS = json.loads((Path(__file__).parents[2] / "docs" / "test-vectors"
                      / "remote-pairing-v1.json").read_text())
PW = "pw12345678"
URL = "https://abcdefghjkmn.home.example.test"
PINS = {"primary": "cHJpbWFyeQ==", "backup": "YmFja3Vw"}


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def new_key() -> tuple[ec.EllipticCurvePrivateKey, str]:
    key = ec.generate_private_key(ec.SECP256R1())
    pub = key.public_key().public_bytes(serialization.Encoding.X962,
                                        serialization.PublicFormat.UncompressedPoint)
    return key, base64.b64encode(pub).decode()


# shared vectors ------------------------------------------------------------------------------


def test_the_signature_format_matches_the_shared_vectors():
    v = VECTORS["device_signature_v1"]
    pub = dev.load_public_key(base64.b64decode(v["public_key_x963_b64"]))
    assert len(v["cases"]) >= 3
    for case in v["cases"]:
        msg = dev.signing_message(case["device_id"], case["method"], case["path"], case["ts"],
                                  case["nonce"])
        assert msg.decode() == case["message"]
        ts, nonce, sig = dev.parse_signature_header(case["header"])
        assert (ts, nonce, sig) == (case["ts"], case["nonce"], case["signature"])
        pub.verify(dev._b64u_decode(sig), msg, ec.ECDSA(hashes.SHA256()))


@pytest.mark.parametrize("header", [
    "", "v2 ts=1, nonce=AAECAwQFBgcICQoLDA0ODw, sig=abcdefgh",
    "v1 ts=1, nonce=AAECAwQFBgcICQoLDA0ODw",                       # no sig
    "v1 ts=x, nonce=AAECAwQFBgcICQoLDA0ODw, sig=abcdefgh",         # ts not a number
    "v1 ts=1, nonce=AAEC, sig=abcdefgh",                           # nonce not 16 bytes
    "v1 ts=1, ts=2, nonce=AAECAwQFBgcICQoLDA0ODw, sig=abcdefgh",   # duplicate
    "v1 ts=1, nonce=AAECAwQFBgcICQoLDA0ODw, sig=abc+/def",         # not base64url
])
def test_bad_signature_headers_are_refused(header):
    with pytest.raises(ValueError):
        ts, nonce, sig = dev.parse_signature_header(header)
        dev._b64u_decode(sig)


def test_pairing_codes_are_128_bit_and_fit_the_contract():
    codes = {dev.new_pairing_code() for _ in range(50)}
    assert len(codes) == 50
    assert all(dev._CODE_RE.fullmatch(c) for c in codes)


# the store -----------------------------------------------------------------------------------


class Clock:
    def __init__(self):
        self.t = time.time()

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def store(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    clock = Clock()

    async def seed():
        s = AuthStore(db)
        await s.init()
        uid = await s.create_user("admin", hash_password(PW), "admin")
        other = await s.create_user("viewer", hash_password(PW), "reader")
        await s.close()
        return uid, other

    uid, other = asyncio.run(seed())
    return SimpleNamespace(s=DeviceStore(db, clock=clock), clock=clock, uid=uid, other=other,
                           db=db)


def run(coro):
    return asyncio.run(coro)


def signed(device_id: str, key, method="GET", path="/api/status", *, ts=None, nonce=None,
           sign_path=None) -> dict[str, str]:
    ts = int(time.time()) if ts is None else ts
    nonce = nonce or b64u(secrets.token_bytes(16))
    msg = dev.signing_message(device_id, method, sign_path or path, ts, nonce)
    sig = b64u(key.sign(msg, ec.ECDSA(hashes.SHA256())))
    return {"x-ems-signature": f"v1 ts={ts}, nonce={nonce}, sig={sig}"}


def scope(method="GET", path="/api/status", query=b""):
    return {"method": method, "path": path, "raw_path": path.encode(), "query_string": query}


def test_a_code_works_once_and_binds_the_device_to_its_user(store):
    key, pub = new_key()
    code, expires = run(store.s.create_pairing_code(store.uid))
    device, token = run(store.s.claim(code, " Phone ", pub))
    assert device.user_id == store.uid and device.name == "Phone"
    assert device.id.startswith("d_") and len(token) >= 40
    with pytest.raises(PairingError) as exc:
        run(store.s.claim(code, "Phone", pub))
    assert exc.value.code == "invalid_code"
    p = run(store.s.authenticate(token, scope(), signed(device.id, key)))
    assert (p.kind, p.token_tier, p.user_id, p.device_id) == ("device", "view", store.uid,
                                                               device.id)


def test_a_new_code_replaces_the_users_pending_one(store):
    _, pub = new_key()
    first, _ = run(store.s.create_pairing_code(store.uid))
    theirs, _ = run(store.s.create_pairing_code(store.other))
    second, _ = run(store.s.create_pairing_code(store.uid))
    with pytest.raises(PairingError):
        run(store.s.claim(first, "Phone", pub))
    run(store.s.claim(second, "Phone", pub))
    run(store.s.claim(theirs, "Theirs", new_key()[1]))  # another user's code is untouched


def test_codes_expire_after_ten_minutes(store):
    _, pub = new_key()
    code, _ = run(store.s.create_pairing_code(store.uid))
    store.clock.t += dev.PAIRING_TTL.total_seconds() + 1
    with pytest.raises(PairingError) as exc:
        run(store.s.claim(code, "Phone", pub))
    assert exc.value.code == "invalid_code"


@pytest.mark.parametrize(("code", "name", "pub", "err"), [
    ("A" * 26, "Phone", "x", "invalid_request"),           # key not base64
    ("A" * 26, "Phone", base64.b64encode(b"\x04" + b"\x00" * 64).decode(), "invalid_request"),
    ("A" * 26, "", None, "invalid_request"),                # empty name
    ("A" * 26, "x" * 65, None, "invalid_request"),          # name too long
    ("A" * 26, "a\nb", None, "invalid_request"),            # not printable
    (123, "Phone", None, "invalid_request"),
    ("short", "Phone", None, "invalid_code"),
    ("A" * 26, "Phone", None, "invalid_code"),              # well-formed but unknown
])
def test_bad_claims(store, code, name, pub, err):
    pub = pub if pub is not None else new_key()[1]
    with pytest.raises(PairingError) as exc:
        run(store.s.claim(code, name, pub))
    assert exc.value.code == err


def test_failed_claims_are_rate_limited(store):
    _, pub = new_key()
    for _ in range(dev.CLAIM_FAILURES):
        with pytest.raises(PairingError):
            run(store.s.claim("A" * 26, "Phone", pub))
    code, _ = run(store.s.create_pairing_code(store.uid))
    with pytest.raises(PairingError) as exc:
        run(store.s.claim(code, "Phone", pub))  # even a good code waits
    assert exc.value.code == "rate_limited"
    store.clock.t += dev.CLAIM_WINDOW_S + 1
    code, _ = run(store.s.create_pairing_code(store.uid))  # the first one has expired by now
    run(store.s.claim(code, "Phone", pub))


def test_the_claim_budget_is_per_client(store):
    _, pub = new_key()
    for _ in range(dev.CLAIM_FAILURES):
        with pytest.raises(PairingError):
            run(store.s.claim("A" * 26, "Phone", pub, "10.0.0.66"))
    code, _ = run(store.s.create_pairing_code(store.uid))
    run(store.s.claim(code, "Phone", pub, "10.0.0.7"))  # the noisy neighbour blocks only itself


def test_at_most_five_devices_per_user(store):
    for i in range(dev.MAX_DEVICES_PER_USER):
        code, _ = run(store.s.create_pairing_code(store.uid))
        run(store.s.claim(code, f"Phone {i}", new_key()[1]))
    code, _ = run(store.s.create_pairing_code(store.uid))
    with pytest.raises(PairingError) as exc:
        run(store.s.claim(code, "One too many", new_key()[1]))
    assert exc.value.code == "too_many_devices"
    other, _ = run(store.s.create_pairing_code(store.other))  # another user is not affected
    run(store.s.claim(other, "Theirs", new_key()[1]))


def pair(store, name="Phone"):
    key, pub = new_key()
    code, _ = run(store.s.create_pairing_code(store.uid))
    device, token = run(store.s.claim(code, name, pub))
    return device, token, key


def refused(store, token, sc, headers) -> DeviceAuthError:
    with pytest.raises(DeviceAuthError) as exc:
        run(store.s.authenticate(token, sc, headers))
    return exc.value


def test_every_refusal_has_its_reason(store):
    device, token, key = pair(store)
    other_key, _ = new_key()
    now = int(store.clock())
    assert refused(store, token, scope(), signed(device.id, other_key)).detail == "bad_signature"
    e = refused(store, token, scope(), signed(device.id, key, ts=now - dev.SKEW_S - 5))
    assert e.detail == "bad_signature" and e.server_time == now  # the app can spot its clock
    assert refused(store, token, scope(path="/api/dashboard"),
                   signed(device.id, key)).detail == "bad_signature"  # signed another path
    assert refused(store, token, scope(method="POST"),
                   signed(device.id, key)).detail == "bad_signature"  # signed another method
    assert refused(store, token, scope(), {}).detail == "bad_signature"
    body = {**signed(device.id, key), "content-length": "2"}
    assert refused(store, token, scope(), body).detail == "bad_signature"
    assert run(store.s.authenticate("not-a-device-token", scope(), signed(device.id, key))) \
        is None


def test_the_query_string_is_signed(store):
    device, token, key = pair(store)
    sc = scope(path="/api/car/sessions", query=b"days=7")
    ok = signed(device.id, key, path="/api/car/sessions?days=7")
    assert run(store.s.authenticate(token, sc, ok)) is not None
    wrong = signed(device.id, key, path="/api/car/sessions?days=8")
    assert refused(store, token, sc, wrong).detail == "bad_signature"


def test_a_nonce_works_once(store):
    device, token, key = pair(store)
    headers = signed(device.id, key)
    assert run(store.s.authenticate(token, scope(), headers)) is not None
    assert refused(store, token, scope(), headers).detail == "bad_signature"


def test_revoked_and_expired_devices(store):
    device, token, key = pair(store)
    assert run(store.s.revoke(device.id))
    assert refused(store, token, scope(), signed(device.id, key)).detail == "device_revoked"

    device, token, key = pair(store, "Second")
    store.clock.t += dev.DEVICE_IDLE.total_seconds() + 60  # 14 days unused
    e = refused(store, token, scope(), signed(device.id, key, ts=int(store.clock())))
    assert e.detail == "device_expired"


def test_renewal_extends_the_absolute_lifetime(store):
    device, token, key = pair(store)
    for _ in range(9):  # used every 10 days, renewed each time: still valid after 90 days
        store.clock.t += 10 * 86400
        assert run(store.s.authenticate(token, scope(),
                                        signed(device.id, key, ts=int(store.clock()))))
        run(store.s.renew(device.id))
    store.clock.t += 10 * 86400
    assert run(store.s.authenticate(token, scope(), signed(device.id, key, ts=int(store.clock()))))

    other, token2, key2 = pair(store, "Not renewed")
    for _ in range(8):  # used every 10 days, never renewed: refused after 90 days
        store.clock.t += 10 * 86400
        run(store.s.authenticate(token2, scope(), signed(other.id, key2, ts=int(store.clock()))))
    store.clock.t += 10 * 86400 + 60
    e = refused(store, token2, scope(), signed(other.id, key2, ts=int(store.clock())))
    assert e.detail == "device_expired"


def test_a_disabled_user_loses_their_devices(store):
    device, token, key = pair(store)

    async def disable():
        import aiosqlite

        async with aiosqlite.connect(store.db) as db:
            await db.execute("UPDATE users SET disabled = 1 WHERE id = ?", (store.uid,))
            await db.commit()

    run(disable())
    assert refused(store, token, scope(), signed(device.id, key)).detail == "device_revoked"


def test_the_device_list_shows_no_secrets(store):
    pair(store, "Kitchen")
    rows = run(store.s.list_devices())
    assert [r["name"] for r in rows] == ["Kitchen"]
    assert set(rows[0]) == {"id", "name", "username", "created_at", "last_used_at", "expires_at",
                            "expired", "control", "management"}


# routes, through the real app ----------------------------------------------------------------


class FakeManager:
    def status(self):
        return {"enrolled": True, "enabled": True, "relay": "relay.example.test", "url": URL,
                "pins": PINS}

    async def start(self):
        pass

    async def stop(self):
        pass


@pytest.fixture
def web(tmp_path):
    db = str(tmp_path / "ems.sqlite")

    async def seed():
        s = AuthStore(db)
        await s.init()
        uid = await s.create_user("admin", hash_password(PW), "admin")
        access = await s.create_token(uid, "access", name="admin", tier="admin")
        await s.create_user("sam", hash_password(PW), "reader")
        await s.close()
        return access

    access = asyncio.run(seed())
    app = create_app(MockSource(), dry_run=True, dev_mode="mock",
                     settings_store=SettingsStore(db),
                     override_store=SettingsStore(db, table="runtime_state"),
                     auth_store=AuthStore(db))
    with TestClient(app) as lan:
        app.state.remote_manager = FakeManager()
        login = lan.post("/api/auth/login", json={"username": "admin", "password": PW})
        session = {"Authorization": f"Bearer {login.json()['token']}"}
        login = lan.post("/api/auth/login", json={"username": "sam", "password": PW})
        reader = {"Authorization": f"Bearer {login.json()['token']}"}
        yield SimpleNamespace(app=app, lan=lan, session=session, reader=reader,
                              access={"Authorization": f"Bearer {access}"})


def claim(w, name="iPhone", headers=None):
    code = w.lan.post("/api/remote/pairing", headers=headers or w.session).json()["code"]
    key, pub = new_key()
    r = w.lan.post("/api/remote/devices", json={"code": code, "name": name, "public_key": pub})
    assert r.status_code == 201, r.text
    body = r.json()
    return body, DeviceAuth(body["device_id"], body["token"], key)


def test_pairing_flow_over_the_lan(web):
    r = web.lan.post("/api/remote/pairing", headers=web.session)
    assert r.status_code == 200
    p = r.json()
    assert dev._CODE_RE.fullmatch(p["code"]) and p["remote_url"] == URL and p["pins"] == PINS
    body, auth = claim(web)
    assert body["remote_url"] == URL and body["pins"] == PINS
    assert body["relay_url"] == "https://relay.example.test" and body["idle_days"] == 14
    # A signed device token reads on the LAN, VIEW only.
    assert web.lan.get("/api/status", auth=auth).status_code == 200
    settings = web.lan.get("/api/settings", auth=auth)
    assert settings.status_code == 200
    assert "battery.usable_kwh" in settings.json()["values"]
    assert web.lan.get("/api/settings/diagnostics", auth=auth).status_code == 200
    home = web.lan.get("/api/settings/house", auth=auth)
    assert home.status_code == 200 and not home.json()["editable"]
    assert web.lan.post("/api/settings/house", auth=auth).status_code == 403
    assert web.lan.post("/api/settings", auth=auth).status_code == 403
    assert web.lan.post("/api/override", auth=auth).status_code == 403
    # The signature alone grants no permission, even for a signed body.
    assert web.lan.post("/api/override", json={}, auth=auth).status_code == 403
    assert web.lan.get("/api/remote", auth=auth).status_code == 403
    assert web.lan.get("/api/remote/devices", auth=auth).status_code == 403
    # Without the signature the token is nothing.
    assert web.lan.get("/api/status",
                       headers={"Authorization": f"Bearer {body['token']}"}).status_code == 401


def test_pairing_needs_a_password_session(web):
    assert web.lan.post("/api/remote/pairing").status_code == 401
    assert web.lan.post("/api/remote/pairing", headers=web.access).status_code == 403
    assert web.lan.get("/api/remote/devices", headers=web.access).status_code == 403


def test_pairing_needs_an_enrolled_mini(web):
    web.app.state.remote_manager = SimpleNamespace(status=lambda: {"enrolled": False})
    r = web.lan.post("/api/remote/pairing", headers=web.session)
    assert r.status_code == 409 and r.json() == {"detail": "not_enrolled"}
    r = web.lan.post("/api/remote/devices", json={"code": "A" * 26, "name": "x",
                                                   "public_key": new_key()[1]})
    assert r.status_code == 404


def test_claim_errors(web):
    r = web.lan.post("/api/remote/devices", json={"code": "A" * 26, "name": "x",
                                                   "public_key": new_key()[1]})
    assert r.status_code == 403 and r.json() == {"detail": "invalid_code"}
    r = web.lan.post("/api/remote/devices", json={"code": "A" * 26})
    assert r.status_code == 400 and r.json() == {"detail": "invalid_request"}


def test_a_phone_renews_and_removes_itself(web):
    body, auth = claim(web)
    r = web.lan.post("/api/remote/devices/self/renew", auth=auth)
    assert r.status_code == 200 and r.json()["expires_at"] >= body["expires_at"]
    # A LAN session cannot pose as a device.
    assert web.lan.post("/api/remote/devices/self/renew",
                        headers=web.session).status_code == 403
    assert web.lan.delete("/api/remote/devices/self", auth=auth).status_code == 204
    r = web.lan.get("/api/status", auth=auth)
    assert r.status_code == 401 and r.json() == {"detail": "device_revoked"}


def test_the_admin_lists_and_removes_phones(web):
    body, auth = claim(web, "Kitchen iPad")
    devices = web.lan.get("/api/remote/devices", headers=web.session).json()["devices"]
    assert [d["name"] for d in devices] == ["Kitchen iPad"]
    assert "token" not in json.dumps(devices) and body["token"] not in json.dumps(devices)
    assert web.lan.delete(f"/api/remote/devices/{body['device_id']}",
                          headers=web.session).status_code == 204
    assert web.lan.delete(f"/api/remote/devices/{body['device_id']}",
                          headers=web.session).status_code == 404
    assert web.lan.get("/api/status", auth=auth).json() == {"detail": "device_revoked"}


def test_away_a_paired_phone_reads_and_nothing_else(web):
    body, auth = claim(web)
    web.app.state.remote_enabled = True
    remote = TestClient(web.app.state.remote_app)
    assert remote.get("/api/status", auth=auth).status_code == 200
    assert remote.get("/api/dashboard", auth=auth).status_code == 200
    assert remote.get("/api/settings", auth=auth).status_code == 404
    assert remote.get("/api/settings/diagnostics", auth=auth).status_code == 404
    assert remote.get("/api/settings/house", auth=auth).status_code == 404
    # Pairing and self-service are LAN only.
    assert remote.post("/api/remote/devices", json={}).status_code == 404
    assert remote.post("/api/remote/devices/self/renew", auth=auth).status_code == 404
    assert remote.post("/api/remote/pairing", auth=auth).status_code == 404
    # The refusal reason reaches the app.
    web.lan.delete(f"/api/remote/devices/{body['device_id']}", headers=web.session)
    r = remote.get("/api/status", auth=auth)
    assert r.status_code == 401 and r.json() == {"detail": "device_revoked"}


def test_a_session_with_a_stray_signature_header_still_works(web):
    headers = {**web.session, "X-EMS-Signature": "v1 ts=1, nonce=x, sig=y"}
    assert web.lan.get("/api/status", headers=headers).status_code == 200


def test_a_refused_device_never_locks_the_listener(web, monkeypatch):
    from ems.remote import gate as gate_mod

    body, auth = claim(web)
    web.app.state.remote_enabled = True
    remote = TestClient(web.app.state.remote_app)
    web.lan.delete(f"/api/remote/devices/{body['device_id']}", headers=web.session)
    for _ in range(gate_mod.FAIL_LIMIT + 3):  # the app keeps telling why, never "locked out"
        r = remote.get("/api/status", auth=auth)
        assert r.status_code == 401 and r.json() == {"detail": "device_revoked"}
    _, other = claim(web, "Other")
    assert remote.get("/api/status", auth=other).status_code == 200


def test_each_phone_has_its_own_rate_limit(web, monkeypatch):
    from ems.remote import gate as gate_mod

    monkeypatch.setattr(gate_mod, "PER_TOKEN_LIMIT", 2)
    _, a = claim(web, "A")
    _, b = claim(web, "B")
    web.app.state.remote_enabled = True
    remote = TestClient(web.app.state.remote_app)
    assert [remote.get("/api/status", auth=a).status_code for _ in range(3)] == [200, 200, 429]
    assert remote.get("/api/status", auth=b).status_code == 200


# every user pairs their own phones -------------------------------------------------------------


def test_any_user_pairs_a_phone_for_themselves(web):
    body, auth = claim(web, "Sam's phone", headers=web.reader)
    devices = web.lan.get("/api/remote/devices", headers=web.session).json()["devices"]
    assert [(d["name"], d["username"]) for d in devices] == [("Sam's phone", "sam")]
    assert web.lan.get("/api/status", auth=auth).status_code == 200
    # A reader gets nothing of the admin surface.
    assert web.lan.get("/api/remote", headers=web.reader).status_code == 403
    assert web.lan.get("/api/remote/devices", headers=web.reader).status_code == 403
    assert web.lan.delete(f"/api/remote/devices/{body['device_id']}",
                          headers=web.reader).status_code == 403


def test_each_user_sees_and_removes_only_their_own_phones(web):
    mine, _ = claim(web, "Admin's phone")
    theirs, auth = claim(web, "Sam's phone", headers=web.reader)
    r = web.lan.get("/api/remote/phones", headers=web.reader)
    assert r.status_code == 200 and r.json()["available"] is True
    assert [d["name"] for d in r.json()["devices"]] == ["Sam's phone"]
    assert web.lan.delete(f"/api/remote/phones/{mine['device_id']}",
                          headers=web.reader).status_code == 404  # not theirs
    assert web.lan.delete(f"/api/remote/phones/{theirs['device_id']}",
                          headers=web.reader).status_code == 204
    assert web.lan.get("/api/status", auth=auth).json() == {"detail": "device_revoked"}
    left = web.lan.get("/api/remote/devices", headers=web.session).json()["devices"]
    assert [d["name"] for d in left] == ["Admin's phone"]


def test_own_phones_need_a_password_session(web):
    assert web.lan.get("/api/remote/phones").status_code == 401
    assert web.lan.get("/api/remote/phones", headers=web.access).status_code == 403
    _, auth = claim(web)
    assert web.lan.get("/api/remote/phones", auth=auth).status_code == 403  # not a phone's own


def test_own_phones_say_when_pairing_is_not_available(web):
    web.app.state.remote_manager = SimpleNamespace(status=lambda: {"enrolled": False})
    r = web.lan.get("/api/remote/phones", headers=web.reader)
    assert r.status_code == 200 and r.json() == {"available": False, "devices": []}
    r = web.lan.post("/api/remote/pairing", headers=web.reader)
    assert r.status_code == 409 and r.json() == {"detail": "not_enrolled"}


# battery control away from home (homeowner review gap 2) ---------------------------------------


def test_remote_control_needs_the_admin_switch_and_stays_within_the_allowlist(web):
    body, auth = claim(web, "Jeroen's iPhone")
    web.app.state.remote_enabled = True
    remote = TestClient(web.app.state.remote_app)
    gate = web.app.state.remote_app
    gate.control_rate._limit = gate.control_day._limit = 100  # this test sends many commands
    # Reading the state is fine; commanding is not until the admin allows it.
    assert remote.get("/api/override", auth=auth).status_code == 200
    r = remote.post("/api/override", json={"intent": "hold_reserve", "minutes": 120}, auth=auth)
    assert r.status_code == 403 and r.json()["detail"] == "remote_control_off"
    # Only an admin session switches it on, and never the phone itself.
    path = f"/api/remote/devices/{body['device_id']}/control"
    assert web.lan.post(path, json={"enabled": True}, headers=web.reader).status_code == 403
    assert web.lan.post(path, json={"enabled": "yes"}, headers=web.session).status_code == 422
    assert web.lan.post("/api/remote/devices/nope/control", json={"enabled": True},
                        headers=web.session).status_code == 404
    sam_phone, _ = claim(web, "Sam's phone", headers=web.reader)  # sam is a reader
    r = web.lan.post(f"/api/remote/devices/{sam_phone['device_id']}/control",
                     json={"enabled": True}, headers=web.session)
    assert r.status_code == 409 and r.json()["detail"] == "reader_cannot_control"
    assert web.lan.post(path, json={"enabled": True}, headers=web.session).json()["control"]
    devices = web.lan.get("/api/remote/devices", headers=web.session).json()["devices"]
    assert [d["control"] for d in devices if d["name"] == "Jeroen's iPhone"] == [True]
    r = remote.post("/api/override", json={"intent": "hold_reserve", "minutes": 120}, auth=auth)
    assert r.status_code == 200, r.text
    assert r.json()["intent"] == "hold_reserve"
    # Never export, discharge or anything else from outside the house; the 8 h cap stays.
    for intent in ("export_for_profit", "grid_charge_to_target", "discharge_for_load",
                   "HOLD_RESERVE", [], {"a": 1}):
        r = remote.post("/api/override", json={"intent": intent, "minutes": 60}, auth=auth)
        assert r.status_code == 403 and r.json()["detail"] == "intent_not_allowed_remotely"
    r = remote.post("/api/override", json={"intent": "hold_reserve", "minutes": 24 * 60},
                    auth=auth)
    assert r.status_code == 422
    # Back to automatic is always allowed.
    r = remote.post("/api/override", json={"intent": None}, auth=auth)
    assert r.status_code == 200 and r.json()["intent"] is None
    assert remote.delete("/api/override/must-charge", auth=auth).status_code == 200
    # Settings and other writes stay unreachable.
    assert remote.post("/api/settings", json={}, auth=auth).status_code == 404
    # Switched off again: refused at once.
    web.lan.post(path, json={"enabled": False}, headers=web.session)
    r = remote.post("/api/override", json={"intent": "hold_reserve", "minutes": 60}, auth=auth)
    assert r.status_code == 403


def test_remote_control_body_is_covered_by_the_signature(web):
    body, auth = claim(web)
    web.app.state.remote_enabled = True
    web.lan.post(f"/api/remote/devices/{body['device_id']}/control", json={"enabled": True},
                 headers=web.session)
    remote = TestClient(web.app.state.remote_app)

    class Swap(httpx.Auth):
        """Signs one body, sends another."""

        def auth_flow(self, request):
            signed_req = remote.build_request("POST", str(request.url),
                                              json={"intent": None})
            for r in auth.auth_flow(signed_req):
                request.headers.update({k: v for k, v in r.headers.items()
                                        if k.lower() in ("authorization", "x-ems-signature")})
            yield request

    r = remote.post("/api/override", json={"intent": "hold_reserve", "minutes": 60}, auth=Swap())
    assert r.status_code == 401 and r.json()["detail"] == "bad_signature"


def test_remote_control_has_a_tight_budget(web, monkeypatch):
    from ems.remote import gate as gate_mod

    body, auth = claim(web)
    web.app.state.remote_enabled = True
    web.lan.post(f"/api/remote/devices/{body['device_id']}/control", json={"enabled": True},
                 headers=web.session)
    remote = TestClient(web.app.state.remote_app)
    web.app.state.remote_app.control_rate._limit = 2
    codes = [remote.post("/api/override", json={"intent": None}, auth=auth).status_code
             for _ in range(3)]
    assert codes == [200, 200, 429]
    assert gate_mod.CONTROL_LIMIT <= 10 and gate_mod.CONTROL_DAY_LIMIT <= 24


def test_paired_plan_preferences_at_home_and_away(web):
    phone, auth = claim(web)
    web.app.state.remote_enabled = True
    away = TestClient(web.app.state.remote_app)
    path = "/api/plan-preferences"
    grant = f"/api/remote/devices/{phone['device_id']}/control"
    key = "strategy.nightly_full"
    expected = {key, "battery.night_reserve_kwh", "ev.advice_enabled"}
    assert web.lan.get(path, headers=web.session).status_code == 403
    assert web.lan.post(path, headers=web.access, json={key: True}).status_code == 403
    for client in (web.lan, away):
        prefs = client.get(path, auth=auth).json()
        assert set(prefs["values"]) == expected and not prefs["editable"]
        assert client.post(path, json={key: True}, auth=auth).status_code == 403
    assert web.lan.post(grant, json={"enabled": True}, headers=web.session).is_success
    assert set(web.lan.get("/api/settings", auth=auth).json()["editable"]) == expected
    for client, value in ((web.lan, True), (away, False)):
        assert set(client.get(path, auth=auth).json()["editable"]) == expected
        r = client.post(path, json={key: value}, auth=auth)
        assert r.json() == {"values": {key: value}}
        assert web.lan.get("/api/settings", headers=web.session).json()["values"][key] is value
        assert client.post(path, json={key: not value, "control.dry_run": False},
                           auth=auth).status_code == 403
        assert client.post(path, json={"battery.night_reserve_kwh": -1},
                           auth=auth).status_code == 422
        assert client.get(path, auth=auth).json()["values"][key] is value
    assert away.get("/api/settings", auth=auth).status_code == 404
    assert web.lan.post(grant, json={"enabled": False}, headers=web.session).is_success
    for client in (web.lan, away):
        assert client.post(path, json={key: True}, auth=auth).status_code == 403


def test_control_permission_without_admin_never_changes_plan_preferences(web, tmp_path):
    async def add_user():
        store = AuthStore(str(tmp_path / "ems.sqlite"))
        await store.init()
        await store.create_user("operator", hash_password(PW), "user")
        await store.close()

    asyncio.run(add_user())
    login = web.lan.post("/api/auth/login", json={"username": "operator", "password": PW})
    device, auth = claim(web, headers={"Authorization": f"Bearer {login.json()['token']}"})
    grant = f"/api/remote/devices/{device['device_id']}/control"
    assert web.lan.post(grant, json={"enabled": True}, headers=web.session).is_success
    web.app.state.remote_enabled = True
    path = "/api/plan-preferences"
    for client in (web.lan, TestClient(web.app.state.remote_app)):
        assert client.get(path, auth=auth).json()["editable"] == []
        assert client.post(path, json={"ev.advice_enabled": True}, auth=auth).status_code == 403


def test_program_preview_save_history_and_conflict(web):
    phone, auth = claim(web)
    web.app.state.remote_enabled = True
    away = TestClient(web.app.state.remote_app)
    path = "/api/battery-options"
    grant = f"/api/remote/devices/{phone['device_id']}/control"
    first = web.lan.get(path, headers=web.session).json()
    assert first["editable"]
    body = dict(first["saved"], mode="full", revision=first["revision"])
    assert away.post(path, auth=auth, json=body).status_code == 403
    assert web.lan.post(grant, json={"enabled": True}, headers=web.session).is_success
    assert away.get(path + "?mode=cheap&value=15", auth=auth).json()["saved"] == first["saved"]
    for patch in ({"mode": "bad"}, {"value": True}, {"mode": "trip", "value": 29},
                  {"control.operational": True}, {"reserve": -1}, {"advice": 1}):
        assert web.lan.post(path, headers=web.session, json=body | patch).status_code == 422
    response = away.post(path, auth=auth, json=body)
    assert response.is_success, response.text
    assert response.json()["saved"]["mode"] == "full"
    assert web.lan.post(path, headers=web.session, json=body).status_code == 409
    updated = web.lan.get(path, auth=auth).json()
    assert updated["active"]["mode"] == "full"
    assert updated["history"][0]["mode"] == "auto"
    trial = dict(body, mode="safe", value=65, revision=updated["revision"])
    assert web.lan.post(path, auth=auth, json=trial).is_success
    state = away.get(path, auth=auth).json()
    assert state["saved"]["mode"] == "safe"
    assert state["active"]["mode"] == "full" and state["trial"]
    assert web.lan.post("/api/settings", headers=web.session,
                        json={"strategy.nightly_full": True}).is_success
    assert web.lan.get(path, auth=auth).json()["saved"]["mode"] == "safe"
    assert web.lan.post(grant, json={"enabled": False}, headers=web.session).is_success
    restricted = away.get(path, auth=auth).json()
    assert not restricted["history"] and restricted["saved"]["mode"] == "full"
    assert web.lan.post("/api/settings", headers=web.session,
                        json={"strategy.nightly_full": False}).is_success
    reset = web.lan.get(path, headers=web.session).json()
    assert reset["saved"]["mode"] == "auto"
    assert [row["mode"] for row in reset["history"]] == ["safe", "full", "auto"]
    assert away.post(path, auth=auth, json=trial).status_code == 403
    assert "_battery_program" not in web.lan.get(
        "/api/settings", headers=web.session).json()["values"]


def test_active_vacation_is_private_to_admins_with_control(web, monkeypatch):
    from ems.planner import programs

    monkeypatch.setattr(programs, "ACCEPTED", True)
    _, auth = claim(web)
    web.app.state.remote_enabled = True
    path = "/api/battery-options"
    plan = web.lan.get(path, headers=web.session).json()
    body = dict(plan["saved"], mode="trip", value=5, revision=plan["revision"])
    assert web.lan.post(path, headers=web.session, json=body).is_success
    assert web.lan.get(path, headers=web.session).json()["active"]["mode"] == "trip"
    for client in (web.lan, TestClient(web.app.state.remote_app)):
        assert client.get(path, auth=auth).status_code == 403


def test_full_phone_management_requires_separate_scoped_approval(web):
    body, auth = claim(web, "Duo")
    other, second = claim(web, "second")
    reader, _ = claim(web, "reader", web.reader)
    web.app.state.remote_enabled = True
    remote = TestClient(web.app.state.remote_app)
    phone = body["device_id"]
    path = f"/api/remote/devices/{phone}/management"
    approval = {"enabled": True, "confirm": phone}
    assert web.lan.post(path, headers=web.access, json=approval).status_code == 403
    assert web.lan.post(path, headers=web.reader, json=approval).status_code == 403
    assert web.lan.post(path, headers=web.session, json={"enabled": True}).status_code == 422
    assert web.lan.post(path.replace(phone, reader["device_id"]), headers=web.session,
                        json=dict(approval, confirm=reader["device_id"])).status_code == 409
    assert web.lan.post(path.replace("management", "control"), headers=web.session,
                        json={"enabled": True}).status_code == 200
    assert not remote.get("/api/auth", auth=auth).json()["phone_management"]
    assert remote.get("/api/settings", auth=auth).status_code == 404
    assert web.lan.post(path, headers=web.session, json=approval).status_code == 200
    assert remote.get("/api/settings", auth=second).status_code == 404
    assert remote.post("/api/push/devices", auth=second, json={}).status_code == 404
    software_path = "/api/system/software"
    assert web.lan.get(software_path, auth=auth).json()["can_manage"]
    assert not remote.get(software_path, auth=auth).json()["can_manage"]
    choice = dict(action="check", confirmed=True, sequence="0", revision=0, at=0)
    # This fixture is native, so even an approved LAN phone cannot schedule.
    assert web.lan.post(software_path+"/approval", auth=auth, json=choice).status_code == 409
    assert remote.post(software_path+"/approval", auth=auth, json=choice).status_code == 404
    assert remote.get("/api/push/status", auth=auth).json()["quiet_hours_supported"]
    assert remote.post("/api/push/test", auth=auth, json={}).status_code == 409
    assert remote.post("/api/notifications/read", auth=second).status_code == 404
    assert remote.post(path, auth=auth, json=approval).status_code == 404
    assert web.lan.post(path, auth=auth, json=approval).status_code == 401
    for client in (web.lan, remote):
        assert client.get("/api/auth", auth=auth).json()["phone_management"]
        assert client.get("/api/settings", auth=auth).json()["installation_admin"]
        assert client.get("/api/settings/house", auth=auth).json()["editable"]
        assert client.get("/api/settings/diagnostics", auth=auth).status_code == 200
        assert client.get("/api/audit", auth=auth).status_code == 200
        assert client.post("/api/settings", auth=auth,
                           json={"strategy.nightly_full": True}).status_code == 200
        assert client.post("/api/settings", auth=auth,
                           json={"web.auth_token": "private"}).status_code == 403
        assert client.post("/api/settings", auth=auth, json={"ev.circuit_a": 16}).status_code == 422
        assert client.post("/api/settings/plugs/command", json={}, auth=auth).status_code == 422
        assert client.post("/api/override", json={"intent": None}, auth=auth).status_code == 200
        assert client.post("/api/override", json={"intent": "export_for_profit"},
                           auth=auth).status_code == 403
        assert client.post("/api/settings/tibber-vehicle", json={"action": "status"},
                           auth=auth).status_code == 409  # reached mock installation
    for private in ("/api/auth/tokens", "/api/remote/devices", "/api/users", "/api/backups"):
        assert remote.get(private, auth=auth).status_code == 404
    assert remote.post("/api/system/restart", auth=auth).status_code == 404
    limits = {"ev.circuit_a": 16, "_expected_limits": {
        "ev.circuit_a": None, "control.grid_fuse": None, "control.grid_limit_w": None}}
    assert remote.post("/api/settings", auth=auth, json=limits).status_code == 200
    assert web.lan.post("/api/settings", auth=auth, json=limits).status_code == 409
    assert remote.post("/api/settings", auth=auth, content=b"x"*65537).status_code == 413
    assert web.lan.post(path, headers=web.session, json={"enabled": False}).status_code == 200
    assert remote.get("/api/settings", auth=auth).status_code == 404
    assert web.lan.post("/api/settings", auth=auth,
                        json={"strategy.nightly_full": False}).status_code == 403
    assert remote.get("/api/plan-preferences", auth=auth).json()["editable"]


def test_phone_management_rechecks_signature_and_owner_on_every_request(web, tmp_path):
    import sqlite3

    phone, auth = claim(web)
    web.app.state.remote_enabled = True
    remote = TestClient(web.app.state.remote_app)
    path = f"/api/remote/devices/{phone['device_id']}/management"
    approval = {"enabled": True, "confirm": phone["device_id"]}
    assert web.lan.post(path, headers=web.session, json=approval).is_success

    # Approve the independent, narrower control permission as well.
    assert web.lan.post(path.replace("management", "control"), headers=web.session,
                        json={"enabled": True}).is_success
    change = {"strategy.nightly_full": True}
    sent = remote.post("/api/settings", auth=auth, json=change)
    assert sent.is_success
    replay = {k: sent.request.headers[k] for k in ("Authorization", "X-EMS-Signature")}
    assert web.lan.post("/api/settings", headers=replay, json=change).status_code == 401

    class ChangedSettings(httpx.Auth):
        def auth_flow(self, request):
            source = remote.build_request("POST", str(request.url),
                                          json={"strategy.nightly_full": False})
            for signed in auth.auth_flow(source):
                for key in ("Authorization", "X-EMS-Signature"):
                    request.headers[key] = signed.headers[key]
            yield request

    for client in (web.lan, remote):
        assert client.post("/api/settings", auth=ChangedSettings(),
                           json={"strategy.nightly_full": True}).status_code == 401
    with sqlite3.connect(tmp_path / "ems.sqlite") as db:
        db.execute("UPDATE users SET role='user' WHERE username='admin'")
    assert not remote.get("/api/auth", auth=auth).json()["phone_management"]
    assert remote.get("/api/settings", auth=auth).status_code == 404
    assert remote.post("/api/override", auth=auth, json={"intent": None}).status_code == 403

    with sqlite3.connect(tmp_path / "ems.sqlite") as db:
        db.execute("UPDATE users SET role='admin' WHERE username='admin'")
    assert not remote.get("/api/auth", auth=auth).json()["phone_management"]
    assert web.lan.post(path, headers=web.session, json=approval).is_success
    with sqlite3.connect(tmp_path / "ems.sqlite") as db:
        db.execute("UPDATE users SET disabled=1 WHERE username='admin'")
    assert remote.get("/api/settings", auth=auth).status_code == 401
    with sqlite3.connect(tmp_path / "ems.sqlite") as db:
        db.execute("UPDATE users SET disabled=0 WHERE username='admin'")
    assert not remote.get("/api/auth", auth=auth).json()["phone_management"]


def test_confirmed_phone_still_needs_battery_readiness(web, monkeypatch):
    from ems.control import go_live

    phone, auth = claim(web)
    web.app.state.remote_enabled = True
    remote = TestClient(web.app.state.remote_app)
    path = f"/api/remote/devices/{phone['device_id']}/management"
    approval = {"enabled": True, "confirm": phone["device_id"]}
    assert web.lan.post(path, headers=web.session, json=approval).is_success
    change = {"control.dry_run": False}
    for client in (web.lan, remote):
        for extra in ({}, {"_confirm_control": False}, {"_confirm_control": 1}):
            response = client.post("/api/settings", auth=auth, json=change | extra)
            assert response.status_code == 409
            assert response.json()["detail"] == "confirm_battery_control"
        confirmed = dict(change, _confirm_control=True)
        response = client.post("/api/settings", auth=auth, json=confirmed)
        assert response.status_code == 409
        assert response.json()["detail"] == "go_live_not_ready"
    monkeypatch.setattr(go_live, "evaluate", lambda inp: go_live.GoLiveReadiness(ready=True))
    assert remote.post("/api/settings", auth=auth, json=confirmed).is_success


def test_managed_phones_still_need_plug_permission_and_off_confirmation(web, monkeypatch):
    from unittest.mock import AsyncMock

    from ems.web.routes.plugs import Plugs

    phone, auth = claim(web)
    _, ordinary = claim(web)
    web.app.state.remote_enabled = True
    remote = TestClient(web.app.state.remote_app)
    path = f"/api/remote/devices/{phone['device_id']}/management"
    approval = {"enabled": True, "confirm": phone["device_id"]}
    assert web.lan.post(path, headers=web.session, json=approval).is_success

    target = dict(id="fixture", blocked=False, name="Lamp", platform="shelly",
                  source="fixture", switching=False)
    adapter = AsyncMock()
    details = SimpleNamespace(actions=["turn_off"])

    def simulated_plug(self):
        self.store = SimpleNamespace(targets=lambda: [target])
        self.latest = {target["id"]: (SimpleNamespace(details=details), None)}
        self.adapters = {"shelly": adapter}
        return True

    monkeypatch.setattr(Plugs, "enabled", property(simulated_plug))
    monkeypatch.setattr(Plugs, "secrets", AsyncMock(return_value={}))
    monkeypatch.setattr(Plugs, "sample", AsyncMock())
    command = "/api/settings/plugs/command"
    payload = {"id": target["id"], "action": "turn_off"}
    assert remote.post(command, auth=ordinary, json=payload).status_code == 404
    assert remote.post(command, auth=auth, json=payload).json()["detail"] == "switching_off"
    target["switching"] = True
    for client in (web.lan, remote):
        assert client.post(command, auth=auth, json=payload).json()["detail"] == "confirm_required"
    adapter.run.assert_not_awaited()
    assert remote.post(command, auth=auth, json=dict(payload, confirm=True)).is_success
    adapter.run.assert_awaited_once_with(target["source"], None, "turn_off")
