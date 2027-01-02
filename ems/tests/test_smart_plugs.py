"""No live network, credentials or hardware are needed."""

import asyncio
import sqlite3
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ems.consumers import sockets
from ems.consumers.plug_history import CATALOG, PlugStore, delta, start_of
from ems.consumers.sockets import Reading
from ems.web.authz import Tier, required_tier
from ems.web.routes.plugs import Plugs

NOW = datetime(2027, 1, 1, 12, tzinfo=UTC)
VALUES = ("Was", "washer", "Badkamer", "")
WRITE = "/api/settings/plugs"


@pytest.fixture()
def store(tmp_path):
    s = PlugStore(str(tmp_path / "data.sqlite"))
    s.init()
    with s.connection() as db:
        db.execute("CREATE TABLE derived_samples(ts TEXT, non_ev_load_w REAL)")
        db.execute("CREATE TABLE price_slots(start_ts TEXT, eur_per_kwh REAL)")
        db.execute("INSERT INTO derived_samples VALUES(?,?)", (NOW.isoformat(), 2840))
        db.execute("INSERT INTO price_slots VALUES(?,?)", (NOW.isoformat(), 0.25))
    return s


def test_catalog_and_access():
    assert len({k["id"] for k in CATALOG}) == 29
    assert required_tier(WRITE, "POST") == Tier.ADMIN
    assert required_tier("/api/plugs", "GET") == Tier.VIEW


def test_mdns(monkeypatch):
    def item(ip, model):
        return SimpleNamespace(ipv4=ip, txt={"serial": "ABCDEF123456", "product_type": model})

    monkeypatch.setattr(
        sockets.mdns,
        "browse",
        lambda *_: [
            item("192.168.1.3", "HWE-SKT"),
            item("127.0.0.1", "HWE-SKT"),
            item("10.0.1.4", "HWE-P1"),
        ],
    )
    assert sockets.sockets() == {"abcdef123456": "192.168.1.3"}


def test_matter_power_energy_and_switch():
    result = sockets.matter_readings(
        [
            {
                "available": True,
                "node_id": 1,
                "attributes": {
                    "1/144/8": 12300,
                    "1/145/1": {"0": 1234000},
                    "2/6/0": True,
                    "3/144/8": 0,
                },
            }
        ]
    )
    assert result["1/1"][1] == Reading(12.3, 1.234)
    assert not result["1/2"][1].usable
    assert result["1/3"][1].watts == 0


def test_ha_units_and_staleness():
    def state(unit, value, age):
        return {
            "entity_id": "sensor.plug",
            "state": value,
            "last_updated": (NOW - timedelta(seconds=age)).isoformat(),
            "attributes": {"unit_of_measurement": unit, "state_class": "total_increasing"},
        }

    for stale in (state("W", "nan", 0), state("W", "unavailable", 700),
                  state("W", "5", -60), state("A", "3", 1)):
        assert not sockets.ha_readings([stale], NOW)
    assert sockets.ha_readings([state("Wh", "23", 0)], NOW)["sensor.plug"][1].kwh == 0.023
    assert sockets.ha_readings([state("kW", "1.2", 0)], NOW)["sensor.plug"][1].watts == 1200


def test_delta_gap_reset_negative():
    assert delta((100, 5), Reading(10, 4), 60) == (None, False)
    assert delta((100, None), Reading(200, None), 900) == (None, False)
    assert delta((100, None), Reading(200, None), 60) == (0.0025, True)
    assert delta((None, 0), Reading(None, 0), 60) == (0, False)
    assert sockets.number(-100) is None


def test_history(store):
    uid = store.save(VALUES, "matter", "1/1", None, Reading(144, 1), NOW.timestamp())
    with pytest.raises(sqlite3.IntegrityError):
        store.save(VALUES, "matter", "1/1", None, Reading(144, 1), NOW.timestamp())
    assert store.report(NOW, "now")["other"] == 2696
    store.record({uid: Reading(0, 1.002)}, NOW.timestamp() + 60)
    data = store.report(NOW + timedelta(seconds=61), "day")
    assert data["devices"][0]["value"] == pytest.approx(0.002)
    assert data["devices"][0]["cost"] == pytest.approx(0.0005)
    assert store.report(NOW + timedelta(minutes=4), "now")["devices"][0]["value"] is None
    assert store.report(NOW + timedelta(minutes=4), "year")["devices"][0]["value"] > 0
    store.change(uid, None)
    assert store.targets() == []


def test_tariff_boundary(store):
    ts = NOW.timestamp()
    uid = store.save(VALUES, "matter", "one", None, Reading(600, 1), ts - 30)
    store.record({uid: Reading(600, 1.01)}, ts + 30)
    d = store.report(NOW + timedelta(seconds=30), "month")
    assert d["devices"][0]["cost"] is None
    assert d["conflict"] and d["other"] is None
    with store.connection() as db:
        assert [r[0] for r in db.execute("SELECT energy FROM plug_intervals")] == pytest.approx(
            [0.005, 0.005]
        )


def test_dst_week():
    day = datetime(2026, 3, 29, 23, tzinfo=ZoneInfo("Europe/Amsterdam"))
    assert day.timestamp() - start_of(day, "day").timestamp() == 22 * 3600
    assert start_of(day, "week").weekday() == 0


def test_flow(store, monkeypatch):
    ctx = SimpleNamespace(
        store=SimpleNamespace(db_path=store.path),
        settings_cache={"connection.use_live_devices": True, "meters.p1_ip": "10.0.0.1"},
        site_tz=UTC,
        house_layout=None,
        dev_mode="live",
    )
    plugs = Plugs(ctx, lambda req: req.headers.get("demo") == "admin")
    plugs.ready = True
    app = FastAPI()
    app.include_router(plugs.router())
    calls = []

    async def wizard(ip, serial, token=None):
        calls.append(token)
        return (None if len(calls) == 1 else "foo" * 10) if not token else Reading(144, 1)

    monkeypatch.setattr(sockets, "wizard", wizard)
    monkeypatch.setattr(sockets, "sockets", lambda: {"abcdef123456": "10.0.0.3"})
    with TestClient(app) as c:
        assert c.post(WRITE, json={"action": "discover"}).status_code == 403
        assert not c.get("/api/plugs").json()["editable"]
        c.headers.update({"demo": "admin"})

        def post(action, **kwargs):
            return c.post(WRITE, json={"action": action, **kwargs})

        ctx.settings_cache["connection.use_live_devices"] = False
        assert post("discover").status_code == 403
        assert not c.get("/api/plugs").json()["editable"]
        ctx.settings_cache["connection.use_live_devices"] = True
        assert post("discover", ip="10.0.0.1").status_code == 422
        choice = post("discover").json()["options"][0]["id"]
        assert post("save", id=choice, name="x").status_code == 409
        assert post("check", id=choice).json() == {"confirm": True}
        assert post("check", id=choice).json()["watts"] == 144
        assert post("save", id=choice, name="x", parent="ghost").status_code == 422
        uid = post("save", id=choice, name="Oven").json()["id"]
        assert post("save", id=choice, name="x").status_code == 409
        assert store.credential("abcdef123456") == "foo" * 10
        with store.connection() as db:
            assert "foo" * 10 not in db.execute("SELECT credential FROM smart_plugs").fetchone()[0]
        for _ in range(2):
            out = c.get("/api/plugs?period=now")
            assert "abcdef123456" not in out.text and "foo" * 10 not in out.text
            assert out.json()["devices"][0]["name"] == "Oven"
        assert c.get("/api/plugs?date=1999-01-01").status_code == 422
        used = post("discover").json()["options"][0]
        assert used["used"]
        assert post("check", id=used["id"]).status_code == 409
        assert len(calls) == 3
        asyncio.run(plugs.sample())
        assert calls[-1] == "foo" * 10
        assert post("remove", id=uid).is_success


def test_counter_gap_preserves_baseline_and_hides_tariff(store):
    start = NOW.timestamp()
    uid = store.save(VALUES, "matter", "one", None, Reading(300, 1), start)
    store.record({uid: Reading(300)}, start + 60)
    store.record({uid: Reading(300)}, start + 120)
    store.record({uid: Reading(300, 1.02)}, start + 180)
    report = store.report(NOW + timedelta(seconds=181), "day")
    device = report["devices"][0]
    assert device["value"] == pytest.approx(0.02)
    assert device["estimated"] and device["partial"] and device["cost"] is None
    assert delta((300, 1), Reading(300, 2), 90000) == (None, False)


def test_past_day_and_no_double_count(store):
    start = NOW.timestamp()
    uid = store.save(VALUES, "matter", "one", None, Reading(300, 1), start)
    store.record({uid: Reading(300, 1.01)}, start + 60)
    later = NOW + timedelta(days=1)
    assert store.report(later, "day")["devices"][0]["value"] is None
    report = store.report(later, "day", NOW.date())
    assert report["devices"][0]["value"] == pytest.approx(0.01)
    assert report["other"] + 0.01 == pytest.approx(report["house"])
    assert report["house"] == pytest.approx(2840 / 4000)
    assert store.report(later, "month", NOW.date())["devices"][0]["value"] == pytest.approx(0.01)


def test_ha_one_outlet_two_sensors():
    power, energy = [
        {
            "entity_id": "sensor.kitchen_" + suffix,
            "state": value,
            "last_updated": NOW.isoformat(),
            "attributes": {"unit_of_measurement": unit, "state_class": "total_increasing"},
        }
        for suffix, value, unit in (("power", "0.5", "kW"), ("energy", "780", "Wh"))
    ]
    paired = sockets.ha_readings([power, energy], NOW)
    assert len(paired) == 1
    assert list(paired.values())[0][1] == Reading(500, 0.78)
    assert paired.keys() == sockets.ha_readings([energy], NOW).keys()


def test_credential_failure_does_not_trigger_rediscovery(store, monkeypatch, caplog):
    plugs = Plugs(SimpleNamespace(store=SimpleNamespace(db_path=store.path)), lambda _: False)
    uid = store.save(VALUES, "homewizard", "one", "fake", Reading(330), NOW.timestamp())
    addresses = plugs.adapters["homewizard"].addresses
    addresses["one"] = "10.0.0.1"

    def bad_token(_):
        raise ValueError("private-error")

    monkeypatch.setattr(plugs.store, "credential", bad_token)
    for _ in range(2):
        asyncio.run(plugs.sample())
    assert uid in plugs.credential_failures and "one" in addresses
    assert "private-error" not in caplog.text
    assert caplog.text.count("credentials could not be read") == 1


def test_one_frozen_hub_measurement_never_becomes_ten_minutes_of_energy(store):
    row = dict(entity_id="sensor.test_power", state="1200", last_updated=NOW.isoformat(),
               attributes={"unit_of_measurement": "W"})
    key = "pair:sensor.test"
    uid = store.save(VALUES, "ha", key, None, Reading(1200, at=NOW), NOW.timestamp())
    for minute in range(1, 11):
        now = NOW + timedelta(minutes=minute)
        found = sockets.ha_readings([row], now)
        store.record({uid: found[key][1]}, now.timestamp())
    [device] = store.report(now, "day")["devices"]
    assert device["value"] is None and device["offline"]


def _pair(watts, kwh, at):
    """A plug behind a hub: only a changed value gets a new time."""
    return [dict(entity_id="sensor.hall_" + kind, state=str(value), last_updated=at.isoformat(),
                 attributes={"unit_of_measurement": unit, "state_class": "total_increasing"})
            for kind, value, unit in (("power", watts, "W"), ("energy", kwh, "kWh"))]


def test_a_plug_that_is_off_stays_online_and_counts_from_its_start(store):
    """Smart plugs behind a hub say nothing for hours while the appliance is off."""
    key, quiet = "pair:sensor.hall", NOW - timedelta(hours=8)
    first = sockets.ha_readings(_pair(0, 0.924, quiet), NOW)[key][1]
    assert (first.watts, first.kwh) == (0, 0.924)
    assert first.at == quiet  # the device roles still see an old value
    assert first.old_since(NOW.timestamp()) is None
    uid = store.save(VALUES, "ha", key, None, first, NOW.timestamp())
    for minute in range(1, 11):
        now = NOW + timedelta(minutes=minute)
        store.record({uid: sockets.ha_readings(_pair(0, 0.924, quiet), now)[key][1]},
                     now.timestamp())
    [device] = store.report(now, "day")["devices"]
    assert not device["offline"] and device["value"] == 0
    later = now + timedelta(minutes=1)
    store.record({uid: sockets.ha_readings(_pair(1200, 0.934, later), later)[key][1]},
                 later.timestamp())
    with store.connection() as db:
        assert [r[0] for r in db.execute(
            "SELECT energy FROM plug_intervals WHERE energy>0")] == pytest.approx([0.01])


def test_a_steady_load_is_shown_for_a_while_but_never_counted_from_an_old_value(store):
    key = "pair:sensor.hall"
    uid = store.save(VALUES, "ha", key, None, Reading(60, 1, at=NOW, counter_at=NOW),
                     NOW.timestamp())
    for minutes, offline in ((5, False), (9, False), (20, True)):
        now = NOW + timedelta(minutes=minutes)
        store.record({uid: sockets.ha_readings(_pair(60, 1, NOW), now)[key][1]}, now.timestamp())
        [device] = store.report(now, "day")["devices"]
        assert device["offline"] is offline and not device["value"]


def test_use_before_the_link_is_not_counted(store):
    """The counter was quiet for hours, then the appliance starts and the plug is linked."""
    key, quiet = "pair:sensor.hall", NOW - timedelta(hours=8)
    power, energy = _pair(60, 1, NOW)[0], _pair(60, 1, quiet)[1]
    uid = store.save(VALUES, "ha", key, None, sockets.ha_readings([power, energy], NOW)[key][1],
                     NOW.timestamp())
    later = NOW + timedelta(minutes=5)
    store.record({uid: sockets.ha_readings(_pair(60, 1.005, later), later)[key][1]},
                 later.timestamp())
    with store.connection() as db:
        assert db.execute("SELECT min(slot) FROM plug_intervals").fetchone()[0] >= (
            NOW.timestamp() - 900)


def test_a_change_during_a_slow_poll_is_not_lost(store):
    def power(watts, at):
        return sockets.ha_readings(_pair(watts, 1, at)[:1], asked)["pair:sensor.hall"][1]

    asked = NOW
    uid = store.save(VALUES, "ha", "pair:sensor.hall", None, power(0, NOW), NOW.timestamp())
    asked = NOW + timedelta(seconds=60)
    store.record({uid: power(0, NOW)}, asked.timestamp() + 8)  # other brands answered slowly
    changed = asked + timedelta(seconds=4)
    asked += timedelta(seconds=60)
    store.record({uid: power(500, changed)}, asked.timestamp())
    assert store.report(asked, "now")["devices"][0]["value"] == 500


def test_paired_hub_counters_keep_their_own_time(store):
    later = NOW + timedelta(seconds=60)
    uid = store.save(VALUES, "ha", "pair:sensor.test", None,
                     Reading(500, 3, at=NOW, counter_at=NOW), NOW.timestamp())
    store.record({uid: Reading(500, 3.01, at=NOW, counter_at=later)}, later.timestamp())
    with store.connection() as db:
        row = db.execute("SELECT ts,counter_ts FROM smart_plugs").fetchone()
        assert tuple(row) == (NOW.timestamp(), later.timestamp())
    assert store.report(later, "day")["devices"][0]["value"] == pytest.approx(0.01)


@pytest.mark.parametrize("period", ["day", "month", "year"])
def test_historical_appliance_purpose_survives_reuse_and_can_be_erased(store, period):
    ts = NOW.timestamp()
    uid = store.save(VALUES, "ha", "one", None, Reading(500, 2), ts)
    store.record({uid: Reading(500, 2.01)}, ts + 60)
    store.details(uid, purpose="solar")
    store.change(uid, ("Panel", "other", "", ""))
    later = NOW + timedelta(days=1)
    [old] = store.report(later, period, NOW.date())["devices"]
    assert old["archived"] and old["name"] == VALUES[0]
    assert old["value"] == pytest.approx(0.01)
    store.change(uid, None)
    assert not store.report(later, period, NOW.date())["devices"]
