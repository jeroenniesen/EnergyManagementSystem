"""DP optimiser as a selectable planner adapter (#481, epic #482).

`planner.mode = dp_optimizer` routes plan building through the dynamic-programming optimiser
(`ems.planner.optimizer.plan_optimal`) instead of the seasonal rule-based planners. It emits the
ordinary `Plan` and goes through the SAME `postprocess_plan` tail as the seasonal planners
(trading overlay, daily grid-charge cap, shared cycle budget, resident / configured must-charge,
daily-min-savings floor), the same `finalize_plan` stamping, the unchanged §8.11 validator,
missed-window recovery and the control guardrails. Solar follows the same risk policy as the
rule-based winter planner: P10 for commitments when `planner.winter_solar_aware` is on, otherwise
no solar credit at all.

It hands over to rule-based (rather than weaken a protection) when its plan would grid-charge
without a deadline — the §8.11 reachability check and §8.12 recovery need one — or buy above the
resident's `planner.max_buy_eur_per_kwh` cap, which the DP does not model.

Scope, honestly: the backtest evidence (51 winter days, Oct–Dec 2026) only covers WINTER, where
rule-based and DP land within €0.35 of the hindsight optimum. In summer, and whenever the inputs
the DP needs are missing (no optimiser sizing, no load profile) or it fails / returns nothing, this
adapter hands the request to the rule-based planner, so the plan says `planner_mode=rule_based`
and the UI never claims the DP planned something it did not.
"""
from __future__ import annotations

import logging
from dataclasses import replace

from ems.domain import BatteryIntent
from ems.planner.base import PlannerRequest, RuleBasedPlanner, finalize_plan
from ems.planner.optimizer import plan_optimal
from ems.planner.schedule import Plan
from ems.planner.strategy import _winter_commit_solar, postprocess_plan

_log = logging.getLogger("ems.planner.dp_adapter")

DP_MODE = "dp_optimizer"


def dp_unavailable_reason(request: PlannerRequest) -> str | None:
    """Why the DP will not plan this request (None = it will try)."""
    if request.strategy != "winter":
        return "summer: no backtest evidence yet — rule-based plans"
    if request.optimizer_cfg is None:
        return "optimiser sizing unavailable"
    if not request.load_w_by:
        return "no expected-load profile yet"
    return None


class DpOptimizerPlanner:
    """Adapter: cost-minimal DP plan, falling back to rule-based (see module docstring)."""

    def __init__(self, fallback: RuleBasedPlanner | None = None) -> None:
        self._fallback = fallback or RuleBasedPlanner()

    def _rule_based(self, request: PlannerRequest, why: str) -> Plan:
        _log.info("dp_optimizer → rule_based: %s", why)
        return self._fallback.plan(replace(request, planner_mode="rule_based"))

    def plan(self, request: PlannerRequest) -> Plan:
        why = dp_unavailable_reason(request)
        if why is not None:
            return self._rule_based(request, why)
        # Same commitment policy as rule-based winter (CLAUDE.md: P10 for commitments).
        solar_w_by = (_winter_commit_solar(request.forecast)
                      if getattr(request.winter_cfg, "solar_aware", False) else {})
        try:
            raw = plan_optimal(
                request.prices, request.now, request.optimizer_cfg,
                soc_pct=request.soc_pct, load_w_by=dict(request.load_w_by or {}),
                solar_w_by=solar_w_by,
            )
        except Exception:
            _log.warning("dp_optimizer failed — falling back to rule_based", exc_info=True)
            return self._rule_based(request, "optimiser error")
        if not raw.slots:
            return self._rule_based(request, "optimiser returned no slots")
        guard = _guard_reason(raw, request)
        if guard is not None:
            return self._rule_based(request, guard)
        plan = postprocess_plan(
            replace(raw, strategy="winter"), "winter", prices=request.prices, now=request.now,
            soc_pct=request.soc_pct, winter_cfg=request.winter_cfg,
            summer_cfg=request.summer_cfg, load_w_by=request.load_w_by,
            adaptive_cfg=request.adaptive_cfg, trading_cfg=request.trading_cfg,
        )
        return finalize_plan(replace(request, planner_mode=DP_MODE), plan)


def _guard_reason(plan: Plan, request: PlannerRequest) -> str | None:
    """Why this DP plan must not act (None = fine). See module docstring."""
    charge = [s for s in plan.slots if s.intent == BatteryIntent.GRID_CHARGE_TO_TARGET]
    if not charge:
        return None
    if plan.deadline is None:
        return "grid charge without a deadline (validator / recovery need one)"
    cap = float(getattr(request.winter_cfg, "max_buy_eur_per_kwh", 0.0) or 0.0)
    if cap > 0:
        price_at = {p.start: p.eur_per_kwh for p in request.prices}
        if any(price_at.get(s.start, 0.0) > cap + 1e-9 for s in charge):
            return "would buy above your max buy price"
    return None


__all__ = ["DP_MODE", "DpOptimizerPlanner", "dp_unavailable_reason"]
