"""APNs push (#483): provider JWT, delivery outcomes, device store, Notifier + watchdog channels,
registration routes. No real Apple endpoint — the HTTP/2 POST is injected everywhere."""
from __future__ import annotations

import asyncio
import base64
import json
import sqlite3
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from ems import apns
from ems.notify import Notifier
from ems.storage import push_devices
from ems.storage.history import HistoryStore

KEY_ID, TEAM_ID = "ABCDE12345", "TEAM123456"   # fake ids — never real ones in tests
TOKEN_A = "a" * 64
TOKEN_B = "b" * 64
TOPIC = "com.example.ems"


@pytest.fixture(autouse=True)
def _fresh_jwt_cache():
    apns._cache.key = apns._cache.token = None
    yield
    apns._cache.key = apns._cache.token = None


def _key(tmp_path) -> tuple[Path, ec.EllipticCurvePrivateKey]:
    key = ec.generate_private_key(ec.SECP256R1())
    path = tmp_path / "secrets" / "apns_key.p8"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                       serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
    return path, key


def _settings(**extra):
    return {"notify.apns_key_id": KEY_ID, "notify.apns_team_id": TEAM_ID, **extra}


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


# --- config + JWT ----------------------------------------------------------------------------
def test_config_needs_ids_and_the_default_key_file(tmp_path):
    db = tmp_path / "ems.sqlite"
    assert apns.ApnsConfig.from_settings(_settings(), db_path=db) is None  # no key file yet
    path, _ = _key(tmp_path)
    cfg = apns.ApnsConfig.from_settings(_settings(), db_path=db)
    assert cfg is not None and cfg.key_path == path
    assert apns.ApnsConfig.from_settings({"notify.apns_key_id": KEY_ID}, db_path=db) is None
    assert apns.ApnsConfig.from_settings(_settings(**{"notify.apns_key_id": "short"}),
                                         db_path=db) is None
    other = tmp_path / "elsewhere.p8"
    other.write_bytes(path.read_bytes())
    cfg2 = apns.ApnsConfig.from_settings(_settings(**{"notify.apns_key_path": str(other)}),
                                         db_path=db)
    assert cfg2.key_path == other


def test_jwt_is_a_valid_es256_token_for_the_team_and_key(tmp_path):
    path, key = _key(tmp_path)
    cfg = apns.ApnsConfig(path, KEY_ID, TEAM_ID)
    token = apns.make_jwt(cfg, 1_700_000_000, path.read_bytes())
    h, c, sig = token.split(".")
    assert json.loads(_unb64(h)) == {"alg": "ES256", "kid": KEY_ID}
    assert json.loads(_unb64(c)) == {"iss": TEAM_ID, "iat": 1_700_000_000}
    raw = _unb64(sig)
    der = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
    key.public_key().verify(der, f"{h}.{c}".encode(), ec.ECDSA(hashes.SHA256()))  # no raise


def test_provider_token_is_cached_then_refreshed(tmp_path):
    path, _ = _key(tmp_path)
    cfg = apns.ApnsConfig(path, KEY_ID, TEAM_ID)
    t1 = apns.provider_token(cfg, now=1000.0)
    assert apns.provider_token(cfg, now=1000.0 + 20 * 60) == t1
    assert apns.provider_token(cfg, now=1000.0 + apns.JWT_MAX_AGE_S + 1) != t1


# --- delivery --------------------------------------------------------------------------------
def _recorder(responses):
    calls = []

    def post(url, headers, body):
        calls.append((url, headers, json.loads(body)))
        r = responses[len(calls) - 1]
        if isinstance(r, Exception):
            raise r
        return r
    return calls, post


def test_deliver_posts_alerts_and_sorts_out_dead_tokens(tmp_path):
    path, _ = _key(tmp_path)
    cfg = apns.ApnsConfig(path, KEY_ID, TEAM_ID)
    devices = [
        apns.Device(TOKEN_A, "production", TOPIC),
        apns.Device(TOKEN_B, "sandbox", TOPIC),
        apns.Device("c" * 64, "production", TOPIC),
        apns.Device("d" * 64, "production", TOPIC),
        apns.Device("e" * 64, "production", TOPIC),
        apns.Device("not-hex", "production", TOPIC),  # filtered, never posted
    ]
    calls, post = _recorder([(200, None), (410, "Unregistered"), (400, "BadDeviceToken"),
                             (500, "InternalServerError"), RuntimeError("net down")])
    r = apns.deliver(cfg, devices, "EMS ligt eruit", "Sinds 03:00", "battery_down", post=post)
    assert (r.sent, r.failed, sorted(r.gone)) == (1, 2, sorted([TOKEN_B, "c" * 64]))
    url, headers, body = calls[0]
    assert url == f"https://api.push.apple.com/3/device/{TOKEN_A}"
    assert calls[1][0].startswith("https://api.sandbox.push.apple.com/3/device/")
    assert headers["apns-topic"] == TOPIC and headers["apns-push-type"] == "alert"
    assert headers["authorization"].startswith("bearer ")
    assert body == {"aps": {"alert": {"title": "EMS ligt eruit", "body": "Sinds 03:00"},
                            "sound": "default"}, "key": "battery_down"}
    assert len(calls) == 5


def test_deliver_is_a_no_op_without_config_or_devices(tmp_path):
    calls, post = _recorder([])
    assert apns.deliver(None, [apns.Device(TOKEN_A, "production", TOPIC)], "t", "b", "k",
                        post=post).sent == 0
    path, _ = _key(tmp_path)
    assert apns.deliver(apns.ApnsConfig(path, KEY_ID, TEAM_ID), [], "t", "b", "k",
                        post=post).sent == 0
    assert calls == []


def test_deliver_with_a_broken_key_fails_soft(tmp_path):
    bad = tmp_path / "bad.p8"
    bad.write_text("not a key")
    r = apns.deliver(apns.ApnsConfig(bad, KEY_ID, TEAM_ID),
                     [apns.Device(TOKEN_A, "production", TOPIC)], "t", "b", "k",
                     post=lambda *a: (200, None))
    assert (r.sent, r.failed) == (0, 1)


# --- device store ----------------------------------------------------------------------------
def test_device_store_scopes_removal_to_the_owner_and_caps_the_household(tmp_path, monkeypatch):
    db = str(tmp_path / "ems.sqlite")
    sqlite3.connect(db).close()
    assert push_devices.upsert(db, apns.Device(TOKEN_A, "production", TOPIC, user="1"))
    assert push_devices.upsert(db, apns.Device(TOKEN_A, "sandbox", TOPIC, user="1"))  # refresh
    assert push_devices.upsert(db, apns.Device(TOKEN_B, "production", TOPIC, user="2"))
    assert [d.env for d in push_devices.list_devices(db, user="1")] == ["sandbox"]
    assert not push_devices.delete(db, TOKEN_B, user="1")      # not yours
    assert push_devices.delete(db, TOKEN_B, user="2")
    assert len(push_devices.list_devices(db, readonly=True)) == 1
    monkeypatch.setattr(push_devices, "MAX_PER_USER", 1)
    assert not push_devices.upsert(db, apns.Device(TOKEN_B, "production", TOPIC, user="1"))
    assert push_devices.upsert(db, apns.Device(TOKEN_A, "production", TOPIC, user="1"))  # own
    monkeypatch.setattr(push_devices, "MAX_DEVICES", 1)
    assert not push_devices.upsert(db, apns.Device(TOKEN_B, "production", TOPIC))
    assert push_devices.delete_many(db, [TOKEN_A]) == 1
    assert push_devices.list_devices(str(tmp_path / "missing.sqlite"), readonly=True) == []


# --- Notifier channel ------------------------------------------------------------------------
def _store(tmp_path) -> HistoryStore:
    store = HistoryStore(str(tmp_path / "ems.sqlite"))
    asyncio.run(store.init())
    return store


def test_notifier_pushes_alerts_to_ios_and_drops_dead_tokens(tmp_path):
    store = _store(tmp_path)
    _key(tmp_path)
    push_devices.upsert(store.db_path, apns.Device(TOKEN_A, "production", TOPIC))
    push_devices.upsert(store.db_path, apns.Device(TOKEN_B, "production", TOPIC))
    calls, post = _recorder([(200, None), (410, "Unregistered")])
    n = Notifier(store, _settings(), apns_post=post)
    row = asyncio.run(n.send("battery_down", "Batterij onbereikbaar", "Sinds 03:00"))
    assert row is not None and len(calls) == 2
    rows = asyncio.run(store.notifications_between("2020-01-01T00:00:00+00:00",
                                                   "2030-01-01T00:00:00+00:00"))
    assert rows[0]["delivered"] == ["in_app", "apns"]
    assert [d.token for d in push_devices.list_devices(store.db_path)] == [TOKEN_A]


def test_notifier_keeps_in_app_only_types_off_the_phone_and_caps_per_day(tmp_path):
    store = _store(tmp_path)
    _key(tmp_path)
    push_devices.upsert(store.db_path, apns.Device(TOKEN_A, "production", TOPIC))
    calls, post = _recorder([(200, None)] * 5)
    n = Notifier(store, _settings(**{"notify.apns_max_per_day": 2}), apns_post=post)
    asyncio.run(n.send("weekly_digest", "Week", "in-app only"))
    assert calls == []
    for i in range(3):
        asyncio.run(n.send("battery_down", f"Down {i}", "b", dedupe_key=f"d{i}"))
    assert len(calls) == 2  # third one is over the daily cap (still stored in-app)


# --- watchdog sink ---------------------------------------------------------------------------
def test_watchdog_sink_reads_settings_and_devices_read_only(tmp_path):
    from ems.watchdog import ApnsSink, Event

    db = tmp_path / "ems.sqlite"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    conn.executemany("INSERT INTO settings VALUES (?, ?)", [
        ("notify.apns_key_id", json.dumps(KEY_ID)), ("notify.apns_team_id", json.dumps(TEAM_ID))])
    conn.commit()
    conn.close()
    push_devices.upsert(str(db), apns.Device(TOKEN_A, "production", TOPIC))
    _key(tmp_path)
    calls, post = _recorder([(200, None)])
    ApnsSink(str(db), post=post).send(Event(kind="down", key="k", title="EMS ligt eruit",
                                            body="Sinds 03:00"))
    assert len(calls) == 1 and calls[0][2]["key"] == "watchdog_down"


# --- settings + routes -----------------------------------------------------------------------
def test_settings_validate_apple_ids():
    from ems.settings import validate_settings

    clean, errors = validate_settings({"notify.apns_key_id": "abcde12345",
                                       "notify.apns_team_id": "nope"})
    assert clean == {"notify.apns_key_id": "ABCDE12345"}
    assert "notify.apns_team_id" in errors


def test_push_routes_register_status_unregister_and_test(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from ems.tests.test_battery_plan_api import _app

    app = _app(tmp_path)
    with TestClient(app) as c:
        assert c.post("/api/push/devices", json={"token": "xyz", "env": "production",
                                                 "topic": TOPIC}).status_code == 422
        assert c.post("/api/push/devices", json={"token": TOKEN_A, "env": "prod",
                                                 "topic": TOPIC}).status_code == 422
        r = c.post("/api/push/devices", json={"token": TOKEN_A.upper(), "env": "production",
                                              "topic": TOPIC})
        assert r.status_code == 200 and r.json() == {"registered": True,
                                                     "apns_configured": False}
        assert c.get("/api/push/status").json() == {
            "apns_configured": False, "devices": 1, "preferences_supported": True,
            "categories_supported": True, "quiet_hours_supported": True,
        }
        assert c.post("/api/push/test").status_code == 409            # APNs not configured
        assert c.request("DELETE", "/api/push/devices",
                         json={"token": TOKEN_A}).json() == {"removed": True}
        assert c.get("/api/push/status").json()["devices"] == 0


def test_deliver_stops_when_the_time_budget_is_spent(tmp_path, monkeypatch):
    path, _ = _key(tmp_path)
    monkeypatch.setattr(apns, "DELIVERY_BUDGET_S", -1.0)  # already over budget
    calls, post = _recorder([(200, None)] * 3)
    r = apns.deliver(apns.ApnsConfig(path, KEY_ID, TEAM_ID),
                     [apns.Device(c * 64, "production", TOPIC) for c in "abc"], "t", "b", "k",
                     post=post)
    assert (r.sent, r.failed, calls) == (0, 3, [])

def test_push_preferences_are_device_scoped_and_weekly_requires_opt_in(tmp_path):
    db = str(tmp_path / "prefs.sqlite")
    device = apns.Device(TOKEN_A, "production", TOPIC, "alice")
    assert push_devices.upsert(db, device)
    assert push_devices.list_devices(db, notification_key="weekly_digest") == []
    assert push_devices.list_devices(db, notification_key="battery_down") == [device]

    assert push_devices.upsert(db, device, preferences=(False, True))
    assert push_devices.list_devices(db, readonly=True, notification_key="watchdog_down") == []
    assert push_devices.list_devices(db, notification_key="weekly_digest") == [device]
    assert push_devices.list_devices(db, notification_key="appliance_tip") == [device]

    reassigned = apns.Device(TOKEN_A, "production", TOPIC, "bob")
    assert push_devices.upsert(db, reassigned)
    assert push_devices.list_devices(db, notification_key="weekly_digest") == []
    assert push_devices.list_devices(db, notification_key="battery_down") == [reassigned]


def test_test_push_carries_the_receipt_id():
    data = json.loads(apns.payload("Test", "Test message", "push_test", test_id="example"))
    assert data["key"] == "push_test"
    assert data["test_id"] == "example"
    assert "test_id" not in json.loads(apns.payload("Test", "Test message", "battery_down"))
