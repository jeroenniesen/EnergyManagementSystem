"""Push through the relay (#502, docs/relay-push.md): signed Mini API, handles bound to their
Mini, delivery to a mocked APNs, and the offline / back-online notices."""

from __future__ import annotations

import base64
import json
import secrets
import time
from dataclasses import replace

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from ems_relay import crypto
from ems_relay.api import public_app
from ems_relay.apns import Apns, LocalSigner, Result
from ems_relay.config import ConfigError, RelayConfig
from ems_relay.service import RelayService

from .conftest import MiniKey, run

TOKEN_A = "a" * 64
TOKEN_B = "b" * 64
TOPIC = "com.jeroenniesen.emscontrol"


class FakeApns:
    def __init__(self):
        self.sent: list[dict] = []
        self.results: dict[str, Result] = {}

    async def send(self, *, token, env, topic, payload, priority="high", collapse_id=None):
        self.sent.append({"token": token, "env": env, "topic": topic, "payload": payload,
                          "priority": priority, "collapse_id": collapse_id})
        return self.results.get(token, Result(200, None))

    async def close(self):
        pass


class FakeHub:
    def __init__(self):
        self.up: set[str] = set()

    def connected(self):
        return list(self.up)

    def known(self):
        return list(self.up)

    def drop(self, mini_id):
        self.up.discard(mini_id)


class Clock:
    def __init__(self):
        self.t = time.time()

    def __call__(self):
        return self.t


class Env:
    def __init__(self, cfg, store):
        self.clock = Clock()
        self.svc = RelayService(cfg, store, clock=self.clock)
        self.apns = FakeApns()
        self.svc.apns = self.apns
        self.hub = FakeHub()
        self.svc.hub = self.hub
        self.client = TestClient(public_app(self.svc))
        self.minis: dict[str, MiniKey] = {}

    def enroll(self) -> str:
        key = MiniKey()
        code, _ = run(self.svc.create_invite())
        out = run(self.svc.enroll(**{k: v for k, v in key.enroll_body(code).items()
                                     if k != "invite"}, invite=code, client_ip="10.0.0.1"))
        self.minis[out["mini_id"]] = key
        return out["mini_id"]

    def headers(self, mini_id: str, method: str, path: str, body: bytes = b"", *,
                key: MiniKey | None = None, ts: int | None = None,
                nonce: str | None = None) -> dict[str, str]:
        key = key or self.minis[mini_id]
        ts, nonce, sig = key.sign(f"api {method} {path}", mini_id, ts=ts, nonce=nonce,
                                  digest=crypto.body_digest(body))
        return {"Authorization": f"EMS-Ed25519 mini_id={mini_id}, ts={ts}, nonce={nonce},"
                                 f" sig={sig}", "Content-Type": "application/json"}

    def call(self, mini_id: str, method: str, path: str, data: dict | None = None, **kw):
        body = json.dumps(data).encode() if data is not None else b""
        return self.client.request(method, path, content=body,
                                   headers=self.headers(mini_id, method, path, body, **kw))

    def handle(self, mini_id: str, token: str = TOKEN_A, env: str = "sandbox") -> str:
        r = self.call(mini_id, "POST", "/v1/push/handles",
                      {"token": token, "env": env, "topic": TOPIC})
        assert r.status_code == 201, r.text
        return r.json()["handle"]


@pytest.fixture
def env(cfg, store):
    return Env(cfg, store)


def blob() -> str:
    return crypto.b64url(secrets.token_bytes(80))


# the signed API ---------------------------------------------------------------------------


def test_a_mini_registers_a_token_and_gets_one_handle_for_it(env):
    m = env.enroll()
    h = env.handle(m)
    assert len(h) == 22
    assert env.handle(m) == h  # the same token again: the same handle
    assert env.handle(m, TOKEN_B) != h


@pytest.mark.parametrize("data", [
    {"token": "xyz", "env": "sandbox", "topic": TOPIC},
    {"token": TOKEN_A, "env": "staging", "topic": TOPIC},
    {"token": TOKEN_A, "env": "sandbox", "topic": "com.example.other"},  # another app: never
    {"token": TOKEN_A},
])
def test_bad_registrations(env, data):
    m = env.enroll()
    r = env.call(m, "POST", "/v1/push/handles", data)
    assert r.status_code == 400 and r.json() == {"error": "invalid_request"}


def test_only_a_valid_fresh_signature_of_an_active_mini_works(env):
    m, other = env.enroll(), env.enroll()
    data = {"token": TOKEN_A, "env": "sandbox", "topic": TOPIC}
    body = json.dumps(data).encode()
    post = lambda h: env.client.post("/v1/push/handles", content=body, headers=h)  # noqa: E731
    r = post({})
    assert r.status_code == 401 and r.json()["error"] == "bad_signature"
    assert "relay_time" in r.json()
    # signed by another Mini's key, a stale timestamp, another path, another body
    assert post(env.headers(m, "POST", "/v1/push/handles", body,
                            key=env.minis[other])).status_code == 401
    assert post(env.headers(m, "POST", "/v1/push/handles", body,
                            ts=int(time.time()) - 600)).status_code == 401
    assert post(env.headers(m, "POST", "/v1/push", body)).status_code == 401
    assert post(env.headers(m, "POST", "/v1/push/handles", b"{}")).status_code == 401
    # a nonce works once
    h = env.headers(m, "POST", "/v1/push/handles", body)
    assert post(h).status_code == 201
    assert post(h).status_code == 401
    # revoked: 403 only with a valid signature
    run(env.svc.revoke_mini(m))
    assert post(env.headers(m, "POST", "/v1/push/handles", body)).status_code == 403


def test_a_push_goes_to_apple_as_an_opaque_blob(env):
    m = env.enroll()
    h = env.handle(m, env="production")
    p = blob()
    r = env.call(m, "POST", "/v1/push", {"handle": h, "payload": p, "collapse_id": "price.1",
                                          "priority": "normal"})
    assert r.status_code == 202
    sent = env.apns.sent[-1]
    assert (sent["token"], sent["env"], sent["topic"]) == (TOKEN_A, "production", TOPIC)
    assert sent["priority"] == "normal" and sent["collapse_id"] == "price.1"
    assert sent["payload"] == {
        "aps": {"alert": {"title-loc-key": "EMS_PUSH_TITLE", "loc-key": "EMS_PUSH_BODY"},
                "mutable-content": 1, "sound": "default", "thread-id": "ems"},
        "ems": {"v": 1, "h": h, "p": p},
    }


def test_a_mini_can_never_push_to_another_minis_handle(env):
    a, b = env.enroll(), env.enroll()
    h = env.handle(a)
    r = env.call(b, "POST", "/v1/push", {"handle": h, "payload": blob()})
    assert r.status_code == 404 and r.json() == {"error": "unknown_handle"}
    assert env.call(b, "DELETE", f"/v1/push/handles/{h}").status_code == 404
    assert env.apns.sent == []
    assert env.call(a, "DELETE", f"/v1/push/handles/{h}").status_code == 204
    assert env.call(a, "POST", "/v1/push", {"handle": h, "payload": blob()}).status_code == 404


def test_a_dead_token_drops_its_handle(env):
    m = env.enroll()
    h = env.handle(m)
    env.apns.results[TOKEN_A] = Result(410, "Unregistered")
    r = env.call(m, "POST", "/v1/push", {"handle": h, "payload": blob()})
    assert r.status_code == 410 and r.json() == {"error": "gone"}
    assert run(env.svc.store.get_handle(m, h)) is None


def test_apple_trouble_is_a_retryable_503(env):
    m = env.enroll()
    h = env.handle(m)
    env.apns.results[TOKEN_A] = Result(500, "InternalServerError")
    assert env.call(m, "POST", "/v1/push", {"handle": h, "payload": blob()}).status_code == 503
    assert run(env.svc.store.get_handle(m, h)) is not None


def test_limits(env, monkeypatch):
    m = env.enroll()
    h = env.handle(m)
    big = env.call(m, "POST", "/v1/push", {"handle": h, "payload": "A" * 3073})
    assert big.status_code == 413
    env.svc.push_handle.limit = 2
    codes = [env.call(m, "POST", "/v1/push", {"handle": h, "payload": blob()}).status_code
             for _ in range(3)]
    assert codes == [202, 202, 429]


def test_at_most_fifty_handles_per_mini(env, monkeypatch):
    from ems_relay import service as svc_mod

    monkeypatch.setattr(svc_mod, "MAX_HANDLES_PER_MINI", 2)
    m = env.enroll()
    env.handle(m, "1" * 64)
    env.handle(m, "2" * 64)
    r = env.call(m, "POST", "/v1/push/handles", {"token": "3" * 64, "env": "sandbox",
                                                  "topic": TOPIC})
    assert r.status_code == 409
    assert env.handle(m, "1" * 64)  # re-registering a known token still works


def test_without_apns_push_is_unavailable_but_handles_work(env):
    env.svc.apns = None
    m = env.enroll()
    h = env.handle(m)
    r = env.call(m, "POST", "/v1/push", {"handle": h, "payload": blob()})
    assert r.status_code == 503 and r.json() == {"error": "unavailable"}


@pytest.mark.parametrize("data", [
    {"handle": "short", "payload": "abc"},
    {"handle": "A" * 22, "payload": "not base64url!"},
    {"handle": "A" * 22, "payload": "abc", "priority": "urgent"},
    {"handle": "A" * 22, "payload": "abc", "collapse_id": "x" * 65},
])
def test_bad_push_requests(env, data):
    m = env.enroll()
    assert env.call(m, "POST", "/v1/push", data).status_code == 400


# offline and back online -------------------------------------------------------------------


def presence(env):
    run(env.svc.check_presence())
    return [s["payload"]["ems"].get("kind") for s in env.apns.sent]


def test_offline_after_twenty_minutes_and_online_after_ten(env):
    m = env.enroll()
    env.handle(m)
    env.svc.started_at = env.clock.t - 3600
    env.svc._seen[m] = env.clock.t
    assert presence(env) == []
    env.clock.t += 19 * 60
    assert presence(env) == []
    env.clock.t += 2 * 60
    assert presence(env) == ["offline"]
    env.clock.t += 60
    assert presence(env) == ["offline"]  # once
    alert = env.apns.sent[0]
    assert "mutable-content" not in alert["payload"]["aps"]
    assert alert["payload"]["aps"]["alert"]["loc-key"] == "EMS_OFFLINE_BODY"
    # Back, but drops again within ten minutes: nothing.
    env.hub.up.add(m)
    presence(env)
    env.clock.t += 5 * 60
    env.hub.up.discard(m)
    assert presence(env) == ["offline"]
    # Back for good.
    env.hub.up.add(m)
    presence(env)
    env.clock.t += 10 * 60
    assert presence(env) == ["offline", "online"]
    env.clock.t += 60
    assert presence(env) == ["offline", "online"]
    assert run(env.svc.store.get_mini(m)).offline_alert_at is None


def test_the_offline_state_survives_a_relay_restart(env, cfg, store):
    m = env.enroll()
    env.handle(m)
    env.svc.started_at = env.clock.t - 3600
    env.clock.t += 30 * 60
    assert presence(env) == ["offline"]
    # A new process: it knows the alert was sent, and does not send it again.
    fresh = RelayService(cfg, store, clock=env.clock)
    fresh.apns, fresh.hub = env.apns, env.hub
    run(fresh.refresh_minis())
    run(fresh.check_presence())
    assert len(env.apns.sent) == 1
    env.hub.up.add(m)
    run(fresh.check_presence())
    env.clock.t += 10 * 60
    run(fresh.check_presence())
    assert [s["payload"]["ems"]["kind"] for s in env.apns.sent] == ["offline", "online"]


def test_a_relay_restart_never_makes_every_mini_look_offline(env):
    m = env.enroll()
    env.handle(m)
    env.clock.t += 3 * 3600  # the relay was down for hours, the Mini's last seen is old
    env.svc.started_at = env.clock.t
    assert presence(env) == []
    env.clock.t += 21 * 60
    assert presence(env) == ["offline"]  # still silent 20 minutes after the relay came back


def test_revoked_minis_and_minis_without_phones(env):
    m, _without_phones = env.enroll(), env.enroll()
    env.handle(m)
    run(env.svc.revoke_mini(m))
    env.svc.started_at = env.clock.t - 3600
    env.clock.t += 30 * 60
    assert presence(env) == []


def test_presence_pushes_drop_dead_tokens(env):
    m = env.enroll()
    h = env.handle(m)
    env.apns.results[TOKEN_A] = Result(400, "BadDeviceToken")
    env.svc.started_at = env.clock.t - 3600
    env.clock.t += 30 * 60
    presence(env)
    assert run(env.svc.store.get_handle(m, h)) is None


# APNs sender ------------------------------------------------------------------------------


def _p8() -> tuple[bytes, ec.EllipticCurvePublicKey]:
    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption())
    return pem, key.public_key()


def _verify_jwt(jwt: str, pub: ec.EllipticCurvePublicKey) -> dict:
    from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

    head, claims, sig = jwt.split(".")
    raw = base64.urlsafe_b64decode(sig + "==")
    der = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
    pub.verify(der, f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))
    return {**json.loads(base64.urlsafe_b64decode(head + "==")),
            **json.loads(base64.urlsafe_b64decode(claims + "=="))}


def test_apns_sends_a_signed_http2_request_and_reuses_the_token():
    pem, pub = _p8()
    posts = []
    clock = Clock()

    async def post(url, headers, body):
        posts.append((url, headers, body))
        return 200, None

    apns = Apns(LocalSigner(pem, "KEYID12345"), "TEAMID1234", post=post, clock=clock)
    run(apns.send(token=TOKEN_A, env="sandbox", topic=TOPIC, payload={"x": 1},
                  collapse_id="c1"))
    url, headers, body = posts[0]
    assert url == f"https://api.sandbox.push.apple.com/3/device/{TOKEN_A}"
    assert headers["apns-topic"] == TOPIC and headers["apns-push-type"] == "alert"
    assert headers["apns-priority"] == "10" and headers["apns-collapse-id"] == "c1"
    jwt = headers["authorization"].removeprefix("bearer ")
    assert _verify_jwt(jwt, pub) == {"alg": "ES256", "kid": "KEYID12345", "iss": "TEAMID1234",
                                     "iat": int(clock.t)}
    run(apns.send(token=TOKEN_A, env="production", topic=TOPIC, payload={}, priority="normal"))
    assert posts[1][1]["authorization"] == headers["authorization"]  # cached
    assert posts[1][0].startswith("https://api.push.apple.com/")
    clock.t += 46 * 60
    run(apns.send(token=TOKEN_A, env="sandbox", topic=TOPIC, payload={}))
    assert posts[2][1]["authorization"] != headers["authorization"]  # refreshed


def test_apns_reports_gone_and_network_errors():
    pem, _ = _p8()

    async def gone(url, headers, body):
        return 400, "DeviceTokenNotForTopic"

    async def broken(url, headers, body):
        raise OSError("no route")

    assert run(Apns(LocalSigner(pem, "K" * 10), "T" * 10, post=gone).send(
        token=TOKEN_A, env="sandbox", topic=TOPIC, payload={})).gone
    r = run(Apns(LocalSigner(pem, "K" * 10), "T" * 10, post=broken).send(
        token=TOKEN_A, env="sandbox", topic=TOPIC, payload={}))
    assert r.status == 0 and not r.ok and not r.gone


def test_key_vault_signatures_become_a_valid_jwt(monkeypatch):
    """KeyVaultSigner sends SHA-256(signing input) to Key Vault and uses its raw r‖s."""
    from ems_relay import apns as apns_mod

    key = ec.generate_private_key(ec.SECP256R1())
    seen = {}

    class FakeCrypto:
        async def sign(self, alg, digest):
            from cryptography.hazmat.primitives.asymmetric.utils import (
                Prehashed,
                decode_dss_signature,
            )

            seen["alg"] = str(alg)
            r, s = decode_dss_signature(key.sign(digest, ec.ECDSA(Prehashed(hashes.SHA256()))))
            return type("R", (), {"signature": r.to_bytes(32, "big") + s.to_bytes(32, "big")})

    signer = object.__new__(apns_mod.KeyVaultSigner)
    signer.key_id, signer._client = "KEYID12345", FakeCrypto()
    jwt = run(apns_mod.Apns(signer, "TEAMID1234", post=None)._token())
    assert _verify_jwt(jwt, key.public_key())["iss"] == "TEAMID1234"
    assert "es256" in seen["alg"].lower()


# config -----------------------------------------------------------------------------------


BASE = {"RELAY_HOSTNAME": "relay.example.test", "RELAY_MINI_ZONE": "home.example.test",
        "RELAY_STORE": "sqlite:///x.db"}


def test_push_config():
    cfg = RelayConfig.from_env(BASE)
    assert not cfg.push_configured
    assert cfg.push_topics == ("com.jeroenniesen.emscontrol", "com.jeroenniesen.emscontrol.dev")
    cfg = RelayConfig.from_env({**BASE, "RELAY_APNS_TEAM_ID": "teamid1234",
                                "RELAY_APNS_KEY_ID": "KEYID12345",
                                "RELAY_KEYVAULT_URL": "https://kv.vault.azure.net/",
                                "RELAY_PUSH_TOPICS": "nl.example.app",
                                "RELAY_OFFLINE_AFTER_S": "900"})
    assert cfg.push_configured and cfg.apns_team_id == "TEAMID1234"
    assert cfg.push_topics == ("nl.example.app",) and cfg.offline_after_s == 900
    for bad in ({"RELAY_APNS_TEAM_ID": "short"}, {"RELAY_PUSH_TOPICS": "bad topic!"},
                {"RELAY_OFFLINE_AFTER_S": "10"}):
        with pytest.raises(ConfigError):
            RelayConfig.from_env({**BASE, **bad})



def test_presence_notices_are_retried_until_one_phone_gets_them(env):
    m = env.enroll()
    env.handle(m)
    env.svc.started_at = env.clock.t - 3600
    env.clock.t += 30 * 60
    env.apns.results[TOKEN_A] = Result(0, None)  # Apple unreachable
    presence(env)
    assert run(env.svc.store.get_mini(m)).offline_alert_at is None  # not marked: retry
    env.apns.results.pop(TOKEN_A)
    env.clock.t += 60
    presence(env)
    assert run(env.svc.store.get_mini(m)).offline_alert_at is not None
    assert len(env.apns.sent) == 2


def test_one_failing_mini_never_stops_the_sweep(env):
    a, b = env.enroll(), env.enroll()
    env.handle(a)
    env.handle(b, TOKEN_B)
    env.svc.started_at = env.clock.t - 3600
    env.clock.t += 30 * 60
    real = env.apns.send

    async def flaky(**kw):
        if kw["token"] == TOKEN_A:
            raise RuntimeError("boom")
        return await real(**kw)

    env.apns.send = flaky
    presence(env)
    assert [s["token"] for s in env.apns.sent] == [TOKEN_B]


def test_silence_counts_from_the_moment_the_tunnel_dropped(env):
    m = env.enroll()
    env.handle(m)
    env.svc.started_at = env.clock.t - 3600
    env.hub.up.add(m)
    env.clock.t += 3 * 3600  # connected for hours; the stored last-seen is old
    presence(env)
    env.hub.up.discard(m)
    env.clock.t += 60
    assert presence(env) == []  # one minute after the drop: not offline yet


def test_a_topic_removed_from_the_allowlist_stops_pushing(env):
    m = env.enroll()
    h = env.handle(m)
    env.svc.cfg = replace(env.svc.cfg, push_topics=("nl.example.other",))
    r = env.call(m, "POST", "/v1/push", {"handle": h, "payload": blob()})
    assert r.status_code == 410 and env.apns.sent == []


def test_key_vault_trouble_is_a_result_not_a_crash():
    class Broken:
        key_id = "KEYID12345"

        async def sign_es256(self, data):
            raise RuntimeError("key vault down")

    async def post(url, headers, body):
        raise AssertionError("must not post without a token")

    r = run(Apns(Broken(), "TEAMID1234", post=post).send(token=TOKEN_A, env="sandbox",
                                                         topic=TOPIC, payload={}))
    assert r.status == 0 and not r.ok


def test_an_expired_provider_token_is_resigned_and_retried_once():
    pem, _ = _p8()
    answers = [(403, "ExpiredProviderToken"), (200, None)]
    seen = []

    async def post(url, headers, body):
        seen.append(headers["authorization"])
        return answers.pop(0)

    clock = Clock()
    apns = Apns(LocalSigner(pem, "K" * 10), "T" * 10, post=post, clock=clock)
    r = run(apns.send(token=TOKEN_A, env="sandbox", topic=TOPIC, payload={}))
    assert r.ok and len(seen) == 2
