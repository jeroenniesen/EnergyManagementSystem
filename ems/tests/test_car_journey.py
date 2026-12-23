"""Advisory single-EV journey planner: economics, limits, data gaps, partial quarters and DST."""

import json
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from ems.planner.car_journey import journey

AMS = ZoneInfo("Europe/Amsterdam")
T0 = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
Q = timedelta(minutes=15)


def quarters(n=96, start=T0, **over):
    out = []
    for i in range(n):
        q = {
            "start": start + i * Q,
            "buy": 0.30,
            "sell": 0.05,
            "solar_w": 0,
            "house_w": 0,
            "battery_w": 0,
        }
        q.update({k: v(i) if callable(v) else v for k, v in over.items()})
        out.append(q)
    return out


def run(qs, **kw):
    args = {
        "now": T0,
        "deadline": T0 + timedelta(hours=24),
        "soc_pct": 50.0,
        "target_pct": 80.0,
        "capacity_kwh": 60.0,
        "efficiency": 1.0,
        "max_w": 11000,
        "phases": None,
        "grid_limit_w": None,
        "quarters": qs,
    }
    args.update(kw)
    return journey(**args)


def at(iso: str) -> datetime:
    return datetime.fromisoformat(iso)


def test_met_when_already_at_target():
    r = run(quarters(), soc_pct=85.0)
    assert r["status"] == "met"
    assert r["windows"] == [] and r["finish_at"] is None
    assert r["end_pct"] == 85.0 and r["cost_eur"] == 0.0 and r["grid_kwh"] == 0.0


def test_picks_cheapest_quarters_at_full_power():
    r = run(quarters(buy=lambda i: 0.10 if 40 <= i < 50 else 0.40))
    assert r["status"] == "planned"
    [w] = r["windows"]
    assert at(w["start"]) == T0 + 40 * Q and w["source"] == "grid" and w["power_w"] == 11000
    assert (at(w["end"]) - (T0 + 46 * Q)).total_seconds() == pytest.approx(1.5 / 11 * 3600, abs=1)
    assert r["finish_at"] == w["end"] and r["ready_by"] == (T0 + timedelta(hours=24)).isoformat()
    assert r["grid_kwh"] == pytest.approx(18.0) and r["cost_eur"] == pytest.approx(1.8)
    assert r["end_pct"] == 80.0 and w["end_pct"] == 80.0


def test_solar_surplus_beats_cheap_grid():
    qs = quarters(
        buy=lambda i: 0.10 if i < 16 else 0.30,
        solar_w=lambda i: 5000 if 40 <= i < 64 else 0,
        house_w=1000,
    )
    r = run(qs)
    [w] = r["windows"]
    assert w["source"] == "solar" and w["power_w"] == 4000 and at(w["start"]) == T0 + 40 * Q
    assert r["solar_kwh"] == pytest.approx(18.0) and r["grid_kwh"] == 0.0 and r["cost_eur"] == 0.0


def test_negative_export_price_soaks_up_solar():
    qs = quarters(
        buy=0.01,
        sell=lambda i: -0.02 if 40 <= i < 60 else 0.05,
        solar_w=lambda i: 4000 if 40 <= i < 60 else 0,
    )
    r = run(qs, capacity_kwh=100.0, target_pct=52.0)
    [w] = r["windows"]
    assert (
        w["source"] == "solar"
        and at(w["start"]) == T0 + 40 * Q
        and r["solar_kwh"] == pytest.approx(2.0)
    )


def test_negative_buy_price_is_used_first():
    r = run(
        quarters(buy=lambda i: -0.05 if 60 <= i < 64 else 0.30), capacity_kwh=100.0, target_pct=52.0
    )
    [w] = r["windows"]
    assert at(w["start"]) == T0 + 60 * Q and w["power_w"] == 11000
    assert r["cost_eur"] == pytest.approx(-0.1)


def test_ties_prefer_solar_then_earliest():
    qs = quarters(buy=0.10, sell=0.10, solar_w=lambda i: 4000 if 40 <= i < 60 else 0)
    r = run(qs, capacity_kwh=100.0, target_pct=52.0)
    [w] = r["windows"]
    assert w["source"] == "solar" and at(w["start"]) == T0 + 40 * Q and at(w["end"]) == T0 + 42 * Q
    flat = run(quarters(buy=0.10), capacity_kwh=100.0, target_pct=52.0)
    assert at(flat["windows"][0]["start"]) == T0


def test_grid_limit_counts_house_and_planned_battery_charge():
    qs = quarters(house_w=2000, battery_w=1000)
    r = run(qs, grid_limit_w=5000, target_pct=51.0)
    assert {w["power_w"] for w in r["windows"]} == {2000}
    assert r["status"] == "planned" and r["grid_kwh"] == pytest.approx(0.6)


def test_planned_battery_charge_takes_solar_first():
    qs = quarters(solar_w=lambda i: 5000 if i in (10, 11) else 0, house_w=1000, battery_w=3000)
    r = run(qs, capacity_kwh=100.0, target_pct=50.5)
    [w] = r["windows"]
    assert w["source"] == "solar" and w["power_w"] == 1000 and r["solar_kwh"] == pytest.approx(0.5)


def test_home_battery_never_discharges_into_car():
    r = run(quarters(house_w=1000, battery_w=-3000), grid_limit_w=4000, target_pct=51.0)
    assert {w["power_w"] for w in r["windows"]} == {3000}
    assert r["grid_kwh"] + r["solar_kwh"] == pytest.approx(0.6)


def test_min_six_amps_mixes_solar_and_grid():
    qs = quarters(solar_w=lambda i: 1000 if 40 <= i < 44 else 0)
    r = run(qs, phases=1, target_pct=51.0)
    [w] = r["windows"]
    assert w["source"] == "mixed" and w["power_w"] == 1380 and w["phases"] == 1
    assert r["solar_kwh"] == pytest.approx(0.4348, abs=1e-3)
    assert r["grid_kwh"] == pytest.approx(0.1652, abs=1e-3)
    assert r["cost_eur"] == pytest.approx(0.05, abs=1e-3)


def test_cap_below_min_current_cannot_charge():
    r = run(quarters(), phases=3, grid_limit_w=3000)
    assert r["status"] == "shortfall" and r["windows"] == []
    assert r["end_pct"] == 50.0 and r["finish_at"] is None


def test_normal_prefers_known_prices_immediate_takes_earliest():
    qs = quarters(buy=lambda i: None if i < 48 else 0.20)
    normal = run(qs)
    assert at(normal["windows"][0]["start"]) == T0 + 48 * Q and normal["cost_eur"] == pytest.approx(
        3.6
    )
    now = run(qs, immediate=True)
    assert now["status"] == "planned" and at(now["windows"][0]["start"]) == T0
    assert now["cost_eur"] is None and now["windows"][0]["cost_eur"] is None
    assert at(now["finish_at"]) < at(normal["finish_at"])


def test_unknown_prices_fill_in_when_known_ones_run_out():
    r = run(quarters(buy=lambda i: 0.20 if i < 4 else None))
    assert (
        r["status"] == "planned" and r["cost_eur"] is None and r["grid_kwh"] == pytest.approx(18.0)
    )


def test_missing_forecast_counts_as_no_solar():
    r = run(quarters(solar_w=None, house_w=None, battery_w=None), target_pct=51.0)
    assert r["status"] == "planned" and r["solar_kwh"] == 0.0


def test_incomplete_when_data_does_not_cover_window():
    r = run(quarters(n=4))
    assert r["status"] == "incomplete" and r["finish_at"] is None
    assert r["grid_kwh"] == pytest.approx(11.0) and r["end_pct"] == 68.3


def test_shortfall_with_full_coverage():
    r = run(quarters(), max_w=100)
    assert r["status"] == "shortfall" and r["end_pct"] == 54.0 and r["finish_at"] is None


def test_deadline_in_past_is_shortfall():
    r = run(quarters(), deadline=T0 - Q)
    assert r["status"] == "shortfall" and r["windows"] == []


def test_partial_first_and_last_quarters():
    now, deadline = T0 + timedelta(minutes=7.5), T0 + timedelta(minutes=37.5)
    r = run(quarters(n=3), now=now, deadline=deadline, max_w=4000)
    [w] = r["windows"]
    assert w["start"] == now.isoformat() and w["end"] == deadline.isoformat()
    assert r["grid_kwh"] == pytest.approx(2.0) and r["status"] == "shortfall"


def test_dst_fall_back_uses_all_28_quarters():
    now, deadline = (
        datetime(2026, 10, 25, 0, 0, tzinfo=AMS),
        datetime(2026, 10, 25, 6, 0, tzinfo=AMS),
    )
    qs = [
        {
            "start": (now.astimezone(UTC) + i * Q).astimezone(AMS),
            "buy": 0.2,
            "sell": 0.0,
            "solar_w": 0,
            "house_w": 0,
            "battery_w": 0,
        }
        for i in range(28)
    ]
    r = run(qs, now=now, deadline=deadline, soc_pct=0.0, target_pct=100.0, max_w=4000)
    [w] = r["windows"]
    assert w["start"] == "2026-10-25T00:00:00+02:00" and w["end"] == "2026-10-25T06:00:00+01:00"
    assert r["grid_kwh"] == pytest.approx(28.0) and r["status"] == "shortfall"


def test_efficiency_raises_wall_energy():
    r = run(quarters(), efficiency=0.9)
    assert r["grid_kwh"] == pytest.approx(20.0) and r["end_pct"] == 80.0


def test_input_order_and_out_of_window_quarters_do_not_matter():
    qs = quarters(n=100, start=T0 - 4 * Q, buy=lambda i: 0.10 + (i % 7) / 100)
    assert run(list(reversed(qs))) == run(qs)


def test_json_serializable_and_shape():
    r = run(quarters(solar_w=lambda i: 3000 if 40 <= i < 50 else 0), phases=3, grid_limit_w=17000)
    json.dumps(r)
    assert set(r) == {
        "status",
        "ready_by",
        "finish_at",
        "latest_start",
        "target_pct",
        "end_pct",
        "grid_kwh",
        "solar_kwh",
        "cost_eur",
        "windows",
    }
    for w in r["windows"]:
        assert set(w) == {
            "start",
            "end",
            "source",
            "pv_w",
            "battery_w",
            "house_w",
            "power_w",
            "phases",
            "solar_kwh",
            "grid_kwh",
            "end_pct",
            "cost_eur",
        }
        assert w["phases"] == 3 and w["power_w"] >= 4140


@pytest.mark.parametrize(
    "bad",
    [
        {"now": datetime(2026, 12, 18, 12, 0)},
        {"phases": 2},
        {"efficiency": 0.0},
        {"capacity_kwh": 0.0},
    ],
)
def test_rejects_invalid_arguments(bad):
    with pytest.raises(ValueError):
        run(quarters(), **bad)


def test_immediate_partial_solar_slot_does_not_wait_for_surplus():
    qs = quarters(n=1, solar_w=2000)
    plan = run(qs, max_w=6000, target_pct=50.5, immediate=True)
    assert at(plan["finish_at"]) == T0 + timedelta(minutes=3)
    assert plan["grid_kwh"] == pytest.approx(0.2)
