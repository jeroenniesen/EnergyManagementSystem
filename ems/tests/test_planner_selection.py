"""#481: planner adapter selection, trial period and the DP adapter's fallbacks."""
from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from ems.domain import BatteryIntent
from ems.planner.base import PlannerRequest
from ems.planner.dp_adapter import DpOptimizerPlanner, dp_unavailable_reason
from ems.planner.factory import build_planner, registered_planners
from ems.planner.optimizer import OptimizerConfig
from ems.planner.rule_based import PlannerConfig
from ems.planner.selection import TRIAL, planner_selection
from ems.planner.summer import SummerConfig
from ems.planner.validator import validate_plan
from ems.sources.forecast import ForecastSlot
from ems.sources.prices import PriceSlot
from ems.storage.cache import CacheStore

AMS = ZoneInfo("Europe/Amsterdam")
T0 = datetime(2026, 1, 15, 0, 0, tzinfo=UTC)
SLOT = timedelta(minutes=15)
REG = registered_planners()


def _cache(tmp_path, t):
    cache = CacheStore(str(tmp_path / "c.sqlite"), clock=lambda: t["now"].timestamp())
    cache.init()
    return cache


# --- selection / trial -----------------------------------------------------------------------
def test_default_rule_based_acts():
    sel = planner_selection(None, None, T0, REG)
    assert sel == {"selected": "rule_based", "acting": "rule_based", "trial_until": None,
                   "reason": "default"}


def test_switch_starts_a_trial_then_goes_live(tmp_path):
    t = {"now": T0}
    cache = _cache(tmp_path, t)
    first = planner_selection(cache, "dp_optimizer", T0, REG)
    assert first["acting"] == "rule_based" and first["reason"] == "trial"
    assert first["trial_until"] == (T0 + TRIAL).isoformat()
    # Later in the trial: the start is remembered, not reset per call.
    t["now"] = T0 + timedelta(hours=40)
    mid = planner_selection(cache, "dp_optimizer", t["now"], REG)
    assert mid["acting"] == "rule_based" and mid["trial_until"] == first["trial_until"]
    t["now"] = T0 + TRIAL
    live = planner_selection(cache, "dp_optimizer", t["now"], REG)
    assert live == {"selected": "dp_optimizer", "acting": "dp_optimizer", "trial_until": None,
                    "reason": "live"}


def test_switching_back_and_again_restarts_the_trial(tmp_path):
    t = {"now": T0}
    cache = _cache(tmp_path, t)
    planner_selection(cache, "dp_optimizer", T0, REG)
    t["now"] = T0 + TRIAL + timedelta(hours=1)
    assert planner_selection(cache, "rule_based", t["now"], REG)["acting"] == "rule_based"
    again = planner_selection(cache, "dp_optimizer", t["now"], REG)
    assert again["reason"] == "trial"
    assert again["trial_until"] == (t["now"] + TRIAL).isoformat()


def test_unavailable_or_unstored_selection_keeps_rule_based(tmp_path):
    assert planner_selection(None, "ml", T0, REG)["reason"] == "not_available"
    assert planner_selection(None, "dp_optimizer", T0, REG) == {
        "selected": "dp_optimizer", "acting": "rule_based", "trial_until": None,
        "reason": "no_store"}
    t = {"now": T0}
    cache = _cache(tmp_path, t)
    cache.set("planner:selected", "{corrupt", 3600)
    assert planner_selection(cache, "dp_optimizer", T0, REG)["reason"] == "trial"


# --- DP adapter ------------------------------------------------------------------------------
def _prices(n: int = 96) -> list[PriceSlot]:
    # Cheap night, expensive morning + evening peaks — room for a profitable cycle.
    out = []
    for i in range(n):
        h = (i * 15) // 60
        price = 0.08 if h < 5 else (0.45 if 7 <= h < 9 or 17 <= h < 21 else 0.22)
        out.append(PriceSlot(T0 + i * SLOT, price))
    return out


def _request(**overrides) -> PlannerRequest:
    prices = _prices()
    base = dict(
        now=T0, prices=prices,
        forecast=[ForecastSlot(p.start, 0.0, 0.0, 0.0) for p in prices],
        soc_pct=30.0, strategy="winter",
        winter_cfg=PlannerConfig(charge_slots=4, discharge_slots=4, site_tz=AMS),
        summer_cfg=SummerConfig(usable_kwh=10.0, target_soc_pct=70.0),
        load_w_by={p.start: 600.0 for p in prices},
        planner_mode="dp_optimizer",
        optimizer_cfg=OptimizerConfig(usable_kwh=10.8, reserve_soc_pct=10.0, site_tz=AMS),
    )
    base.update(overrides)
    return PlannerRequest(**base)


def test_factory_builds_the_dp_adapter():
    assert isinstance(build_planner("dp_optimizer"), DpOptimizerPlanner)


def test_dp_plans_in_winter_and_passes_the_validator():
    req = _request()
    plan = DpOptimizerPlanner().plan(req)
    assert plan.planner_mode == "dp_optimizer"
    assert plan.strategy == "winter"
    assert plan.input_snapshot is not None and plan.id
    assert any(s.intent == BatteryIntent.GRID_CHARGE_TO_TARGET for s in plan.slots)
    v = validate_plan(plan, soc_pct=30.0, data_quality="complete", min_reserve_soc=10.0,
                      load_w_by=req.load_w_by)
    assert v.status != "unsafe", v


def test_dp_hands_summer_and_missing_inputs_to_rule_based():
    for req in (_request(strategy="summer"), _request(optimizer_cfg=None),
                _request(load_w_by={})):
        assert dp_unavailable_reason(req) is not None
        plan = DpOptimizerPlanner().plan(req)
        # Honest provenance: the plan says rule_based, never dp_optimizer.
        assert plan.planner_mode == "rule_based"


def test_dp_error_falls_back_to_rule_based(monkeypatch):
    import ems.planner.dp_adapter as mod

    def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(mod, "plan_optimal", boom)
    assert DpOptimizerPlanner().plan(_request()).planner_mode == "rule_based"


def test_request_without_optimizer_cfg_is_unchanged_for_rule_based():
    req = _request(planner_mode="rule_based", optimizer_cfg=None)
    assert dataclasses.replace(req).optimizer_cfg is None
    assert build_planner("rule_based").plan(req).planner_mode == "rule_based"


def test_control_service_acts_rule_based_during_the_trial(tmp_path):
    from ems.clock import FrozenClock
    from ems.control.service import ControlContext, ControlService
    from ems.planner.optimizer import OptimizerConfig as OC
    from ems.planner.validator import PlanValidation
    from ems.settings import effective_settings

    t = {"now": T0}
    cache = _cache(tmp_path, t)
    svc = ControlService(
        ctx=ControlContext(), settings=effective_settings({"planner.mode": "dp_optimizer"}),
        controller=None, store=None, audit_store=None, price_source=None, solar_forecast=None,
        site_tz=AMS, dry_run=True, cache_store=cache, clock=FrozenClock(T0),
        data_quality=lambda now: "fresh",
        validate_plan_obj=lambda p, now: PlanValidation(status="valid"),
    )
    sel = svc.planner_selection()
    assert (sel["selected"], sel["acting"], sel["reason"]) == (
        "dp_optimizer", "rule_based", "trial")
    assert svc.planner_selection(T0 + TRIAL)["acting"] == "dp_optimizer"
    cfg = svc.optimizer_cfg(1.5)
    assert isinstance(cfg, OC) and cfg.already_bought_today_kwh == 1.5 and cfg.usable_kwh > 0


# --- review fixes: same tail, same risk policy, no weakened protections ----------------------
def test_dp_plan_runs_the_shared_postprocess_tail(monkeypatch):
    import ems.planner.dp_adapter as mod

    seen = {}
    real = mod.postprocess_plan

    def spy(plan, strategy, **kw):
        seen.update(kw, strategy=strategy)
        return real(plan, strategy, **kw)

    monkeypatch.setattr(mod, "postprocess_plan", spy)
    req = _request(trading_cfg=None)
    assert DpOptimizerPlanner().plan(req).planner_mode == "dp_optimizer"
    assert seen["strategy"] == "winter" and seen["winter_cfg"] is req.winter_cfg
    assert "trading_cfg" in seen and seen["adaptive_cfg"] is req.adaptive_cfg


def test_dp_uses_no_solar_unless_solar_aware_then_p10(monkeypatch):
    import ems.planner.dp_adapter as mod

    got = []
    real = mod.plan_optimal

    def spy(*a, **k):
        got.append(k["solar_w_by"])
        return real(*a, **k)

    monkeypatch.setattr(mod, "plan_optimal", spy)
    fc = [ForecastSlot(T0 + i * SLOT, p10_w=100.0, p50_w=900.0, p90_w=1200.0) for i in range(96)]
    DpOptimizerPlanner().plan(_request(forecast=fc))
    assert got[-1] == {}
    aware = dataclasses.replace(_request().winter_cfg, solar_aware=True)
    DpOptimizerPlanner().plan(_request(forecast=fc, winter_cfg=aware))
    assert max(got[-1].values()) <= 100.0  # P10 (or ≤ 0.6×P50), never the P50 900 W


def test_dp_hands_over_when_charge_has_no_deadline(monkeypatch):
    import ems.planner.dp_adapter as mod
    from ems.planner.schedule import Plan, PlanSlot

    def no_deadline(prices, now, cfg, **k):
        return Plan(created_at=now, strategy="winter", deadline=None, slots=(
            PlanSlot(prices[0].start, BatteryIntent.GRID_CHARGE_TO_TARGET, "c", target_soc=60.0),
        ))

    monkeypatch.setattr(mod, "plan_optimal", no_deadline)
    assert DpOptimizerPlanner().plan(_request()).planner_mode == "rule_based"


def test_dp_hands_over_when_it_would_buy_above_the_max_buy_cap():
    capped = dataclasses.replace(_request().winter_cfg, max_buy_eur_per_kwh=0.05)
    assert DpOptimizerPlanner().plan(_request(winter_cfg=capped)).planner_mode == "rule_based"
    roomy = dataclasses.replace(_request().winter_cfg, max_buy_eur_per_kwh=0.30)
    assert DpOptimizerPlanner().plan(_request(winter_cfg=roomy)).planner_mode == "dp_optimizer"
