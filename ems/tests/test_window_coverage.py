"""#130 rework: evening-peak / night coverage card — pure window + measurement maths."""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from ems.intelligence import window_coverage as wc

AMS = ZoneInfo("Europe/Amsterdam")
LAT, LON = 52.13, 5.29


def _slot(start, load, battery=0.0, grid=0.0, solar=0.0):
    return SimpleNamespace(start=start, load_w=load, battery_w=battery, grid_w=grid,
                           solar_w=solar)


def test_winter_window_is_tonights_evening_peak_then_tomorrows():
    morning = datetime(2026, 12, 8, 9, 0, tzinfo=AMS)
    w = wc.current_window("winter", morning, AMS, LAT, LON)
    assert (w.kind, w.start.hour, w.end.hour, w.start.date()) == (
        "evening_peak", 17, 22, date(2026, 12, 8))
    late = datetime(2026, 12, 8, 23, 0, tzinfo=AMS)
    assert wc.current_window("winter", late, AMS, LAT, LON).start.date() == date(2026, 12, 9)


def test_summer_window_is_the_running_or_next_night():
    after_midnight = datetime(2026, 6, 21, 2, 0, tzinfo=AMS)
    w = wc.current_window("summer", after_midnight, AMS, LAT, LON)
    assert w.kind == "night" and w.start.date() == date(2026, 6, 20) and w.start < after_midnight
    afternoon = datetime(2026, 6, 21, 15, 0, tzinfo=AMS)
    w2 = wc.current_window("summer", afternoon, AMS, LAT, LON)
    assert w2.start.date() == date(2026, 6, 21) and w2.start > afternoon


def test_past_windows_are_the_previous_days_oldest_first():
    w = wc.evening_window(date(2026, 12, 8), AMS)
    past = wc.past_windows(w, AMS, LAT, LON, days=3)
    assert [p.start.date() for p in past] == [date(2026, 12, 5), date(2026, 12, 6),
                                             date(2026, 12, 7)]


def test_expected_split_sums_the_projection_inside_the_window():
    w = wc.evening_window(date(2026, 12, 8), AMS)
    now = datetime(2026, 12, 8, 12, 0, tzinfo=AMS)
    slots = [_slot(w.start - timedelta(minutes=15), 9999, grid=9999)]  # outside: ignored
    for i in range(20):  # 17:00–22:00, 2 kW load: 1.6 kW battery, 0.4 kW grid
        slots.append(_slot(w.start + i * timedelta(minutes=15), 2000, battery=1600, grid=400))
    e = wc.expected_split(slots, w, now)
    assert e["available"] and not e["partial"]
    assert (e["load_kwh"], e["battery_kwh"], e["grid_kwh"]) == (10.0, 8.0, 2.0)


def test_grid_charging_inside_the_window_is_not_counted_as_house_import():
    w = wc.evening_window(date(2026, 12, 8), AMS)
    now = datetime(2026, 12, 8, 12, 0, tzinfo=AMS)
    # 1 kW load, battery charging 3 kW from the grid → 4 kW import, but the house took only 1 kW.
    slots = [_slot(w.start + i * timedelta(minutes=15), 1000, battery=-3000, grid=4000)
             for i in range(20)]
    e = wc.expected_split(slots, w, now)
    assert e["grid_kwh"] == 5.0 and e["battery_kwh"] == 0.0


def test_expected_split_starts_at_the_running_slot_not_the_previous_one():
    w = wc.evening_window(date(2026, 12, 8), AMS)
    slots = [_slot(w.start + i * timedelta(minutes=15), 1000) for i in range(20)]
    on_boundary = w.start + timedelta(hours=1)          # 18:00 exactly
    assert wc.expected_split(slots, w, on_boundary)["load_kwh"] == 4.0   # 18:00–22:00
    mid_slot = on_boundary + timedelta(minutes=7)
    assert wc.expected_split(slots, w, mid_slot)["load_kwh"] == 4.0     # 18:00 slot still runs


def test_expected_split_flags_a_horizon_that_stops_early_and_empty_is_unavailable():
    w = wc.evening_window(date(2026, 12, 8), AMS)
    now = datetime(2026, 12, 8, 12, 0, tzinfo=AMS)
    slots = [_slot(w.start + i * timedelta(minutes=15), 1000) for i in range(8)]  # until 19:00
    e = wc.expected_split(slots, w, now)
    assert e["partial"]
    assert datetime.fromisoformat(e["covered_until"]) == datetime(2026, 12, 8, 19, 0, tzinfo=AMS)
    assert wc.expected_split([], w, now) == {"available": False}


def _raw(start, minutes, *, grid, battery=0.0, ev=0.0, step_s=300):
    return [{"ts": (start + timedelta(seconds=k)).astimezone(UTC).isoformat(),
             "grid_power_w": grid, "solar_power_w": 0.0, "battery_power_w": battery,
             "ev_power_w": ev} for k in range(0, minutes * 60 + 1, step_s)]


def test_measured_windows_reconstruct_house_load_without_ev_and_skip_outages():
    w1 = wc.evening_window(date(2026, 12, 6), AMS)
    w2 = wc.evening_window(date(2026, 12, 7), AMS)
    # Day 1: grid 3 kW, battery charging 1 kW (−), car 1 kW → house 1 kW, all of it imported;
    # the charging and the car are NOT house import.
    rows = _raw(w1.start, 300, grid=3000, battery=-1000, ev=1000)
    # Day 2: only the first hour has data → < 90 % coverage → skipped.
    rows += _raw(w2.start, 60, grid=1000)
    m = wc.measured_windows(rows, [w1, w2])
    assert len(m) == 1
    assert m[0]["load_kwh"] == 5.0 and m[0]["grid_kwh"] == 5.0


def test_measured_grid_share_excludes_what_the_battery_delivered():
    w = wc.evening_window(date(2026, 12, 6), AMS)
    # House 2 kW: battery discharges 1.5 kW, grid 0.5 kW → 10 kWh load, 2.5 kWh from the grid.
    rows = _raw(w.start, 300, grid=500, battery=1500)
    m = wc.measured_windows(rows, [w])
    assert m[0]["load_kwh"] == 10.0 and m[0]["grid_kwh"] == 2.5


def test_drift_needs_five_days_and_a_real_gap():
    days = [{"load_kwh": v, "grid_kwh": 0.0} for v in (6.0, 6.2, 5.8, 6.1, 6.0)]
    assert wc.drift(5.8, days) is None            # within max(1 kWh, 25 %)
    assert wc.drift(4.0, days) == "higher"
    assert wc.drift(9.0, days) == "lower"
    assert wc.drift(4.0, days[:4]) is None        # too few days
    assert wc.drift(None, days) is None


def test_summary():
    days = [{"load_kwh": v, "grid_kwh": g} for v, g in ((5.0, 0.2), (7.4, 1.0), (3.8, 0.0))]
    assert wc.summarize(days) == {"days": 3, "median_load_kwh": 5.0, "min_load_kwh": 3.8,
                                  "max_load_kwh": 7.4, "median_grid_kwh": 0.2}
    assert wc.summarize([]) is None


def test_endpoint_returns_the_window_split_from_the_live_projection(tmp_path):
    from fastapi.testclient import TestClient

    from ems.tests.test_battery_plan_api import _app

    with TestClient(_app(tmp_path)) as c:
        body = c.get("/api/advisor/coverage").json()
    # Mock sources yield a plan, so the window split must be there.
    assert body["automatic"] is False and body["available"] is True, body
    assert body["kind"] in {"evening_peak", "night"}
    assert body["window_start"] < body["window_end"]
    e = body["expected"]
    assert e["load_kwh"] >= e["battery_kwh"] >= 0.0 and e["grid_kwh"] >= 0.0
