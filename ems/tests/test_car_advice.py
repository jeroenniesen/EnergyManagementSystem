"""Check the read-only bridge between the battery forecast, EV and reminders."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from ems.car_advice import advice
from ems.detectors import ev_plug_in_reminder, plug_in_plan
from ems.ev_limits import ChargingLimits

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
Q = timedelta(minutes=15)


def calculate(**changes):
    inputs = dict(
        now=NOW,
        deadline={"ready_by": NOW + 4 * Q, "min_pct": 60},
        soc={"soc_pct": 50},
        settings={
            "ev.battery_kwh": 20,
            "ev.charge_efficiency": 1,
            "control.grid_fuse": "custom",
            "control.grid_limit_w": 5000,
        },
        prices=[(NOW + i * Q, price) for i, price in enumerate((0.5, 0.1, 0.2, 0.4))],
        solar={},
        projection=None,
        load_by=lambda starts: dict.fromkeys(starts, 1000),
        limits=ChargingLimits(7.4, 1, 1.38),
        reading=None,
    )
    return advice(**(inputs | changes))


def test_same_input_replans_on_local_restriction_and_recovers():
    result = calculate()
    assert result["version"] == calculate()["version"]
    plan = result["recommended"]
    assert plan["windows"][0]["start"] == (NOW + Q).isoformat()
    assert plan["latest_start"] == (NOW + 2 * Q).isoformat()
    assert result["immediate"]["cost_eur"] > plan["cost_eur"]
    limited = calculate(reading=dict(state="charging", age_s=5, limit_ma=6000, capacity_w=4140))
    assert limited["limited"] and limited["recommended"]["status"] == "shortfall"
    assert limited["recommended"]["windows"][0]["power_w"] == 1380
    assert limited["version"] != result["version"]
    paused = dict(state="connected", age_s=10, limit_ma=0)
    assert calculate(reading=paused)["recommended"]["windows"] == []
    assert calculate(reading=paused | {"age_s": 90})["recommended"] == plan
    assert calculate()["recommended"] == plan


def test_home_target_is_reserved_even_in_cheapest_period():
    row = SimpleNamespace(start=NOW + Q, load_w=1000, battery_w=-4000)
    result = calculate(projection={"projected": [row]})
    assert result["recommended"]["windows"][0]["start"] == (NOW + 2 * Q).isoformat()
    assert not result["home_complete"]


def test_multiday_solar_uses_only_excess_and_unknown_rates_are_marked():
    day = NOW + timedelta(days=4)
    solar = {day + i * Q: 3000 for i in range(4)}
    result = calculate(
        deadline={"ready_by": day + 4 * Q, "min_pct": 60},
        prices=[(t, 0.12) for t in solar],
        solar=solar,
    )
    assert not result["prices_complete"]
    assert result["recommended"]["solar_kwh"] == 2
    assert result["recommended"]["grid_kwh"] == 0
    assert result["immediate"]["cost_eur"] is None
    assert calculate(provisional=True)["recommended"]["cost_eur"] is None


def test_plug_notification_uses_the_same_earlier_window_and_dedupes():
    response = {"plan": {"windows": []}, "journey": calculate()}
    empty = {"state": "unplugged", "age_s": 5}
    selected = plug_in_plan(response, empty)
    reminder = ev_plug_in_reminder(selected, False, now=NOW)
    assert "12:15" in reminder["body"] and "60%" in reminder["body"]
    active = ev_plug_in_reminder(selected, False, now=NOW + Q + timedelta(seconds=2))
    assert active["dedupe_key"] == reminder["dedupe_key"]
    assert ev_plug_in_reminder(selected, True, now=NOW) is None
    assert plug_in_plan(response, empty | {"age_s": 90}) is None
    assert plug_in_plan(response, {"state": "connected"}) is None


@pytest.mark.parametrize("month,day,hours", [(3, 29, 5), (10, 25, 7)])
def test_clock_change(month, day, hours):
    zone = ZoneInfo("Europe/Amsterdam")
    start = datetime(2026, month, day, tzinfo=zone)
    result = calculate(
        now=start,
        deadline={"ready_by": start.replace(hour=6), "min_pct": 100},
        limits=ChargingLimits(1.4, 1, 1.38),
    )
    assert result["recommended"]["grid_kwh"] == pytest.approx(1.4 * hours)


def test_one_reminder_per_departure_even_when_current_slot_crosses_midnight():
    result = calculate()
    trip = result["recommended"]
    trip["ready_by"] = "2026-12-19T07:00:00+00:00"
    response = {"plan": {"windows": [{"start": NOW.isoformat()}]}, "journey": result}
    keys = set()
    for hour in (23, 24):
        now = NOW + timedelta(hours=hour - 12)
        trip["windows"][0].update(start=now.isoformat(), end=(now + Q).isoformat())
        reminder = ev_plug_in_reminder(plug_in_plan(response, None), False, now=now)
        keys.add(reminder["dedupe_key"])
    assert len(keys) == 1
    trip["status"] = "met"
    assert plug_in_plan(response, None) is None


def test_single_phase_reserves_load_and_marks_grid_cost_assumptions():
    settings = {
        "ev.battery_kwh": 20,
        "ev.charge_efficiency": 1,
        "control.grid_fuse": "3x25",
        "meters.car_ip": "192.0.2.1",
    }
    result = calculate(settings=settings)
    assert result["recommended"]["windows"][0]["power_w"] == 4750
    assert not result["battery_may_supply_car"]
    settings["control.car_charging_battery_mode"] = "static_discharge"
    assert calculate(settings=settings)["battery_may_supply_car"]
