"""Forecast-only scenarios. No hardware, recorded outcomes or credentials."""

import json
from dataclasses import replace
from datetime import timedelta

import pytest

from ems.planner.energy_budget import Budget, simulate
from ems.planner.joint import ZERO
from ems.shadow_sim import example_budget


def scenario(*, prices=(400000,), **overrides):
    sample = example_budget()
    end = sample.now + timedelta(minutes=15 * len(prices))
    slots = tuple(
        replace(q, buy=p, house=ZERO)
        for q, p in zip(sample.intervals[: len(prices)], prices, strict=True)
    )
    update = dict(
        intervals=slots,
        car=replace(sample.car, deadline=end, target_wh=1000),
        battery=replace(sample.battery, deadline=end),
    )
    return sample.model_copy(update=update | overrides)


def test_one_budget_and_one_solar_allocation_for_two_simultaneous_goals():
    s = scenario()
    slot = replace(s.intervals[0], solar=(6000, 0, 0), house=(1000, 0, 0))
    battery = replace(s.battery, stored_wh=2200, efficiency_permille=800)
    data = s.model_copy(update=dict(battery=battery, intervals=(slot,)))
    before = data.model_dump_json()
    result = simulate(Budget.model_validate_json(before))
    assert data.model_dump_json() == before
    assert result["status"] == "simulation"
    (row,) = result["quarters"]
    assert row["car_w"] == row["battery_w"] == 4000
    assert row["battery_to_car_w"] == 0
    assert row["solar_home_w"] == 1000 and row["solar_battery_w"] == 4000
    assert row["car"]["solar_kwh"] == 0.25 and row["car"]["grid_kwh"] == 0.75
    assert row["stored_wh"] == 3000
    assert row["stored_kwh_price_eur"] == pytest.approx(0.0625)
    assert row["direct_solar_value_eur"] == pytest.approx(0.0875)
    assert result["net_eur"] == 0.30
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize("limit", ["phase", "balancer", "unknown"])
def test_overloaded_single_phase_or_unknown_balancer_never_promises_both(limit):
    s = scenario()
    link = replace(
        s.connection,
        has_balancer=True,
        balancer_limits_w=None if limit == "unknown" else (7000, 8000, 8000),
    )
    q = replace(s.intervals[0], phase_limits=(7000, 8000, 8000))
    data = s.model_copy(
        update=dict(
            connection=s.connection if limit == "phase" else link,
            intervals=(q,) if limit == "phase" else s.intervals,
            battery=replace(s.battery, stored_wh=2000),
        )
    )
    assert simulate(data) == {"status": "conflict"}


def test_transfer_keeps_same_charge_volume_and_prices_energy_loss_and_wear_once():
    s = scenario(discharge_efficiency=800)
    report = simulate(s)
    (row,) = report["quarters"]
    assert row["battery_to_car_w"] == 2000
    assert row["car"]["grid_kwh"] == 0.5
    assert row["wear_eur"] == 0.0125 and row["inventory_eur"] == 0.05
    assert report["closing_wh"] == 4375
    assert report["transfer_advantage_eur"] == pytest.approx(0.1375)
    assert report["reference_net_eur"] - report["net_eur"] == pytest.approx(0.2)
    assert report["closing_wh"] >= s.evening_wh


@pytest.mark.parametrize(
    "fields",
    [
        {"nightly_full": True},
        {"verified_supply": None},
        {"stored_value": 400000},
        {"wear": 300000},
        {"evening_wh": 4500},
        {"reserve_wh": 4800},
        {"verified_supply": (0, 2000, 0)},
        {"verified_supply": (5000, 0, 0)},
    ],
)
def test_no_transfer_without_explicit_benefit_capacity_and_permission(fields):
    r = simulate(scenario(**fields))
    assert r["closing_wh"] == 5000 and r["transfer_advantage_eur"] == 0
    assert r["net_eur"] == r["reference_net_eur"]


def test_future_house_use_protects_inventory_even_if_current_price_beats_cost():
    s = scenario(prices=(180000, 400000))
    one, two = s.intervals
    assert simulate(s)["transfer_advantage_eur"] > 0
    evening = replace(two, house=(800, 0, 0))
    r = simulate(s.model_copy(update={"intervals": (one, evening)}))
    assert r["quarters"][0]["car_w"] == 4000
    assert r["closing_wh"] == 5000 and r["transfer_advantage_eur"] == 0


def test_reserved_house_supply_is_never_spent_on_the_car():
    s = scenario(prices=(300000, 400000), evening_wh=4000)
    one, two = s.intervals
    evening = replace(two, house=(2000, 0, 0), discharge=(2000, 0, 0))
    r = simulate(s.model_copy(update={"intervals": (one, evening)}))
    assert r["transfer_advantage_eur"] == 0
    assert r["closing_wh"] >= 4000


def test_negative_tariff_and_surplus_do_not_trigger_discharge():
    s = scenario(prices=(-100000,))
    assert simulate(s)["net_eur"] == -0.1
    assert simulate(s)["transfer_advantage_eur"] == 0
    sunny = replace(s.intervals[0], solar=(6000, 0, 0), sell=-20000)
    r = simulate(s.model_copy(update={"intervals": (sunny,)}))
    assert r["net_eur"] == 0.01
    assert r["quarters"][0]["car"]["export_eur"] == -0.02
    assert r["closing_wh"] == 5000


def test_incomplete_or_disconnected_has_no_amount():
    s = scenario()
    assert simulate(scenario(car=None)) == {"status": "independent"}
    assert simulate(scenario(connection=None)) == {"status": "independent"}
    assert simulate(scenario(prices=(None,))) == {"status": "missing_price"}
    assert simulate(scenario(connection=replace(s.connection, active_phases=None))) == {
        "status": "missing_phases"
    }
    stale = replace(s.connection, observed_at=s.now - timedelta(seconds=90))
    assert simulate(scenario(connection=stale)) == {"status": "independent"}


def test_demo_uses_solver_and_conserves_energy_in_every_quarter():
    from scripts.energy_demo import scenarios

    demos = dict(scenarios())
    assert demos["unknown"]["status"] == "missing_phases"
    assert demos["sun"]["quarters"][0]["battery_w"] == 4000
    assert demos["cloud"]["quarters"][0]["battery_w"] == 0
    assert demos["evening"]["transfer_advantage_eur"] == 0
    assert demos["transfer"]["transfer_advantage_eur"] > 0
    for demo in demos.values():
        for q in demo.get("quarters", []):
            assert sum(q["grid_w"]) + q["solar_w"] == q["car_w"] + q["battery_w"] + q["house_w"]
            car = q["car"]
            assert (car["solar_kwh"] + car["grid_kwh"]) * 4000 + q["battery_to_car_w"] == q["car_w"]
            assert q["stored_wh"] >= 3000


def test_car_above_import_cap_gets_surplus_before_flexible_storage():
    s = scenario()
    data = s.model_copy(
        update=dict(
            car=replace(s.car, price_cap=200000),
            battery=replace(s.battery, stored_wh=2000),
            intervals=(replace(s.intervals[0], solar=(5000, 0, 0)),),
        )
    )
    (row,) = simulate(data)["quarters"]
    assert row["car"]["solar_kwh"] == 1
    assert row["car"]["grid_kwh"] == 0
    assert row["solar_battery_w"] == 1000
    assert row["storage_input_eur"] == pytest.approx(0.3125)
