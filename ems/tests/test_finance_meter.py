"""Money from the meter readings instead of power snapshots (review point 10)."""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from ems.clock import FrozenClock
from ems.finance import day_finance
from ems.meter_counters import quarter_grid_energy
from ems.sources.mock import MockSource
from ems.storage.history import (
    HistoryStore,
    materialize_daily_energy,
    materialize_observations,
)
from ems.storage.settings import SettingsStore
from ems.tests.conftest import NO_HISTORY_PURGE
from ems.web.api import create_app, finance_version

T0 = datetime(2026, 6, 28, tzinfo=UTC)


def _rows(watts, step=300, battery=0.0):
    return [{"ts": (T0 + timedelta(seconds=i * step)).isoformat(), "grid_power_w": w,
             "battery_power_w": battery, "solar_power_w": 0.0} for i, w in enumerate(watts)]


def _price(eur=0.30):
    return [{"start_ts": (T0 + timedelta(minutes=15 * i)).isoformat(), "eur_per_kwh": eur}
            for i in range(96)]


def _finance(rows, quarters, **kw):
    return day_finance(rows, _price(), day="2026-06-28", sample_interval_seconds=300,
                       max_hold_seconds=600, meter_quarters=quarters, **kw)


def test_a_kettle_between_two_samples_is_paid_for():
    rows = _rows([400.0] * 3)  # 0.1 kWh in the quarter; the meter saw 0.2 kWh
    was, now = _finance(rows, None), _finance(rows, {T0: (0.2, 0.0)})
    assert was.grid_import_kwh == pytest.approx(0.1)
    assert now.grid_import_kwh == pytest.approx(0.2) and now.grid_export_kwh == pytest.approx(0)
    assert now.grid_cost_eur == pytest.approx(0.06)
    # The home would have used it without a battery too, so it is no saving or loss.
    assert now.saved_eur == pytest.approx(was.saved_eur) == pytest.approx(0.0)
    assert (was.meter_coverage, now.meter_coverage) == (0.0, 1.0)


def test_import_and_export_in_one_quarter_are_both_counted():
    f = _finance(_rows([0.0] * 3), {T0: (0.10, 0.04)},
                 export_price_model="fixed", fixed_feed_in_eur_per_kwh=0.05)
    assert (f.grid_import_kwh, f.grid_export_kwh) == (pytest.approx(0.10), pytest.approx(0.04))
    assert f.import_cost_eur == pytest.approx(0.03)
    assert f.export_credit_eur == pytest.approx(0.002)
    assert f.grid_cost_eur == pytest.approx(f.import_cost_eur - f.export_credit_eur)
    assert f.saved_eur == pytest.approx(0.0)  # the battery did nothing


@pytest.mark.parametrize("quarter", [(0.10, 0.04), (0.05, 0.01), (0.0, 0.08)])
def test_an_idle_battery_never_saves_or_costs_anything(quarter):
    f = _finance(_rows([800.0, -900.0, 500.0]), {T0: quarter},
                 export_price_model="fixed", fixed_feed_in_eur_per_kwh=0.05)
    assert f.saved_eur == pytest.approx(0.0)


def test_battery_saving_survives_a_meter_that_agrees():
    rows = _rows([200.0] * 12, battery=1000.0)
    agrees = {T0 + timedelta(minutes=15 * i): (0.05, 0.0) for i in range(4)}
    was, now = _finance(rows, None).to_dict(), _finance(rows, agrees).to_dict()
    assert {**was, "meter_coverage": 1.0} == now


def test_a_quarter_without_an_answer_keeps_the_snapshots():
    rows = _rows([400.0] * 6)
    f = _finance(rows, {T0: (0.2, 0.0)})
    assert f.grid_import_kwh == pytest.approx(0.2 + 0.1)
    assert f.meter_coverage == pytest.approx(0.5)
    # One sample in a quarter says too little about the battery to use the meter for it.
    assert _finance(_rows([400.0]), {T0: (0.2, 0.0)}).meter_coverage == 0.0


def _counters(values, step=300, **extra):
    return [{"ts": (T0 + timedelta(seconds=i * step)).isoformat(), "meter": "p1",
             "import_kwh": v, "export_kwh": 5.0, **extra} for i, v in enumerate(values)]


def test_quarters_add_up_to_the_register():
    start, end = T0 + timedelta(minutes=15), T0 + timedelta(minutes=60)
    # Readings every 7 minutes, so no boundary falls on a reading.
    got = quarter_grid_energy(_counters([100 + 0.07 * i for i in range(12)], step=420), start, end)
    assert list(got) == [start, start + timedelta(minutes=15), start + timedelta(minutes=30)]
    assert sum(i for i, _ in got.values()) == pytest.approx(0.01 * 45)
    assert all(e == 0.0 for _, e in got.values())


@pytest.mark.parametrize("jump", [-40.0, 400.0])
def test_a_swapped_meter_costs_one_quarter_only(jump):
    values = [100 + 0.05 * i + (jump if i >= 5 else 0.0) for i in range(13)]
    got = quarter_grid_energy(_counters(values), T0, T0 + timedelta(hours=1))
    assert [int((q - T0).total_seconds() // 900) for q in got] == [0, 2, 3]
    assert all(i == pytest.approx(0.15) for i, _ in got.values())


def test_a_long_outage_and_the_running_quarter_have_no_answer():
    rows = _counters([100.0, 100.1]) + [
        {"ts": (T0 + timedelta(hours=3)).isoformat(), "meter": "p1",
         "import_kwh": 101.0, "export_kwh": 5.0}]
    assert quarter_grid_energy(rows, T0, T0 + timedelta(hours=4)) == {}


# --- setting + comparison -----------------------------------------------------------------------


@pytest.fixture
def home(tmp_path):
    """Nine days in which the meter counts 10% more than the snapshots show."""
    store = HistoryStore(str(tmp_path / "ems.sqlite"))
    today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    first = today - timedelta(days=9)

    async def seed():
        await store.init()
        async with store._write_conn() as db:
            for i in range(9 * 288 + 1):
                ts = (first + timedelta(minutes=5 * i)).isoformat()
                await db.execute(
                    "INSERT INTO raw_samples (ts, grid_power_w, solar_power_w, ev_power_w, "
                    "battery_power_w, soc_pct) VALUES (?, 400, 0, 0, 0, 50)", (ts,))
                await db.execute(
                    "INSERT INTO meter_counters (ts, meter, import_kwh, export_kwh) "
                    "VALUES (?, 'p1', ?, 7)", (ts, 1000 + 0.11 * i / 3))
            await db.commit()
        for d in range(9):
            day = first + timedelta(days=d)
            end = day + timedelta(days=1)
            await materialize_observations(store, day, end, cadence_seconds=300)
            await materialize_daily_energy(store, day, end, cadence_seconds=300)

    asyncio.run(seed())
    return store, today


def _client(store, clock=None, **settings):
    prefs = SettingsStore(store.db_path)

    async def save():
        await prefs.init()
        if settings:
            await prefs.set_many(settings)

    asyncio.run(save())
    return TestClient(create_app(
        MockSource(), dry_run=True, dev_mode="mock", tz=ZoneInfo("UTC"), store=store,
        settings_store=prefs, clock=clock, **NO_HISTORY_PURGE))


def test_comparison_says_when_it_is_ready(home):
    store, today = home
    with _client(store) as client:
        r = client.get("/api/diagnostics/meter-check").json()
    assert r["active"] is False and r["ready"] is True and len(r["days"]) == 7
    day = r["days"][-1]
    assert day["samples"]["grid_import_kwh"] == pytest.approx(9.6, abs=0.01)
    assert day["meter"]["grid_import_kwh"] == day["registers"]["grid_import_kwh"] == 10.56


def test_switch_changes_new_days_and_keeps_stored_ones(home):
    store, today = home
    day = (today - timedelta(days=1)).date().isoformat()
    older = (today - timedelta(days=2)).date().isoformat()
    asyncio.run(store.upsert_daily_finance(older, {
        "day": older, "has_data": True, "grid_import_kwh": 9.6, "calc_v": finance_version(older)}))

    with _client(store, **{"history.money_from_meter": True}) as client:
        week = client.get(f"/api/finance?period=month&date={day}").json()["days"]
        shown = {d["day"]: d for d in week}
        assert shown[day]["grid_import_kwh"] == 10.56 and shown[day]["meter_coverage"] == 1.0
        one = client.get(f"/api/finance?period=day&date={older}").json()["days"][0]
        assert one["grid_import_kwh"] == 9.6


def test_a_day_is_not_stored_before_its_last_reading(home):
    """Just after midnight the last quarter has no closing reading yet."""
    store, today = home
    day = (today - timedelta(days=1)).date().isoformat()

    async def rows():
        return await store.daily_finance_between(day, today.date().isoformat())

    async def last_reading(present):
        async with store._write_conn() as db:
            if present:
                await db.execute(
                    "INSERT INTO meter_counters (ts, meter, import_kwh, export_kwh) "
                    "VALUES (?, 'p1', ?, 7)", (today.isoformat(), 1000 + 0.11 * 9 * 288 / 3))
            else:
                await db.execute("DELETE FROM meter_counters WHERE ts >= ?", (today.isoformat(),))
            await db.commit()

    asyncio.run(last_reading(False))
    # The rollup at startup would store the day; here only the page asks for it.
    with _client(store, clock=FrozenClock(today + timedelta(minutes=1)),
                 **{"history.money_from_meter": True}) as client:
        # Use the app's own event loop: its background work can hold the store's write lock.
        for period in ("day", "month"):
            asked = client.get(f"/api/finance?period={period}&date={day}").json()["days"]
            assert next(d for d in asked if d["day"] == day)["provisional"] is True
        assert client.portal.call(rows) == []
        client.portal.call(last_reading, True)
        client.get(f"/api/finance?period=day&date={day}")
        assert client.portal.call(rows)[0]["data"]["meter_coverage"] == 1.0
