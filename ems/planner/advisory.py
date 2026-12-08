"""Shadow (advisory) optimiser plan next to the rule-based plan (review V1).

`advisory_comparison` builds the DP optimiser's plan from the SAME inputs the rule-based planner
used and prices both with one continuous model. The result is display-only. (Since #481 the DP can
also ACT via the separate `dp_optimizer` adapter in `planner.dp_adapter`, selected in Settings
after a trial; `planner.mode=advisory` still falls back to `rule_based` until M6.)
"""
from __future__ import annotations

from datetime import datetime

from ems.planner.optimizer import (
    OptimizerConfig,
    compare_plans,
    optimizer_config_from,
    plan_optimal,
)
from ems.planner.schedule import Plan
from ems.sources.forecast import ForecastSlot
from ems.sources.prices import PriceSlot


def plan_runs(plan: Plan, tz) -> list[dict]:
    """Compress a plan into contiguous same-intent runs for display."""
    runs: list[dict] = []
    for slot in plan.slots:
        intent = slot.intent.value
        if runs and runs[-1]["intent"] == intent and runs[-1]["_end"] == slot.start:
            runs[-1]["_end"] = slot.slot_end
            if slot.target_soc is not None:
                runs[-1]["target_soc"] = slot.target_soc
            continue
        runs.append({
            "start": slot.start.astimezone(tz).isoformat(),
            "_end": slot.slot_end,
            "intent": intent,
            "reason": slot.reason,
            "target_soc": slot.target_soc,
        })
    for run in runs:
        run["end"] = run.pop("_end").astimezone(tz).isoformat()
    return runs


def advisory_comparison(
    *,
    now: datetime,
    prices: list[PriceSlot],
    rule_plan: Plan,
    soc_pct: float,
    load_w_by: dict[datetime, float],
    forecast: list[ForecastSlot] | None,
    cfg: OptimizerConfig,
    tz,
) -> dict:
    """Optimiser plan + € comparison against `rule_plan` over the optimiser's horizon.

    Solar uses the forecast P50 (the expected case, SPEC §6) for both plans.
    """
    solar_w_by = {f.start: max(0.0, float(f.p50_w)) for f in (forecast or [])}
    opt = plan_optimal(prices, now, cfg, soc_pct=soc_pct, load_w_by=load_w_by,
                       solar_w_by=solar_w_by)
    comparison = compare_plans(rule_plan, opt, prices, soc_pct=soc_pct, load_w_by=load_w_by,
                               solar_w_by=solar_w_by, cfg=cfg)
    return {
        "comparison": comparison,
        "optimizer_plan": plan_runs(opt, tz),
        "rule_based_plan": plan_runs(rule_plan, tz),
        "optimizer_target_soc": opt.target_soc,
        "optimizer_deadline": opt.deadline.astimezone(tz).isoformat() if opt.deadline else None,
    }


__all__ = ["advisory_comparison", "optimizer_config_from", "plan_runs"]
