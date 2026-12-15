"""Where the money went (Insights redesign): cost per consumer, always-on load, expensive moments.
Pure — canned raw rows + price slots, no hardware."""
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from ems.cost_insights import cost_insights
from ems.tariffs import TariffPolicy

UTC0 = datetime(2026, 12, 8, 0, 0, tzinfo=UTC)  # a winter Tuesday; UTC == local-1h
TZ = ZoneInfo("UTC")
Q = timedelta(minutes=15)


@dataclass(frozen=True)
class P:
    start: datetime
    eur_per_kwh: float
    origin: str = "live"


def _flat_day(over=None):
    """96 quarters of 150 W house load from the grid; `over` maps quarter index → row patch."""
    rows = []
    for i in range(96):
        row = {"ts": (UTC0 + Q * i).isoformat(), "grid_power_w": 150.0, "battery_power_w": 0.0,
               "solar_power_w": 0.0, "ev_power_w": 0.0}
        row.update((over or {}).get(i, {}))
        rows.append(row)
    return rows


def _prices(day_price=0.20, dear=(68, 80), dear_price=0.40, cheap=(92, 96), cheap_price=0.10,
            days=2):
    out = []
    for i in range(96 * days):
        idx = i % 96
        p = day_price
        if dear[0] <= idx < dear[1]:
            p = dear_price
        if cheap[0] <= idx < cheap[1] or idx < 20:
            p = cheap_price
        out.append(P(UTC0 + Q * i, p))
    return out


def _run(rows, prices, **kw):
    return cost_insights(rows, prices, start=UTC0, end=UTC0 + timedelta(days=1), tz=TZ, **kw)


def test_empty_window_is_none():
    assert _run([], _prices()) is None


def test_always_on_load_from_night_and_costs_add_up():
    out = _run(_flat_day(), _prices())
    assert out["base_load_w"] == pytest.approx(150.0)
    by = {c["key"]: c for c in out["by_consumer"]}
    assert "car" not in by  # no car charging → no car line
    assert by["base"]["kwh"] == pytest.approx(3.6, abs=0.01)
    assert sum(c["eur"] for c in out["by_consumer"]) == pytest.approx(out["used_eur"], abs=0.02)
    tip = next(t for t in out["tips"] if t["id"] == "base_load")
    assert tip["base_load_w"] == 150
    assert tip["year_eur"] > 0


def test_car_charging_in_dear_hours_is_a_moment_with_cheaper_alternative():
    # Car draws 8 kW (2 kWh / quarter) from the grid in the dear 17:00-18:00 block.
    over = {i: {"grid_power_w": 8150.0, "ev_power_w": 8000.0} for i in range(68, 72)}
    out = _run(_flat_day(over), _prices())
    car = next(c for c in out["by_consumer"] if c["key"] == "car")
    assert car["kwh"] == pytest.approx(8.0, abs=0.01)
    assert car["eur"] == pytest.approx(3.2, abs=0.01)  # 8 kWh × €0.40
    m = out["expensive_moments"][0]
    assert m["source"] == "car"
    assert m["kwh"] == pytest.approx(8.0, abs=0.01)
    assert m["eur"] == pytest.approx(3.2, abs=0.01)
    assert m["alt_eur"] == pytest.approx(0.8, abs=0.01)  # 23:00 at €0.10
    assert m["delta_eur"] == pytest.approx(2.4, abs=0.01)
    assert m["alt_start"] == (UTC0 + Q * 92).isoformat()


def test_battery_energy_costs_what_it_cost_to_store():
    # Charge 4 kWh from the grid at night (€0.10), then the battery serves the car in dear hours.
    over = {i: {"grid_power_w": 4150.0, "battery_power_w": -4000.0} for i in range(4, 8)}
    over.update({i: {"grid_power_w": 150.0, "battery_power_w": 4000.0, "ev_power_w": 4000.0}
                 for i in range(68, 72)})
    out = _run(_flat_day(over), _prices())
    car = next(c for c in out["by_consumer"] if c["key"] == "car")
    # 4 kWh at the €0.10 it cost to store (plus its share of the 150 W grid draw at €0.40 in
    # the same quarters), far from the €1.60 the dear hour would have cost.
    assert 0.40 <= car["eur"] <= 0.46


def test_solar_is_free():
    over = {i: {"grid_power_w": 0.0, "solar_power_w": 150.0} for i in range(40, 60)}
    out = _run(_flat_day(over), _prices())
    grid_only = _run(_flat_day(), _prices())
    assert out["used_eur"] < grid_only["used_eur"]
    assert out["used_kwh"] == pytest.approx(grid_only["used_kwh"], abs=0.01)


def test_no_prices_keeps_kwh_without_euros():
    out = _run(_flat_day(), [])
    assert out["has_prices"] is False
    assert out["used_eur"] is None
    assert all(c["eur"] is None for c in out["by_consumer"])
    assert out["expensive_moments"] == []


def test_tariff_import_fee_is_applied():
    plain = _run(_flat_day(), _prices())
    fee = _run(_flat_day(), _prices(), policy=TariffPolicy(False, 0.10, 0.0))
    assert fee["used_eur"] == pytest.approx(plain["used_eur"] + 3.6 * 0.10, abs=0.02)


def test_small_moments_are_dropped():
    # 0.2 kWh in a dear quarter saves < €0.25 → not a moment.
    over = {68: {"grid_power_w": 950.0, "ev_power_w": 800.0}}
    out = _run(_flat_day(over), _prices())
    assert out["expensive_moments"] == []


def test_unpriced_quarters_do_not_inflate_the_battery_unit_cost():
    # Charge 4 kWh at €0.10, drain it all during unpriced quarters, top up 0.1 kWh of free
    # solar, then discharge that into the house in a priced quarter: it must not be costed at
    # the leftover €0.40 / 0.1 kWh = €4 per kWh.
    over = {i: {"grid_power_w": 4150.0, "battery_power_w": -4000.0} for i in range(4, 8)}
    over.update({i: {"grid_power_w": -3850.0, "battery_power_w": 4000.0} for i in range(40, 44)})
    over[50] = {"grid_power_w": 150.0, "solar_power_w": 400.0, "battery_power_w": -400.0}
    over[60] = {"grid_power_w": -250.0, "battery_power_w": 400.0}
    prices = [p for p in _prices() if not (36 <= (p.start - UTC0) // Q < 56)]
    out = _run(_flat_day(over), prices)
    grid_only = dict(over)
    grid_only[60] = {}  # the same 150 W in quarter 60 drawn from the grid instead
    ref = _run(_flat_day(grid_only), prices)
    # Free solar via the battery is at most as dear as the grid quarter (no leftover €0.40).
    assert out["used_eur"] <= ref["used_eur"] + 0.005
