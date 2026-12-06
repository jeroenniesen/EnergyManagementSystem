"""Winter planner review fixes (B1, B2, B4, B5, B6, V5 + evening-reserve horizon).

Canned Dutch winter all-in price days and a realistic house profile (evening peak
1.4–1.8 kW). Pure planner calls — no hardware.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from ems.domain import BatteryIntent
from ems.planner.projection import (
    BatteryModel,
    evening_discharge_slots,
    project_energy,
)
from ems.planner.rule_based import (
    PlannerConfig,
    _ceiling_fn,
    merit_order_buy_count,
    plan_rule_based,
)
from ems.planner.schedule import PlanSlot
from ems.sources.prices import PriceSlot

AMS = ZoneInfo("Europe/Amsterdam")
CHARGE = BatteryIntent.GRID_CHARGE_TO_TARGET
DISCHARGE = BatteryIntent.DISCHARGE_FOR_LOAD
HOLD = BatteryIntent.HOLD_RESERVE

# Night dip, morning peak, midday dip, evening peak (€/kWh incl. tax).
DAY_A = [0.24, 0.23, 0.22, 0.21, 0.21, 0.22, 0.26, 0.33, 0.35, 0.30, 0.27, 0.25,
         0.23, 0.22, 0.24, 0.27, 0.31, 0.38, 0.40, 0.36, 0.31, 0.28, 0.26, 0.25]
# Midday dip cheaper than the night.
DAY_B = [0.26, 0.25, 0.25, 0.24, 0.24, 0.25, 0.28, 0.36, 0.37, 0.30, 0.25, 0.21,
         0.19, 0.19, 0.22, 0.27, 0.33, 0.40, 0.42, 0.38, 0.32, 0.29, 0.27, 0.26]
_LOAD_BY_HOUR = {
    0: 350, 1: 350, 2: 350, 3: 350, 4: 350, 5: 350, 6: 500, 7: 900, 8: 900, 9: 600,
    10: 500, 11: 500, 12: 600, 13: 500, 14: 500, 15: 600, 16: 800, 17: 1600, 18: 1800,
    19: 1400, 20: 1000, 21: 800, 22: 600, 23: 450,
}


def _day(hourly: list[float], day: int) -> list[PriceSlot]:
    return [
        PriceSlot(datetime(2026, 12, day, h, 15 * q, tzinfo=AMS), price)
        for h, price in enumerate(hourly) for q in range(4)
    ]


def _plan(prices, now, soc, cfg=None):
    load = {p.start: float(_LOAD_BY_HOUR[p.start.astimezone(AMS).hour]) for p in prices}
    return plan_rule_based(
        prices, now, cfg or PlannerConfig(), soc_pct=soc, load_w_by=load,
        usable_kwh=10.8, reserve_soc_pct=10.0, max_charge_w=4000.0,
    )


def _intent_at(plan, day: int, hour: int, minute: int = 0):
    t = datetime(2026, 12, day, hour, minute, tzinfo=AMS)
    return next(s for s in plan.slots if s.start == t).intent


def _charges(plan, day: int | None = None):
    return [
        s for s in plan.slots
        if s.intent is CHARGE and (day is None or s.start.astimezone(AMS).day == day)
    ]


def test_b1_morning_peak_survives_when_tomorrow_prices_are_known():
    """B1: the discharge budget is per local day; tomorrow cannot crowd out this morning."""
    two_days = _plan(_day(DAY_A, 7) + _day(DAY_A, 8), datetime(2026, 12, 7, 0, 1, tzinfo=AMS), 15)
    today_only = _plan(_day(DAY_A, 7), datetime(2026, 12, 7, 0, 1, tzinfo=AMS), 15)
    for plan in (two_days, today_only):
        assert _intent_at(plan, 7, 7, 30) is DISCHARGE
        assert _intent_at(plan, 7, 8, 30) is DISCHARGE
        assert _intent_at(plan, 7, 18, 0) is DISCHARGE
    # Same morning decision before and after Tibber publishes tomorrow (no 13:00 flip).
    assert two_days.target_soc == pytest.approx(today_only.target_soc)
    assert _intent_at(two_days, 8, 7, 30) is DISCHARGE


def test_b2_small_preserve_remainder_does_not_block_the_overnight_buy():
    """B2: 2 pp above reserve at 21:00 used to set max_buy from a €0.28 preserve slot."""
    tonight = list(DAY_A)
    tonight[22], tonight[23] = 0.27, 0.19
    tomorrow = list(DAY_A)
    tomorrow[0:5] = [0.19, 0.19, 0.22, 0.24, 0.24]
    prices = _day(tonight, 7) + _day(tomorrow, 8)
    now = datetime(2026, 12, 7, 21, 1, tzinfo=AMS)
    above = _plan(prices, now, 12.0)
    below = _plan(prices, now, 9.0)
    for plan in (above, below):
        night = [s for s in _charges(plan) if s.start < datetime(2026, 12, 8, 6, tzinfo=AMS)]
        assert night, "the €0.19 valley must be bought for tomorrow's peaks"
        assert all(s.target_soc > 70.0 for s in night)
    assert _intent_at(above, 8, 7, 30) is DISCHARGE
    assert _intent_at(above, 8, 18, 0) is DISCHARGE


def test_later_day_buy_has_its_own_setpoint_not_todays_soc():
    """Tomorrow's overnight slots used to carry today's target (= SoC now) and stop at once."""
    prices = _day(DAY_A, 7) + _day(DAY_A, 8)
    plan = _plan(prices, datetime(2026, 12, 7, 21, 1, tzinfo=AMS), 12.0)
    tomorrow = _charges(plan, 8)
    assert tomorrow
    assert plan.target_soc == pytest.approx(12.0)  # today: nothing to buy
    assert all(s.target_soc > 60.0 for s in tomorrow)


def test_b4_merit_order_ceiling_follows_the_marginal_kwh():
    """B4: a cheap extra peak only limits the kWh meant for it, not the dear ones."""
    ceiling = _ceiling_fn(PlannerConfig())
    # Dear 2 kWh @ €0.40, then 2 kWh @ €0.31. Buy candidates €0.22 ×4.
    n, marginal = merit_order_buy_count(
        [0.22, 0.22, 0.22, 0.22], [(0.40, 2.0), (0.31, 2.0)],
        slot_kwh=1.0, ceiling_of=ceiling,
    )
    # €0.22 clears €0.40's ceiling (0.297) but not €0.31's (0.216): two slots, not zero.
    assert n == 2
    assert marginal == pytest.approx((0.40 - 0.07) * 0.9)
    assert merit_order_buy_count([0.30], [(0.40, 1.0)], slot_kwh=1.0, ceiling_of=ceiling) == (
        0, None,
    )


def test_b5_small_need_is_not_priced_as_a_three_hour_window():
    """B5: with the pack nearly covering the peak, the gate prices ~1 h, not charge_slots."""
    prices = _day(DAY_A, 7)
    full = _plan(prices, datetime(2026, 12, 7, 0, 1, tzinfo=AMS), 70.0)
    reasons = [s.reason for s in full.slots if s.intent is DISCHARGE]
    assert reasons
    # 4 cheapest €0.21 → break-even 0.21/0.9 + 0.07 = €0.30 (not the 12th cheapest €0.22).
    assert any("break-even €0.30" in r for r in reasons)


def test_b6_peak_need_is_capped_at_discharge_power():
    """B6: a 6 kW peak cannot be served faster than 4 kW, so do not buy for 6 kW."""
    start = datetime(2026, 12, 7, 0, 0, tzinfo=AMS)
    prices = [PriceSlot(start + i * timedelta(minutes=15), 0.10 if i < 16 else 0.45)
              for i in range(24)]
    load = {p.start: (6000.0 if p.eur_per_kwh > 0.4 else 0.0) for p in prices}
    kwargs = dict(soc_pct=10.0, load_w_by=load, usable_kwh=20.0, reserve_soc_pct=10.0,
                  max_charge_w=4000.0)
    capped = plan_rule_based(prices, start, PlannerConfig(), max_discharge_w=4000.0, **kwargs)
    uncapped = plan_rule_based(prices, start, PlannerConfig(), max_discharge_w=6000.0, **kwargs)
    assert len(_charges(capped)) < len(_charges(uncapped))


def test_v5_midday_dip_refills_for_the_evening_and_morning_is_served():
    """V5: night window for the morning, cheaper midday window for the evening."""
    now = datetime(2026, 12, 7, 0, 1, tzinfo=AMS)
    # Default: the morning top-up is worth less than the €0.10 an extra window must earn,
    # so one midday window serves the evening — never the dearer night (review s1/DAY_B).
    default = _plan(_day(DAY_B, 7), now, 15.0)
    assert {s.start.astimezone(AMS).hour for s in _charges(default)} <= {11, 12, 13, 14}
    plan = _plan(_day(DAY_B, 7), now, 15.0, PlannerConfig(split_window_min_saving_eur=0.0))
    night = [s for s in _charges(plan) if s.start.astimezone(AMS).hour < 7]
    midday = [s for s in _charges(plan) if 10 <= s.start.astimezone(AMS).hour < 16]
    assert night and midday
    assert max(s.target_soc for s in night) < min(s.target_soc for s in midday)
    assert all(s.deadline.astimezone(AMS).hour == 7 for s in night)
    assert all(s.deadline.astimezone(AMS).hour == 16 for s in midday)
    assert plan.target_soc == pytest.approx(night[0].target_soc)
    # The planned midday refill means the morning is not held for the evening.
    assert _intent_at(plan, 7, 7, 30) is DISCHARGE
    assert _intent_at(plan, 7, 18, 0) is DISCHARGE


def test_v5_single_night_window_kept_when_split_saves_too_little():
    """Day A: midday is barely cheaper; one night window wins (fewer switches)."""
    plan = _plan(_day(DAY_A, 7), datetime(2026, 12, 7, 0, 1, tzinfo=AMS), 15.0)
    hours = {s.start.astimezone(AMS).hour for s in _charges(plan)}
    assert hours and max(hours) < 7
    starts = sorted(s.start for s in _charges(plan))
    assert all(b - a == timedelta(minutes=15) for a, b in zip(starts, starts[1:], strict=False))


def test_buys_never_exceed_pack_headroom():
    """A huge cheap valley must not plan slots the pack cannot store (they spent the cap)."""
    start = datetime(2026, 12, 7, 0, 0, tzinfo=AMS)
    prices = [PriceSlot(start + i * timedelta(minutes=15), 0.05 if i < 28 else 0.45)
              for i in range(48)]
    load = {p.start: 4000.0 for p in prices}
    plan = plan_rule_based(
        prices, start, PlannerConfig(max_daily_grid_charge_kwh=40.0), soc_pct=60.0,
        load_w_by=load, usable_kwh=10.0, reserve_soc_pct=10.0, max_charge_w=4000.0,
    )
    stored_per_slot = 4000.0 * 0.25 / 1000.0 * 0.9 ** 0.5
    headroom = 10.0 * 0.4
    assert len(_charges(plan)) * stored_per_slot < headroom + stored_per_slot


def test_evening_reserve_counts_only_the_next_evening():
    """With a horizon through tomorrow, tonight + tomorrow evening used to be summed."""
    def slot(day, hour, intent=DISCHARGE):
        return PlanSlot(datetime(2026, 12, day, hour, tzinfo=AMS), intent, "x")

    slots = [slot(7, 8), slot(7, 17), slot(7, 18), slot(8, 17), slot(8, 18)]
    evening, start = evening_discharge_slots(slots, AMS)
    assert start == datetime(2026, 12, 7, 17, tzinfo=AMS)
    assert {s.start.day for s in evening} == {7}


def test_projection_honours_each_charge_slots_own_target():
    t0 = datetime(2026, 12, 7, 0, 0, tzinfo=AMS)
    slots = [
        PlanSlot(t0, CHARGE, "x", target_soc=20.0),
        PlanSlot(t0 + timedelta(minutes=15), CHARGE, "x", target_soc=20.0),
        PlanSlot(t0 + timedelta(minutes=30), CHARGE, "x", target_soc=60.0),
    ]
    model = BatteryModel(usable_kwh=10.0, max_charge_w=4000.0, max_discharge_w=4000.0,
                         round_trip_efficiency=1.0, reserve_soc_pct=10.0)
    proj = project_energy(slots, start_soc_pct=10.0, solar_w_by={},
                          load_w_by={s.start: 0.0 for s in slots}, model=model)
    assert proj[1].soc_pct == pytest.approx(20.0)
    assert proj[2].soc_pct == pytest.approx(30.0)


# --- review follow-ups -----------------------------------------------------------------

def test_cheap_midday_dip_beats_a_dearer_night_for_the_evening():
    """Review s1: night €0.26, midday €0.10 → buy midday (a lone split window used to force
    the 'single' night window regardless of price)."""
    hourly = [0.26] * 6 + [0.27, 0.31, 0.31, 0.29, 0.20, 0.10, 0.10, 0.10, 0.20, 0.30,
                           0.40, 0.45, 0.45, 0.42, 0.35, 0.30, 0.29, 0.28]
    plan = _plan(_day(hourly, 7), datetime(2026, 12, 7, 0, 1, tzinfo=AMS), 10.0)
    hours = {s.start.astimezone(AMS).hour for s in _charges(plan)}
    assert hours and hours <= {11, 12, 13}


def test_catch_up_keeps_the_later_refill_window():
    """Review s6: catching up the night window must not wipe the midday window."""
    from ems.planner.recovery import recover_if_needed

    hourly = [0.22, 0.21, 0.20, 0.20, 0.20, 0.21, 0.27, 0.36, 0.37, 0.30, 0.20, 0.12,
              0.11, 0.11, 0.15, 0.30, 0.40, 0.45, 0.45, 0.42, 0.35, 0.30, 0.29, 0.28]
    prices = _day(hourly, 7)
    now = datetime(2026, 12, 7, 4, 1, tzinfo=AMS)
    plan = _plan(prices, now, 12.0, PlannerConfig(split_window_min_saving_eur=0.0))
    midday = {s.start for s in _charges(plan) if 10 <= s.start.astimezone(AMS).hour < 16}
    assert midday, "fixture must produce a split plan"
    recovered, _status, _catch = recover_if_needed(
        plan, now, soc_pct=12.0, prices=prices, usable_kwh=10.8, reserve_soc_pct=10.0,
        max_charge_w=4000.0, round_trip_efficiency=0.9, car_session_catchup=True,
        site_tz=AMS, degradation_eur_per_kwh=0.05, risk_margin_eur_per_kwh=0.02,
    )
    kept = {s.start for s in _charges(recovered)}
    assert midday <= kept
    # Catch-up for the night window finishes before the morning peak.
    first = [s for s in _charges(recovered) if s.start not in midday]
    assert all(s.start.astimezone(AMS).hour < 7 for s in first)


def test_morning_is_held_again_when_the_cap_removes_the_refill():
    """Review s4b: the evening reserve re-checks after the daily cap trims the midday window."""
    now = datetime(2026, 12, 7, 0, 1, tzinfo=AMS)
    cfg = PlannerConfig(split_window_min_saving_eur=0.0, already_bought_today_kwh=9.0)
    plan = _plan(_day(DAY_B, 7), now, 15.0, cfg)
    assert _intent_at(plan, 7, 8, 0) is HOLD
    assert _intent_at(plan, 7, 18, 0) is DISCHARGE


def test_at_most_two_buy_windows_per_day():
    hourly = [0.20, 0.20, 0.12, 0.12, 0.20, 0.30, 0.38, 0.40, 0.25, 0.12, 0.12, 0.30,
              0.40, 0.42, 0.25, 0.12, 0.12, 0.30, 0.45, 0.45, 0.40, 0.30, 0.25, 0.22]
    plan = _plan(_day(hourly, 7), datetime(2026, 12, 7, 0, 1, tzinfo=AMS), 10.0,
                 PlannerConfig(split_window_min_saving_eur=0.0))
    starts = sorted(s.start for s in _charges(plan, 7))
    windows = 1 + sum(1 for a, b in zip(starts, starts[1:], strict=False)
                      if b - a > timedelta(minutes=15))
    assert starts and windows <= 2


def test_zero_charge_power_does_not_crash():
    plan = plan_rule_based(
        _day(DAY_A, 7), datetime(2026, 12, 7, 0, 1, tzinfo=AMS), PlannerConfig(),
        soc_pct=50.0, load_w_by={p.start: 500.0 for p in _day(DAY_A, 7)},
        usable_kwh=10.8, reserve_soc_pct=10.0, max_charge_w=0.0,
    )
    assert not _charges(plan)


def test_short_profitable_gaps_are_bridged_and_lone_quarters_dropped():
    """Fewer AUTO↔IDLE writes: join ≤45 min profitable gaps, drop a lone 15-min slot."""
    from ems.planner.rule_based import _bridge_profitable_gaps

    t0 = datetime(2026, 12, 7, 17, 0, tzinfo=AMS)
    q = timedelta(minutes=15)
    horizon = [PriceSlot(t0 + i * q, 0.40) for i in range(16)]
    horizon[10] = PriceSlot(t0 + 10 * q, 0.10)  # below break-even
    horizon[12] = PriceSlot(t0 + 12 * q, 0.10)  # below break-even
    chosen = {t0, t0 + q, t0 + 4 * q, t0 + 5 * q, t0 + 9 * q, t0 + 11 * q, t0 + 14 * q}
    out = _bridge_profitable_gaps(chosen, horizon, PlannerConfig(), breakeven=0.30)
    assert {t0 + 2 * q, t0 + 3 * q} <= out                 # 30-min profitable gap joined
    assert {t0 + 6 * q, t0 + 7 * q, t0 + 8 * q} <= out     # 45-min profitable gap joined
    assert t0 + 10 * q in out                              # 1-slot gap always joined
    assert t0 + 12 * q not in out                          # unprofitable 2-slot gap kept
    # Lone quarter dropped when the same day still has other discharge.
    assert t0 + 14 * q not in out


def test_lone_tonight_peak_not_dropped_when_tomorrow_has_discharge():
    """EMS-47: bridge must not erase today's sole seat just because tomorrow has peaks.

    Prefer-today seats a lone expensive island tonight; dropping it for tomorrow's cluster
    HOLDs through tonight (Mini evening regression). Same-day lone jitter may still drop.
    """
    from ems.planner.rule_based import _bridge_profitable_gaps

    tonight = datetime(2026, 12, 6, 18, 45, tzinfo=AMS)
    q = timedelta(minutes=15)
    tomorrow = [datetime(2026, 12, 7, 7, 0, tzinfo=AMS) + i * q for i in range(8)]
    # Horizon covers both days so gap fill has prices.
    start = datetime(2026, 12, 6, 18, 0, tzinfo=AMS)

    def _price(t: datetime) -> float:
        return 0.55 if t == tonight or t in tomorrow else 0.20

    horizon = [PriceSlot(start + i * q, _price(start + i * q)) for i in range(80)]
    out = _bridge_profitable_gaps({tonight, *tomorrow}, horizon, PlannerConfig(), breakeven=0.30)
    assert tonight in out, "tonight's sole discharge seat must survive cross-day bridge"
    assert set(tomorrow) <= out

    # Full planner: lone €0.55 island tonight + tomorrow morning peak → DISCHARGE tonight.
    day = datetime(2026, 12, 6, tzinfo=AMS)
    prices, load = [], {}
    for i in range(192):
        t = day + i * q
        if t == tonight:
            price, lw = 0.55, 1800.0
        elif t.day == 7 and 7 <= t.hour < 10:
            price, lw = 0.56, 1200.0
        elif t.hour < 5:
            price, lw = 0.14, 350.0
        else:
            price, lw = 0.22, 400.0
        prices.append(PriceSlot(t, price))
        load[t] = lw
    plan = plan_rule_based(
        prices, datetime(2026, 12, 6, 18, 30, tzinfo=AMS), PlannerConfig(),
        soc_pct=40.0, load_w_by=load, usable_kwh=10.8, reserve_soc_pct=10.0,
        max_charge_w=4000.0,
    )
    slot = next(s for s in plan.slots if s.start == tonight)
    assert slot.intent is DISCHARGE, (
        f"tonight lone peak must DISCHARGE_FOR_LOAD, got {slot.intent.value}: {slot.reason}"
    )
