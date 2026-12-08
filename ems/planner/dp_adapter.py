"""DP optimiser as a selectable planner adapter (#481, epic #482).

`planner.mode = dp_optimizer` routes plan building through the dynamic-programming optimiser
(`ems.planner.optimizer.plan_optimal`) instead of the seasonal rule-based planners. It emits the
ordinary `Plan` and goes through the same `finalize_plan` stamping, the unchanged §8.11 validator,
missed-window recovery and the control guardrails — nothing is bypassed.

Scope, honestly: the backtest evidence (51 winter days, Oct–Dec 2026) only covers WINTER, where
rule-based and DP land within €0.35 of the hindsight optimum. In summer, and whenever the inputs
the DP needs are missing (no optimiser sizing, no load profile) or it fails / returns nothing, this
adapter hands the request to the rule-based planner, so the plan says `planner_mode=rule_based`
and the UI never claims the DP planned something it did not.
"""
from __future__ import annotations

import logging
from dataclasses import replace

from ems.planner.base import PlannerRequest, RuleBasedPlanner, finalize_plan
from ems.planner.optimizer import plan_optimal
from ems.planner.schedule import Plan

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
        solar_w_by = {f.start: max(0.0, float(f.p50_w)) for f in request.forecast}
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
        return finalize_plan(replace(request, planner_mode=DP_MODE),
                             replace(raw, strategy="winter"))


__all__ = ["DP_MODE", "DpOptimizerPlanner", "dp_unavailable_reason"]
