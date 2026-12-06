"""Advisory DP optimiser (review V1): cost-optimality, guardrails, plan shape, speed."""
from __future__ import annotations

import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from ems.domain import BatteryIntent
from ems.planner import factory
from ems.planner.optimizer import (
    OptimizerConfig,
    compare_plans,
    plan_optimal,
    simulate_plan_cost,
)
from ems.planner.rule_based import PlannerConfig, plan_rule_based
from ems.sources.prices import PriceSlot

AMS = ZoneInfo("Europe/Amsterdam")
# A Dutch winter day (all-in €/kWh): night dip, morning peak, midday dip, evening peak.
DAY_A = [0.24, 0.23, 0.22, 0.21, 0.21, 0.22, 0.26, 0.33, 0.35, 0.30, 0.27, 0.25, 0.23, 0.22,
         0.24, 0.27, 0.31, 0.38, 0.40, 0.36, 0.31, 0.28, 0.26, 0.25]
LOAD_W = {0: 350, 1: 350, 2: 350, 3: 350, 4: 350, 5: 350, 6: 500, 7: 900, 8: 900, 9: 600,
          10: 500, 11: 500, 12: 600, 13: 500, 14: 500, 15: 600, 16: 800, 17: 1600, 18: 1800,
          19: 1400, 20: 1000, 21: 800, 22: 600, 23: 450}
CFG = OptimizerConfig(usable_kwh=10.8, reserve_soc_pct=10.0)


def _prices(hourly: list[float], day: int = 7) -> list[PriceSlot]:
    return [PriceSlot(datetime(2026, 12, day, h, 15 * q, tzinfo=AMS), p)
            for h, p in enumerate(hourly) for q in range(4)]


def _load(prices: list[PriceSlot]) -> dict[datetime, float]:
    return {p.start: float(LOAD_W[p.start.astimezone(AMS).hour]) for p in prices}


def _intent_at(plan, hour: int, minute: int = 0, day: int = 7) -> BatteryIntent:
    slot = plan.intent_at(datetime(2026, 12, day, hour, minute, tzinfo=AMS))
    assert slot is not None
    return slot.intent


def test_charges_in_the_night_dip_and_serves_both_peaks():
    prices = _prices(DAY_A)
    plan = plan_optimal(prices, datetime(2026, 12, 7, 0, 1, tzinfo=AMS), CFG,
                        soc_pct=15.0, load_w_by=_load(prices))
    assert _intent_at(plan, 4) is BatteryIntent.GRID_CHARGE_TO_TARGET
    assert _intent_at(plan, 8) is BatteryIntent.DISCHARGE_FOR_LOAD
    assert _intent_at(plan, 18) is BatteryIntent.DISCHARGE_FOR_LOAD
    # Between the peaks the stored energy is held, not drained at €0.27.
    assert _intent_at(plan, 11) is BatteryIntent.HOLD_RESERVE
    assert plan.target_soc is not None and 50.0 < plan.target_soc <= 100.0
    assert plan.planner_mode == "advisory"
    charge = [s for s in plan.slots if s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET]
    assert all(s.target_soc is not None and s.deadline is not None for s in charge)
    assert all(s.floor_soc == 10.0 for s in plan.slots)


def test_flat_prices_are_no_trade_with_reason():
    prices = _prices([0.25] * 24)
    plan = plan_optimal(prices, datetime(2026, 12, 7, 0, 1, tzinfo=AMS), CFG,
                        soc_pct=10.0, load_w_by=_load(prices))
    assert all(s.intent is BatteryIntent.ALLOW_SELF_CONSUMPTION for s in plan.slots)
    assert plan.slots[0].reason.startswith("no-trade")
    assert plan.target_soc is None


def test_small_sliver_above_reserve_does_not_block_night_buy():
    """Review B2 scenario: SoC 12 % at 21:00 must still buy tomorrow's €0.19 night valley."""
    today = list(DAY_A)
    today[22], today[23] = 0.27, 0.19
    tomorrow = list(DAY_A)
    tomorrow[0:5] = [0.19, 0.19, 0.22, 0.24, 0.24]
    prices = _prices(today) + _prices(tomorrow, day=8)
    plan = plan_optimal(prices, datetime(2026, 12, 7, 21, 1, tzinfo=AMS), CFG,
                        soc_pct=12.0, load_w_by=_load(prices))
    charged_at = [s.start.astimezone(AMS) for s in plan.slots
                  if s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET]
    assert charged_at, "optimizer must buy the night valley"
    assert all(t.hour in (23, 0, 1) for t in charged_at)


def test_beats_or_matches_rule_based_on_same_inputs():
    prices = _prices(DAY_A) + _prices(DAY_A, day=8)
    now = datetime(2026, 12, 7, 0, 1, tzinfo=AMS)
    load = _load(prices)
    rule = plan_rule_based(prices, now, PlannerConfig(), soc_pct=15.0, load_w_by=load,
                           usable_kwh=10.8, reserve_soc_pct=10.0, max_charge_w=4000.0)
    opt = plan_optimal(prices, now, CFG, soc_pct=15.0, load_w_by=load)
    cmp = compare_plans(rule, opt, prices, soc_pct=15.0, load_w_by=load, cfg=CFG)
    assert cmp["optimizer_saves_eur"] >= -0.01
    assert cmp["window_slots"] == len(opt.slots)


def test_never_projects_below_reserve():
    prices = _prices(DAY_A)
    load = {k: v * 3 for k, v in _load(prices).items()}  # heavy house
    plan = plan_optimal(prices, datetime(2026, 12, 7, 0, 1, tzinfo=AMS), CFG,
                        soc_pct=60.0, load_w_by=load)
    cost = simulate_plan_cost(plan, prices, soc_pct=60.0, load_w_by=load, cfg=CFG)
    assert cost.end_soc_pct >= 10.0 - 1e-6


def test_switch_penalty_limits_mode_changes():
    prices = _prices(DAY_A) + _prices(DAY_A, day=8)
    plan = plan_optimal(prices, datetime(2026, 12, 7, 0, 1, tzinfo=AMS), CFG,
                        soc_pct=15.0, load_w_by=_load(prices))
    cost = simulate_plan_cost(plan, prices, soc_pct=15.0, load_w_by=_load(prices), cfg=CFG)
    assert cost.switches <= 2 * 8  # well under the < 10 writes/day budget per local day


def test_daily_grid_charge_cap_is_respected():
    prices = _prices(DAY_A)
    cfg = OptimizerConfig(usable_kwh=10.8, reserve_soc_pct=10.0, max_daily_grid_charge_kwh=2.0)
    plan = plan_optimal(prices, datetime(2026, 12, 7, 0, 1, tzinfo=AMS), cfg,
                        soc_pct=10.0, load_w_by=_load(prices))
    charge = [s for s in plan.slots if s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET]
    assert len(charge) * 4000 * 0.25 / 1000.0 <= 2.0 + 1e-9


def test_solar_surplus_reduces_grid_buy():
    prices = _prices(DAY_A)
    now = datetime(2026, 12, 7, 0, 1, tzinfo=AMS)
    load = _load(prices)
    solar = {p.start: 3000.0 for p in prices if 10 <= p.start.astimezone(AMS).hour < 15}
    dark = plan_optimal(prices, now, CFG, soc_pct=10.0, load_w_by=load)
    sunny = plan_optimal(prices, now, CFG, soc_pct=10.0, load_w_by=load, solar_w_by=solar)

    def bought(plan):
        return sum(1 for s in plan.slots if s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET)

    assert bought(sunny) < bought(dark)


def test_runtime_for_192_slots_is_fast():
    prices = _prices(DAY_A) + _prices(DAY_A, day=8)
    load = _load(prices)
    t0 = time.perf_counter()
    plan = plan_optimal(prices, datetime(2026, 12, 7, 0, 1, tzinfo=AMS), CFG,
                        soc_pct=15.0, load_w_by=load)
    elapsed = time.perf_counter() - t0
    assert len(plan.slots) == 192
    assert elapsed < 2.0  # generous for CI; ~40 ms on a Mac Mini


def test_empty_horizon_returns_empty_plan():
    plan = plan_optimal([], datetime(2026, 12, 7, 0, 1, tzinfo=AMS), CFG,
                        soc_pct=50.0, load_w_by={})
    assert plan.slots == ()


def test_optimizer_is_not_an_applied_planner_mode():
    """Advisory only: `planner.mode=advisory` must keep falling back to rule_based (M6)."""
    assert "advisory" not in factory.registered_planners()
    assert type(factory.build_planner("advisory")).__name__ == "RuleBasedPlanner"


def test_simulate_plan_cost_charge_respects_slot_target():
    prices = _prices(DAY_A)
    plan = plan_optimal(prices, datetime(2026, 12, 7, 0, 1, tzinfo=AMS), CFG,
                        soc_pct=10.0, load_w_by=_load(prices))
    first_charge = next(s for s in plan.slots
                        if s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET)
    end = first_charge.start + timedelta(hours=5)
    cost = simulate_plan_cost(plan, prices, soc_pct=10.0, load_w_by=_load(prices), cfg=CFG,
                              until=end)
    assert cost.grid_charge_kwh > 0
