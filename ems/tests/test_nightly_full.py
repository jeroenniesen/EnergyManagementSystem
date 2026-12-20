"""Cheap overnight charging is opt-in and shares the normal charge limits."""
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from ems.domain import BatteryIntent
from ems.planner.adaptive import AdaptiveConfig
from ems.planner.rule_based import PlannerConfig
from ems.planner.schedule import SLOT
from ems.planner.strategy import build_plan
from ems.planner.summer import SummerConfig
from ems.sources.prices import PriceSlot

AMS = ZoneInfo("Europe/Amsterdam")
START = datetime(2026, 12, 19, 22, tzinfo=UTC)  # 23:00 CET
DUE = START + timedelta(hours=8)
CHARGE = BatteryIntent.GRID_CHARGE_TO_TARGET
HOLD = BatteryIntent.HOLD_RESERVE


def _plan(now=START, *, season="winter", soc=70, price=lambda i: .30, **overrides):
    prices = [PriceSlot(now + i * SLOT, price(i)) for i in range(96)]
    options = dict(
        nightly_full=True, usable_kwh=10, max_charge_w=4000, round_trip_efficiency=1,
        must_charge_capability_ready=True, must_charge_device_min_target_soc=5,
        site_tz=AMS, degradation_eur_per_kwh=1, risk_margin_eur_per_kwh=1,
    )
    cfg = AdaptiveConfig(**(options | overrides))
    winter = PlannerConfig(
        site_tz=AMS, degradation_eur_per_kwh=1, risk_margin_eur_per_kwh=1,
        daily_min_savings_eur=99, max_daily_grid_charge_kwh=cfg.max_daily_grid_charge_kwh,
        max_cycles_per_day=cfg.max_cycles_per_day,
    )
    return build_plan(
        season, prices=prices, now=now, soc_pct=soc, forecast=[], winter_cfg=winter,
        summer_cfg=SummerConfig(10, 70), adaptive_cfg=cfg,
        load_w_by={p.start: 300 for p in prices},
    )


def _buys(plan):
    return [s for s in plan.slots if s.intent == CHARGE]


@pytest.mark.parametrize("season", ["winter", "summer"])
def test_nightly_uses_cheapest_block_even_without_profit(season):
    # 3 kWh + one control tick takes four quarters. Ignore an isolated dip.
    def price(i):
        if i in (0, 32):
            return .26
        return .27 if 12 <= i < 16 else .30

    plan = _plan(price=price, season=season)
    assert [s.start for s in _buys(plan)] == [START + i * SLOT for i in range(12, 16)]
    assert all(s.target_soc == 100 and s.deadline == DUE for s in _buys(plan))
    assert all(s.intent in (HOLD, CHARGE) for s in plan.slots if s.start < DUE)
    assert not _buys(_plan(price=price, season=season, nightly_full=False))


def test_nightly_repeats_and_releases_at_seven():
    for now in [START - SLOT, DUE, DUE + timedelta(hours=5)]:
        assert _plan(now) == _plan(now, nightly_full=False)
    assert _plan(START + timedelta(days=1)).deadline == DUE + timedelta(days=1)
    full = _plan(soc=100)
    assert not _buys(full)
    assert full.intent_at(START).intent == HOLD
    assert _buys(_plan(DUE - SLOT, soc=99))[0].target_soc == 100


@pytest.mark.parametrize(("night", "hours"), [
    ("2026-03-28T23:00:00+01:00", 7), ("2026-10-24T23:00:00+02:00", 9),
])
def test_local_morning_across_clock_changes(night, hours):
    now = datetime.fromisoformat(night).astimezone(UTC)
    plan = _plan(now)
    assert plan.deadline == now + timedelta(hours=hours)
    assert plan.deadline.astimezone(AMS).hour == 7
    assert _buys(plan)[-1].slot_end == plan.deadline


def test_nightly_limits_and_manual_goal_priority():
    assert not _buys(_plan(must_charge_capability_ready=False))
    assert not _buys(_plan(max_buy_eur_per_kwh=.20))
    assert not _buys(_plan(must_charge_max_price_eur_per_kwh=.20))
    assert not _buys(_plan(max_cycles_per_day=0))
    assert len(_buys(_plan(max_daily_grid_charge_kwh=1))) == 1
    assert all(s.power_w == 2000 for s in _buys(_plan(nightly_power_limit_w=2000)))
    goal = _plan(resident_must_charge_target_soc=80,
                 resident_must_charge_deadline=START + timedelta(hours=2))
    assert not goal.nightly_full
    assert {s.target_soc for s in _buys(goal)} == {80}



def test_replan_checks_the_price_ceiling_even_after_start():
    plan = _plan(price=lambda i: .50 if i == 0 else .30, nightly_commitment_deadline=DUE)
    assert plan.intent_at(START).intent == HOLD
    assert _buys(plan) and all(s.start > START for s in _buys(plan))


@pytest.mark.parametrize("origin", ["missing", "fixed_backup"])
def test_nightly_never_buys_on_unknown_or_fallback_prices(origin):
    from ems.planner.must_charge import apply_nightly_full

    prices = [PriceSlot(START + i * SLOT, .25) for i in range(32)]
    if origin == "missing":
        del prices[8]
    else:
        prices[8] = PriceSlot(prices[8].start, .25, origin=origin)
    cfg = AdaptiveConfig(
        usable_kwh=10, nightly_full=True, must_charge_capability_ready=True,
        must_charge_device_min_target_soc=5, site_tz=AMS,
    )
    plan = apply_nightly_full(_plan(), prices, START, soc_pct=70, adaptive_cfg=cfg)
    assert not _buys(plan)
    assert plan.intent_at(START).intent == BatteryIntent.ALLOW_SELF_CONSUMPTION


def test_repeated_hour_uses_only_the_cheaper_occurrence_with_local_price_labels():
    from ems.planner.must_charge import apply_nightly_full
    from ems.planner.schedule import Plan, PlanSlot

    now = datetime(2026, 10, 24, 21, tzinfo=UTC)
    starts = [(now + i * SLOT).astimezone(AMS) for i in range(36)]
    prices = [
        PriceSlot(start, .10 if start.hour == 2 and start.fold else .30)
        for start in starts
    ]
    baseline = Plan(now, tuple(PlanSlot(t, HOLD, "idle") for t in starts))
    cfg = AdaptiveConfig(
        usable_kwh=10, nightly_full=True, must_charge_capability_ready=True,
        must_charge_device_min_target_soc=5, site_tz=AMS,
    )
    plan = apply_nightly_full(baseline, prices, now, soc_pct=70, adaptive_cfg=cfg)
    assert [s.start for s in _buys(plan)] == [now + i * SLOT for i in range(16, 20)]
    assert plan.intent_at(now + 16 * SLOT).intent == CHARGE


def test_bounded_battery_programs_and_priority():
    safe = _plan(soc=35, resident_mode="safe", resident_value=65)
    assert safe.target_soc == 65 and _buys(safe)
    assert all(s.target_soc == 65 for s in _buys(safe))
    assert not _buys(_plan(soc=75, resident_mode="safe", resident_value=65))
    blocked = _plan(soc=35, price=lambda i: .6, resident_mode="safe", resident_value=65,
                    max_buy_eur_per_kwh=.22)
    assert not _buys(blocked) and blocked.intent_at(START).intent == HOLD
    cheap = dict(resident_mode="cheap", resident_value=20)
    assert not _buys(_plan(price=lambda i: .2, **cheap))
    assert _buys(_plan(price=lambda i: .19, **cheap))
    assert not _buys(_plan(price=lambda i: .01, must_charge_max_price_eur_per_kwh=0, **cheap))
    assert not _buys(_plan(price=lambda i: .19, max_buy_eur_per_kwh=.18, **cheap))
    for mode in ("room", "self", "trip"):
        assert not _buys(_plan(resident_mode=mode, nightly_full=False))
        goal = _plan(resident_mode=mode, resident_must_charge_target_soc=90,
                     resident_must_charge_deadline=DUE, resident_timed_goal=True)
        assert any(s.target_soc == 90 for s in _buys(goal))


def test_temporary_program_returns_to_previous_at_local_midnight(monkeypatch):
    from ems.planner import programs as p

    monkeypatch.setattr(p, "ACCEPTED", True)
    day = START.date()
    state = {p.KEY: p.new_state({}, day, p.Program("safe", 60), [])}
    state[p.KEY] = p.new_state(state, day, p.Program("trip", 2), [])
    assert p.selection(state, day + timedelta(days=1), live=True) == p.Program("trip", 1)
    assert p.selection(state, day + timedelta(days=2), live=True) == p.Program("safe", 60)


def test_trials_never_activate_from_a_host_restart_or_unrelated_edit(monkeypatch):
    from ems.planner import programs as p
    from ems.web.battery_options import updates

    day = START.date()
    settings = {p.RESERVE: 3, p.ADVICE: False, p.FULL: True}
    monkeypatch.setattr(p, "ACCEPTED", False)
    body = dict(mode="safe", value=65, reserve=3, advice=False, revision="test")
    settings.update(updates(body, settings, START))
    monkeypatch.setattr(p, "ACCEPTED", True)
    settings.update(updates(dict(body, advice=True), settings, START))
    assert p.selection(settings, day, live=True) == p.Program("full")
    settings.update(updates(dict(body, mode="trip", value=1), settings, START))
    assert p.selection(settings, day + timedelta(days=1), live=True) == p.Program("full")
