"""Homeowner review gap 4: notification categories (car, weekly) and quiet hours per phone.
Old apps only send alerts/tips; the new categories fall back to the tips choice."""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from ems import apns
from ems.notify import Notifier
from ems.storage import push_devices
from ems.tests.test_apns import TOKEN_A, TOKEN_B, TOPIC, _key, _recorder, _settings, _store

AMS = ZoneInfo("Europe/Amsterdam")


def test_categories_follow_tips_until_the_phone_sets_them(tmp_path):
    db = str(tmp_path / "p.sqlite")
    dev = apns.Device(TOKEN_A, "production", TOPIC, "alice")
    assert push_devices.upsert(db, dev, preferences=(True, False))
    assert push_devices.list_devices(db, notification_key="ev_charging_expensive") == []
    assert push_devices.list_devices(db, notification_key="weekly_digest") == []
    assert push_devices.upsert(db, dev, preferences=(True, False),
                               extra={"car": True, "weekly": True})
    assert push_devices.list_devices(db, notification_key="ev_charging_expensive") == [dev]
    assert push_devices.list_devices(db, notification_key="weekly_digest") == [dev]
    assert push_devices.list_devices(db, notification_key="appliance_tip") == []
    assert push_devices.preference_allows(db, TOKEN_A, "ev_charging_expensive") is True
    assert push_devices.explicit_choice(db, TOKEN_A, "weekly_digest") is True
    assert push_devices.explicit_choice(db, TOKEN_A, "battery_down") is None
    # an old app re-registering with only alerts/tips keeps the newer choices
    assert push_devices.upsert(db, dev, preferences=(True, False))
    assert push_devices.preferences(db, TOKEN_A)["car"] is True


def test_category_mapping():
    assert push_devices.category("ev_charging_expensive") == "car"
    assert push_devices.category("weekly_digest") == "weekly"
    assert push_devices.category("appliance_tip") == "tips"
    assert push_devices.category("battery_down") == "alerts"


def test_quiet_hours_wrap_past_midnight():
    q = push_devices.in_quiet_hours
    assert q("22:00", "07:00", "23:30") and q("22:00", "07:00", "06:59")
    assert not q("22:00", "07:00", "07:00") and not q("22:00", "07:00", "12:00")
    assert q("13:00", "14:00", "13:30") and not q("13:00", "14:00", "14:00")
    assert not q("07:00", "07:00", "07:00") and not q(None, "07:00", "03:00")
    assert not push_devices.valid_hhmm("24:00") and push_devices.valid_hhmm("00:00")


def _notifier(tmp_path, calls_out, now):
    store = _store(tmp_path)
    _key(tmp_path)
    calls, post = _recorder([(200, None)] * 10)
    calls_out.append(calls)
    n = Notifier(store, _settings(), apns_post=post)
    n.tz = AMS
    n._now = lambda: now[0]
    return store, n


def test_quiet_hours_hold_tips_and_release_them_later(tmp_path):
    now = [datetime(2026, 12, 14, 22, 30, tzinfo=AMS).astimezone(UTC)]
    box: list = []
    store, n = _notifier(tmp_path, box, now)
    calls = box[0]
    push_devices.upsert(store.db_path, apns.Device(TOKEN_A, "production", TOPIC),
                        preferences=(True, True),
                        extra={"quiet_start": "22:00", "quiet_end": "07:00"})
    push_devices.upsert(store.db_path, apns.Device(TOKEN_B, "production", TOPIC))
    asyncio.run(n.send("appliance_tip", "Was nu", "goedkoop"))
    assert [c[0].rsplit("/", 1)[1] for c in calls] == [TOKEN_B]  # A sleeps
    asyncio.run(n.send("battery_down", "Batterij weg", "nu", dedupe_key="x"))
    assert len(calls) == 3  # urgent: both phones, quiet hours or not
    asyncio.run(n.send("battery_up", "Batterij terug", "nu", dedupe_key="y"))
    assert len(calls) == 5  # and so is the all-clear
    asyncio.run(n.send("ev_charging_expensive", "Auto laadt duur", "nu", dedupe_key="z"))
    assert len(calls) == 6  # B only; A skips it (only true right now), nothing held
    assert asyncio.run(n.flush_deferred()) == 0  # still quiet
    now[0] = datetime(2026, 12, 15, 7, 5, tzinfo=AMS).astimezone(UTC)
    assert asyncio.run(n.flush_deferred()) == 1
    assert len(calls) == 7
    assert calls[-1][0].endswith(TOKEN_A) and calls[-1][2]["aps"]["alert"]["title"] == "Was nu"
    assert push_devices.deferred(store.db_path) == []


def test_stale_held_pushes_are_dropped(tmp_path):
    now = [datetime(2026, 12, 14, 22, 30, tzinfo=AMS).astimezone(UTC)]
    box: list = []
    store, n = _notifier(tmp_path, box, now)
    push_devices.upsert(store.db_path, apns.Device(TOKEN_A, "production", TOPIC),
                        preferences=(True, True),
                        extra={"quiet_start": "22:00", "quiet_end": "23:00"})
    asyncio.run(n.send("appliance_tip", "Was nu", "goedkoop"))
    now[0] = datetime(2026, 12, 15, 23, 0, tzinfo=AMS).astimezone(UTC)  # 24.5 h later
    assert asyncio.run(n.flush_deferred()) == 0 and box[0] == []
    assert push_devices.deferred(store.db_path) == []


def test_routes_save_and_return_categories_and_quiet_hours(tmp_path):
    from fastapi.testclient import TestClient

    from ems.tests.test_battery_plan_api import _app

    base = {"token": TOKEN_A, "env": "production", "topic": TOPIC}
    with TestClient(_app(tmp_path)) as c:
        bad = [{"car": True},  # new choices need alerts/tips too
               {"alerts": True, "tips": True, "car": "yes"},
               {"alerts": True, "tips": True, "quiet_start": "22:00"},
               {"alerts": True, "tips": True, "quiet_start": "25:00", "quiet_end": "07:00"}]
        for extra in bad:
            assert c.post("/api/push/devices", json={**base, **extra}).status_code == 422, extra
        r = c.post("/api/push/devices", json={**base, "alerts": True, "tips": False,
                                              "car": True, "weekly": False,
                                              "quiet_start": "22:00", "quiet_end": "07:00"})
        assert r.status_code == 200
        s = c.get("/api/push/status").json()
        assert s["categories_supported"] and s["quiet_hours_supported"]
        db = str(tmp_path / "ems.sqlite")
        assert push_devices.preferences(db, TOKEN_A) == {
            "alerts": True, "tips": False, "car": True, "weekly": False,
            "quiet_start": "22:00", "quiet_end": "07:00"}
        r = c.post("/api/push/devices", json={**base, "alerts": True, "tips": False,
                                              "quiet_start": None, "quiet_end": None})
        assert r.status_code == 200
        assert push_devices.preferences(db, TOKEN_A)["quiet_start"] is None
        r = c.post("/api/push/devices", json={**base, "alerts": True, "tips": False,
                                              "car": None})
        assert r.status_code == 200
        assert push_devices.preferences(db, TOKEN_A)["car"] is False  # follows tips again
        assert push_devices.explicit_choice(db, TOKEN_A, "ev_charging_expensive") is None


def test_readers_never_migrate_and_unregister_drops_held_pushes(tmp_path):
    db = str(tmp_path / "p.sqlite")
    dev = apns.Device(TOKEN_A, "production", TOPIC)
    assert push_devices.upsert(db, dev, preferences=(True, True))  # old-app shape: no new columns
    assert push_devices.explicit_choice(db, TOKEN_A, "weekly_digest") is None
    assert push_devices.preference_allows(db, TOKEN_A, "ev_charging_expensive") is True
    assert push_devices.preferences(db, TOKEN_A) is None
    push_devices.init(db)
    push_devices.init(db)  # idempotent
    push_devices.defer(db, TOKEN_A, "appliance_tip", "t", "b")
    assert push_devices.delete(db, TOKEN_A)
    assert push_devices.deferred(db) == []


def test_relay_push_prefers_the_explicit_car_choice():
    from ems.remote.push import RelayPush

    rp = RelayPush(None, None, lambda h: None,  # type: ignore[arg-type]
                   explicit=lambda t, k: False if k == "ev_charging_expensive" else None)
    target = {"token": TOKEN_A, "alerts": True, "tips": True}
    assert rp.wants(target, "ev_charging_expensive") is False
    assert rp.wants(target, "appliance_tip") is True
