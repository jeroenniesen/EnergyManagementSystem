"""Insights report assembly: window resolution (day/week/month/year), pure build_report, and the
/api/report endpoint over a seeded history DB. No hardware."""
import asyncio
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import aiosqlite
from fastapi.testclient import TestClient

from ems.domain import RawSample
from ems.load_model import DerivedSample
from ems.reporting import (
    _import_price_slots,
    build_report,
    build_series_from_daily_energy,
    gas_m3_consumed,
    gas_summary,
    resolve_window,
)
from ems.sources.mock import MockSource
from ems.sources.prices import MockPriceSource
from ems.storage.history import HistoryStore, materialize_daily_energy, materialize_observations
from ems.storage.settings import SettingsStore
from ems.tests.conftest import NO_HISTORY_PURGE
from ems.web import api as api_mod
from ems.web.api import create_app

AMS = ZoneInfo("Europe/Amsterdam")
PAST = datetime(2026, 6, 28, 12, 0, tzinfo=AMS)  # a completed past day (deterministic)


class _P:
    """Minimal price slot (build_report only reads .start / .eur_per_kwh)."""

    def __init__(self, start: datetime, eur: float):
        self.start = start
        self.eur_per_kwh = eur


def test_resolve_window_all_periods():
    tz = AMS
    now = datetime(2026, 7, 1, 12, 0, tzinfo=tz)  # a Wednesday
    anchor = date(2026, 7, 1)
    s, e, label, partial = resolve_window("day", anchor, tz, now)
    assert label == "2026-07-01" and (e - s) == timedelta(days=1) and partial is True
    s, e, _, _ = resolve_window("week", anchor, tz, now)
    assert (e - s) == timedelta(days=7) and s.date() == date(2026, 6, 29)  # Monday
    s, e, label, _ = resolve_window("month", anchor, tz, now)
    assert s.date() == date(2026, 7, 1) and e.date() == date(2026, 8, 1) and label == "2026-07"
    s, e, label, _ = resolve_window("year", anchor, tz, now)
    assert s.date() == date(2026, 1, 1) and e.date() == date(2027, 1, 1) and label == "2026"


def test_resolve_window_december_month_rolls_the_year():
    _, e, _, _ = resolve_window("month", date(2026, 12, 15), AMS, datetime(2027, 1, 2, tzinfo=AMS))
    assert e.date() == date(2027, 1, 1)


def test_resolve_window_not_partial_for_a_past_period():
    now = datetime(2026, 7, 1, 12, 0, tzinfo=AMS)
    _, _, _, partial = resolve_window("day", date(2026, 6, 1), AMS, now)
    assert partial is False


def test_build_report_has_flows_and_three_scores():
    start = datetime(2026, 6, 28, tzinfo=UTC)
    end = start + timedelta(days=1)
    raw = [{"ts": (start + timedelta(hours=12)).isoformat(), "grid_power_w": -1000,
            "solar_power_w": 3000, "battery_power_w": -1000, "ev_power_w": 0.0, "soc_pct": 50.0}]
    der = [{"ts": (start + timedelta(hours=12)).isoformat(), "house_load_w": 1000,
            "non_ev_load_w": 1000}]
    prices = [_P(start + timedelta(hours=h), round(0.10 + 0.01 * h, 3)) for h in range(24)]
    r = build_report(raw, der, prices, period="day", start=start, end=end,
                     label="2026-06-28", partial=False, grid_factor=0.27)
    assert r.period == "day" and r.flows["has_data"] is True
    assert {s["key"] for s in r.scores} == {"self_consumption", "co2", "best_price"}
    # Every score has value/raw/unit/explanation fields.
    assert all({"value", "raw", "unit", "explanation"} <= set(s) for s in r.scores)


def test_import_price_slots_aligns_hourly_prices_and_ignores_export():
    start = datetime(2026, 6, 28, tzinfo=UTC)
    end = start + timedelta(hours=2)
    raw = [
        {"ts": start.isoformat(), "grid_power_w": 2000},  # import 0.5 kWh in the 00:00 slot
        # the 01:00 slot exports (negative grid) → counts as 0 import:
        {"ts": (start + timedelta(hours=1)).isoformat(), "grid_power_w": -1000},
    ]
    prices = [_P(start, 0.10), _P(start + timedelta(hours=1), 0.30)]  # hourly, coarser than 15-min
    slots = _import_price_slots(raw, prices, start, end)
    assert (round(slots[0][0], 3), slots[0][1]) == (0.5, 0.10)  # 00:00 slot: 0.5 kWh at €0.10
    assert slots[1][0] == 0.0 and slots[1][1] == 0.30           # 01:00 slot: export, priced €0.30


def test_build_report_threads_gas_into_co2_score():
    start = datetime(2026, 6, 28, tzinfo=UTC)
    end = start + timedelta(days=1)
    raw = [{"ts": (start + timedelta(hours=12)).isoformat(), "grid_power_w": 1000,
            "solar_power_w": 0, "battery_power_w": 0, "ev_power_w": 0.0, "soc_pct": 50.0}]
    der = [{"ts": (start + timedelta(hours=12)).isoformat(), "house_load_w": 1000,
            "non_ev_load_w": 1000}]
    r = build_report(raw, der, [], period="day", start=start, end=end, label="x", partial=False,
                     grid_factor=0.27, gas_factor=1.78, gas_m3=50.0)
    co2 = next(s for s in r.scores if s["key"] == "co2")
    assert "Gas heating" in co2["explanation"]  # gas folded into the footprint


def test_build_report_grid_factor_note_appended_to_co2_explanation():
    # Roadmap F3: the API appends a short note when it resolved grid_factor from a live window
    # average rather than the flat setting — build_report's job is just to thread it onto the
    # existing co2_score explanation, unchanged otherwise.
    start = datetime(2026, 6, 28, tzinfo=UTC)
    end = start + timedelta(days=1)
    raw = [{"ts": (start + timedelta(hours=12)).isoformat(), "grid_power_w": 1000,
            "solar_power_w": 0, "battery_power_w": 0, "ev_power_w": 0.0, "soc_pct": 50.0}]
    der = [{"ts": (start + timedelta(hours=12)).isoformat(), "house_load_w": 1000,
            "non_ev_load_w": 1000}]
    r = build_report(raw, der, [], period="day", start=start, end=end, label="x", partial=False,
                     grid_factor=0.19, grid_factor_note=" (live grid signal, avg 0.19 kg/kWh)")
    co2 = next(s for s in r.scores if s["key"] == "co2")
    assert co2["explanation"].endswith("(live grid signal, avg 0.19 kg/kWh)")


def test_build_report_no_note_when_grid_factor_note_omitted():
    start = datetime(2026, 6, 28, tzinfo=UTC)
    end = start + timedelta(days=1)
    raw = [{"ts": (start + timedelta(hours=12)).isoformat(), "grid_power_w": 1000,
            "solar_power_w": 0, "battery_power_w": 0, "ev_power_w": 0.0, "soc_pct": 50.0}]
    der = [{"ts": (start + timedelta(hours=12)).isoformat(), "house_load_w": 1000,
            "non_ev_load_w": 1000}]
    r = build_report(raw, der, [], period="day", start=start, end=end, label="x", partial=False,
                     grid_factor=0.27)
    co2 = next(s for s in r.scores if s["key"] == "co2")
    assert "live grid signal" not in co2["explanation"]


def test_gas_m3_consumed_is_last_minus_first():
    rows = [{"ts": "2026-06-28T00:00:00+00:00", "total_gas_m3": 1000.0},
            {"ts": "2026-06-28T12:00:00+00:00", "total_gas_m3": 1002.5},
            {"ts": "2026-06-28T23:00:00+00:00", "total_gas_m3": 1005.0}]
    assert gas_m3_consumed(rows) == 5.0


def test_gas_m3_consumed_fewer_than_two_rows_is_zero():
    assert gas_m3_consumed([]) == 0.0
    assert gas_m3_consumed([{"ts": "2026-06-28T00:00:00+00:00", "total_gas_m3": 1000.0}]) == 0.0


def test_gas_m3_consumed_never_negative():
    # A meter reset/rollover must never report negative use — floored at 0.
    rows = [{"ts": "2026-06-28T00:00:00+00:00", "total_gas_m3": 1000.0},
            {"ts": "2026-06-28T12:00:00+00:00", "total_gas_m3": 5.0}]
    assert gas_m3_consumed(rows) == 0.0


def test_gas_m3_consumed_is_monotonic_over_more_readings():
    rows = [{"ts": f"2026-06-28T{h:02d}:00:00+00:00", "total_gas_m3": 1000.0 + h * 0.1}
            for h in range(24)]
    assert abs(gas_m3_consumed(rows) - 2.3) < 1e-9


def test_gas_summary_math():
    # 10 m³ consumed @ €1.40/m³, 1.78 kg CO₂/m³.
    rows = [{"ts": "2026-06-28T00:00:00+00:00", "total_gas_m3": 1000.0},
            {"ts": "2026-06-28T23:00:00+00:00", "total_gas_m3": 1010.0}]
    g = gas_summary(rows, price_eur_per_m3=1.40, co2_factor=1.78)
    assert g == {"m3": 10.0, "kwh_eq": 97.7, "eur": 14.0, "co2_kg": 17.8,
                 "daily_m3": 10.43, "annualized_eur": 5332.0}


def test_gas_summary_malformed_timestamp_falls_back_without_crashing():
    rows = [{"ts": "not-a-date", "total_gas_m3": 1000.0},
            {"ts": "also-not-a-date", "total_gas_m3": 1010.0}]
    result = gas_summary(rows, price_eur_per_m3=1.40, co2_factor=1.78)
    assert result["m3"] == 10.0
    assert result["daily_m3"] == 10.0


def test_gas_summary_none_with_fewer_than_two_rows():
    assert gas_summary([], price_eur_per_m3=1.40, co2_factor=1.78) is None
    one = [{"ts": "2026-06-28T00:00:00+00:00", "total_gas_m3": 1000.0}]
    assert gas_summary(one, price_eur_per_m3=1.40, co2_factor=1.78) is None


def _seed(db: str) -> None:
    async def go():
        store = HistoryStore(db)
        await store.init()
        await store.record(PAST.isoformat(), RawSample(-1000, 3000, -1000, 0.0, 50.0),
                           DerivedSample(1000, 1000))
        await store.record((PAST + timedelta(hours=6)).isoformat(),
                           RawSample(800, 0, 0, 0.0, 50.0), DerivedSample(800, 800))
    asyncio.run(go())


def _app(db: str):
    return create_app(
        MockSource(), dry_run=True, dev_mode="mock", tz=AMS,
        store=HistoryStore(db), settings_store=SettingsStore(db),
        price_source=MockPriceSource(AMS),
        **NO_HISTORY_PURGE,
    )


def test_report_endpoint_returns_day_report(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    _seed(db)
    with TestClient(_app(db)) as c:
        b = c.get("/api/report?period=day&date=2026-06-28").json()
    assert b["period"] == "day" and b["flows"]["has_data"] is True
    assert {s["key"] for s in b["scores"]} == {"self_consumption", "co2", "best_price"}
    assert b["label"] == "2026-06-28"


def test_report_endpoint_reflects_gas_in_co2_score(tmp_path):
    # B-02: /api/report reads the window's gas readings, computes the delta, and threads it into
    # the CO2 score — the step-down explanation text is the observable proof it's wired end to end.
    db = str(tmp_path / "ems.sqlite")
    _seed(db)

    async def seed_gas():
        store = HistoryStore(db)
        await store.init()
        await store.record_gas(PAST.astimezone(UTC).isoformat(), 1000.0)
        await store.record_gas((PAST + timedelta(hours=6)).astimezone(UTC).isoformat(), 1050.0)
    asyncio.run(seed_gas())

    with TestClient(_app(db)) as c:
        b = c.get("/api/report?period=day&date=2026-06-28").json()
    co2 = next(s for s in b["scores"] if s["key"] == "co2")
    assert "Gas heating" in co2["explanation"]  # co2_score's step-down text when gas > 0


def test_report_endpoint_no_gas_readings_omits_gas_from_co2_explanation(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    _seed(db)
    with TestClient(_app(db)) as c:
        b = c.get("/api/report?period=day&date=2026-06-28").json()
    co2 = next(s for s in b["scores"] if s["key"] == "co2")
    assert "Gas heating" not in co2["explanation"]  # no gas meter/readings → untouched footprint


def test_report_endpoint_uses_live_carbon_window_average_when_present(tmp_path):
    # Roadmap F3: when the recorder has persisted carbon_intensity rows for this window, the CO2
    # score uses their plain average as grid_factor and the explanation notes it's live.
    db = str(tmp_path / "ems.sqlite")
    _seed(db)

    async def seed_carbon():
        store = HistoryStore(db)
        await store.init()
        await store.upsert_carbon([
            (PAST.astimezone(UTC).isoformat(), 0.10),
            ((PAST + timedelta(hours=6)).astimezone(UTC).isoformat(), 0.20),
        ])
    asyncio.run(seed_carbon())

    with TestClient(_app(db)) as c:
        b = c.get("/api/report?period=day&date=2026-06-28").json()
    co2 = next(s for s in b["scores"] if s["key"] == "co2")
    assert "live grid signal, avg 0.15 kg/kWh" in co2["explanation"]


def test_report_endpoint_flat_factor_when_no_carbon_rows(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    _seed(db)
    with TestClient(_app(db)) as c:
        b = c.get("/api/report?period=day&date=2026-06-28").json()
    co2 = next(s for s in b["scores"] if s["key"] == "co2")
    assert "live grid signal" not in co2["explanation"]


def test_report_endpoint_gas_panel_present_with_two_or_more_readings(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    _seed(db)

    async def seed_gas():
        store = HistoryStore(db)
        await store.init()
        await store.record_gas(PAST.astimezone(UTC).isoformat(), 1000.0)
        await store.record_gas((PAST + timedelta(hours=6)).astimezone(UTC).isoformat(), 1010.0)
    asyncio.run(seed_gas())

    with TestClient(_app(db)) as c:
        b = c.get("/api/report?period=day&date=2026-06-28").json()
    assert b["gas"] == {"m3": 10.0, "kwh_eq": 97.7, "eur": 14.0, "co2_kg": 17.8,
                         "daily_m3": 40.0, "annualized_eur": 20440.0}


def test_report_endpoint_gas_panel_none_without_two_readings(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    _seed(db)
    with TestClient(_app(db)) as c:
        b = c.get("/api/report?period=day&date=2026-06-28").json()
    assert b["gas"] is None


def test_report_endpoint_gas_panel_none_for_future_window(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    _seed(db)
    with TestClient(_app(db)) as c:
        b = c.get("/api/report?period=day&date=2099-01-01").json()
    assert b["gas"] is None


def test_report_endpoint_validation_and_future(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    _seed(db)
    with TestClient(_app(db)) as c:
        assert c.get("/api/report?period=day&date=not-a-date").status_code == 422
        assert c.get("/api/report?period=decade").status_code == 422  # bad period → pattern reject
        fut = c.get("/api/report?period=day&date=2099-01-01").json()
        assert fut["flows"]["has_data"] is False  # future window → honest empty, not an error


def test_build_series_day_15min_buckets():
    # Spec 2026-07-03 (A): the day view buckets P1/house/car/solar per 15-min slot.
    from ems.reporting import build_series

    day = datetime(2026, 6, 28, 0, 0, tzinfo=AMS)
    ts0 = day + timedelta(hours=12)
    raw, der = [], []
    for i in range(4):  # one hour of samples: import 1 kW, car 500 W, solar 800 W
        ts = (ts0 + timedelta(minutes=15 * i)).astimezone(UTC).isoformat()
        raw.append({"ts": ts, "grid_power_w": 1000.0, "solar_power_w": 800.0,
                    "battery_power_w": 0.0, "ev_power_w": 500.0, "soc_pct": 50.0})
        der.append({"ts": ts, "house_load_w": 2300.0, "non_ev_load_w": 1800.0})
    buckets = build_series(raw, der, period="day", start=day, end=day + timedelta(days=1), tz=AMS)
    assert len(buckets) == 96  # a stable axis: every slot present, sampled or not
    noon = next(b for b in buckets if b["start"] == ts0.astimezone(UTC).isoformat())
    assert abs(noon["grid_import_kwh"] - 0.25) < 1e-9
    assert noon["grid_export_kwh"] == 0.0
    assert abs(noon["house_kwh"] - 0.45) < 1e-9  # non-EV house: 1800 W × 15 min
    assert abs(noon["car_kwh"] - 0.125) < 1e-9
    assert abs(noon["solar_kwh"] - 0.2) < 1e-9
    assert noon["samples"] == 1
    empty = buckets[0]
    assert empty["samples"] == 0 and empty["grid_import_kwh"] == 0.0


def test_build_series_uses_observed_sample_duration():
    from ems.reporting import build_series

    day = datetime(2026, 6, 28, tzinfo=UTC)
    raw = [{"ts": day.isoformat(), "grid_power_w": 1000.0,
            "solar_power_w": 0.0, "ev_power_w": 0.0}]
    buckets = build_series(
        raw, [], period="day", start=day, end=day + timedelta(minutes=30), tz=UTC,
        sample_interval_seconds=300, max_hold_seconds=600,
    )
    assert sum(row["grid_import_kwh"] for row in buckets) == 0.083


def test_build_series_week_buckets_respect_local_days():
    from ems.reporting import build_series

    monday = datetime(2026, 6, 22, 0, 0, tzinfo=AMS)
    # 23:30 LOCAL on Tuesday = 21:30 UTC — must land in Tuesday's bucket, not Wednesday's.
    late = (monday + timedelta(days=1, hours=23, minutes=30)).astimezone(UTC)
    raw = [{"ts": late.isoformat(), "grid_power_w": -2000.0, "solar_power_w": 0.0,
            "battery_power_w": 0.0, "ev_power_w": 0.0, "soc_pct": 50.0}]
    der = [{"ts": late.isoformat(), "house_load_w": 0.0, "non_ev_load_w": 0.0}]
    buckets = build_series(raw, der, period="week", start=monday,
                           end=monday + timedelta(days=7), tz=AMS)
    assert len(buckets) == 7
    assert buckets[1]["start"].startswith("2026-06-23")
    assert abs(buckets[1]["grid_export_kwh"] - 0.5) < 1e-9  # 2 kW export × 15 min
    assert buckets[2]["grid_export_kwh"] == 0.0


def test_build_series_year_month_buckets():
    from ems.reporting import build_series

    jan1 = datetime(2026, 1, 1, 0, 0, tzinfo=AMS)
    ts = datetime(2026, 3, 10, 12, 0, tzinfo=AMS).astimezone(UTC)
    raw = [{"ts": ts.isoformat(), "grid_power_w": 4000.0, "solar_power_w": 0.0,
            "battery_power_w": 0.0, "ev_power_w": 4000.0, "soc_pct": 50.0}]
    der = [{"ts": ts.isoformat(), "house_load_w": 4000.0, "non_ev_load_w": 0.0}]
    buckets = build_series(raw, der, period="year", start=jan1,
                           end=datetime(2027, 1, 1, tzinfo=AMS), tz=AMS)
    assert len(buckets) == 12
    assert abs(buckets[2]["car_kwh"] - 1.0) < 1e-9  # March
    assert buckets[0]["samples"] == 0


def test_build_series_from_daily_energy_sums_days_into_months():
    # BACKLOG B-49 §4: the year view built from the daily_energy rollup instead of raw iteration.
    jan1 = datetime(2026, 1, 1, tzinfo=AMS)
    daily_rows = [
        {"date": "2026-03-10", "solar_kwh": 5.0, "non_ev_load_kwh": 8.0, "ev_kwh": 1.0,
         "grid_import_kwh": 3.0, "grid_export_kwh": 1.0, "coverage": 1.0},
        {"date": "2026-03-11", "solar_kwh": 4.0, "non_ev_load_kwh": 7.0, "ev_kwh": 0.5,
         "grid_import_kwh": 2.0, "grid_export_kwh": 0.5, "coverage": 1.0},
        {"date": "2026-07-01", "solar_kwh": 9.0, "non_ev_load_kwh": 6.0, "ev_kwh": 0.0,
         "grid_import_kwh": 0.0, "grid_export_kwh": 3.0, "coverage": 1.0},
    ]
    buckets = build_series_from_daily_energy(
        daily_rows, start=jan1, end=datetime(2027, 1, 1, tzinfo=AMS), tz=AMS)
    assert len(buckets) == 12  # a stable 12-month axis, same shape as build_series(period="year")
    march = buckets[2]
    assert abs(march["solar_kwh"] - 9.0) < 1e-9        # 5.0 + 4.0
    assert abs(march["house_kwh"] - 15.0) < 1e-9       # 8.0 + 7.0 (non_ev_load_kwh)
    assert abs(march["car_kwh"] - 1.5) < 1e-9          # 1.0 + 0.5 (ev_kwh)
    assert abs(march["grid_import_kwh"] - 5.0) < 1e-9
    assert abs(march["grid_export_kwh"] - 1.5) < 1e-9
    assert march["samples"] == 2                       # two contributing days
    july = buckets[6]
    assert abs(july["solar_kwh"] - 9.0) < 1e-9
    assert july["samples"] == 1
    # An empty month reports an honest all-zero bucket, not a missing one.
    assert buckets[0] == {
        "start": buckets[0]["start"], "grid_import_kwh": 0.0, "grid_export_kwh": 0.0,
        "house_kwh": 0.0, "car_kwh": 0.0, "solar_kwh": 0.0, "samples": 0,
    }
    assert buckets[0]["start"].startswith("2026-01-01")


def test_build_series_from_daily_energy_ignores_rows_outside_the_year_and_bad_dates():
    jan1 = datetime(2026, 1, 1, tzinfo=AMS)
    daily_rows = [
        {"date": "2025-12-31", "solar_kwh": 99.0, "coverage": 1.0},  # previous year → dropped
        {"date": "not-a-date", "solar_kwh": 99.0, "coverage": 1.0},  # malformed → dropped
        {"date": "2026-05-05", "solar_kwh": 2.0, "coverage": 1.0},
    ]
    buckets = build_series_from_daily_energy(
        daily_rows, start=jan1, end=datetime(2027, 1, 1, tzinfo=AMS), tz=AMS)
    assert sum(b["solar_kwh"] for b in buckets) == 2.0
    assert buckets[4]["solar_kwh"] == 2.0  # May


def test_build_series_from_daily_energy_zero_coverage_day_does_not_count_as_a_sample():
    jan1 = datetime(2026, 1, 1, tzinfo=AMS)
    daily_rows = [{"date": "2026-02-14", "solar_kwh": 0.0, "coverage": 0.0}]
    buckets = build_series_from_daily_energy(
        daily_rows, start=jan1, end=datetime(2027, 1, 1, tzinfo=AMS), tz=AMS)
    assert buckets[1]["samples"] == 0  # February


def _seed_prices(db: str) -> None:
    async def go():
        store = HistoryStore(db)
        await store.init()
        await store.upsert_price_slots([
            (PAST.astimezone(UTC).isoformat(), 0.20),
            ((PAST + timedelta(hours=6)).astimezone(UTC).isoformat(), 0.40),
        ])
    asyncio.run(go())


def test_report_endpoint_includes_series(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    _seed(db)
    with TestClient(_app(db)) as c:
        b = c.get("/api/report?period=day&date=2026-06-28").json()
    assert len(b["series"]) == 96
    noon = next(s for s in b["series"] if s["start"] == PAST.astimezone(UTC).isoformat())
    assert abs(noon["grid_export_kwh"] - 0.167) < 1e-9  # bounded 10-minute observed hold
    assert abs(noon["house_kwh"] - 0.167) < 1e-9


def _seed_2025_day_with_rollup(db: str) -> None:
    """One day of raw+derived history in a fully-PAST year (2025), plus its materialized
    observation + daily_energy rollup — so a year-period /api/report over 2025 has a real rollup
    row to pre-aggregate from (BACKLOG B-49 §4)."""
    async def go():
        store = HistoryStore(db)
        await store.init()
        day_start = datetime(2025, 3, 10, tzinfo=AMS)
        ts = day_start + timedelta(hours=12)
        await store.record(ts.isoformat(), RawSample(-1000, 3000, -1000, 0.0, 50.0),
                           DerivedSample(1000, 1000))
        await materialize_observations(store, day_start, day_start + timedelta(days=1))
        await materialize_daily_energy(store, day_start, day_start + timedelta(days=1))
    asyncio.run(go())


def test_report_endpoint_year_series_comes_from_daily_energy_rollup(tmp_path, monkeypatch):
    # BACKLOG B-49 §4: for period=year, the SERIES is built from the daily_energy rollup (one
    # query, ~365 rows) instead of build_series() re-iterating the window's raw/derived rows a
    # second time. day/week/month must be UNCHANGED (still build_series over the raw rows).
    db = str(tmp_path / "ems.sqlite")
    _seed_2025_day_with_rollup(db)

    calls = {"daily_energy_between": 0, "build_series": 0}
    orig_daily_energy_between = HistoryStore.daily_energy_between

    async def counting_daily_energy_between(self, *a, **kw):
        calls["daily_energy_between"] += 1
        return await orig_daily_energy_between(self, *a, **kw)

    monkeypatch.setattr(HistoryStore, "daily_energy_between", counting_daily_energy_between)
    orig_build_series = api_mod.build_series

    def counting_build_series(*a, **kw):
        calls["build_series"] += 1
        return orig_build_series(*a, **kw)

    monkeypatch.setattr(api_mod, "build_series", counting_build_series)

    with TestClient(_app(db)) as c:
        year = c.get("/api/report?period=year&date=2025-06-15").json()
        c.get("/api/report?period=day&date=2025-03-10").json()

    # Year series still comes from the rollup (one read). Boot catch-up (F-48) reads the
    # last-7 window once, and the day request reads coverage once to stamp `provisional`.
    assert calls["daily_energy_between"] == 3
    assert calls["build_series"] == 1          # only the day request used the raw-iteration path
    assert len(year["series"]) == 12
    march = year["series"][2]
    assert abs(march["solar_kwh"] - 0.75) < 1e-9  # 3000 W solar for one 15-min slot
    assert march["samples"] == 1                  # one contributing day that month


def _seed_year_contradiction(db: str) -> None:
    """F2 setup: 200 full daily_energy rollup rows across a PAST year (2025) — the never-purged
    year evidence — plus raw for only ONE day that, on its own, gives a totally different
    flows-based self-consumption/CO₂ (the 90-day-purged-raw situation a year view faces). The
    rollup's full-year self-consumption is 90% and CO₂-avoided 75%; the lone raw day (pure grid
    import, no solar) alone would score ~0%."""
    async def go():
        store = HistoryStore(db)
        await store.init()
        # A lone raw day: 800 W grid import at noon, no solar/battery → flows self-consumption ~0.
        ts = datetime(2025, 6, 15, 12, 0, tzinfo=AMS)
        await store.record(ts.isoformat(), RawSample(800, 0, 0, 0.0, 50.0), DerivedSample(800, 800))
        await store.upsert_price_slots([(ts.astimezone(UTC).isoformat(), 0.25)])
        await store.close()
        # 200 identical rollup rows: solar 10 / load 8 (home 8, car 0) / import 2 / export 1 kWh.
        async with aiosqlite.connect(db) as raw_db:
            day = date(2025, 1, 1)
            for _ in range(200):
                await raw_db.execute(
                    "INSERT OR REPLACE INTO daily_energy (date, solar_kwh, load_kwh, "
                    "non_ev_load_kwh, ev_kwh, grid_import_kwh, grid_export_kwh, "
                    "battery_charge_kwh, battery_discharge_kwh, coverage) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (day.isoformat(), 10.0, 8.0, 8.0, 0.0, 2.0, 1.0, 0.0, 0.0, 1.0))
                day += timedelta(days=1)
            await raw_db.commit()
    asyncio.run(go())


def test_report_year_scores_use_full_year_rollup_not_purged_raw(tmp_path):
    # F2: for period=year, self-consumption and CO₂ come from the never-purged daily_energy rollup
    # (full year), NOT the raw window (only partially retained). best_price stays raw-window-based
    # but is LABELED, and the flows/Sankey block carries a window_note the frontend renders.
    db = str(tmp_path / "ems.sqlite")
    _seed_year_contradiction(db)
    with TestClient(_app(db)) as c:
        year = c.get("/api/report?period=year&date=2025-06-15").json()
        month = c.get("/api/report?period=month&date=2025-06-15").json()

    scores = {s["key"]: s for s in year["scores"]}
    # Full-year totals: solar 2000, export 200 ⇒ 90% kept; import 400 vs load 1600 ⇒ 75% avoided.
    assert scores["self_consumption"]["value"] == 90.0
    assert scores["co2"]["value"] == 75.0
    # best_price stays raw-window-based, now explicitly labeled as such.
    assert "last 90 days" in scores["best_price"]["explanation"]
    assert "slot prices needed" in scores["best_price"]["explanation"]
    # The flows/Sankey block carries the window caption (raw window, not the full year).
    assert year["flows"]["window_note"] == "last 90 days"

    # Month view is UNCHANGED: no window_note, scores from the raw window as before.
    assert month["flows"].get("window_note") is None


def _pin_net_metering(db: str) -> None:
    """Hand-computed finance € below assume saldering; pin past E-11 spot_minus_tax default."""
    async def go():
        store = SettingsStore(db)
        await store.init()
        await store.set_many({"prices.export_price_model": "net_metering"})
        await store.close()
    asyncio.run(go())


def test_finance_endpoint_computes_and_persists_rollup(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    _seed(db)
    _seed_prices(db)
    _pin_net_metering(db)
    with TestClient(_app(db)) as c:
        b = c.get("/api/finance?period=day&date=2026-06-28").json()
    assert len(b["days"]) == 1
    d = b["days"][0]
    assert d["day"] == "2026-06-28" and d["has_data"] is True
    assert d["price_coverage"] == 1.0
    # Isolated recorder rows own a bounded 10 minutes, not a full 15-minute reporting bucket.
    assert abs(d["grid_cost_eur"] - (-0.01)) < 1e-9
    assert d["battery_cost_eur"] == 0.0
    assert abs(d["saved_eur"] - (-0.03)) < 1e-9  # honest negative: stored solar it could export
    assert abs(b["totals"]["saved_eur"] - (-0.03)) < 1e-9

    async def rollup():
        store = HistoryStore(db)
        return await store.daily_finance_between("2026-06-28", "2026-06-29")
    rows = asyncio.run(rollup())
    assert len(rows) == 1 and rows[0]["data"]["saved_eur"] == -0.03  # completed day persisted


def test_recent_week_crosses_month_boundary(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    _seed(db)
    with TestClient(_app(db)) as c:
        b = c.get("/api/finance?period=week&rolling=true&date=2026-07-02").json()
    assert len(b["days"]) == 7
    assert (b["days"][0]["day"], b["days"][-1]["day"]) == ("2026-06-26", "2026-07-02")


def test_finance_endpoint_week_totals_and_empty_days(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    _seed(db)
    _seed_prices(db)
    _pin_net_metering(db)
    with TestClient(_app(db)) as c:
        b = c.get("/api/finance?period=week&date=2026-06-28").json()
    assert len(b["days"]) == 7  # Mon..Sun of that week (all in the past)
    with_data = [d for d in b["days"] if d["has_data"]]
    assert [d["day"] for d in with_data] == ["2026-06-28"]
    assert abs(b["totals"]["saved_eur"] - (-0.03)) < 1e-9
    assert b["totals"]["days_with_prices"] == 1


def test_report_endpoint_carries_costs_block(tmp_path):
    """Insights redesign: /api/report gains an additive `costs` block (kWh per consumer, euros
    where prices are stored); the year view and future windows carry none."""
    db = str(tmp_path / "ems.sqlite")
    _seed(db)
    with TestClient(_app(db)) as c:
        day = c.get("/api/report?period=day&date=2026-06-28").json()
        year = c.get("/api/report?period=year&date=2026-06-28").json()
        future = c.get("/api/report?period=day&date=2099-01-01").json()
    costs = day["costs"]
    assert costs["used_kwh"] > 0
    assert {c["key"] for c in costs["by_consumer"]} <= {"car", "base", "house"}
    assert isinstance(costs["expensive_moments"], list)
    assert year["costs"] is None
    assert future["costs"] is None
