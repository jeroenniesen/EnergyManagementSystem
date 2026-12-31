"""Push through the relay, end-to-end encrypted (#502, docs/relay-push.md): the HPKE payload
against the shared vectors the iOS extension is tested with, the Mini's relay client, the phone's
signed registration (the signature covers the body) and the Notifier channel."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import secrets
import time
from pathlib import Path

import httpx
import pytest
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from ems.notify import Notifier
from ems.remote import devices as dev
from ems.remote import push as rp
from ems.remote.relay_client import RelayClient, RelayError
from ems.remote.state import Enrolment, RemoteState
from ems.storage.history import HistoryStore
from ems.tests.test_remote_devices import claim, new_key, web  # noqa: F401  (fixture)

VECTORS = json.loads((Path(__file__).parents[2] / "docs" / "test-vectors"
                      / "relay-push-v1.json").read_text())
MINI = "abcdefghjkmn"
TOKEN = "ab" * 32
TOPIC = "com.jeroenniesen.emscontrol"


def run(coro):
    return asyncio.run(coro)


def b64u_decode(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def push_keypair() -> tuple[X25519PrivateKey, bytes]:
    key = X25519PrivateKey.generate()
    return key, key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)


def open_payload(key: X25519PrivateKey, payload: str, mini_id: str, handle: str) -> dict:
    return json.loads(rp.SUITE.decrypt(b64u_decode(payload), key, rp.push_info(mini_id, handle)))


# the payload --------------------------------------------------------------------------------


def test_the_shared_vectors_open_with_the_same_info():
    key = X25519PrivateKey.from_private_bytes(
        base64.b64decode(VECTORS["recipient_private_key_raw_b64"]))
    assert len(VECTORS["cases"]) >= 2
    for case in VECTORS["cases"]:
        info = rp.push_info(VECTORS["mini_id"], VECTORS["handle"])
        assert info.decode() == case["info"]
        assert rp.SUITE.decrypt(b64u_decode(case["payload"]), key, info).decode() \
            == case["plaintext"]


def test_seal_opens_only_for_its_mini_and_handle():
    key, pub = push_keypair()
    msg = rp.message(mini_id=MINI, n=7, ts=1, key="battery_down", title="T", body="B")
    p = rp.seal(pub, mini_id=MINI, handle="A" * 22, message=msg)
    assert open_payload(key, p, MINI, "A" * 22) == msg
    with pytest.raises(InvalidTag):
        open_payload(key, p, MINI, "B" * 22)
    with pytest.raises(InvalidTag):
        open_payload(X25519PrivateKey.generate(), p, MINI, "A" * 22)


def test_a_long_message_still_fits_the_relay_limit():
    _, pub = push_keypair()
    msg = rp.message(mini_id=MINI, n=2**53, ts=2**31, key="appliance_tip", title="é" * 500,
                     body="ë" * 5000)
    p = rp.seal(pub, mini_id=MINI, handle="A" * 22, message=msg)
    assert len(p) <= 3072
    assert msg["body"].endswith("…") and len(msg["title"]) == rp.MAX_TITLE


@pytest.mark.parametrize("value,ok", [
    (base64.b64encode(bytes(range(1, 33))).decode(), True),
    (base64.b64encode(b"x" * 31).decode(), False),
    ("not base64!", False), (None, False), (12, False),
])
def test_push_keys(value, ok):
    assert (rp.decode_push_key(value) is not None) is ok


# the relay client -----------------------------------------------------------------------------


class FakeRelay:
    """A relay on httpx.MockTransport that checks the Mini's signatures like the real one."""

    def __init__(self, public_key):
        self.public_key = public_key
        self.calls: list[tuple[str, str, dict | None]] = []
        self.answer: dict[str, tuple[int, dict]] = {}
        self.handles = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        auth = request.headers["authorization"]
        fields = dict(p.strip().split("=", 1) for p in auth.removeprefix("EMS-Ed25519 ").split(","))
        body = request.content
        digest = hashlib.sha256(body).hexdigest() if body else "-"
        msg = "\n".join(["ems-relay/v1", f"api {request.method} {request.url.path}",
                         fields["mini_id"], fields["ts"], fields["nonce"], digest]).encode()
        self.public_key.verify(b64u_decode(fields["sig"]), msg)  # raises when wrong
        data = json.loads(body) if body else None
        self.calls.append((request.method, request.url.path, data))
        key = f"{request.method} {request.url.path}"
        if key in self.answer:
            status, out = self.answer[key]
            return httpx.Response(status, json=out)
        if key == "POST /v1/push/handles":
            self.handles += 1
            return httpx.Response(201, json={"handle": f"{self.handles:022d}"})
        return httpx.Response(204 if request.method == "DELETE" else 202)


@pytest.fixture
def relay(tmp_path):
    state = RemoteState(tmp_path)
    state.ensure_keys()
    state.save(Enrolment(MINI, f"{MINI}.home.example.test", "relay.example.test", "2026-12-10"))
    fake = FakeRelay(state.relay_key().public_key())
    client = RelayClient("relay.example.test", transport=httpx.MockTransport(fake))
    return state, fake, client


def test_the_client_signs_every_push_call(relay):
    state, fake, client = relay
    key = state.relay_key()
    h = run(client.register_handle(mini_id=MINI, key=key, token=TOKEN, env="sandbox",
                                   topic=TOPIC))
    run(client.push(mini_id=MINI, key=key, handle=h, payload="abc"))
    run(client.remove_handle(mini_id=MINI, key=key, handle=h))
    assert [c[:2] for c in fake.calls] == [("POST", "/v1/push/handles"), ("POST", "/v1/push"),
                                           ("DELETE", f"/v1/push/handles/{h}")]
    assert fake.calls[0][2] == {"token": TOKEN, "env": "sandbox", "topic": TOPIC}
    assert fake.calls[1][2] == {"handle": h, "payload": "abc", "priority": "high"}


def test_relay_errors_have_safe_codes(relay):
    state, fake, client = relay
    key = state.relay_key()
    fake.answer["POST /v1/push"] = (410, {"error": "gone"})
    with pytest.raises(RelayError) as e:
        run(client.push(mini_id=MINI, key=key, handle="A" * 22, payload="x"))
    assert e.value.code == "gone"
    fake.answer["POST /v1/push"] = (500, {"error": "<script>"})
    with pytest.raises(RelayError) as e:
        run(client.push(mini_id=MINI, key=key, handle="A" * 22, payload="x"))
    assert e.value.code == "bad_response"
    fake.answer["POST /v1/push/handles"] = (201, {"handle": "../../x"})
    with pytest.raises(RelayError) as e:
        run(client.register_handle(mini_id=MINI, key=key, token=TOKEN, env="sandbox",
                                   topic=TOPIC))
    assert e.value.code == "bad_response"
    fake.answer["DELETE /v1/push/handles/" + "A" * 22] = (404, {"error": "unknown_handle"})
    run(client.remove_handle(mini_id=MINI, key=key, handle="A" * 22))  # already gone: fine


# RelayPush with a real device store ------------------------------------------------------------


async def _paired(db: str, n: int = 1) -> tuple[dev.DeviceStore, list[str]]:
    from ems.authn import hash_password
    from ems.storage.auth import AuthStore

    auth = AuthStore(db)
    await auth.init()
    uid = await auth.create_user("admin", hash_password("pw12345678"), "admin")
    await auth.close()
    store = dev.DeviceStore(db)
    ids = []
    for i in range(n):
        code, _ = await store.create_pairing_code(uid)
        device, _ = await store.claim(code, f"phone {i}", new_key()[1])
        ids.append(device.id)
    return store, ids


@pytest.fixture
def pusher(tmp_path, relay):
    state, fake, client = relay
    store, ids = run(_paired(str(tmp_path / "ems.sqlite"), 2))
    return rp.RelayPush(state, store, lambda host: client), fake, store, ids


def test_register_then_send_encrypted_to_each_phone(pusher):
    rpush, fake, store, ids = pusher
    keys = {}
    for i, device_id in enumerate(ids):
        k, pub = push_keypair()
        keys[device_id] = k
        run(rpush.register(device_id, token=f"{i}" * 64, env="sandbox", topic=TOPIC,
                           push_key=pub))
    assert run(rpush.send("battery_down", "Batterij offline", "Geheim detail")) == 2
    pushes = [c[2] for c in fake.calls if c[1] == "/v1/push"]
    targets = {t["handle"]: t["device_id"] for t in run(store.push_targets())}
    counters = []
    for p in pushes:
        assert "Geheim" not in json.dumps(p)  # the relay only sees ciphertext
        msg = open_payload(keys[targets[p["handle"]]], p["payload"], MINI, p["handle"])
        assert (msg["v"], msg["mini"], msg["key"], msg["body"]) == (1, MINI, "battery_down",
                                                                   "Geheim detail")
        assert abs(msg["ts"] - time.time()) < 5
        counters.append(msg["n"])
    assert counters[1] > counters[0]


def test_the_counter_only_goes_up_even_when_its_file_is_lost(pusher):
    rpush = pusher[0]
    a = rpush._next_counter()
    b = rpush._next_counter()
    (rpush.state.dir / rp.COUNTER_FILE).unlink()
    c = rpush._next_counter()
    assert a < b and c >= a
    rpush.clock = lambda: time.time() - 3600  # a clock that jumped back
    assert rpush._next_counter() > c


def test_a_new_registration_replaces_and_drops_the_old_handle(pusher):
    rpush, fake, _, ids = pusher
    _, pub = push_keypair()
    run(rpush.register(ids[0], token=TOKEN, env="sandbox", topic=TOPIC, push_key=pub))
    run(rpush.register(ids[0], token="cd" * 32, env="sandbox", topic=TOPIC, push_key=pub))
    assert ("DELETE", f"/v1/push/handles/{1:022d}") in [c[:2] for c in fake.calls]


def test_dead_tokens_are_dropped_and_a_down_relay_is_not_hammered(pusher):
    rpush, fake, store, ids = pusher
    for i, device_id in enumerate(ids):
        run(rpush.register(device_id, token=f"{i}" * 64, env="sandbox", topic=TOPIC,
                           push_key=push_keypair()[1]))
    fake.answer["POST /v1/push"] = (410, {"error": "gone"})
    assert run(rpush.send("battery_down", "t", "b")) == 0
    assert run(store.push_targets()) == []
    for i, device_id in enumerate(ids):
        run(rpush.register(device_id, token=f"{i}" * 64, env="sandbox", topic=TOPIC,
                           push_key=push_keypair()[1]))
    fake.answer["POST /v1/push"] = (503, {"error": "unavailable"})
    before = len(fake.calls)
    assert run(rpush.send("battery_down", "t", "b")) == 0
    assert len(fake.calls) == before + 1  # stopped after the first
    assert len(run(store.push_targets())) == 2  # kept: a relay outage is not a dead token


def test_revoked_phones_preferences_and_a_mini_that_left(pusher):
    rpush, fake, store, ids = pusher
    for i, device_id in enumerate(ids):
        run(rpush.register(device_id, token=f"{i}" * 64, env="sandbox", topic=TOPIC,
                           push_key=push_keypair()[1]))
    run(store.revoke(ids[0]))
    assert run(rpush.send("battery_down", "t", "b")) == 1
    rpush.allows = lambda token, key: key != "appliance_tip"
    assert run(rpush.send("appliance_tip", "t", "b")) == 0
    rpush.state.forget()
    assert not rpush.available() and run(rpush.send("battery_down", "t", "b")) == 0
    with pytest.raises(RelayError):
        run(rpush.register(ids[1], token=TOKEN, env="sandbox", topic=TOPIC,
                           push_key=push_keypair()[1]))


def test_unregister_clears_locally_even_when_the_relay_is_down(pusher):
    rpush, fake, store, ids = pusher
    run(rpush.register(ids[0], token=TOKEN, env="sandbox", topic=TOPIC,
                       push_key=push_keypair()[1]))
    fake.answer[f"DELETE /v1/push/handles/{1:022d}"] = (503, {"error": "unavailable"})
    run(rpush.unregister(ids[0]))  # never raises
    assert run(store.push_targets()) == []


def test_send_never_raises(pusher):
    rpush = pusher[0]

    async def boom():
        raise RuntimeError("db gone")

    rpush.devices.push_targets = boom
    assert run(rpush.send("battery_down", "t", "b")) == 0


# the phone's registration route ----------------------------------------------------------------


class BodyAuth(httpx.Auth):
    """Signs like the app, including the body's SHA-256 (docs/relay-push.md §2)."""

    def __init__(self, auth, sign_body: bytes | None = None):
        self.auth, self.sign_body = auth, sign_body

    def auth_flow(self, request):
        ts, nonce = int(time.time()), rp.b64url(secrets.token_bytes(16))
        body = request.content if self.sign_body is None else self.sign_body
        msg = dev.signing_message(self.auth.device_id, request.method,
                                  request.url.raw_path.decode(), ts, nonce, body)
        sig = rp.b64url(self.auth.key.sign(msg, ec.ECDSA(hashes.SHA256())))
        request.headers["Authorization"] = f"Bearer {self.auth.token}"
        request.headers["X-EMS-Signature"] = f"v1 ts={ts}, nonce={nonce}, sig={sig}"
        yield request


class FakeRelayPush:
    def __init__(self):
        self.registered: list[tuple] = []
        self.dropped: list[str] = []
        self.error: str | None = None
        self.up = True

    def available(self):
        return self.up

    async def register(self, device_id, **kw):
        if self.error:
            raise RelayError(self.error)
        self.registered.append((device_id, kw))

    async def unregister(self, device_id):
        self.dropped.append(device_id)


def registration(**over) -> dict:
    body = {"apns_token": TOKEN, "env": "sandbox", "topic": TOPIC,
            "push_key": base64.b64encode(push_keypair()[1]).decode()}
    body.update(over)
    return body


PUSH = "/api/remote/devices/self/push"


def test_a_phone_registers_with_a_signed_body(web):  # noqa: F811
    fake = web.app.state.relay_push = FakeRelayPush()
    body, auth = claim(web)
    r = web.lan.post(PUSH, json=registration(), auth=BodyAuth(auth))
    assert r.status_code == 204, r.text
    device_id, kw = fake.registered[0]
    assert device_id == body["device_id"] and kw["token"] == TOKEN and len(kw["push_key"]) == 32
    # The device can still read: the body exception is this one route only.
    assert web.lan.get("/api/status", auth=auth).status_code == 200
    assert web.lan.delete(PUSH, auth=auth).status_code == 204
    assert fake.dropped == [body["device_id"]]


def test_the_signature_must_cover_the_body(web):  # noqa: F811
    fake = web.app.state.relay_push = FakeRelayPush()
    _, auth = claim(web)
    other = json.dumps(registration(apns_token="ff" * 32)).encode()
    r = web.lan.post(PUSH, json=registration(), auth=BodyAuth(auth, sign_body=other))
    assert r.status_code == 401 and r.json()["detail"] == "bad_signature"
    # Unsigned body (the old scheme) is refused as well.
    r = web.lan.post(PUSH, json=registration(), auth=BodyAuth(auth, sign_body=b""))
    assert r.status_code == 401
    # A body on any other device route stays refused.
    r = web.lan.post("/api/remote/devices/self/renew", json={}, auth=BodyAuth(auth))
    assert r.status_code == 401
    assert fake.registered == []


def test_registration_refusals(web):  # noqa: F811
    fake = web.app.state.relay_push = FakeRelayPush()
    _, auth = claim(web)
    for bad in (registration(apns_token="xyz"), registration(env="staging"),
                registration(topic="bad topic"), registration(push_key="short")):
        assert web.lan.post(PUSH, json=bad, auth=BodyAuth(auth)).status_code == 400
    big = registration(pad="x" * 3000)
    assert web.lan.post(PUSH, json=big, auth=BodyAuth(auth)).status_code == 413
    fake.error = "invalid_request"  # the relay refuses the topic
    assert web.lan.post(PUSH, json=registration(), auth=BodyAuth(auth)).status_code == 400
    fake.error = "unreachable"
    r = web.lan.post(PUSH, json=registration(), auth=BodyAuth(auth))
    assert r.status_code == 409 and r.json() == {"detail": "relay_unavailable"}
    fake.error, fake.up = None, False
    assert web.lan.post(PUSH, json=registration(), auth=BodyAuth(auth)).status_code == 409
    web.app.state.relay_push = None
    assert web.lan.post(PUSH, json=registration(), auth=BodyAuth(auth)).status_code == 409
    # A LAN session is not a phone.
    assert web.lan.post(PUSH, json=registration(), headers=web.session).status_code == 403


def test_removing_a_phone_drops_its_push(web):  # noqa: F811
    fake = web.app.state.relay_push = FakeRelayPush()
    body, auth = claim(web)
    assert web.lan.delete(f"/api/remote/devices/{body['device_id']}",
                          headers=web.session).status_code == 204
    body2, auth2 = claim(web)
    assert web.lan.delete(f"/api/remote/phones/{body2['device_id']}",
                          headers=web.session).status_code == 204
    body3, auth3 = claim(web)
    assert web.lan.delete("/api/remote/devices/self", auth=auth3).status_code == 204
    assert fake.dropped == [body["device_id"], body2["device_id"], body3["device_id"]]


# the Notifier channel -----------------------------------------------------------------------------


class CountingRelay:
    def __init__(self, up=True):
        self.sent: list[tuple[str, str, str]] = []
        self.up = up

    def available(self):
        return self.up

    async def send(self, key, title, body, **_kw):
        if not _kw["reserve"]():
            return 0
        self.sent.append((key, title, body))
        return 1


def _notifier(tmp_path, cfg=None) -> Notifier:
    store = HistoryStore(str(tmp_path / "ems.sqlite"))
    run(store.init())
    return Notifier(store, cfg or {"notify.ntfy_url": "", "notify.ntfy_topic": ""})


def test_the_notifier_uses_the_relay_without_an_apns_key(tmp_path):
    n = _notifier(tmp_path)
    n.relay_push = CountingRelay()
    run(n.send("battery_down", "Batterij", "weg"))
    run(n.send("plan_changed", "Plan", "nieuw"))  # in-app only: never pushed
    assert n.relay_push.sent == [("battery_down", "Batterij", "weg")]
    rows = run(n.store.notifications_between("2020-01-01T00:00:00+00:00",
                                             "2100-01-01T00:00:00+00:00"))
    assert ["in_app", "relay"] in [r["delivered"] for r in rows]


def test_the_relay_shares_the_daily_cap(tmp_path):
    n = _notifier(tmp_path, {"notify.apns_max_per_day": 2})
    n.relay_push = CountingRelay()
    for i in range(4):
        run(n.send("battery_down", "t", "b", dedupe_key=f"k{i}"))
    assert len(n.relay_push.sent) == 2


def test_paired_only_phone_receives_real_alert_with_direct_key(tmp_path, pusher):
    from ems.tests.test_apns import _key, _settings

    relay, fake, _, ids = pusher
    _key(tmp_path)
    n = _notifier(tmp_path, _settings(**{"notify.apns_max_per_day": 1}))
    n.relay_push = relay
    run(relay.register(ids[0], token=TOKEN, env="production", topic=TOPIC,
                       push_key=push_keypair()[1], alerts=True, tips=False))
    assert run(relay.send_test(ids[0], "test", "test")) is None
    fake.calls.clear()
    run(n.send("appliance_tip", "muted", "tip"))
    assert not [c for c in fake.calls if c[1] == "/v1/push"]
    run(n.send("ev_plug_in", "Cable", "Plug in", goal_ref="trip"))
    assert len([c for c in fake.calls if c[1] == "/v1/push"]) == 1
    rows = run(n.store.notifications_between("2020", "2100"))
    assert rows[-1]["delivered"] == ["in_app", "relay"]


@pytest.mark.parametrize("enabled,status", [(True, 200), (False, 200), (True, 410)])
def test_mixed_push_routes_do_not_duplicate_or_bypass_opt_out(tmp_path, pusher, enabled, status):
    from ems import apns
    from ems.storage import push_devices
    from ems.tests.test_apns import _key, _recorder, _settings

    relay, fake, _, ids = pusher
    _key(tmp_path)
    n = _notifier(tmp_path, _settings(**{"notify.apns_max_per_day": 1}))
    n.relay_push = relay
    calls, n._apns_post = _recorder([(status, "Unregistered" if status == 410 else None)])
    for index, device_id in enumerate(ids):
        run(relay.register(device_id, token=str(index) * 64, env="production", topic=TOPIC,
                           push_key=push_keypair()[1], alerts=True))
    push_devices.upsert(n.store.db_path, apns.Device("0"*64, "production", TOPIC),
                        preferences=(enabled, False))
    run(n.send("battery_down", "test", "test"))
    run(n.send("battery_up", "over budget", "test"))
    assert len(calls) == int(enabled)
    pushes = [c[2] for c in fake.calls if c[1] == "/v1/push"]
    assert [p["handle"] for p in pushes] == [f"{2:022d}"]
    rows = run(n.store.notifications_between("2020", "2100"))
    expected = ["in_app", "apns", "relay"] if enabled and status == 200 else ["in_app", "relay"]
    assert rows[0]["delivered"] == expected


def test_relay_reminder_only_reaches_original_device_with_direct_key(tmp_path, pusher):
    from ems.tests.test_apns import _key, _settings

    relay, fake, _, ids = pusher
    _key(tmp_path)
    n = _notifier(tmp_path, _settings())
    n.relay_push = relay
    for index, device_id in enumerate(ids):
        run(relay.register(device_id, token=str(index) * 64, env="production", topic=TOPIC,
                           push_key=push_keypair()[1], alerts=True))
    owner = "device:" + ids[0]
    run(n._push_phones(n._cfg(), "ev_plug_in", "t", "b", only="1"*64, owner=owner))
    assert not [c for c in fake.calls if c[1] == "/v1/push"]
    run(n._push_phones(n._cfg(), "ev_plug_in", "t", "b", only="0"*64, owner=owner))
    assert [c[2]["handle"] for c in fake.calls if c[1] == "/v1/push"] == [f"{1:022d}"]


def test_a_broken_relay_never_breaks_a_notification(tmp_path):
    class Broken(CountingRelay):
        async def send(self, key, title, body, **_kw):
            raise RuntimeError("boom")

    n = _notifier(tmp_path)
    n.relay_push = Broken()
    assert run(n.send("battery_down", "t", "b")) is not None
    n.relay_push = CountingRelay(up=False)
    run(n.send("p1_down", "t", "b"))
    assert n.relay_push.sent == []


def test_a_re_paired_phone_keeps_push_when_its_old_entry_is_removed(pusher):
    """The relay has one handle per APNs token: the old device row must give it up."""
    rpush, fake, store, ids = pusher
    old, new = ids
    run(rpush.register(old, token=TOKEN, env="sandbox", topic=TOPIC, push_key=push_keypair()[1]))
    fake.answer["POST /v1/push/handles"] = (201, {"handle": f"{1:022d}"})  # same token: same
    key, pub = push_keypair()
    run(rpush.register(new, token=TOKEN, env="sandbox", topic=TOPIC, push_key=pub))
    targets = run(store.push_targets())
    assert [t["device_id"] for t in targets] == [new]
    run(store.revoke(old))
    run(rpush.unregister(old))
    assert not any(c[0] == "DELETE" for c in fake.calls)  # the handle is the new phone's now
    assert run(rpush.send("battery_down", "t", "b")) == 1


def test_each_phone_keeps_its_own_alert_and_tip_choice(pusher):
    rpush, fake, store, ids = pusher
    run(rpush.register(ids[0], token="0" * 64, env="sandbox", topic=TOPIC,
                       push_key=push_keypair()[1], alerts=False, tips=True))
    run(rpush.register(ids[1], token="1" * 64, env="sandbox", topic=TOPIC,
                       push_key=push_keypair()[1], alerts=True, tips=False))
    rpush.allows = lambda token, key: True  # a LAN-login choice never overrides the phone's own
    assert run(rpush.send("battery_down", "t", "b")) == 1
    assert run(rpush.send("appliance_tip", "t", "b")) == 1
    sent_to = [c[2]["handle"] for c in fake.calls if c[1] == "/v1/push"]
    targets = {t["device_id"]: t["handle"] for t in run(store.push_targets())}
    assert sent_to == [targets[ids[1]], targets[ids[0]]]


def test_without_a_choice_of_its_own_the_lan_login_choice_applies(pusher):
    rpush, fake, store, ids = pusher
    run(rpush.register(ids[0], token="0" * 64, env="sandbox", topic=TOPIC,
                       push_key=push_keypair()[1]))
    rpush.allows = lambda token, key: key != "appliance_tip"
    assert run(rpush.send("appliance_tip", "t", "b")) == 0
    assert run(rpush.send("battery_down", "t", "b")) == 1


def test_the_route_passes_the_phones_choices_on(web):  # noqa: F811
    fake = web.app.state.relay_push = FakeRelayPush()
    _, auth = claim(web)
    r = web.lan.post(PUSH, json=registration(alerts=True, tips=False), auth=BodyAuth(auth))
    assert r.status_code == 204
    assert (fake.registered[0][1]["alerts"], fake.registered[0][1]["tips"]) == (True, False)
    for bad in (registration(alerts="yes"), registration(tips=1)):
        assert web.lan.post(PUSH, json=bad, auth=BodyAuth(auth)).status_code == 400


# the end-to-end test push --------------------------------------------------------------------


def test_relay_delivery_preserves_quiet_hours_and_only_releases_held_phones(pusher):
    rpush, fake, store, ids = pusher
    for i, device_id in enumerate(ids):
        run(rpush.register(device_id, token=str(i) * 64, env="sandbox", topic=TOPIC,
                           push_key=push_keypair()[1], alerts=True, tips=True))
    handles = {t["device_id"]: t["handle"] for t in run(store.push_targets())}
    held = "0" * 64
    assert run(rpush.send("battery_down", "t", "b", hold=lambda token: token == held)) == 1
    assert run(rpush.send("battery_down", "t", "b", only_tokens={held})) == 1
    assert run(rpush.send("battery_down", "t", "b", only_tokens=set())) == 0
    sent = [c[2]["handle"] for c in fake.calls if c[1] == "/v1/push"]
    assert sent == [handles[ids[1]], handles[ids[0]]]


def test_a_test_push_goes_to_that_phone_only_whatever_its_choices(pusher):
    rpush, fake, store, ids = pusher
    keys = {}
    for i, device_id in enumerate(ids):
        k, pub = push_keypair()
        keys[device_id] = k
        run(rpush.register(device_id, token=f"{i}" * 64, env="sandbox", topic=TOPIC,
                           push_key=pub, alerts=False, tips=False))
    assert run(rpush.send_test(ids[1], "EMS testmelding", "via de relay")) is None
    pushes = [c[2] for c in fake.calls if c[1] == "/v1/push"]
    targets = {t["device_id"]: t["handle"] for t in run(store.push_targets())}
    assert [p["handle"] for p in pushes] == [targets[ids[1]]]
    msg = open_payload(keys[ids[1]], pushes[0]["payload"], MINI, pushes[0]["handle"])
    assert (msg["key"], msg["title"]) == ("push_test", "EMS testmelding")


def test_test_push_reasons(pusher):
    rpush, fake, store, ids = pusher
    assert run(rpush.send_test(ids[0], "t", "b")) == "not_registered"
    run(rpush.register(ids[0], token=TOKEN, env="sandbox", topic=TOPIC,
                       push_key=push_keypair()[1]))
    fake.answer["POST /v1/push"] = (503, {"error": "unavailable"})
    assert run(rpush.send_test(ids[0], "t", "b")) == "unavailable"
    rpush.state.forget()
    assert run(rpush.send_test(ids[0], "t", "b")) == "not_enrolled"


class StubRelayPush(FakeRelayPush):
    def __init__(self, answer=None):
        super().__init__()
        self.tested: list[str] = []
        self.answer = answer

    async def send_test(self, device_id, title, body):
        self.tested.append(device_id)
        return self.answer


TEST = "/api/remote/devices/self/push/test"


def test_a_phone_tests_relay_push_for_itself(web):  # noqa: F811
    fake = web.app.state.relay_push = StubRelayPush()
    body, auth = claim(web)
    r = web.lan.post(TEST, auth=auth)
    assert r.status_code == 200 and r.json() == {"sent": True}
    assert fake.tested == [body["device_id"]]
    assert web.lan.post(TEST, auth=auth).status_code == 429  # once a minute
    assert web.lan.post(TEST, headers=web.session).status_code == 403  # a session is no phone
    assert web.lan.post(TEST, json={}, auth=BodyAuth(auth)).status_code == 401  # no body


@pytest.mark.parametrize("answer,status", [("not_registered", 409), ("not_enrolled", 404),
                                           ("unreachable", 502), ("gone", 502)])
def test_test_push_failures_are_reported(web, answer, status):  # noqa: F811
    web.app.state.relay_push = StubRelayPush(answer)
    _, auth = claim(web)
    r = web.lan.post(TEST, auth=auth)
    assert r.status_code == status and r.json() == {"detail": answer}


def test_the_test_push_speaks_the_users_language(web):  # noqa: F811
    fake = web.app.state.relay_push = StubRelayPush()
    sent = []

    async def send_test(device_id, title, body):
        sent.append(title)

    fake.send_test = send_test
    _, auth = claim(web)
    assert web.lan.post(TEST, auth=auth).status_code == 200
    assert web.lan.patch("/api/auth/me/preferences", json={"language": "en"},
                         headers=web.session).status_code == 200
    _, auth2 = claim(web)
    assert web.lan.post(TEST, auth=auth2).status_code == 200
    assert sent == ["EMS testmelding", "EMS test notification"]


def test_held_relay_push_with_direct_key_stays_pending_at_cap(tmp_path, pusher):
    from ems.storage import push_devices
    from ems.tests.test_apns import _key, _settings

    relay, fake, _, ids = pusher
    _key(tmp_path)
    n = _notifier(tmp_path, _settings(**{"notify.apns_max_per_day": 1}))
    n.relay_push = relay
    run(relay.register(ids[0], token=TOKEN, env="production", topic=TOPIC,
                       push_key=push_keypair()[1], alerts=True, tips=True))
    push_devices.init(n.store.db_path)
    run(n.send("battery_down", "test", "test"))
    fake.calls.clear()
    push_devices.defer(n.store.db_path, TOKEN, "appliance_tip", "t", "b")
    assert run(n.flush_deferred()) == 0
    assert len(push_devices.deferred(n.store.db_path)) == 1
    n._apns_day = ("", 0)
    assert run(n.flush_deferred()) == 1
    assert run(n.flush_deferred()) == 0
    assert len([c for c in fake.calls if c[1] == "/v1/push"]) == 1
