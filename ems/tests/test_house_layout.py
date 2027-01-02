import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from ems.domain import RawSample
from ems.house_layout import Layout, Node, assess, readings
from ems.storage.settings import SettingsConflict, SettingsStore
from ems.tests.test_car_plan_api import _app

PATH = "/api/settings/house"


def house():
    return Layout(
        nodes=[
            Node(id="grid", kind="grid", source="grid"),
            Node(id="garage", kind="meter", parent="grid", source="device:garage"),
            Node(
                id="car",
                kind="charger",
                parent="garage",
                source="ev",
                witness="charger",
                balancing=True,
                scope="grid",
            ),
            Node(id="heat", kind="heat", parent="grid", source="device:pump"),
            Node(id="battery", kind="battery", parent="grid", source="battery"),
            Node(id="solar", kind="solar", parent="grid", source="solar"),
        ]
    )


def test_loads_include_each_primary_once_and_respect_signed_sources():
    power = {
        "grid": 7000,
        "device:garage": 4000,
        "device:pump": 2000,
        "ev": 3600,
        "charger": 3600,
        "battery": 0,
        "solar": 0,
    }
    layout = house()
    assert assess(layout, power, {}) == {
        "issues": [],
        "total": 7000,
        "residual": {"grid": 1000, "garage": 400},
    }
    for grid, solar, battery in ((-1000, 8000, 0), (9000, 0, -2000), (5000, 0, 2000)):
        assert (
            assess(layout, dict(power, grid=grid, solar=solar, battery=battery), {})["total"]
            == 7000
        )
    layout.nodes[2].parent = "grid"
    assessment = assess(layout, power, {})
    assert assessment["suggestion"] == {"node": "car", "parent": "garage"}
    assert assessment["residual"]["grid"] == -2600
    assert assessment["total"] is None
    assert assessment["issues"] == [{"node": "grid", "code": "overlap"}]
    layout.nodes[2].parent = "garage"
    layout.nodes[2].witness = "ev"
    assert assess(layout, power, {})["issues"][0]["code"] == "duplicate"


@pytest.mark.parametrize(
    "index,field,value",
    [
        (1, "parent", "garage"),
        (1, "parent", "car"),
        (2, "parent", "missing"),
        (1, "id", "car"),
        (0, "id", "other"),
        (2, "scope", "heat"),
        (2, "external", "yes"),
        (1, "witness", "device:test"),
        (1, "limits", {"L1": -2}),
        (2, "limits", {"L3": 2000}),
    ],
)
def test_bad_structure_refused(index, field, value):
    raw = house().model_dump()
    raw["nodes"][index][field] = value
    with pytest.raises(ValidationError):
        Layout.model_validate(raw)


def test_drop_fallback_and_misaligned_measurements():
    now = datetime.now(UTC)
    cache = {"house_observation": (RawSample(7000, 0, 0, 3600, 50), now, {"grid"})}
    charger = {
        "observed_at": (now - timedelta(seconds=31)).isoformat(),
        "power_w": 3600,
        "state": "charging",
    }
    assert readings(cache, charger, [], now)[0] == {"grid": 7000}
    assert readings(cache, {}, [], now + timedelta(seconds=90))[0] == {}
    assert assess(house(), {"grid": 7000}, {})["total"] is None


def test_draft_persists_without_affecting_settings_or_active_layout(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        initial = c.get(PATH).json()
        old = c.get("/api/settings").json()["values"]
        assert initial["active"] is None and not initial["draft"]
        assert initial["report"]["total"] == 1000  # P1 imports 200 W, battery provides 800 W
        assert not any(n["kind"] == "charger" for n in initial["layout"]["nodes"])
        cmd = {"revision": initial["revision"], "layout": house().model_dump(), "action": "draft"}
        assert c.post(PATH, json=dict(cmd, action="activate")).status_code == 422
        assert c.post(PATH, json=cmd).json()["draft"]
        assert c.post(PATH, json=cmd).status_code == 409
        assert c.get("/api/settings").json()["values"] == old
    with TestClient(_app(tmp_path)) as c:
        draft = c.get(PATH).json()
        assert draft["layout"] == cmd["layout"] and draft["active"] is None
        cmd["revision"] = draft["revision"]
        reply = c.post(PATH, json=dict(cmd, action="discard")).json()
        assert not reply["draft"]
        assert (
            c.post(
                PATH,
                json=dict(
                    cmd, action="activate", revision=reply["revision"], layout=reply["layout"]
                ),
            ).json()["active"]
            == reply["layout"]
        )


def test_only_confirmed_whole_home_monitoring_updates_the_legacy_switch(tmp_path):
    key = "house.charger_load_balancing"
    with TestClient(_app(tmp_path)) as c:
        home = c.get(PATH).json()
        car = Node(
            id="car", kind="charger", parent="grid", source="ev", balancing=True, scope="grid"
        )
        layout = home["layout"]
        layout["nodes"].append(car.model_dump())
        cmd = {"action": "activate", "layout": layout, "revision": home["revision"]}
        assert not c.post(PATH, json=dict(cmd, action="preview")).json()["report"]["issues"]
        assert not c.get("/api/settings").json()["values"][key]
        active = c.post(PATH, json=cmd).json()
        assert c.get("/api/settings").json()["values"][key]
        assert c.post("/api/settings", json={key: False}).status_code == 200
        assert c.post(PATH, json=dict(cmd, revision=active["revision"])).status_code == 409
        assert not c.get(PATH).json()["active"]["nodes"][-1]["balancing"]
        layout["nodes"][0]["name"] = "Home"
        draft = c.post(PATH, json=dict(cmd, action="draft", revision=active["revision"])).json()
        assert draft["layout"]["nodes"][0]["name"] == "Home"
        assert not draft["layout"]["nodes"][-1]["balancing"]
        assert c.post("/api/settings", json={key: True}).status_code == 200
        reopened = c.get(PATH).json()
        assert reopened["layout"]["nodes"][-1]["scope"] == "grid"
        assert reopened["layout"]["nodes"][-1]["balancing"]


def test_nested_export_and_unmetered_appliances():
    now = datetime.now(UTC)
    obs = (RawSample(-600, 1100, 0, 0, 50), now, {"grid", "solar"})
    data = {
        "capabilities": {"reports_power": True},
        "integration": "ha",
        "id": "barn",
        "name": "Barn",
        "status": {"power_w": -800, "state": "running", "observed_at": now.isoformat()},
    }
    power = readings({"house_observation": obs}, {}, [data], now)[0]
    layout = Layout(
        nodes=[
            Node(id="grid", kind="grid", source="grid"),
            Node(id="barn", kind="meter", parent="grid", source="device:ha:barn"),
            Node(id="solar", kind="solar", parent="barn", source="solar"),
            Node(id="oven", kind="load", parent="grid"),
        ]
    )
    report = assess(layout, power, {})
    assert report["total"] == 500 and report["residual"] == {"grid": 200, "barn": 300}
    layout.nodes[1].source = ""
    layout.nodes[3].source = "device:ha:barn"
    assert {"code": "source", "node": "oven"} in assess(layout, power, {})["issues"]


def test_concurrent_settings_write_preserves_the_other_device(tmp_path):
    asyncio.run(_race(tmp_path))


async def _race(tmp_path):
    store = SettingsStore(str(tmp_path / "house.sqlite"))
    await store.init()
    try:
        await store.set_many({"layout": {"revision": 1}}, expected={"layout": None})
        await store.set_many({"flag": True})
        with pytest.raises(SettingsConflict):
            await store.set_many(
                {"layout": {"revision": 2}, "flag": False},
                expected={"layout": {"revision": 1}, "flag": None},
            )
        assert await store.all() == {"layout": {"revision": 1}, "flag": True}
        await store.set_many({"layout": {"revision": 2}}, expected={"flag": True})
    finally:
        await store.close()


def test_write_protection_and_no_nested_settings_write(tmp_path):
    with TestClient(_app(tmp_path, token="test-house")) as c:
        assert c.post(PATH, json={}).status_code == 401
        auth = {"Authorization": "Bearer test-house"}
        assert (
            c.post(
                PATH,
                json={
                    "action": "draft",
                    "revision": 0,
                    "layout": {**house().model_dump(), "control.operational": True},
                },
                headers=auth,
            ).status_code
            == 422
        )


def test_activate_reads_the_house_again_next_to_the_charger(tmp_path):
    """The shared sample can be a minute old while the charger was read just now."""
    from types import SimpleNamespace

    from fastapi import FastAPI

    from ems.web.routes.house import build_router

    cache = {}
    now = [datetime.now(UTC)]

    def sample(at):
        if cache.get("at") is None:
            reading = RawSample(4000, 0, 0, 0, 50)
            cache.update(at=at, house_observation=(reading, at, {"grid"}))

    def snapshot(at, _settings):
        return {"state": "charging", "power_w": 3600, "label": "Peblar",
                "observed_at": at.isoformat()}

    def call(c, action):
        home = c.get(PATH).json()
        layout = {"nodes": [
            {"id": "grid", "kind": "grid", "source": "grid"},
            {"id": "car", "kind": "charger", "parent": "grid", "source": "charger"}]}
        return c.post(PATH, json=dict(action=action, revision=home["revision"], layout=layout))

    store = SettingsStore(str(tmp_path / "house.sqlite"))
    asyncio.run(store.init())
    try:
        app = FastAPI()
        app.state.charger = SimpleNamespace(snapshot=snapshot)
        app.include_router(build_router({}, store, None, sample, cache, [], lambda: now[0],
                                        legacy_authorized=lambda _: True))
        with TestClient(app) as c:
            call(c, "draft")
            now[0] += timedelta(seconds=40)
            assert "missing" in {i["code"] for i in c.get(PATH).json()["report"]["issues"]}
            assert call(c, "activate").json()["active"]
    finally:
        asyncio.run(store.close())
