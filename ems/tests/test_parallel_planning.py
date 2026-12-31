"""Simulations use frozen observations. No device, service or network fixtures."""

import asyncio
import json
import sqlite3
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from ems.detectors import evening_peak_risk, projected_level_at
from ems.domain import BatteryIntent, RawSample
from ems.planner.parallel import car_trial, compare, observation
from ems.planner.projection import ProjectedSlot
from ems.settings import defaults
from ems.sources.live import HomeWizardMeter, LiveSource
from ems.storage.history import HistoryStore
from ems.web.household import replay_summary

ZONE = ZoneInfo("Europe/Amsterdam")
NOW = datetime(2027, 4, 14, 11, 15, tzinfo=UTC)
STEP = timedelta(minutes=15)
CFG = defaults() | {
    "control.grid_fuse": "3x25",
    "strategy.mode": "winter",
    "battery.usable_kwh": 10,
    "planner.round_trip_efficiency": 1,
    "prices.export_price_model": "fixed",
    "prices.fixed_feed_in_eur_per_kwh": 0.06,
}


def reading(lines=(12, 15, 16), battery=0, grid=12000):
    return (
        RawSample(grid, 0, battery, 11000, 12, phase_current_a=lines),
        NOW,
        {"grid", "battery", "ev"},
    )


def projection(count=120, sun=0):
    times = [NOW + n * STEP for n in range(count)]
    peaks = {16, 17, 112, 113}
    return dict(
        now=NOW,
        current_soc=12,
        floor_pct=10,
        bought_today=0,
        throughput=(0.0, 0.0),
        strategy="winter",
        projected=[
            ProjectedSlot(
                t,
                BatteryIntent.HOLD_RESERVE,
                12,
                0,
                0,
                sun if 78 <= n <= 100 else 0,
                2000 if n in peaks else 400,
            )
            for n, t in enumerate(times)
        ],
        tier_by={t: "expensive" for n, t in enumerate(times) if n in peaks},
        solar_slots=set(times),
        price_by={
            t: 0.50 if n in peaks else (0.05 if n in (1, 98) else 0.25) for n, t in enumerate(times)
        },
    )


def vehicle(prices, *, phases=3, solar=0, house=0, pct=55):
    return dict(
        now=NOW,
        deadline=NOW + len(prices) * STEP,
        phases=phases,
        soc_pct=50,
        target_pct=pct,
        capacity_kwh=55,
        efficiency=1,
        max_w=11000,
        grid_limit_w=17250,
        quarters=[
            dict(
                start=NOW + n * STEP,
                solar_w=solar if n == 0 else 0,
                house_w=house,
                battery_w=0,
                sell=0.06,
                buy=p,
            )
            for n, p in enumerate(prices)
        ],
    )


def test_p1_is_inclusive_and_phases_are_never_inferred():
    assert observation(NOW, reading(), CFG)["charge_room_w"] == 2070
    assert observation(NOW, reading(battery=-1000), CFG)["charge_room_w"] == 3070
    assert observation(NOW, reading(lines=(25, 2, 2)), CFG)["charge_room_w"] == 0
    assert observation(NOW, reading(lines=(26, 2, 2)), CFG)["status"] == "over"
    total = observation(NOW, reading(lines=(), grid=15000), CFG)
    assert total["status"] == "total_only" and total["charge_room_w"] == 2250
    assert observation(NOW + timedelta(minutes=6), reading(), CFG) == {"status": "stale"}
    assert observation(NOW - STEP, reading(), CFG) == {"status": "stale"}
    assert observation(NOW, reading(), defaults())["status"] == "unknown_limit"


def test_lines_are_read_once_and_never_reused():
    payloads = iter(
        [
            {
                "active_power_w": 90,
                "active_current_l1_a": 2,
                "active_current_l2_a": 5,
                "active_current_l3_a": 9,
            },
            {"active_power_w": 90, "active_current_l1_a": "bad"},
        ]
    )
    source = LiveSource(p1=HomeWizardMeter("192.0.2.1", http_get=lambda _: next(payloads)))
    assert source.read_sample()[0].phase_current_a == (2, 5, 9)
    assert source.read_sample()[0].phase_current_a == ()


def test_only_available_solar_can_cover_each_peak_and_idle_has_no_credit():
    sunny = projection(sun=6000)
    frozen = deepcopy(sunny)
    a = compare(NOW, ZONE, sunny, CFG, reading())
    b = compare(NOW, ZONE, projection(), CFG, reading())
    assert sunny == frozen
    assert a["baseline"]["end_pct"] == 12
    assert a["trial"]["purchases"] == [[(NOW + STEP).isoformat(), 0.8]]
    assert b["trial"]["purchases"] == a["trial"]["purchases"] + [[(NOW + 98 * STEP).isoformat(), 1]]
    assert a["trial"]["peak_grid_kwh"] == b["trial"]["peak_grid_kwh"] == 0
    assert a["trial"]["min_pct"] >= 10
    assert "model_cost_eur" not in a
    assert a["trial"]["export_kwh"] < a["baseline"]["export_kwh"]


def test_caps_missing_data_and_protected_schedule():
    fp = projection()
    assert compare(NOW, ZONE, fp | {"protected": True}, CFG, None)["status"] == "protected"
    waiting = compare(NOW, ZONE, fp, CFG | {"strategy.nightly_full": True}, None)
    assert waiting["status"] == "incomplete"
    assert compare(NOW, ZONE, fp | {"price_by": {}}, CFG, None)["status"] == "incomplete"
    capped = compare(NOW, ZONE, fp, CFG | {"planner.max_buy_eur_per_kwh": 0.04}, None)
    assert not capped["trial"]["purchases"]
    assert "model_cost_eur" not in capped
    budget = compare(NOW, ZONE, fp | {"bought_today": 12}, CFG, None)
    assert budget["trial"]["peak_grid_kwh"] >= 0.8


def test_unknown_phases_charge_only_actual_residual_pv_at_export_value():
    original = vehicle([0.30, 0.18], phases=None, solar=1000)
    frozen = deepcopy(original)
    _, new, provisional = car_trial(original, CFG, ZONE)
    assert provisional and new["windows"][0]["start"] == (NOW + STEP).isoformat()
    assert new["cost_eur"] == pytest.approx(0.495)
    assert frozen == original
    _, one, _ = car_trial(vehicle([0.30], phases=None, solar=1000), CFG, ZONE)
    assert one["solar_kwh"] == 0.25 and one["cost_eur"] == 0.765
    _, house, _ = car_trial(vehicle([0.30], solar=1000, house=1000), CFG, ZONE)
    assert house["solar_kwh"] == 0


def test_fewer_starts_without_missing_a_departure():
    a, b, provisional = car_trial(vehicle([0.18, 0.182, 0.18], pct=60), CFG, ZONE)
    assert not provisional and len(a["windows"]) == 2 and len(b["windows"]) == 1
    assert a["end_pct"] == b["end_pct"] == 60
    assert b["cost_eur"] - a["cost_eur"] <= 0.02


def test_estimated_prices_never_support_cost_claim():
    data = vehicle([0.2] * 95 + [0.08, None], pct=60)
    data["quarters"][-1]["sell"] = None
    report = compare(NOW, ZONE, projection(), CFG, reading(), data)
    assert report["status"] == "provisional"
    assert "model_cost_eur" not in report
    assert report["car"]["end_pct"][1] == 60
    assert "Laadstarts" in str(replay_summary(report, "nl", ZONE))
    assert "Charging starts" in str(replay_summary(report, "en", ZONE))


def test_peak_message_uses_local_date_across_midnight():
    now = datetime(2026, 12, 31, 21, tzinfo=ZONE)
    stamp = datetime(2026, 12, 31, 23, 15, tzinfo=UTC)
    warning = evening_peak_risk(10, 25, "high", stamp, now=now)
    assert warning["dedupe_key"] == "peak_risk:2027-01-01"
    assert "01-01 om 00:15" in warning["body"] and "vanavond" not in str(warning)
    assert evening_peak_risk(10, 25, "high", stamp, now=stamp) is None


def test_isolated_archive_cannot_overwrite_learning_or_previous_evidence(tmp_path):
    path = str(tmp_path / "local.sqlite")
    result = compare(NOW, ZONE, projection(), CFG, reading())

    async def run():
        store = HistoryStore(path)
        await store.init()
        await store.record_replay({"as_of": (NOW - timedelta(days=15)).isoformat()})
        await store.record_replay(result)
        await store.record_replay(result | {"status": "other"})
        await store.close()

    asyncio.run(run())
    with sqlite3.connect(path) as db:
        assert (
            json.loads(db.execute("SELECT report FROM household_replays").fetchone()[0]) == result
        )
        assert db.execute("SELECT COUNT(*) FROM household_replays").fetchone() == (1,)
        assert not db.execute("SELECT 1 FROM household_forecasts").fetchall()


def test_background_only_and_read_only_day_route(tmp_path, monkeypatch):
    from threading import Event

    from fastapi.testclient import TestClient

    from ems.tests.test_battery_plan_api import _app
    from ems.web import api

    db = str(tmp_path / "ems.sqlite")
    store = HistoryStore(db)
    saved = Event()
    writes = []
    original = store.record_replay

    async def record(report):
        await original(report)
        writes.append(report)
        saved.set()

    monkeypatch.setattr(store, "record_replay", record)
    monkeypatch.setattr(api, "_HOUSEHOLD_INTERVAL", 1)
    with TestClient(_app(tmp_path, store=store)) as client:
        assert saved.wait(timeout=5)
        assert writes[0]["status"] in ("provisional", "simulated")
        assert "car" not in writes[0]
        day = client.get("/api/battery-day?language=en").json()
        summary = day["household"]["replay"]
        assert summary["title"] == "How do the plans compare?"
        assert "purchases" not in str(summary)
        assert len(writes) == 1


def test_peak_level_at_partial_and_outside_projection():
    from dataclasses import replace

    fp = projection(2)
    fp["now"] += timedelta(minutes=5)
    fp["projected"][0] = replace(fp["projected"][0], soc_pct=22)
    assert projected_level_at(fp, NOW + timedelta(minutes=10)) == 17
    assert projected_level_at(fp, NOW + STEP) == 22
    assert projected_level_at(fp, NOW + 3 * STEP) is None


def test_quarter_is_opening_level_and_price_difference_only_at_equal_endpoints():
    from dataclasses import replace

    from ems.household_trial import forecast

    fp = projection(3)
    fp["projected"][0] = replace(fp["projected"][0], soc_pct=42)
    event = forecast(NOW, ZONE, fp, {"enabled": False}, {}, None)["plans"][0]["events"][0]
    assert event["levels"][(NOW + STEP).isoformat()]["home"] == 42
    good = compare(NOW, ZONE, fp, CFG, reading())
    assert good["model_cost_eur"] == [0.055, 0.055]
    assert "model_cost_eur" not in compare(NOW, ZONE, fp, defaults(), reading())


def test_car_only_added_once_and_does_not_mutate_tibber_plan():
    data = vehicle([0.12], pct=55) | {"include_export": True}
    original = deepcopy(data)
    report = compare(NOW, ZONE, projection(1), CFG, reading(), data)
    assert data == original
    assert report["baseline"]["over_slots"] == report["trial"]["over_slots"] == 0
    assert report["car"]["end_pct"] == [55, 55]
    # (0.4 kW non-EV + 11 kW EV) x 15 min x EUR 0.25, rounded to mills.
    assert report["model_cost_eur"] == pytest.approx([0.7125, 0.7125], abs=0.00051)


@pytest.mark.parametrize(
    "date", [datetime(2027, 3, 28, tzinfo=UTC), datetime(2027, 10, 31, tzinfo=UTC)]
)
def test_strategy_excludes_past_and_after_24_hours_across_dst(date):
    from dataclasses import replace

    fp = projection()
    times = [date + i * STEP for i in range(-10, 110)]
    fp.update(
        now=date,
        price_by={t: 0.10 if i % 2 else 0.50 for i, t in enumerate(times)},
        projected=[
            replace(p, start=t, solar_w=20000 if t < date or t >= date + timedelta(days=1) else 0)
            for t, p in zip(times, fp["projected"], strict=True)
        ],
        solar_slots=set(times),
    )
    assert compare(date, ZONE, fp, CFG | {"strategy.mode": "auto"}, None)["strategy"] == "winter"
    fp["projected"] = [replace(p, solar_w=2000) for p in fp["projected"]]
    assert compare(date, ZONE, fp, CFG | {"strategy.mode": "auto"}, None)["strategy"] == "summer"


def test_estimated_market_price_never_proves_parallel_savings():
    sunny = projection(sun=6000)
    dynamic = CFG | {"prices.export_price_model": "spot_minus_tax"}
    estimate = compare(NOW, ZONE, sunny, dynamic, reading())
    assert estimate["baseline"]["export_estimated"]
    assert estimate["status"] == "provisional" and "model_cost_eur" not in estimate
    sunny["market_by"] = dict.fromkeys(sunny["price_by"], 0)
    observed = compare(NOW, ZONE, sunny, dynamic, reading())
    assert not observed["baseline"]["export_estimated"]
