"""Charging advice must respect a confirmed installation without changing its controls."""

import json

import pytest
from fastapi.testclient import TestClient

from ems.cars import CARS, by_id
from ems.ev_limits import charging_limits
from ems.house_layout import Node
from ems.tests.test_car_plan_api import _all_days_enabled, _app
from ems.tests.test_house_layout import PATH, house


def test_catalog_profiles_are_variant_specific():
    for car in CARS:
        assert len(set(car.ac_phases)) == len(car.ac_phases)
        for profile in car.ac_profiles:
            assert profile["phases"] in (1, 3)
            assert profile["min_kw"] == pytest.approx(1.38 * profile["phases"])
            assert profile["min_kw"] < profile["max_kw"] <= car.max_ac_kw
    assert by_id("nissan-leaf-40").ac_phases == (1,)
    assert by_id("tesla-model-3-rwd").ac_phases == (1, 3)
    assert not by_id("vw-id4-pro").ac_profiles


def test_fuse_circuit_and_branch_are_ceilings():
    s = {"control.grid_fuse": "3x25", "ev.charger_kw": 22, "ev.circuit_a": 16}
    model = by_id("renault-zoe-r110")
    layout = house()
    grid, branch, car = layout.nodes[:3]
    car.phase = "L123"
    assert charging_limits(s, model, layout).kw == pytest.approx(11.04)
    branch.limits = {"L3": 3100}
    assert charging_limits(s, model, layout).kw == pytest.approx(9.3)
    grid.limits = {"L1": 2800}
    assert charging_limits(s, model, layout).kw == pytest.approx(8.4)
    car.phase = "L2"
    assert charging_limits(s, model, layout).kw == pytest.approx(3.68)
    branch.phase = "L1"
    assert charging_limits(s, model, layout).kw == 0


def test_single_phase_car_on_three_phase_charger_and_unknowns():
    s = {"control.grid_fuse": "3x25", "ev.charger_kw": 11}
    layout = house()
    layout.nodes[2].phase = "L123"
    limits = charging_limits(s, by_id("nissan-leaf-40"), layout)
    assert limits.phases == 1
    assert limits.minimum_kw == 1.38
    assert limits.kw == pytest.approx(11 / 3)
    assert charging_limits(s, None, None).kw == 11
    assert charging_limits(s, None, None).phases is None
    # A three-phase main fuse does not prove which lines reach the charger.
    unknown = charging_limits({**s, "ev.circuit_a": 16}, by_id("tesla-model-3-rwd"), None)
    assert unknown.phases is None and unknown.kw == 3.68 and unknown.minimum_kw is None
    assert charging_limits({**s, "ev.circuit_a": 5}, None, None).kw == 0
    incompatible = {**s, "control.grid_fuse": "1x25"}
    assert charging_limits(incompatible, None, layout).kw == 0
    s.update({"control.grid_fuse": "custom", "control.grid_limit_w": 4000})
    assert charging_limits(s, None, None).kw == 4
    s["control.grid_limit_w"] = 0
    assert charging_limits(s, None, None).kw == 11


def test_active_layout_drives_advice_but_draft_does_not(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        config = {
            "ev.advice_enabled": True,
            "ev.car_id": "tesla-model-3-rwd",
            "ev.charger_kw": 11,
            "ev.schedule": json.dumps(_all_days_enabled()),
            "control.grid_fuse": "3x25",
        }
        assert c.post("/api/settings", json=config).is_success
        assert c.post("/api/car/soc", json={"pct": 15}).is_success
        home = c.get(PATH).json()
        layout = home["layout"]
        layout["nodes"].append(
            Node(id="car", kind="charger", parent="grid", source="ev", phase="L123").model_dump()
        )
        layout["nodes"][0]["limits"] = {"L2": 3000}
        cmd = {"action": "preview", "layout": layout, "revision": home["revision"]}
        assert c.post(PATH, json=cmd).is_success
        assert c.get("/api/car/plan").json()["effective_kw"] == 11
        assert c.post(PATH, json=dict(cmd, action="activate")).is_success
        plan = c.get("/api/car/plan").json()
        assert plan["effective_kw"] == 9
        assert plan["minimum_kw"] == 4.14 and plan["charging_phases"] == 3
        assert c.post("/api/settings", json={"ev.circuit_a": 5}).is_success
        plan = c.get("/api/car/plan").json()
        assert plan["effective_kw"] == 0 and not plan["plan"]["windows"]
        assert not plan["plan"]["deadlines"][0]["feasible"]
        assert "circuit" in plan["plan"]["advice"]
        assert c.post("/api/settings", json={"ev.circuit_a": 16}).is_success
    with TestClient(_app(tmp_path)) as c:
        assert c.get("/api/car/plan").json()["effective_kw"] == 9
        assert c.get("/api/settings").json()["values"]["control.grid_limit_w"] == 17250


def test_fuse_without_charger_layout_caps_one_phase():
    limits = charging_limits(
        {"control.grid_fuse": "1x25", "ev.charger_kw": 11}, by_id("tesla-model-3-rwd"), None
    )
    assert limits.kw == 5.75 and limits.phases == 1
