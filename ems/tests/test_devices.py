"""One device overview: same values as the existing screens, no extra requests, nothing private."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from fastapi import FastAPI
from fastapi.testclient import TestClient

from ems import devices
from ems.consumers.mock import MockConsumerSource
from ems.consumers.plug_model import Details
from ems.consumers.plug_model import Reading as PlugReading
from ems.consumers.selection import MOCK_DEVICE_IDS_KEY
from ems.domain import MeterCounter, RawSample
from ems.sources.charger import Reading, State
from ems.sources.indevolt import TowerReading
from ems.sources.mock import MockSource
from ems.sources.vehicle_tibber import observation
from ems.storage.history import HistoryStore
from ems.storage.settings import SettingsStore
from ems.web.api import create_app
from ems.web.authz import Tier, required_tier
from ems.web.routes.devices import build_router

NOW = datetime(2027, 1, 1, 12, tzinfo=UTC)
ALL = frozenset({"grid", "solar", "ev", "battery", "soc"})
ROLES = {"grid", "solar", "car", "battery"}
SAMPLE = RawSample(
    grid_power_w=-420.0, solar_power_w=1800.0, battery_power_w=-900.0, ev_power_w=0.0, soc_pct=63.0,
    total_gas_m3=812.5, phase_current_a=(1.5, 0.2, 0.0),
    meter_counters=(
        MeterCounter("p1", 5000.0, 2000.0, 3000.0, 2000.0, 800.0, 1200.0),
        MeterCounter("solar", 2.0, 9100.0),
    ),
)
TOWERS = [
    TowerReading("192.168.1.20", 64.0, -900.0, 5.4, "master", True, "charging"),
    TowerReading("192.168.1.21", None, 0.0, 5.4, "slave", False, "standby"),
]


def rows(device):
    return {e["key"]: e for e in device["entities"]}


def metered(fresh=ALL, age=0, towers=(None, None), roles=ROLES):
    found = devices.metered(
        (SAMPLE, NOW - timedelta(seconds=age), frozenset(fresh)), roles, towers, NOW, live=True)
    return {d["id"]: d for d in found}


def test_power_keeps_the_sign_and_zero_is_a_measurement():
    found = metered()
    assert rows(found["grid"])["power"]["value"] == -420
    assert rows(found["battery"])["power"]["value"] == -900
    car = rows(found["car-meter"])["power"]
    assert (car["value"], car["state"]) == (0, "fresh")


def test_a_silent_meter_is_unknown_and_not_the_repeated_value():
    found = metered(fresh={"grid"})
    for uid in ("solar", "battery", "car-meter"):
        power = rows(found[uid])["power"]
        assert (power["value"], power["state"], power["at"]) == (None, "missing", None)
        assert found[uid]["state"] == "missing"


def test_an_old_reading_keeps_its_value_and_says_so():
    grid = metered(age=601)["grid"]
    assert grid["state"] == "stale"
    assert rows(grid)["power"]["value"] == -420


def test_nothing_is_read_yet():
    found = devices.metered(None, ROLES, (None, None), NOW, live=True)
    assert [d["state"] for d in found] == ["missing"] * 4


def test_only_configured_meters_are_listed():
    assert set(metered(roles={"grid"})) == {"grid"}


def test_extra_data_is_marked_and_solar_counts_production():
    found = metered()
    grid = rows(found["grid"])
    assert grid["gas_total"]["value"] == 812.5
    assert grid["current_l3"]["value"] == 0
    assert all(grid[k]["extra"] for k in grid if k != "power")
    assert rows(found["solar"])["production_total"]["value"] == 9100
    assert "import_total" not in rows(found["solar"])


def test_towers_are_parts_and_an_offline_tower_has_no_power():
    main, second = metered(towers=(TOWERS, NOW))["battery"]["parts"]
    assert rows(main)["mode"]["text"]["nl"] == "Laadt"
    assert rows(main)["power"]["value"] == -900
    assert second["state"] == "missing"
    assert rows(second)["power"]["value"] is None
    assert "mode" not in rows(second)


def test_charger_drops_measurements_when_it_is_offline():
    reading = Reading(State.CHARGING, power_w=5320, total_wh=98000, firmware="1.2")
    snapshot = {"label": "Peblar", "state": "charging", "observed_at": NOW.isoformat(),
                "power_w": 5320, "session_wh": 2137, "limit_ma": 8000, "phase_count": 1,
                "currents_ma": (8000, 0, 0)}
    found = rows(devices.charger(snapshot, reading, NOW))
    assert found["session_energy"]["value"] == 2.137
    assert found["limit"]["value"] == 8
    assert found["energy_total"]["value"] == 98
    assert found["state"]["text"]["nl"] == "Laadt"
    offline = devices.charger(
        {"label": "Peblar", "state": "offline", "observed_at": NOW.isoformat()}, reading, NOW)
    assert offline["state"] == "missing"
    assert set(rows(offline)) == {"state", "power"}


def test_car_level_marks_an_estimate():
    soc = {"soc_pct": 71.5, "anchor_ts": NOW.isoformat(), "stale": True, "estimated": True}
    level = rows(devices.car("Tesla Model Y", soc, NOW))["soc"]
    assert (level["value"], level["state"], level["estimated"]) == (71.5, "stale", True)
    assert devices.car("", None, NOW)["state"] == "missing"


def test_plug_offline_has_no_power_but_keeps_todays_use():
    row = {"id": "a1", "name": "Droger", "platform": "homewizard", "room": "Zolder",
           "watts": None, "value": 1.25, "offline": True, "estimated": False, "partial": False,
           "read_at": (NOW - timedelta(minutes=5)).isoformat()}
    [plug] = devices.plugs([row], NOW)
    assert plug["state"] == "stale"
    assert rows(plug)["power"]["value"] is None
    assert rows(plug)["energy_today"]["value"] == 1.25


def test_plug_extras_settings_and_actions():
    row = {"id": "a1", "name": "Droger", "platform": "shelly", "room": "", "watts": 85, "value": 1,
           "offline": False, "read_at": NOW.isoformat(), "switching": False}
    details = Details("Shelly Plug S Gen3", "1.7.1", {"switch": True, "voltage": 231.0},
                      {"power_on_state": "restore", "led": "off"}, ("turn_on", "turn_off"), "aabb")
    latest = {"a1": (PlugReading(85, 1, details), NOW)}
    [plug] = devices.plugs([row], NOW, latest)
    assert rows(plug)["switch"]["text"]["nl"] == "Aan"
    assert rows(plug)["voltage"]["value"] == 231 and rows(plug)["voltage"]["extra"]
    assert {s["key"]: s["allowed"] for s in plug["settings"]} == {
        "power_on_state": False, "led": True}
    assert [a["allowed"] for a in plug["actions"]] == [False, False]
    assert "aabb" not in json.dumps(plug)
    [plug] = devices.plugs([row | {"switching": True}], NOW, latest)
    assert [(a["allowed"], a["confirm"]) for a in plug["actions"]] == [(True, False), (True, True)]


def test_solar_on_a_plug_shows_production():
    row = {"id": "a1", "name": "Balkon", "platform": "shelly", "watts": 0, "offline": False,
           "read_at": NOW.isoformat(), "purpose": "solar"}

    def power(platform, watts, **values):
        reading = PlugReading(watts, 1, Details(values=values, directional=platform == "shelly"))
        [plug] = devices.plugs([row | {"platform": platform}], NOW, {"a1": (reading, NOW)})
        assert "energy_today" not in rows(plug)
        return rows(plug)["power"]["value"]

    assert power("shelly", 0.0, feed_in=310.0) == 310
    assert power("shelly", 2.0) == 0
    assert power("matter", 300.0) == 300


def test_meter_extras_come_from_the_same_answer_without_private_fields():
    payloads = {"p1": {"active_voltage_l1_v": 229.5, "active_power_l1_w": -420,
                       "voltage_sag_l1_count": 2, "voltage_sag_l2_count": 1,
                       "wifi_ssid": "PrivateNet", "unique_id": "secret", "wifi_strength": 80},
                "solar": {"active_voltage_v": 230}}
    observation = (SAMPLE, NOW, frozenset({"grid"}))
    probed = (SimpleNamespace(p1_paired=True, max_charge_w=2400, max_discharge_w=2400), NOW)
    found = {d["id"]: d for d in devices.metered(
        observation, ROLES, (None, None), NOW, live=True, payloads=payloads, probed=probed)}
    grid = rows(found["grid"])
    assert (grid["voltage_l1"]["value"], grid["voltage_sags"]["value"]) == (229.5, 3)
    assert grid["power_l1"]["value"] == -420
    assert "voltage" not in rows(found["solar"])  # not fresh in this reading
    assert rows(found["battery"])["meter_link"]["text"]["nl"] == "In orde"
    assert "PrivateNet" not in json.dumps(found) and "secret" not in json.dumps(found)


def test_leading_roles_still_show_the_meter_itself():
    total = replace(SAMPLE, solar_power_w=2110.5)  # a meter and a plug together
    found = devices.metered(
        (total, NOW, ALL), ROLES, (None, None), NOW, live=True, own=True,
        payloads={"solar": {"active_power_w": -1800.5, "total_power_export_kwh": 9100.0}})
    found = {d["id"]: d for d in found}
    assert rows(found["solar"])["power"]["value"] == 1800.5
    assert rows(found["car-meter"])["power"]["value"] is None
    assert rows(found["grid"])["power"]["value"] == -420


def test_appliance_no_longer_chosen_disappears():
    seen = ({"devices": [{"id": "w1", "integration": "ha", "name": "Was",
                          "capabilities": {"reports_power": True},
                          "status": {"state": "running", "power_w": 410}}]}, NOW)
    [washer] = devices.appliances(seen, {("ha", "w1")}, NOW)
    assert rows(washer)["power"]["value"] == 410
    assert devices.appliances(seen, set(), NOW) == []


def test_newest_reading_wins():
    old, new = (SAMPLE, NOW - timedelta(minutes=5), ALL), (SAMPLE, NOW, ALL)
    assert devices.newest(old, new) is new
    assert devices.newest(new, None) is new
    assert devices.newest((None, None, ALL), None) is None


class Hardware:
    """Any read through the overview is a failure."""

    solar = car = object()

    class battery:  # noqa: N801 - mirrors LiveSource.battery
        @staticmethod
        def read_towers():
            raise AssertionError("extra battery request")

    def read_sample(self):
        raise AssertionError("extra meter request")

    read = read_sample


def test_endpoint_asks_no_device_and_shows_nothing_private():
    ctx = SimpleNamespace(
        source=Hardware(), recorder=None, store=None, vehicle=None, settings_cache={
            "meters.p1_ip": "192.168.1.10", "battery.indevolt_ip": "192.168.1.20"},
        house_observations={"house_observation": (SAMPLE, NOW, ALL)}, consumers_seen=None,
        site_tz=ZoneInfo("Europe/Amsterdam"))
    app = FastAPI()
    app.include_router(build_router(
        ctx, SimpleNamespace(enabled=False, store=None, admin=lambda _: False),
        lambda: (TOWERS, NOW), lambda: NOW))
    with TestClient(app) as client:
        response = client.get("/api/devices")
    assert response.status_code == 200
    body = response.json()
    assert [d["id"] for d in body["devices"]] == ["grid", "solar", "battery", "car-meter"]
    assert body["demo"] is False
    assert "192.168." not in json.dumps(body)


def _app(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    return create_app(
        MockSource(), dry_run=True, config_dry_run=False, dev_mode="mock",
        store=HistoryStore(db), settings_store=SettingsStore(db),
        consumer_sources=[MockConsumerSource()])


def test_overview_matches_status_and_waits_for_an_appliance_reading(tmp_path):
    assert required_tier("/api/devices", "GET") == Tier.VIEW
    with TestClient(_app(tmp_path)) as client:
        status = client.get("/api/status").json()
        found = {d["id"]: d for d in client.get("/api/devices").json()["devices"]}
        assert rows(found["grid"])["power"]["value"] == status["grid_power_w"]
        assert rows(found["solar"])["power"]["value"] == status["solar_power_w"]
        assert rows(found["battery"])["soc"]["value"] == status["soc_pct"]

        client.post("/api/settings", json={MOCK_DEVICE_IDS_KEY: '["mock-washer-1"]'})
        body = client.get("/api/devices").json()
        assert body["appliances_pending"] is True
        client.get("/api/consumers")
        body = client.get("/api/devices").json()
        assert body["appliances_pending"] is False
        assert body["devices"][-1]["kind"] == "appliance"


def test_tibber_car_reports_range_and_limit():
    data = {"id": "c", "status": {"lastSeen": NOW.isoformat()}, "capabilities": [
        {"id": "storage.stateOfCharge", "value": 71, "unit": "%"},
        {"id": "range.remaining", "value": 312000, "unit": "m"},
        {"id": "storage.targetStateOfCharge", "value": 80, "unit": "percent"}]}
    level = observation(data, "c")
    assert dict(level.extras) == {"range": 312, "charge_limit": 80}
    soc = {"soc_pct": 71, "anchor_ts": NOW.isoformat()}
    assert rows(devices.car("Tesla", soc, NOW, level))["range"]["value"] == 312
    assert "range" not in rows(devices.car("Tesla", soc | {"estimated": True}, NOW, level))
