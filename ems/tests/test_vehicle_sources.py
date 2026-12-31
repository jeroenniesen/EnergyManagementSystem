import asyncio
import json
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi.testclient import TestClient

from ems import vehicles
from ems.detectors import ev_plug_in_reminder, plug_in_plan
from ems.notify import Notifier
from ems.sources.vehicle import VehicleLevel
from ems.sources.vehicle_ha import HomeAssistantVehicle
from ems.sources.vehicle_tibber import TibberVehicle, save_grant
from ems.tests.test_car_plan_api import _all_days_enabled, _app
from ems.tests.test_notify import _store
from ems.web.api import _run_detectors

NOW = datetime(2026, 1, 1, 12, tzinfo=UTC)
HA = {
    "EMS_EV_HA_URL": "http://ha.local:8123",
    "EMS_EV_HA_TOKEN": "test",
    "EMS_EV_HA_ENTITY": "sensor.car_battery",
}


def test_ha_reads_only_selected_percentage():
    def handle(req):
        assert req.method == "GET" and req.url.path == "/api/states/sensor.car_battery"
        assert req.headers["authorization"] == "Bearer test"
        return httpx.Response(
            200,
            json=dict(
                entity_id=HA["EMS_EV_HA_ENTITY"],
                state="0",
                last_updated=NOW.isoformat(),
                attributes={"unit_of_measurement": "%"},
            ),
        )

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            return await HomeAssistantVehicle(HA, {}).fetch(client)

    assert asyncio.run(scenario()) == VehicleLevel(0, NOW)
    with pytest.raises(ValueError):
        HomeAssistantVehicle({**HA, "EMS_EV_HA_ENTITY": "../states"}, {})


@pytest.mark.parametrize(
    "value,unit,stamp",
    [
        (False, "%", NOW.isoformat()),
        ("unavailable", "%", NOW.isoformat()),
        (105, "%", NOW.isoformat()),
        ("NaN", "%", NOW.isoformat()),
        (11, "kWh", NOW.isoformat()),
        (50, "%", "2026-01-01"),
    ],
)
def test_bad_vehicle_reports(value, unit, stamp):
    with pytest.raises(ValueError):
        VehicleLevel.parse(value, unit, stamp)


def test_tibber_refresh_is_private_and_never_uses_target_or_wrong_car(tmp_path, monkeypatch):
    grant = tmp_path / "grant"
    save_grant(
        grant,
        dict(
            home_id="home",
            device_id="car",
            client_id="client",
            client_secret="secret",
            access_token="old",
            refresh_token="refresh",
        ),
    )
    device = {
        "id": "car",
        "status": {"lastSeen": NOW.isoformat()},
        "capabilities": [
            {"id": "storage.targetStateOfCharge", "unit": "%", "value": 90},
            {"id": "storage.stateOfCharge", "unit": "%", "value": "42.5"},
        ],
    }

    refreshes = []

    def handle(req):
        if req.method == "POST":
            refreshes.append(req.method)
            assert req.url.host == "thewall.tibber.com"
            return httpx.Response(200, json={"access_token": "new", "refresh_token": "rotated"})
        assert req.url.path == "/v1/homes/home/devices/car"
        if req.headers["authorization"] == "Bearer old":
            return httpx.Response(401)
        assert req.headers["authorization"] == "Bearer new"
        return httpx.Response(200, json=device)

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            source = TibberVehicle(grant)

            def unavailable(*_):
                raise OSError("disk full")

            with monkeypatch.context() as patch:
                patch.setattr("ems.sources.vehicle_tibber.save_grant", unavailable)
                with pytest.raises(OSError):
                    await source.fetch(client)
            assert json.loads(grant.read_text())["refresh_token"] == "refresh"
            assert await source.fetch(client) == VehicleLevel(42.5, NOW)
            assert refreshes == ["POST"]
            assert json.loads(grant.read_text())["refresh_token"] == "rotated"
            assert grant.stat().st_mode & 0o077 == 0
            device["id"] = "other"
            with pytest.raises(ValueError):
                await source.fetch(client)
            grant.chmod(0o644)
            with pytest.raises(ValueError):
                await source.fetch(client)

    asyncio.run(scenario())


def test_source_switch_late_reply_and_manual_override(monkeypatch):
    async def scenario():
        gate = asyncio.Event()

        async def late():
            await gate.wait()
            return VehicleLevel(30, NOW)

        monkeypatch.setitem(
            vehicles.ADAPTERS, "test", vehicles.Adapter("Test", lambda *_: AsyncMock(read=late))
        )
        a = {"ev.advice_enabled": True, "ev.car_id": "same", "ev.soc_source": "test"}
        first = vehicles.VehicleMonitor(a, HA)
        pending = asyncio.create_task(first.poll())
        await asyncio.sleep(0)
        a["ev.soc_source"] = "manual"
        first.configure()
        gate.set()
        await pending
        assert first.latest is None
        a["ev.soc_source"] = "home_assistant"
        first.configure()
        assert isinstance(first.reader, HomeAssistantVehicle)
        first.reader = AsyncMock()
        first.reader.read.return_value = VehicleLevel(55, NOW)
        await first.poll()
        assert first.snapshot(NOW, None)[0]["soc_pct"] == 55
        assert first.snapshot(NOW, (18, NOW.isoformat())) == (None, None)
        assert first.snapshot(NOW + timedelta(minutes=16), None) == (None, "expired")

    asyncio.run(scenario())


def test_actual_car_api_selects_only_one_source_and_manual_remains(monkeypatch, tmp_path):
    calls = []

    def connect(env, settings):
        calls.append("one")
        mock = AsyncMock()
        mock.read.return_value = VehicleLevel(62, datetime.now(UTC) - timedelta(seconds=30))
        return mock

    monkeypatch.setitem(vehicles.ADAPTERS, "tibber", vehicles.Adapter("Tibber", connect))
    assert vehicles.configured_vehicle("mock", {}, env={}) is None
    monkeypatch.setattr(
        vehicles,
        "configured_vehicle",
        lambda mode, s: vehicles.VehicleMonitor(s, {}),
    )
    with TestClient(_app(tmp_path)) as c:
        assert (
            c.post("/api/settings", json={"ev.soc_source": "home_assistant,tibber"}).status_code
            >= 400
        )
        assert c.post(
            "/api/settings",
            json={
                "ev.advice_enabled": True,
                "ev.soc_source": "tibber",
                "ev.schedule": json.dumps(_all_days_enabled()),
            },
        ).is_success
        for _ in range(10):
            data = c.get("/api/car/plan").json()
            if data.get("soc"):
                break
        assert data["soc"]["source_label"] == "Tibber"
        assert data["soc"]["estimated"] is False
        assert data["plan"]["soc"] == 62
        assert calls == ["one"]
        c.post("/api/car/soc", json={"pct": 25})
        assert c.get("/api/car/plan").json()["soc"]["soc_pct"] == 25
        c.post("/api/settings", json={"ev.soc_source": "manual"})
        assert c.get("/api/car/plan").json()["soc"]["estimated"] is True
        assert c.get("/api/car/plan").json()["soc"]["soc_pct"] == 25


def test_reminder_requires_free_cable_and_dedupes_replanning(tmp_path):
    zone = ZoneInfo("Europe/Amsterdam")
    now = NOW.astimezone(zone)
    resp = {
        "plan": {
            "windows": [{"start": (NOW + timedelta(hours=1)).isoformat(), "battery_kwh": 2}],
            "deadlines": [{"ready_by": (NOW + timedelta(hours=5)).isoformat(), "min_pct": 80}],
        }
    }
    sensor = {"state": "unplugged", "age_s": 15}
    for state in ("unknown", "offline", "connected", "charging", "fault"):
        assert plug_in_plan(resp, {**sensor, "state": state}) is None
    assert plug_in_plan(resp, {**sensor, "age_s": 90}) is None
    assert plug_in_plan({**resp, "soc": {"stale": True}}, sensor) is None
    assert plug_in_plan({**resp, "skip_today": {"active": True}}, sensor) is None
    plan = plug_in_plan(resp, sensor)
    notice = ev_plug_in_reminder(plan, False, now=now)
    assert notice["title"] == "Sluit de auto aan" and "14:00" in notice["body"]
    other = {"ready_by": (NOW + timedelta(hours=6)).isoformat(), "min_pct": 90}
    future = {
        **plan,
        "slots": [{"start": plan["windows"][0]["start"], "for_deadline": other["ready_by"]}],
        "deadlines": [*plan["deadlines"], other],
    }
    assert "90%" in ev_plug_in_reminder(future, False, now=now)["body"]
    store = _store(tmp_path)
    calls = []
    notifier = Notifier(
        store,
        {"notify.ntfy_url": "https://ntfy.sh", "notify.ntfy_topic": "t"},
        post=lambda *args: calls.append(1),
    )
    for minutes in (60, 75):
        plan["windows"][0]["start"] = (NOW + timedelta(minutes=minutes)).isoformat()
        asyncio.run(_run_detectors(store, notifier, now, car_plan=plan))
    assert calls == [1]
