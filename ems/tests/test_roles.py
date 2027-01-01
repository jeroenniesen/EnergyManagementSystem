"""Device roles: an exact shadow first, and only leading after a proven week."""

import asyncio
import random
import threading
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ems import roles
from ems.consumers.plug_model import Details, Reading
from ems.roles import CONFIG_KEY, EVIDENCE_KEY, Config, Evidence, Roles, State
from ems.sources.indevolt import BatteryUnavailable, TowerReading, aggregate_soc
from ems.sources.live import LiveSource
from ems.web.routes import roles as routes

NOW = datetime(2027, 1, 1, 12, tzinfo=UTC)
P1 = {"active_power_w": -420, "total_gas_m3": 812.5, "active_current_l1_a": -1.5,
      "total_power_import_kwh": 5000.5, "total_power_export_kwh": 3000.25}
SOLAR = {"active_power_w": -1800.5, "total_power_export_kwh": 9100.0,
         "total_power_import_kwh": 2.0}
CAR = {"active_power_w": 0, "total_power_import_kwh": 700.0}


class Meter:
    def __init__(self, payload):
        self.payload = payload

    def read(self):
        if self.payload is None:
            raise OSError("offline")
        return self.payload


class Cluster:
    def __init__(self, *towers):
        self.towers = list(towers)

    def read_cluster(self):
        online = [t for t in self.towers if t.online and t.soc_pct is not None]
        if not online:
            raise BatteryUnavailable("offline")
        return sum(t.power_w for t in online), aggregate_soc(online), self.towers


def tower(soc=60.0, power=-900.0, capacity=5.4, online=True):
    return TowerReading("192.168.1.20", soc, power, capacity, "master", online)


class House:
    def __init__(self, tmp_path, **config):
        self.now = NOW
        self.state = State(str(tmp_path / "ems.sqlite"))
        if config:
            self.state.put(CONFIG_KEY, Config(**config).dump())
        self.source = LiveSource(p1=Meter(P1), solar=Meter(SOLAR), car=Meter(CAR),
                                 battery=Cluster(tower(), tower(40.0, 300.0)))
        self.start()

    def start(self):
        self.roles = Roles(self.state, {"grid", "solar", "ev", "battery"}, lambda: self.now)
        self.source.roles = self.roles

    def read(self, minutes=5):
        self.now += timedelta(minutes=minutes)
        return self.source.read_sample()


@pytest.fixture()
def house(tmp_path):
    return House(tmp_path)


def test_shadow_agrees_and_changes_nothing(house):
    with_roles = house.read()
    house.source.roles = None
    assert with_roles == house.source.read_sample()
    assert house.roles.evidence.samples == 1 and not house.roles.evidence.different


def test_both_routes_agree_on_every_kind_of_answer(house):
    rng = random.Random(7)
    power = [0, -0.5, 3, 11000.25, -2400, None, "12.5", "x"]
    for _ in range(400):
        for meter in (house.source.p1, house.source.solar, house.source.car):
            payload = {k: rng.choice([1.5, 20, None]) for k in P1 if k != "active_power_w"}
            payload |= {f"active_current_l{i}_a": rng.choice([1, -2.5, 4000, None])
                        for i in (1, 2, 3)}
            meter.payload = rng.choice([None, payload | {"active_power_w": rng.choice(power)}])
        house.source.battery.towers = [
            tower(rng.choice([None, 12.3, 99]), rng.choice([0, -800, 640.5]),
                  rng.choice([None, 5.4, 2.7]), rng.choice([True, True, False]))
            for _ in range(rng.choice([1, 2, 3]))]
        house.read()
        assert house.roles.evidence.different == []


def test_a_difference_restarts_the_proof_and_keeps_the_current_route(house, monkeypatch):
    house.read()
    honest = roles.battery
    monkeypatch.setattr(roles, "battery", lambda t: honest(t) | {"soc": 51.0})
    sample, fresh = house.read()
    assert sample.soc_pct == 50 and "soc" in fresh
    proof = house.roles.evidence
    assert (proof.samples, proof.since, proof.different) == (0, "", ["soc"])
    assert house.state.get(EVIDENCE_KEY)["different"] == ["soc"]


def test_a_crash_in_the_roles_never_reaches_the_meters(house, monkeypatch):
    def fail(*_):
        raise RuntimeError

    monkeypatch.setattr(roles, "resolve", fail)
    assert house.read()[0].grid_power_w == -420
    assert house.roles.evidence.different == ["error"]
    monkeypatch.undo()
    monkeypatch.setattr(house.roles.state, "put", fail)
    assert "grid" in house.read()[1]


def week(house, *, outage=True, restart=True):
    for hour in range(24 * 7 + 2):
        if outage and hour == 30:
            house.source.solar.payload = None
        if hour == 31:
            house.source.solar.payload = SOLAR
        if restart and hour == 60:
            house.start()
        house.read(60)


def test_proof_needs_seven_days_an_outage_and_a_restart(tmp_path):
    for index, (outage, restart) in enumerate(((False, True), (True, False), (True, True))):
        folder = tmp_path / str(index)
        folder.mkdir()
        house = House(folder)
        week(house, outage=outage, restart=restart)
        assert house.roles.evidence.passed(house.now) is (outage and restart)
    early = Evidence(since=NOW.isoformat(), hours=500, outages=1, restarts=1)
    assert not early.passed(NOW + timedelta(days=6, hours=23))


def test_a_pc_that_was_off_proves_nothing(house):
    house.read()
    house.start()
    house.now += timedelta(days=8)
    house.read()
    assert not house.roles.evidence.checks(house.now)["hours"]


def test_another_set_of_meters_needs_its_own_proof(house):
    house.read()
    fewer = Roles(house.state, {"grid", "battery"}, lambda: house.now)
    assert fewer.evidence.since == ""


def test_overlapping_reads_do_not_look_like_a_difference(house):
    values = iter(range(100000))

    class Moving:
        def read(self):
            return {"active_power_w": next(values)}

    house.source.p1 = Moving()
    threads = [threading.Thread(target=lambda: [house.read(0) for _ in range(40)])
               for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert house.roles.evidence.different == []


def test_leading_with_the_same_meters_gives_the_same_numbers(tmp_path):
    house = House(tmp_path, leading=True)
    leading = house.read()
    house.source.roles = None
    assert leading == house.source.read_sample()


def test_solar_from_a_meter_and_a_plug_adds_up_or_is_unknown(tmp_path):
    house = House(tmp_path, leading=True, solar=("meter", "plug:a"))
    watts = {"a": 310.0}
    house.roles.plugs = lambda: watts
    sample, fresh = house.read()
    assert sample.solar_power_w == 2110.5 and "solar" in fresh
    # The register of one meter is not the whole answer.
    assert [c.meter for c in sample.meter_counters] == ["p1", "car"]
    watts.clear()
    sample, fresh = house.read()
    assert "solar" not in fresh and {"grid", "soc"} <= fresh
    assert sample.solar_power_w == 2110.5  # repeated for the load, never a lower total
    assert house.roles.evidence.different == []


def test_leading_trusts_neither_route_when_they_disagree(tmp_path, monkeypatch):
    house = House(tmp_path, leading=True)
    honest = roles.battery
    monkeypatch.setattr(roles, "battery", lambda t: honest(t) | {"soc": 99.0})
    assert "soc" not in house.read()[1]  # missing charge level means AUTO


def test_leading_failure_or_unreadable_choice_means_no_signal(tmp_path, monkeypatch):
    house = House(tmp_path, leading=True)
    monkeypatch.setattr(house.roles, "_lead", lambda *_: 1 / 0)
    assert house.read()[1] == set()
    house.state.put(CONFIG_KEY, {"leading": "yes"})
    house.start()
    assert house.roles.broken and house.read()[1] == set()


def test_every_source_is_checked():
    for bad in (["meter", "meter"], ["plug:"], ["http://x"], "meter", [1], ["plug:" + "x" * 80]):
        with pytest.raises(ValueError):
            roles.sources(bad)


# --- choosing ------------------------------------------------------------------------------------


@pytest.fixture()
def api(house):
    calls, log = [], []

    async def watch_only():
        calls.append(1)

    class Audit:
        async def append(self, *row):
            log.append(row)

    plugs = SimpleNamespace(
        admin=lambda r: r.headers.get("who") == "admin", enabled=True, lock=asyncio.Lock(),
        store=SimpleNamespace(targets=lambda: [
            dict(id="a", name="Balkon", purpose="solar", hardware="", blocked=False, power=True),
            dict(id="b", name="Was", purpose="appliance", hardware="", blocked=False, power=True),
            dict(id="c", name="Teller", purpose="car", hardware="", blocked=False, power=False)]))
    ctx = SimpleNamespace(source=house.source, audit_store=Audit(), settings_cache={})
    app = FastAPI()
    app.include_router(routes.build_router(ctx, plugs, watch_only))
    with TestClient(app, headers={"who": "admin"}) as client:
        yield SimpleNamespace(client=client, house=house, calls=calls, log=log)


def choose(api, leading=True, **kw):
    return api.client.post("/api/settings/roles", json={"leading": leading, **kw})


def proven(api, monkeypatch):
    monkeypatch.setattr(Evidence, "passed", lambda *_: True)


def test_roles_cannot_lead_before_the_proof(api):
    assert choose(api).json()["detail"] == "not_proven"
    assert choose(api, leading=False, solar=["plug:a"]).status_code == 422
    assert api.house.state.get(CONFIG_KEY) is None


def test_choosing_is_for_an_administrator(api, monkeypatch):
    proven(api, monkeypatch)
    api.client.headers["who"] = "guest"
    assert choose(api).status_code == 403
    assert api.client.get("/api/roles").json()["editable"] is False


def test_same_devices_lead_without_watch_only_and_another_device_does_not(api, monkeypatch):
    proven(api, monkeypatch)
    assert choose(api).json() == {"restart_required": True, "watch_only": False}
    assert api.calls == []
    assert api.client.get("/api/roles").json()["pending"] is True
    assert api.house.roles.pending is True
    assert choose(api, solar=["plug:b"]).status_code == 422  # an appliance is not solar
    assert choose(api, solar=["plug:a"]).json()["detail"] == "confirm_required"
    assert choose(api, solar=["plug:a"], confirm=True).json()["watch_only"] is True
    assert api.calls == [1]
    # Back to the old device is a change as well, also before a restart.
    assert choose(api, leading=False).json()["detail"] == "confirm_required"
    assert len(api.log) == 2


def test_running_process_keeps_its_route_until_a_restart(api, monkeypatch):
    proven(api, monkeypatch)
    choose(api, solar=["plug:a"], confirm=True)
    assert api.house.read()[0].solar_power_w == 1800.5
    api.house.start()
    assert "solar" not in api.house.read()[1]


def test_new_address_of_the_same_meter_is_not_a_new_meter(tmp_path):
    house = House(tmp_path, leading=True)
    house.state.put(routes.SERIALS_KEY, {"meters.solar_ip": "abc"})
    old = {"meters.solar_ip": "192.168.1.2", "battery.indevolt_ip": "192.168.1.3"}

    def replaced(clean, serial="abc", instance=house.roles):
        return asyncio.run(routes.replaced(instance, old, clean, lambda ip: serial))

    assert replaced({"meters.solar_ip": "192.168.1.9"}) is False
    assert replaced({"meters.solar_ip": "192.168.1.9"}, "other") is True
    assert replaced({"meters.solar_ip": ""}) is True
    assert replaced({"meters.solar_ip": "192.168.1.2"}, "other") is False
    assert replaced({"battery.indevolt_ip": "192.168.1.9"}) is True
    # Chosen but not restarted yet counts as well.
    assert replaced({"meters.solar_ip": ""}, instance=Roles(house.state, {"grid"})) is True
    house.state.put(CONFIG_KEY, Config().dump())
    shadow = Roles(house.state, {"grid"})
    assert replaced({"battery.indevolt_ip": "192.168.1.9"}, instance=shadow) is False


def test_identity_is_kept_for_a_meter_that_was_offline_and_after_a_replacement(tmp_path):
    house = House(tmp_path, leading=True)
    house.state.put(routes.SERIALS_KEY, {"meters.p1_ip": "p"})
    ips = {"meters.p1_ip": "192.168.1.1", "meters.solar_ip": "192.168.1.2"}

    def keep(**kw):
        asyncio.run(routes.remember(house.roles, ips, ask=lambda ip: "new" + ip[-1], **kw))
        return house.state.get(routes.SERIALS_KEY)

    assert keep(only_missing=True) == {"meters.p1_ip": "p", "meters.solar_ip": "new2"}
    assert keep() == {"meters.p1_ip": "new1", "meters.solar_ip": "new2"}


def test_proof_belongs_to_the_devices_that_were_read(api, monkeypatch):
    proven(api, monkeypatch)
    settings = {"meters.p1_ip": "192.168.1.1", "battery.indevolt_ip": "192.168.1.3"}
    api.house.roles.identity = routes.settings_fingerprint(settings)
    assert choose(api).json()["detail"] == "restart_first"
    first = Roles(api.house.state, {"grid"}, identity="one")
    first.evidence.since = NOW.isoformat()
    api.house.state.put(EVIDENCE_KEY, vars(first.evidence))
    assert Roles(api.house.state, {"grid"}, identity="one").evidence.since
    assert not Roles(api.house.state, {"grid"}, identity="two").evidence.since


def test_source_and_settings_give_the_same_identity(tmp_path):
    from ems.sources.indevolt import IndevoltClusterReader, IndevoltReadClient
    from ems.sources.live import HomeWizardMeter

    settings = {"meters.p1_ip": " 192.168.1.1", "meters.solar_ip": "192.168.1.2",
                "battery.indevolt_ip": "192.168.1.3", "battery.indevolt_ips_extra": "192.168.1.4"}
    source = LiveSource(
        p1=HomeWizardMeter("192.168.1.1"), solar=HomeWizardMeter("192.168.1.2"),
        battery=IndevoltClusterReader(
            [IndevoltReadClient("192.168.1.3"), IndevoltReadClient("192.168.1.4")]))
    roles.attach(source, str(tmp_path / "x.sqlite"))
    assert source.roles.identity == routes.settings_fingerprint(settings)


def test_only_recent_solar_and_car_plugs_count():
    plugs = SimpleNamespace(
        unchecked=set(),
        purposes={"a": ("solar", "shelly"), "b": ("car", "matter"), "c": ("appliance", "ha"),
                  "d": ("solar", "matter"), "e": ("car", "ha")},
        latest={"a": (Reading(0, 1, Details(values={"feed_in": 310.0}, directional=True)), NOW),
                "b": (Reading(2000, 1), NOW), "c": (Reading(50, 1), NOW),
                "d": (Reading(100, 1), NOW - timedelta(seconds=151)),
                "e": (Reading(900, 1, at=NOW - timedelta(seconds=300)), NOW)})
    assert routes.plug_watts(plugs, NOW) == {"a": 310, "b": 2000}


def test_changing_a_leading_device_returns_to_watch_only(tmp_path):
    from ems.control import go_live
    from ems.storage.history import HistoryStore
    from ems.storage.settings import SettingsStore
    from ems.web.api import create_app

    house = House(tmp_path, leading=True)
    db = house.state.db_path
    settings = SettingsStore(db)
    app = create_app(house.source, dry_run=False, config_dry_run=False, dev_mode="live",
                     store=HistoryStore(db), settings_store=settings,
                     override_store=SettingsStore(db, table="runtime_state"))
    with TestClient(app) as client:
        client.portal.call(settings.set_many, {go_live.WATCH_ONLY_KEY: False})
        house.state.put(go_live.GO_LIVE_STAMP_KEY, NOW.isoformat())
        body = client.post("/api/settings", json={"battery.indevolt_ip": "192.168.1.99"}).json()
        assert body["values"][go_live.WATCH_ONLY_KEY] is True and body["restart_required"]
        assert house.state.get(go_live.GO_LIVE_STAMP_KEY) is None
        assert client.get("/api/diagnostics").json()["device_roles"]["leading"] is True
        assert client.get("/api/roles").json()["available"] is True


def test_a_role_choice_offers_a_restart(tmp_path):
    from ems.sources.mock import MockSource
    from ems.storage.auth import AuthStore
    from ems.storage.settings import SettingsStore
    from ems.tests.test_system_restart import _login, _seed_user
    from ems.web.api import create_app

    db = str(tmp_path / "auth.sqlite")
    _seed_user(db, "admin", "pw12345678", "admin")
    source = MockSource()
    route = source.roles = Roles(State(db), {"grid"})
    app = create_app(source, dry_run=True, dev_mode="mock", settings_store=SettingsStore(db),
                     auth_store=AuthStore(db))
    with TestClient(app) as client:
        headers = _login(client, "admin", "pw12345678")

        def pending():
            return client.get("/api/auth/me", headers=headers).json()["restart_pending"]

        assert pending() is False
        route.pending = True
        assert pending() is True


def test_proof_needs_real_measurements_and_recovery(house):
    house.read(60)
    house.source.solar.payload = None
    for hour in range(168):
        if hour == 80:
            house.start()
        house.read(60)
    assert house.roles.evidence.hours == 1
    assert not house.roles.evidence.passed(house.now)
    house.source.solar.payload = SOLAR
    house.read(60)
    assert house.roles.evidence.outages == 1
    assert house.roles.evidence.hours == 2


def test_pre_coverage_proof_cannot_release_roles(house):
    house.state.put(EVIDENCE_KEY, dict(devices="battery,ev,grid,solar,", hours=200,
                                       since=(NOW - timedelta(days=8)).isoformat(),
                                       outages=1, restarts=1))
    house.start()
    assert not house.roles.evidence.passed(NOW)


@pytest.mark.anyio
async def test_missing_role_does_not_repeat_power_in_history(tmp_path):
    from unittest.mock import AsyncMock, Mock

    from ems.sense import Recorder

    h = House(tmp_path, leading=True, ev=("plug:a",))
    watts = {"a": 1200}
    h.roles.plugs = lambda: watts
    store = AsyncMock()
    rec = Recorder(h.source, store, Mock())
    await rec.sense_once(h.now)
    watts.clear()
    for _ in range(12):
        h.now += timedelta(minutes=5)
        await rec.sense_once(h.now)
    assert "ev" not in rec.latest[2]
    assert "missing_role" in rec.last_reconstruction_flags
    assert store.record.await_count == 1
    assert store.record_meter_counters.await_count == 13
    watts["a"] = 0
    await rec.sense_once(h.now + timedelta(minutes=5))
    assert store.record.await_count == 2
    assert store.record.call_args.args[1].ev_power_w == 0


def test_energy_counter_alone_cannot_answer_a_power_role(api, monkeypatch):
    proven(api, monkeypatch)
    options = api.client.get("/api/roles").json()["options"]["ev"]
    assert options[-1]["issue"] == "power_required"
    response = choose(api, ev=["plug:c"], confirm=True)
    assert response.status_code == 422 and response.json()["detail"] == "power_required"
    assert not api.calls


def test_show_current_and_next_source_until_restart(api, monkeypatch):
    from ems.web.routes.devices import source_changes

    proven(api, monkeypatch)
    choose(api, solar=["plug:a"], confirm=True)
    state = api.client.get("/api/roles").json()
    assert state["solar"] == ["meter"] and state["chosen"]["solar"] == ["plug:a"]
    plugs = SimpleNamespace(enabled=True, store=SimpleNamespace(
        targets=lambda: [dict(id="a", name="Balkon")]))
    [change] = asyncio.run(source_changes(api.house.source, plugs))
    assert change["active"][0]["en"] == "The configured meter"
    assert change["saved"][0]["nl"] == "Balkon"
    api.house.start()
    assert asyncio.run(source_changes(api.house.source, plugs)) == []


def test_restored_sources_are_inactive_until_proven_and_confirmed(api, monkeypatch):
    restored = Config(leading=False, solar=("plug:a",))
    api.house.state.put(CONFIG_KEY, restored.dump())
    api.house.start()
    state = api.client.get("/api/roles").json()
    assert state["solar"] == ["meter"] and state["chosen"] == restored.dump()
    assert not state["pending"]
    assert choose(api, solar=["plug:a"], confirm=True).json()["detail"] == "not_proven"
    proven(api, monkeypatch)
    assert choose(api, solar=["plug:a"]).json()["detail"] == "confirm_required"
    assert choose(api, solar=["plug:a"], confirm=True).json()["watch_only"]


def test_damaged_preferences_do_not_prevent_backup(house):
    import sqlite3

    with sqlite3.connect(house.state.db_path) as db:
        house.state.put(CONFIG_KEY, ["invalid"])
        roles.reset_after_restore(db)
    assert house.state.get(CONFIG_KEY) == Config().dump()
