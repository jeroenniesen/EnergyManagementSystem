"""Prospective advice, read-only charging checks and local-week coverage."""

import asyncio
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from ems.domain import RawSample
from ems.household_trial import HouseholdTrial, forecast
from ems.load_model import reconstruct
from ems.resident_advice import (
    car_focus,
    confirm_risk,
    departure_warning,
    diagnosis,
    negative_window,
)
from ems.storage.history import HistoryStore
from ems.tests.test_battery_plan_api import _app
from ems.tests.test_household_learning import obs
from ems.tests.test_household_trial import NOW, SITE, STEP, fixture
from ems.tests.test_rolling_trial import scenario, trace
from ems.tibber_trial import score
from ems.web.household import present
from ems.week_check import compare, summarize, week_check


def test_departure_requires_current_data_and_an_active_goal():
    _, car, _, charger = fixture()
    car.update(charger=dict(charger), soc={"soc_pct": 50, "stale": False})
    plan = car["journey"]["recommended"]
    plan.update(status="shortfall", end_pct=52)
    assert car_focus(car, NOW) == "risk"
    assert departure_warning(car, NOW, True)["key"] == "ev_departure_risk"
    assert not departure_warning(car, NOW, False)
    assert not departure_warning(car, NOW - timedelta(hours=5), True)
    plan["end_pct"] = 54
    assert not departure_warning(car, NOW, True)
    plan.update(status="planned", solar_kwh=1.2)
    assert car_focus(car, NOW) == "solar"
    car["journey"]["limited"] = True
    assert car_focus(car, NOW) == "limited"
    car["charger"]["state"] = "unplugged"
    assert car_focus(car, NOW) == "plug"
    for extra in [
        dict(paused_for_away=True),
        dict(skip_today={"active": True}),
        dict(charger=dict(charger, age_s=3600)),
        dict(soc={"soc_pct": 50, "stale": True}),
        dict(soc={"soc_pct": 55}),
    ]:
        assert car_focus(car | extra, NOW) is None


def test_two_checks_must_confirm_the_same_risk():
    from ems.storage.push_devices import SKIP_IN_QUIET_KEYS, category

    risk = dict(dedupe_key="trip1")
    initial, send = confirm_risk(None, risk, NOW)
    assert not send
    assert confirm_risk(initial, risk, NOW + timedelta(minutes=1)) == (initial, False)
    assert confirm_risk(initial, risk, NOW + timedelta(minutes=5))[1]
    assert not confirm_risk(initial, risk, NOW + STEP)[1]
    assert not confirm_risk(initial, dict(dedupe_key="trip2"), NOW + timedelta(minutes=5))[1]
    assert category("ev_departure_risk") == "car"
    assert category("negative_hour") == "tips"
    assert {"negative_hour", "ev_departure_risk"} <= SKIP_IN_QUIET_KEYS


def test_repeated_gaps_only_in_recent_matching_installation():
    rows = [dict(departure=str(i), matched=True, age_days=2, reason="gap") for i in range(3)]
    p = dict(declared=True, sessions=rows, profile=dict(scope_known=True, samples=0))
    assert diagnosis(p) == "meters"
    assert diagnosis(p | {"capture": {"code": "paused"}}) is None
    assert diagnosis(p | {"capture": {"code": "reader"}}) == "setup"
    for row in rows:
        row.update(reason=None, departure_status="unknown")
    assert diagnosis(p) == "departure"
    for row in rows:
        row.update(departure_status="confirmed", start_pct=52, level_pct=58)
    assert diagnosis(p) == "short"
    rows[0]["matched"] = False
    assert not diagnosis(p)


@pytest.mark.parametrize("month,day,count", [(3, 28, 92), (10, 24, 100), (12, 5, 96)])
def test_negative_hour_only_after_fees_and_with_complete_prices(month, day, count):
    now = datetime(2026, month, day, 17, tzinfo=SITE)
    first = (now + timedelta(hours=7)).astimezone(UTC)
    slots = [
        SimpleNamespace(start=first + i * STEP, eur_per_kwh=-0.04 if 40 <= i < 44 else 0.2)
        for i in range(count)
    ]
    notice = negative_window(slots, now, 0.03)
    assert notice["key"] == "negative_hour"
    assert notice["price_start"] == slots[40].start.astimezone(SITE).isoformat()
    assert not negative_window(slots, now, 0.04)
    assert not negative_window(slots[:-1], now, 0)
    assert not negative_window(slots, now.replace(hour=21), 0)
    slots[42].origin = "fixed_backup"
    assert not negative_window(slots, now, 0)
    assert compare([], [], [], first, first + count * STEP, SITE)["slots"] == count


def test_quarter_freezes_first_soc_and_uses_last_reading(tmp_path):
    asyncio.run(_check_quarter(tmp_path))


async def _check_quarter(tmp_path):
    store = HistoryStore(str(tmp_path / "history.sqlite"))
    await store.init()
    try:
        row = dict(
            target_start=NOW.isoformat(),
            issued_at=(NOW - STEP).isoformat(),
            load_w=900,
            solar_w=1100,
            personal_w=None,
            battery_w=0,
            intent="hold",
            end_soc=50,
        )
        await store.record_household([row, row | {"end_soc": 54}], None)
        for minutes in (3, 8, 13):
            raw = RawSample(-300, 1000, 0, 0, 54 if minutes == 13 else 52)
            await store.record(
                (NOW + timedelta(minutes=minutes)).isoformat(), raw, reconstruct(raw)
            )
        store.observations_between = AsyncMock(return_value=[obs(NOW, 700, 1000)])
        data = await week_check(store, NOW, NOW + STEP * 2, NOW + STEP * 1.5, SITE)
        assert data["matched"] == data["slots"] == data["battery_samples"] == 1
        assert data["battery_error"] == 4 and data["share"] == 70
        assert data["home_error"] == 200 and data["solar_error"] == 100
        assert data["tip"] == "early"
        raw = RawSample(-400, 1000, 100, 0, 54)
        await store.record((NOW + timedelta(minutes=14)).isoformat(), raw, reconstruct(raw))
        assert (await week_check(store, NOW, NOW + STEP, NOW + STEP, SITE))["share"] is None
    finally:
        await store.close()


def test_no_weekly_progress_from_partial_or_missing_data():
    times = [NOW + i * STEP - timedelta(days=d) for d in [0, 7] for i in range(96)]
    plans = [
        dict(target_start=t.isoformat(), issued_at=(t - STEP).isoformat(), load_w=900, solar_w=0)
        for t in times
    ]
    observations = [obs(t, 800) for t in times]
    end = NOW + 96 * STEP
    good = summarize(plans, observations, [], NOW, end, SITE)
    assert good["prior_home_error"] == 100
    assert good["share"] is None and good["battery_error"] is None
    partial = summarize(plans, observations[1:], [], NOW, end, SITE)
    assert "prior_home_error" not in partial and partial["tip"] == "coverage"


def test_api_keeps_empty_week_unknown(tmp_path):
    with TestClient(_app(tmp_path)) as client:
        week = client.get("/api/finance?period=week&rolling=true").json()["week_check"]
        assert week["matched"] == 0 and week["home"] is None
        assert not client.get("/api/finance?period=day").json().get("week_check")


def test_shift_only_explains_the_same_confirmed_trip():
    engine = HouseholdTrial()
    initial = forecast(NOW, SITE, *fixture())
    engine.remember(initial)
    changed = deepcopy(initial)
    changed["as_of"] = (NOW + timedelta(minutes=5)).isoformat()
    plan = changed["plans"][0]
    plan["finish"] = (datetime.fromisoformat(plan["finish"]) + STEP).isoformat()
    plan["solar_kwh"] += 0.6
    engine.remember(changed)
    assert "0,6 kWh meer zon" in present(changed, "nl")["plans"][0]["detail"]
    assert "0.6 kWh more solar" in present(changed, "en")["plans"][0]["detail"]
    next_trip = deepcopy(initial)
    next_trip["target"] += 1
    engine.remember(next_trip)
    assert "shift" not in next_trip["plans"][0]


def test_charging_only_costs_do_not_include_the_house_or_backfill_old_runs():
    _, _, run = scenario()
    result = score(run, trace(), 2000)
    assert result["charge_estimate"] == 0.35 and result["charge_actual"] == 0.65
    assert result["measured_eur"] != result["charge_actual"]
    run.pop("charge_estimate")
    assert score(run, trace(), 2000)["charge_actual"] is None
