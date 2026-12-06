"""B3: opt-in solar-aware winter planning (planner.winter_solar_aware).

P10 solar nets off peak need, a sunny surplus before a peak is credited against the
grid buy, and HOLD slots with a reliable surplus run vendor AUTO (soak) instead of
standby. Off by default: with the flag off the plan is byte-identical.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

from ems.control.safety import resolve_peak_hold_anti_flap
from ems.domain import BatteryIntent
from ems.planner.adaptive import AdaptiveConfig
from ems.planner.reason import SOLAR_SOAK_REASON_PREFIX, is_solar_soak_slot
from ems.planner.rule_based import PlannerConfig, plan_rule_based
from ems.planner.strategy import build_plan
from ems.planner.summer import SummerConfig
from ems.sources.forecast import ForecastSlot
from ems.sources.prices import PriceSlot

AMS = ZoneInfo("Europe/Amsterdam")
NOW = datetime(2026, 3, 2, 0, 1, tzinfo=AMS)
CHARGE = BatteryIntent.GRID_CHARGE_TO_TARGET
ALLOW = BatteryIntent.ALLOW_SELF_CONSUMPTION
HOLD = BatteryIntent.HOLD_RESERVE
DISCHARGE = BatteryIntent.DISCHARGE_FOR_LOAD

# Night valley deep enough that the buy is need-limited, not price-limited.
PRICES = [0.24, 0.23, 0.18, 0.16, 0.16, 0.18, 0.26, 0.33, 0.35, 0.30, 0.27, 0.25,
          0.24, 0.24, 0.25, 0.27, 0.31, 0.38, 0.40, 0.36, 0.31, 0.28, 0.26, 0.25]
LOAD = [350, 350, 350, 350, 350, 350, 500, 900, 900, 600, 500, 500,
        600, 500, 500, 600, 800, 1600, 1800, 1400, 1000, 800, 600, 450]
# A March day: 3 kWp gives a solid P10 surplus around noon.
SOLAR_P10 = [0, 0, 0, 0, 0, 0, 0, 0, 200, 700, 1300, 1800,
             2000, 1800, 1300, 700, 200, 0, 0, 0, 0, 0, 0, 0]


def _slots():
    return [
        PriceSlot(datetime(2026, 3, 2, h, 15 * q, tzinfo=AMS), PRICES[h])
        for h in range(24) for q in range(4)
    ]


def _by_hour(values):
    return {p.start: float(values[p.start.hour]) for p in _slots()}


def _plan(cfg, solar=None, soc=15.0):
    return plan_rule_based(
        _slots(), NOW, cfg, soc_pct=soc, load_w_by=_by_hour(LOAD), usable_kwh=10.8,
        reserve_soc_pct=10.0, max_charge_w=4000.0, solar_w_by=solar,
    )


def _grid_buy_slots(plan):
    return [s for s in plan.slots if s.intent is CHARGE]


def test_flag_off_ignores_solar_entirely():
    off = _plan(PlannerConfig(), solar=_by_hour(SOLAR_P10))
    none = _plan(PlannerConfig(), solar=None)
    assert off.slots == none.slots
    assert off.target_soc == none.target_soc


def test_soak_runs_auto_in_sunny_hold_slots_once_per_day():
    plan = _plan(PlannerConfig(solar_aware=True), solar=_by_hour(SOLAR_P10))
    soak = [s for s in plan.slots if is_solar_soak_slot(s)]
    assert soak, "midday surplus between the peaks must be soaked, not exported"
    assert all(s.intent is ALLOW for s in soak)
    assert all(s.reason.startswith(SOLAR_SOAK_REASON_PREFIX) for s in soak)
    starts = sorted(s.start for s in soak)
    # One contiguous run (at most one IDLE→AUTO→IDLE pair of switches).
    assert all((b - a).total_seconds() == 900 for a, b in zip(starts, starts[1:], strict=False))
    assert len(starts) >= 2
    # Surplus ≥ 250 W only: 10:00 (1300−500) … 15:00 (700−500 < 250 → excluded).
    assert min(starts).hour >= 9 and max(starts).hour <= 14


def test_solar_credit_reduces_the_grid_buy():
    without = _plan(PlannerConfig())
    with_sun = _plan(PlannerConfig(solar_aware=True), solar=_by_hour(SOLAR_P10))
    assert len(_grid_buy_slots(with_sun)) < len(_grid_buy_slots(without))
    assert with_sun.target_soc < without.target_soc
    # The peaks are still served.
    by = {s.start: s.intent for s in with_sun.slots}
    assert by[datetime(2026, 3, 2, 18, 0, tzinfo=AMS)] is DISCHARGE


def test_solar_during_a_peak_nets_off_its_need():
    sunny_morning = list(SOLAR_P10)
    sunny_morning[7] = sunny_morning[8] = 900  # covers the 900 W morning load
    base = _plan(PlannerConfig(solar_aware=True), solar=_by_hour([0] * 24))
    sunny = _plan(PlannerConfig(solar_aware=True), solar=_by_hour(sunny_morning))
    assert len(_grid_buy_slots(sunny)) <= len(_grid_buy_slots(base))
    assert sunny.target_soc <= base.target_soc


def test_build_plan_passes_p10_only_when_enabled():
    forecast = [ForecastSlot(p.start, SOLAR_P10[p.start.hour], SOLAR_P10[p.start.hour] * 1.5,
                             SOLAR_P10[p.start.hour] * 2.0, real_p10=True) for p in _slots()]
    adaptive = AdaptiveConfig(usable_kwh=10.8, reserve_soc_pct=10.0, max_charge_w=4000.0,
                              site_tz=AMS)

    def run(cfg):
        return build_plan(
            "winter", prices=_slots(), forecast=forecast, now=NOW, soc_pct=15.0,
            winter_cfg=cfg, summer_cfg=SummerConfig(usable_kwh=10.8, target_soc_pct=90.0),
            load_w_by=_by_hour(LOAD),
            adaptive_cfg=adaptive,
        )

    off = run(PlannerConfig(daily_min_savings_eur=0.0))
    on = run(replace(PlannerConfig(daily_min_savings_eur=0.0), solar_aware=True))
    assert not any(is_solar_soak_slot(s) for s in off.slots)
    assert any(is_solar_soak_slot(s) for s in on.slots)


def test_peak_hold_latch_lets_a_solar_soak_through_and_stays_armed():
    kwargs = dict(soc_pct=60.0, min_reserve_soc=10.0, observed_mode=None, has_later_peak=True)
    intent, note, holding, streak = resolve_peak_hold_anti_flap(
        ALLOW, holding=True, solar_soak=True, **kwargs,
    )
    assert (intent, note, holding, streak) == (ALLOW, None, True, 0)
    # A plain ALLOW blip while latched is still remapped to HOLD (EMS-38 unchanged).
    intent, _, holding, _ = resolve_peak_hold_anti_flap(ALLOW, holding=True, **kwargs)
    assert intent is HOLD and holding


# --- review follow-ups -----------------------------------------------------------------

def test_todays_soak_is_not_credited_again_to_tomorrows_buy():
    from datetime import timedelta

    d0 = datetime(2026, 3, 2, tzinfo=AMS)
    slots = [PriceSlot(d0 + timedelta(minutes=15 * k), PRICES[(k // 4) % 24])
             for k in range(192)]
    load = {p.start: float(LOAD[p.start.hour]) for p in slots}

    def run(today_sun: bool):
        solar = {
            p.start: float(SOLAR_P10[p.start.hour])
            if (today_sun or p.start.date() != d0.date()) else 0.0
            for p in slots
        }
        plan = plan_rule_based(
            slots, datetime(2026, 3, 2, 12, 1, tzinfo=AMS), PlannerConfig(solar_aware=True),
            soc_pct=50.0, load_w_by=load, usable_kwh=10.8, reserve_soc_pct=10.0,
            max_charge_w=4000.0, solar_w_by=solar,
        )
        return [s for s in plan.slots if s.intent is CHARGE and s.start.date() > d0.date()]

    assert len(run(True)) == len(run(False)) > 0


def test_winter_evening_reserve_does_not_model_standby_as_soaking():
    from ems.planner.projection import apply_evening_reserve
    from ems.planner.schedule import Plan, PlanSlot

    day = datetime(2026, 3, 2, tzinfo=AMS)
    sunny, late_morning = day.replace(hour=10), day.replace(hour=11)
    ev1, ev2 = day.replace(hour=18), day.replace(hour=18, minute=15)
    slots = (PlanSlot(sunny, HOLD, "h"), PlanSlot(late_morning, DISCHARGE, "m"),
             PlanSlot(ev1, DISCHARGE, "e"), PlanSlot(ev2, DISCHARGE, "e"))
    plan = Plan(created_at=day, slots=slots, strategy="winter")
    kwargs = dict(start_soc_pct=30.0,
                  load_w_by={sunny: 0.0, late_morning: 3000.0, ev1: 4000.0, ev2: 4000.0},
                  usable_kwh=10.0, reserve_soc_pct=10.0, max_charge_w=4000.0,
                  max_discharge_w=4000.0, round_trip_efficiency=1.0, site_tz=AMS,
                  solar_w_by={sunny: 4000.0})
    soaking = apply_evening_reserve(plan, **kwargs)
    standby = apply_evening_reserve(plan, hold_soaks_solar=False, **kwargs)
    assert soaking.slots[1].intent is DISCHARGE      # summer-style HOLD would refill
    assert standby.slots[1].intent is HOLD           # winter standby does not


def test_unstamped_p10_is_capped_at_sixty_percent_of_p50():
    from ems.planner.strategy import _winter_commit_solar

    t = NOW
    got = _winter_commit_solar([
        ForecastSlot(t, 1000.0, 1000.0, 1200.0, real_p10=False),   # Solcast fallback P10=P50
        ForecastSlot(t.replace(hour=1), 300.0, 1000.0, 1200.0, real_p10=True),
    ])
    assert got[t] == 600.0
    assert got[t.replace(hour=1)] == 300.0


def test_soak_tag_survives_an_overlay_prefix():
    from ems.planner.schedule import PlanSlot

    slot = PlanSlot(NOW, ALLOW, f"Voorzichtig: meter verouderd — {SOLAR_SOAK_REASON_PREFIX}: …")
    assert is_solar_soak_slot(slot)
