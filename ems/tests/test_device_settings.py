"""Names, messages and extra meters per device: what the resident chooses, and nothing more."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ems import devices
from ems.consumers.cycle import Cycle
from ems.consumers.plug_model import Reading
from ems.detectors import (
    DeviceUnreachableState,
    device_unreachable,
    open_incidents_from_notifications,
)
from ems.freshness import FreshnessTracker
from ems.house_devices import HOUSE, KEY, HouseDevices
from ems.sources import submeter
from ems.storage import push_devices
from ems.storage.settings import SettingsStore
from ems.web.routes.device_settings import build_router
from ems.web.routes.devices import _personal

NOW = datetime(2027, 1, 2, 12, tzinfo=UTC)
PUMP, SPARE = "device:homewizard:pump", "device:homewizard:spare"


def layout(*extra, name="Warmtepomp"):
    return {"nodes": [
        {"id": "grid", "kind": "grid", "source": "grid"},
        {"id": "solar", "kind": "solar", "parent": "grid", "source": "solar"},
        {"id": "m1", "kind": "meter", "parent": "grid", "name": name, "source": PUMP},
        *extra]}


def record(**kw):
    return {"revision": 4, "active": layout(), "draft": None,
            "meters": {PUMP: {"ip": "192.168.1.30", "name": "Warmtepomp"}}} | kw


class Home:
    kind = "tv"

    def __init__(self, tmp_path, house=None, may=True):
        self.storage = SettingsStore(str(tmp_path / "s.sqlite"))
        self.settings = {"meters.p1_ip": "192.168.1.10", "connection.use_live_devices": True}
        self.layouts, self.may = [], may
        asyncio.run(self.storage.init())
        if house:
            asyncio.run(self.storage.set_many({HOUSE: house}))
        self.devices = HouseDevices(self.storage, self.settings, read=self.read)
        plugs = SimpleNamespace(names={"a": "Was", "b": "Tv"}, kinds={"a": "washer", "b": "tv"},
                                store=SimpleNamespace(targets=lambda: [
                                    {"id": "b", "kind": self.kind, "purpose": "appliance"}]),
                                latest={})
        self.plugs = plugs
        app = FastAPI()
        app.state.installation_live = True
        app.include_router(build_router(self.devices, plugs, None, lambda: NOW,
                                        lambda _: self.may, self.layouts.append,
                                        lambda _: self.may))
        self.client = TestClient(app)

    @staticmethod
    def read(ip):
        return PUMP, "HWE-KWH1", {"active_power_w": 320, "total_power_import_kwh": 880.3}

    def post(self, uid, action, **kw):
        return self.client.post("/api/settings/devices", json={"id": uid, "action": action, **kw})

    def saved(self, key):
        return asyncio.run(self.storage.all()).get(key)


def test_a_name_goes_to_the_drawing_and_the_list(tmp_path):
    home = Home(tmp_path, record(draft=layout(name="Oud")))
    assert home.post("solar", "label", name="Dak achter", room="Zolder").status_code == 200
    assert home.post("meter-m1", "label", name="Pomp").status_code == 200
    saved = home.saved(HOUSE)
    for version in ("active", "draft"):
        nodes = {n["id"]: n for n in saved[version]["nodes"]}
        assert (nodes["solar"]["name"], nodes["solar"]["location"]) == ("Dak achter", "Zolder")
        assert nodes["m1"]["name"] == "Pomp"
    assert saved["meters"][PUMP]["name"] == "Pomp"
    assert saved["revision"] == 6  # an open drawing has to load again
    assert home.layouts[-1].nodes[1].name == "Dak achter"
    assert home.devices.label("solar") == ("Dak achter", "Zolder")


def test_a_name_without_a_layout_is_kept_and_a_brand_is_no_name(tmp_path):
    home = Home(tmp_path)
    assert home.post("charger", "label", name="Oprit").status_code == 200
    assert home.saved(HOUSE) is None
    assert home.devices.label("charger", "Peblar") == ("Oprit", "")
    home.devices.house = {"active": {"nodes": [
        {"id": "car", "kind": "charger", "source": "ev", "name": "Peblar"}]}}
    assert home.devices.label("charger", "Peblar")[0] == "Oprit"


def test_only_an_administrator_and_only_what_fits(tmp_path):
    home = Home(tmp_path, record(), may=False)
    assert home.post("solar", "label", name="X").status_code == 403
    home.may = True
    assert home.post("meter-zz", "alert", on=True).status_code == 404
    assert home.post("plug-weg", "alert", on=True).status_code == 404
    assert home.post("plug-b", "alert", alert="done", on=True).status_code == 422
    assert home.post("plug-a", "label", name="X").status_code == 422
    assert home.post("solar", "label", name="").status_code == 422
    assert home.post("solar", "remove").status_code == 422
    assert home.saved(KEY) is None


def test_messages_stay_as_they_were_until_somebody_chooses(tmp_path):
    home = Home(tmp_path, record())
    asyncio.run(home.devices.refresh())
    told = {uid: home.devices.tells(uid) for uid in ("battery", "grid", "solar", "plug-a")}
    assert told == {"battery": True, "grid": True, "solar": False, "plug-a": False}
    assert not home.devices.tells("plug-a", "done")
    for uid, on in (("battery", False), ("plug-a", True), ("meter-m1", True)):
        assert home.post(uid, "alert", on=on).status_code == 200
    assert home.post("plug-a", "alert", alert="done", on=True).status_code == 200
    assert not home.devices.tells("battery") and home.devices.tells("plug-a", "done")
    watched = home.devices.watched(FreshnessTracker(), None, home.plugs)
    assert [(w[0], w[1]) for w in watched] == [("meter-m1", "Warmtepomp"), ("plug-a", "Was")]


def test_an_extra_meter_is_in_the_list_without_its_address(tmp_path):
    home = Home(tmp_path, record(active=None, draft=layout()))
    asyncio.run(home.devices.poll())
    found = [devices.device("grid", "grid", devices.words("Slimme meter", "x"), "HomeWizard", []),
             devices.device("car", "car", devices.words("Auto", "Car"), "", [])]
    _personal(home.devices, found, datetime.now(UTC))
    assert [d["id"] for d in found] == ["grid", "meter-m1", "car"]
    meter = found[1]
    values = {e["key"]: e["value"] for e in meter["entities"]}
    assert (values["power"], values["energy_total"], meter["state"]) == (320, 880.3, "fresh")
    assert meter["alerts"] == {"offline": False} and "alerts" not in found[2]
    assert "192.168" not in str(found) and PUMP not in str(found)


def test_another_meter_on_the_address_is_not_this_device(tmp_path):
    home = Home(tmp_path, record())
    home.devices._read = lambda ip: (SPARE, "HWE-KWH1", {"active_power_w": 5})
    asyncio.run(home.devices.poll())
    assert home.devices.latest == {}


def test_remove_keeps_what_hung_under_the_meter(tmp_path):
    below = {"id": "b", "kind": "load", "parent": "m1", "name": "Boiler"}
    home = Home(tmp_path, record(active=layout(below), draft=layout(below)))
    assert home.post("meter-m1", "remove").status_code == 200
    saved = home.saved(HOUSE)
    assert saved["meters"] == {}
    for version in ("active", "draft"):
        assert [(n["id"], n.get("parent")) for n in saved[version]["nodes"]][-1] == ("b", "grid")
    assert home.devices.meters() == []


def test_a_meter_the_charger_depends_on_stays(tmp_path):
    car = {"id": "car", "kind": "charger", "parent": "m1", "source": "ev", "balancing": True,
           "scope": "m1"}
    home = Home(tmp_path, record(active=layout(car)))
    answer = home.post("meter-m1", "remove")
    assert (answer.status_code, answer.json()["detail"]) == (409, "in_use")


def test_replace_keeps_name_place_and_choices(tmp_path, monkeypatch):
    home = Home(tmp_path, record())
    monkeypatch.setattr(submeter, "read", lambda ip: (SPARE, "HWE-KWH1", {}))
    assert home.post("meter-m1", "alert", on=True).status_code == 200
    assert home.post("meter-m1", "replace", ip="192.168.1.10").json()["detail"] == "already_used"
    assert home.post("meter-m1", "replace", ip="192.168.1.31").status_code == 200
    meter = home.devices.meters()[0]
    assert (meter["source"], meter["ip"], meter["name"]) == (SPARE, "192.168.1.31", "Warmtepomp")
    assert home.devices.tells("meter-m1")
    monkeypatch.setattr(submeter, "read", lambda ip: (_ for _ in ()).throw(ValueError()))
    assert home.post("meter-m1", "replace", ip="192.168.1.32").json()["detail"] == (
        "meter_unavailable")


def test_a_limit_for_the_charger_is_never_lifted_unnoticed(tmp_path):
    car = {"id": "car", "kind": "charger", "parent": "m1", "source": "ev"}
    house = layout(car)
    house["nodes"][2]["limits"] = {"L1": 3680}
    assert Home(tmp_path, record(active=house)).post("meter-m1", "remove").status_code == 409


def test_a_meter_without_a_source_in_the_draft_can_go(tmp_path):
    draft = layout()
    draft["nodes"][2]["source"] = ""
    home = Home(tmp_path, record(draft=draft))
    assert home.post("meter-m1", "remove").status_code == 200
    assert len(home.saved(HOUSE)["draft"]["nodes"]) == 2


def test_a_meter_only_an_old_layout_knows_can_be_used_again(tmp_path, monkeypatch):
    house = record()
    house["meters"][SPARE] = {"ip": "192.168.1.31", "name": "Oud"}
    home = Home(tmp_path, house)
    monkeypatch.setattr(submeter, "read", lambda ip: (SPARE, "HWE-KWH1", {}))
    assert home.post("meter-m1", "replace", ip="192.168.1.31").status_code == 200


def test_an_old_outage_is_forgotten_after_a_new_choice(tmp_path):
    home = Home(tmp_path)
    assert home.post("battery", "alert", on=True).status_code == 200
    assert home.devices.forgets("battery", NOW - timedelta(days=1))
    assert not home.devices.forgets("battery", NOW + timedelta(days=1))
    assert not home.devices.forgets("grid", NOW)


def test_a_hub_that_repeats_an_old_value_does_not_hide_an_outage(tmp_path):
    home = Home(tmp_path)
    assert home.post("plug-a", "alert", on=True).status_code == 200
    home.plugs.latest = {"a": (Reading(watts=85, kwh=None, at=NOW), NOW + timedelta(hours=1))}
    assert home.devices.watched(None, None, home.plugs) == [("plug-a", "Was", NOW)]


def test_two_appliances_in_one_night_are_one_push(tmp_path):
    db = str(tmp_path / "p.sqlite")
    for title in ("Was is klaar", "Droger is klaar"):
        push_devices.defer(db, "t", "appliance_done", title, "Klaar om 23:10.")
    held = push_devices.deferred(db)
    assert [(h["title"], h["body"]) for h in held] == [
        ("Droger is klaar", "Klaar om 23:10. Was is klaar.")]


def run(kind, readings, step=1):
    cycle, done = Cycle(), []
    for i, watts in enumerate(readings):
        if cycle.observe(kind, watts, NOW + timedelta(minutes=i * step)):
            done.append(i * step)
    return done


@pytest.mark.parametrize("kind,readings,expected", [
    ("washer", [2] * 3 + [2000] * 20 + [60] * 40 + [3] * 30, [68]),  # once, five minutes quiet
    ("washer", [2000] * 20 + [3] * 3 + [300] * 20 + [3] * 10, [48]),  # a pause is not the end
    ("dishwasher", [2000] * 30 + [3] * 15 + [1800] * 20 + [3] * 30, [85]),
    ("washer", [60] * 4 + [3] * 20, []),  # too short to be a wash
    ("washer", [2000] * 20 + [None] * 90 + [3] * 20, []),  # nobody knows when it stopped
    ("fridge", [90] * 20 + [1] * 30, []),
])
def test_an_appliance_is_done_once(kind, readings, expected):
    assert run(kind, readings) == expected


def test_a_dropped_device_is_told_once_and_survives_a_restart():
    state = DeviceUnreachableState()

    def check(minutes, last, state=state):
        return device_unreachable("plug-a", last, now=NOW + timedelta(minutes=minutes),
                                  state=state, name="Vriezer")

    assert check(5, NOW) is None
    down = check(20, NOW)
    assert (down["key"], down["title"]) == ("device_down", "Vriezer reageert niet")
    assert check(25, NOW)["dedupe_key"] == down["dedupe_key"]
    restored = open_incidents_from_notifications([down])
    assert list(restored) == ["plug-a"]
    back = NOW + timedelta(minutes=30)
    assert check(30, back, restored["plug-a"]) is None
    up = check(41, NOW + timedelta(minutes=41), restored["plug-a"])
    assert (up["key"], up["title"]) == ("device_up", "Vriezer weer bereikbaar")
    assert open_incidents_from_notifications([down, up]) == {}


def _switch(kind, purpose="appliance", chosen=""):
    plug = {"appliance": kind, "purpose": purpose,
            "actions": [{"key": k} for k in ("turn_on", "turn_off", "identify")]}
    devices.guarded(plug, chosen)
    return plug["guard"], [a["key"] for a in plug["actions"] if a["ask"]]


def test_the_kind_of_appliance_decides_how_careful_the_switch_is():
    assert _switch("audio") == ("direct", [])
    assert _switch("iron") == ("ask", ["turn_on"])
    assert _switch("washer") == _switch("other") == ("ask", ["turn_off"])
    assert _switch("freezer") == ("locked", ["turn_off"])
    assert _switch("audio", "solar") == ("ask", ["turn_off"])  # no appliance at all
    assert _switch("audio", chosen="ask") == ("ask", ["turn_on", "turn_off"])
    assert _switch("freezer", chosen="direct") == ("direct", [])


def test_the_resident_chooses_another_guard_and_the_usual_one_is_not_stored(tmp_path):
    home = Home(tmp_path, record())
    assert home.post("plug-b", "guard", guard="locked").status_code == 200
    assert home.saved(KEY)["plug-b"]["guard"] == "locked"
    found = devices.plugs([{"id": "b", "name": "Tv", "platform": "shelly", "kind": "tv",
                            "read_at": NOW.isoformat(), "offline": False}], NOW)
    asyncio.run(home.devices.refresh())
    _personal(home.devices, found, NOW)
    assert found[-1]["guard"] == "locked"
    assert home.post("plug-b", "guard", guard="direct").status_code == 200
    assert home.saved(KEY)["plug-b"]["guard"] == ""  # follows the kind again
    home.kind = "freezer"  # just changed; the names and kinds in memory still say tv
    assert home.post("plug-b", "guard", guard="direct").status_code == 200
    assert home.saved(KEY)["plug-b"]["guard"] == "direct"
    assert home.post("solar", "guard", guard="ask").status_code == 422
    assert home.post("plug-b", "guard", guard="anders").status_code == 422
