"""B-46 stage 1: `ControlService` exists as a UNIT — it constructs standalone (no FastAPI /
`create_app`) with mock collaborators + injected callables, and runs a control tick + a full async
cycle end-to-end. This is the proof B-46 asks for: the brain is testable outside the web app.

The exhaustive behaviour of the tick, the car-session lifecycle, the guards and the plan path is
still covered by the app-level suites (test_manual_control / test_car_session / test_car_guard /
test_failsafe_api / test_recovery_wiring / …), which exercise the SAME methods through the aliases
`create_app` sets. Here we only assert the standalone construction + a real tick works.
"""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from ems.clock import FrozenClock
from ems.consumers.start_advice import remember_accepted_window
from ems.control.mode_controller import ModeController
from ems.control.override import Override
from ems.control.service import ControlContext, ControlService
from ems.domain import BatteryIntent, PhysicalMode
from ems.lifecycle import Lifecycle
from ems.planner.budgets import ac_grid_kwh_per_slot, plan_day_efc, planned_grid_charge_kwh
from ems.planner.ev_load import estimate_ev_exogenous_kwh
from ems.planner.load_profile import build_load_profile
from ems.planner.validator import PlanValidation
from ems.settings import effective_settings
from ems.sources.battery import BatteryWriteUnconfirmed, MockBatteryDriver
from ems.sources.prices import PriceSlot
from ems.storage.history import HistoryStore

NOW = datetime(2026, 6, 28, 12, 0, tzinfo=UTC)


def _controlling_controller(driver=None) -> ModeController:
    """A ModeController already driven to CONTROLLING (SPEC §13.3) so `control_tick` may command."""
    lc = Lifecycle(dry_run=False, startup_grace_seconds=0.0)
    lc.start(NOW)
    lc.mark_sensors_validated()
    lc.mark_probe_ok()
    lc.mark_plan_loaded()
    lc.tick(NOW)  # -> CONTROLLING
    return ModeController(driver or MockBatteryDriver(), lc, dry_run=False)  # starts in AUTO


def _service(
    controller: ModeController,
    *,
    audit_store=None,
    car_charging=None,
    price_source=None,
    current_mode=None,
    clock=None,
) -> tuple[ControlService, ControlContext]:
    """Build a ControlService with mock collaborators + trivial injected callables. `price_source`
    is None so the plan path is a no-op (`current_plan()` returns None) — this test drives the
    tick through an active manual override, not the planner, keeping the unit self-contained.
    `car_charging` overrides the (default: never-charging) car reading for the F2 deferral tests."""
    ctx = ControlContext()
    settings = effective_settings({})
    svc = ControlService(
        ctx=ctx,
        settings=settings,
        controller=controller,
        store=None,
        audit_store=audit_store,
        price_source=price_source,
        solar_forecast=None,
        site_tz=ZoneInfo("Europe/Amsterdam"),
        dry_run=False,
        clock=clock,
        current_soc=lambda now: 50.0,
        current_mode=current_mode or (lambda now: PhysicalMode.AUTO),
        current_towers=lambda now: None,
        data_quality=lambda now: "fresh",
        car_charging=car_charging if car_charging is not None else (lambda now: False),
        load_by=lambda starts: {s: 0.0 for s in starts},
        active_strategy=lambda now: "winter",
        # Permissive default: override path (#135) always runs the §8.11 gate; tests that need a
        # rejecting validator replace `_validate_plan_obj` explicitly.
        validate_plan_obj=lambda plan, now: PlanValidation(status="valid"),
        planner_cfg=lambda: None,
        summer_cfg=lambda soc: None,
        adaptive_cfg=lambda: None,
    )
    return svc, ctx


def test_load_by_hour_golden_and_quarter_opt_in():
    svc, ctx = _service(_controlling_controller())
    rows = [
        {"ts": datetime(2026, 6, day, 16, minute, tzinfo=UTC).isoformat(),
         "non_ev_load_w": 1200.0 if minute == 0 else 200.0}
        for day in range(1, 7) for minute in (0, 15, 30, 45)
    ]
    ctx.load_profile_box["profile"] = build_load_profile(rows, svc._site_tz)
    starts = [datetime(2026, 6, 28, 16, minute, tzinfo=UTC) for minute in (0, 15, 30, 45)]
    assert svc.load_by(starts) == dict.fromkeys(starts, 450.0)
    svc._settings["planner.load_profile_resolution"] = "quarter"
    assert svc.load_by(starts) == dict(zip(starts, (1200.0, 200.0, 200.0, 200.0), strict=True))


def test_incomplete_live_prices_return_a_forced_battery_to_auto():
    now = datetime.now(UTC)
    local = now.astimezone(ZoneInfo("Europe/Amsterdam"))
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)

    class _IncompletePrices:
        def slots(self):
            # Deliberately omit one slot from today's otherwise complete local-day curve.
            slots = [PriceSlot(midnight + timedelta(minutes=15 * i), 0.20) for i in range(96)]
            del slots[20]
            return slots

    controller = _controlling_controller()
    controller.driver.apply(PhysicalMode.CHARGE)
    svc, ctx = _service(
        controller,
        price_source=_IncompletePrices(),
        current_mode=lambda now: controller.driver.current_mode(),
    )
    ctx.car_session["active"] = True  # price fail-safe must bypass the EV-stop grace window

    intent, reason, *_ = svc.effective_intent(now)
    records = svc.control_tick(now)

    assert intent is BatteryIntent.ALLOW_SELF_CONSUMPTION
    assert "incomplete prices" in reason
    assert controller.driver.current_mode() is PhysicalMode.AUTO
    assert records


def test_cycle_throughput_today_is_none_without_a_store():
    svc, _ctx = _service(_controlling_controller())
    assert svc.cycle_throughput_today(NOW) is None


def test_control_service_constructs_and_runs_a_tick_standalone():
    # Constructs with no FastAPI in sight, and a manual "charge now" override drives one real tick.
    controller = _controlling_controller()
    svc, ctx = _service(controller)
    ctx.override_box["ov"] = Override(
        intent=BatteryIntent.GRID_CHARGE_TO_TARGET, expires_at=NOW + timedelta(hours=1)
    )

    records = svc.control_tick(NOW)

    # One audit record for the single per-cycle write, and the mock battery was actually commanded
    # to CHARGE (AUTO -> charge, "command sent").
    assert len(records) == 1
    assert "command sent" in records[0]["summary"]
    assert records[0]["detail"]["desired_mode"] == "charge"
    assert controller.driver.current_mode() is PhysicalMode.CHARGE


def test_expected_ev_exogenous_honours_skip_today_setting():
    """#320: ev.skip_date matching today forces 0 kWh exogenous before other sources."""
    controller = _controlling_controller()
    svc, _ = _service(controller)
    svc._settings["ev.day_hint"] = True
    svc._settings["ev.charge_kwh"] = 30.0
    svc._settings["ev.skip_date"] = NOW.astimezone(ZoneInfo("Europe/Amsterdam")).date().isoformat()
    est = svc.expected_ev_exogenous(NOW)
    assert est.expected_kwh == 0.0
    assert est.source == "skipped_today"


@pytest.mark.parametrize(
    "skip_date",
    [
        None,
        (NOW.astimezone(ZoneInfo("Europe/Amsterdam")).date() - timedelta(days=1)).isoformat(),
        "not-a-date",
    ],
)
def test_expected_ev_exogenous_inactive_skip_matches_estimator_without_skip(skip_date):
    svc, _ = _service(_controlling_controller())
    svc._settings["ev.day_hint"] = True
    svc._settings["ev.charge_kwh"] = 30.0
    svc._settings.pop("ev.skip_date", None)
    if skip_date is not None:
        svc._settings["ev.skip_date"] = skip_date

    baseline = estimate_ev_exogenous_kwh(
        now=NOW,
        tz=svc._site_tz,
        expected_day_kwh=None,
        day_hint=True,
        typical_charge_kwh=30.0,
        schedule_raw=svc._settings.get("ev.schedule"),
        daily_ev_rows=None,
    )
    actual = svc.expected_ev_exogenous(NOW)

    assert baseline.expected_kwh > 0.0
    assert (actual.expected_kwh, actual.source, actual.reason) == (
        baseline.expected_kwh, baseline.source, baseline.reason,
    )


def test_expected_ev_exogenous_active_skip_reduces_positive_ev_load_to_zero():
    svc, _ = _service(_controlling_controller())
    svc._settings["ev.day_hint"] = True
    svc._settings["ev.charge_kwh"] = 30.0
    svc._settings.pop("ev.skip_date", None)
    without_skip = svc.expected_ev_exogenous(NOW)

    svc._settings["ev.skip_date"] = NOW.astimezone(svc._site_tz).date().isoformat()
    with_skip = svc.expected_ev_exogenous(NOW)

    assert without_skip.expected_kwh > 0.0
    assert with_skip.expected_kwh == 0.0
    assert with_skip.expected_kwh < without_skip.expected_kwh


def test_adaptive_cfg_uses_effective_floor_when_device_above_reserve():
    """#310 / F-16a: planner cfgs use max(user reserve, probed min_target_soc)."""
    driver = MockBatteryDriver()
    controller = _controlling_controller(driver)
    svc, ctx = _service(controller)
    ctx.capability = replace(driver.probe(), min_target_soc=6.0)
    svc._settings["battery.min_reserve_soc"] = 5.0
    assert svc.effective_floor_soc() == 6.0
    assert svc.adaptive_cfg().reserve_soc_pct == 6.0
    assert svc.recovery_sizing()["reserve_soc_pct"] == 6.0


def test_forced_discharge_sizing_requires_export_intent_and_arming():
    """E-11 / B-105: export sizing arms EXPORT_FOR_PROFIT only — not DISCHARGE_FOR_LOAD."""
    controller = _controlling_controller()
    svc, ctx = _service(controller)
    ctx.override_box["ov"] = Override(
        intent=BatteryIntent.DISCHARGE_FOR_LOAD, expires_at=NOW + timedelta(hours=1)
    )

    intent, _, _, target, power, _, _ = svc.effective_intent(NOW)
    assert intent is BatteryIntent.DISCHARGE_FOR_LOAD
    assert target is None and power is None

    controller.allow_export_discharge = True
    intent, _, _, target, power, _, _ = svc.effective_intent(NOW)
    # DFL still has no export setpoint even when the arming flag is on.
    assert intent is BatteryIntent.DISCHARGE_FOR_LOAD
    assert target is None and power is None

    ctx.override_box["ov"] = Override(
        intent=BatteryIntent.EXPORT_FOR_PROFIT, expires_at=NOW + timedelta(hours=1)
    )
    intent, _, _, target, power, _, _ = svc.effective_intent(NOW)
    assert intent is BatteryIntent.EXPORT_FOR_PROFIT
    assert target == svc._settings["battery.min_reserve_soc"]
    assert power == svc._settings["battery.max_discharge_w"]


def test_control_service_run_cycle_audits_the_write():
    # The async wrapper (run_cycle) serialises on ctx.control_lock, runs the tick off the loop, and
    # writes the tick's records to the injected audit store — proven with a tiny fake store.
    from ems.clock import FrozenClock

    appended: list[tuple[str, str, str]] = []

    class _FakeAudit:
        async def append(self, ts, kind, summary, detail):
            appended.append((ts, kind, summary))

    controller = _controlling_controller()
    svc, ctx = _service(controller, audit_store=_FakeAudit(), clock=FrozenClock(NOW))
    ctx.override_box["ov"] = Override(
        intent=BatteryIntent.GRID_CHARGE_TO_TARGET, expires_at=NOW + timedelta(hours=1)
    )

    asyncio.run(svc.run_cycle())

    assert len(appended) == 1
    ts, kind, summary = appended[0]
    assert ts == NOW.isoformat()
    assert kind == "battery_decision"
    assert "command sent" in summary
    assert controller.driver.current_mode() is PhysicalMode.CHARGE


# ==================================================================================================
# F2 — defer non-safety grid-charge writes while a car discharge session is active
#
# Production audit: ~15 battery-command failures/week, ALL inside ~10 kW car-charging windows — the
# Indevolt's single embedded HTTP server saturates and register writes time out. While a car
# discharge session is active AND the car is still drawing, a non-safety PLANNER grid-charge is
# DEFERRED (no write, no cap/dwell spend, session kept alive) rather than written into the saturated
# device; the B-16 recovery/replan path re-issues it once the session ends. Safety actions (a manual
# override / the car-guard hold / return-to-AUTO / the data fail-safe) are NEVER deferred.
# ==================================================================================================

_CHARGE_INTENT = (
    BatteryIntent.GRID_CHARGE_TO_TARGET,
    "cheap window — charge to full",
    False,
    100.0,
    4000.0,
    None,
    None,
)


def test_f2_defers_planner_grid_charge_during_active_car_session():
    # A planner grid-charge, an active session and the car still drawing => DEFER: no write, audited
    # with outcome "deferred", the session stays alive, and the cap/dwell clock is untouched.
    controller = _controlling_controller()  # MockBatteryDriver starts AUTO
    svc, ctx = _service(controller, car_charging=lambda now: True)
    ctx.car_session["active"] = True
    svc.effective_intent = lambda now: _CHARGE_INTENT  # pin the plan intent (no price wiring)

    records = svc.control_tick(NOW)

    assert controller.driver.current_mode() is PhysicalMode.AUTO  # untouched — nothing written
    assert len(records) == 1
    assert records[0]["detail"]["outcome"] == "deferred"
    assert "deferring grid-charge command" in records[0]["summary"]
    assert ctx.car_session["active"] is True  # session kept alive across the deferral
    # A deferral must NOT spend the daily switch cap or start the dwell clock.
    assert controller.switches_today == 0
    assert controller.last_switch_at is None


def test_f2_defer_counts_toward_catchup_on_session_end():
    controller = _controlling_controller()
    svc, ctx = _service(controller, car_charging=lambda now: True)
    ctx.car_session["active"] = True
    svc.effective_intent = lambda now: _CHARGE_INTENT
    svc.control_tick(NOW)
    assert ctx.car_session["deferred_charge_cycles"] == 1


def test_f2_deferral_is_deduped_across_cycles():
    # Explainability-first, but not spammy: a long car+charge window audits the deferral ONCE, not a
    # row every cycle — mirroring how a recurring held/blocked decision is explained once.
    controller = _controlling_controller()
    svc, ctx = _service(controller, car_charging=lambda now: True)
    ctx.car_session["active"] = True
    svc.effective_intent = lambda now: _CHARGE_INTENT
    first = svc.control_tick(NOW)
    again = svc.control_tick(NOW + timedelta(seconds=1))
    assert len(first) == 1 and first[0]["detail"]["outcome"] == "deferred"
    assert again == []  # deduped — same deferral episode


def test_f2_manual_override_grid_charge_is_not_deferred():
    # SAFETY: a manual "charge now" override bypasses the deferral (priority actions bypass
    # everything). The override wins, ends the car session, and the charge is actually sent.
    controller = _controlling_controller()
    svc, ctx = _service(controller, car_charging=lambda now: True)
    ctx.car_session["active"] = True
    ctx.override_box["ov"] = Override(
        intent=BatteryIntent.GRID_CHARGE_TO_TARGET, expires_at=NOW + timedelta(hours=1)
    )

    svc.control_tick(NOW)  # real effective_intent — the active override resolves to GRID_CHARGE

    assert controller.driver.current_mode() is PhysicalMode.CHARGE  # sent, NOT deferred


def test_car_session_end_arms_catchup_and_invalidates_plan_cache():
    controller = _controlling_controller()
    car_on = {"v": True}
    svc, ctx = _service(controller, car_charging=lambda now: car_on["v"])
    ctx.car_session["active"] = True
    ctx.car_session["commands"] = 2  # a real discharge session ran
    ctx.plan_cache["key"] = "warm"
    ctx.plan_cache["result"] = ("x", [], None)
    svc._settings["control.car_session_end_cycles"] = 1
    svc.effective_intent = lambda now: (
        BatteryIntent.ALLOW_SELF_CONSUMPTION, "x", False, None, None, None, None,
    )

    car_on["v"] = False
    records = svc.control_tick(NOW + timedelta(seconds=1))

    assert any(r.get("detail", {}).get("car_catchup") is True for r in records)
    assert ctx.car_catchup_box.get("pending") is True
    assert ctx.plan_cache["key"] is None


def test_f2_deferred_charge_is_issued_on_the_first_post_session_tick():
    # B-16 pickup: while the car charges the grid-charge is deferred; the moment the car stops the
    # session ends and the still-wanted charge is issued (end_cycles=1 => the session ends at once).
    controller = _controlling_controller()
    car_on = {"v": True}
    svc, ctx = _service(controller, car_charging=lambda now: car_on["v"])
    ctx.car_session["active"] = True
    svc._settings["control.car_session_end_cycles"] = 1
    svc.effective_intent = lambda now: _CHARGE_INTENT

    # Cycle 1: car still charging => deferred, nothing written.
    svc.control_tick(NOW)
    assert controller.driver.current_mode() is PhysicalMode.AUTO
    assert controller.switches_today == 0

    # Car stops => the session ends and the deferred charge is picked up on this post-session tick.
    car_on["v"] = False
    svc.control_tick(NOW + timedelta(seconds=1))
    assert controller.driver.current_mode() is PhysicalMode.CHARGE


def test_f2_master_switch_off_does_not_defer_the_plan():
    # With the car-charging master switch OFF the planner runs untouched — no deferral even with a
    # (stale) active-session flag and the car drawing.
    controller = _controlling_controller()
    svc, ctx = _service(controller, car_charging=lambda now: True)
    ctx.car_session["active"] = True
    svc._settings["control.hold_battery_when_car_charging"] = False
    svc._settings["control.car_session_end_cycles"] = 1
    svc.effective_intent = lambda now: _CHARGE_INTENT

    svc.control_tick(NOW)
    assert controller.driver.current_mode() is PhysicalMode.CHARGE  # plan ran, not deferred


# ==================================================================================================
# B-46 (b) — the tick consults ActionDecision.audit (F3) when recording an unconfirmed incident row
#
# The controller's episode de-dupe sets dec.audit False for repeat "device slow" cycles within one
# stuck episode (and True again after ~60 min). The tick must record ONE incident row per episode,
# not one per cycle — and honour the hourly re-log (which the old held-box latch would suppress).
# ==================================================================================================


class _AlwaysUnconfirmedDriver(MockBatteryDriver):
    """Every write times out (BatteryWriteUnconfirmed) — the stuck 'device slow' episode."""

    def apply(self, mode, *, target_soc=None, power_w=None):
        raise BatteryWriteUnconfirmed("device slow — write timed out")


def test_repeated_unconfirmed_episode_records_one_incident_row_then_relogs_hourly():
    # A manual override forces a write every tick (bypasses dwell) so all cycles hit the unconfirmed
    # path. dec.audit gates the incident row: one for the episode, then one more after >60 min.
    controller = _controlling_controller(_AlwaysUnconfirmedDriver())
    svc, ctx = _service(controller)
    ctx.override_box["ov"] = Override(
        intent=BatteryIntent.GRID_CHARGE_TO_TARGET, expires_at=NOW + timedelta(hours=3)
    )

    rows = []
    for i in range(5):  # five back-to-back cycles within the hour
        rows += svc.control_tick(NOW + timedelta(seconds=i))
    within_hour = [r for r in rows if r["detail"].get("outcome") == "unconfirmed"]
    assert len(within_hour) == 1  # ONE incident for the whole episode, not one per cycle
    assert "unconfirmed" in within_hour[0]["summary"]

    # Still stuck >60 min later → a SECOND incident row (periodic evidence of the ongoing outage).
    later = svc.control_tick(NOW + timedelta(minutes=61))
    relog = [r for r in later if r["detail"].get("outcome") == "unconfirmed"]
    assert len(relog) == 1


# ==================================================================================================
# Intent persistence (anti-flap) — a ROUTINE (idle / non-AUTO) intent change must persist
# control.intent_persistence_cycles consecutive cycles before it commands the battery, so a
# transient auto<->idle flap can never burn the daily switch cap and starve a committed grid-charge
# (the 07-12 incident: 13 routine flaps exhausted the cap by 09:48, a COMMITTED charge then missed
# its deadline by 66 min). EXEMPT — act immediately: a manual override, a car-charging safety
# context, the first GRID_CHARGE of the day, and any return-to-AUTO / fail-safe (AUTO is never
# held, mirroring the controller's _gate). Later catch-up CHARGE re-entries use persistence
# (EMS-38). 1 = legacy (no smoothing).
# ==================================================================================================

_HOLD = (BatteryIntent.HOLD_RESERVE, "hold reserve", False, None, None, None, None)
_CHARGE = (BatteryIntent.GRID_CHARGE_TO_TARGET, "cheap window", False, 90.0, 4000.0, None, None)
_ASC = (BatteryIntent.ALLOW_SELF_CONSUMPTION, "self-consumption", False, None, None, None, None)


def test_routine_intent_change_is_observed_before_switching():
    # settings default intent_persistence_cycles=2 => cycle 1 OBSERVES (no write), cycle 2 ACTS.
    controller = _controlling_controller()  # AUTO
    svc, ctx = _service(controller)
    svc.effective_intent = lambda now: _HOLD

    first = svc.control_tick(NOW)
    assert controller.driver.current_mode() is PhysicalMode.AUTO  # nothing written on cycle 1
    assert len(first) == 1 and first[0]["detail"]["outcome"] == "intent_pending"
    assert "confirming" in first[0]["summary"]
    assert controller.switches_today == 0  # no switch spent while observing

    svc.control_tick(NOW + timedelta(seconds=1))  # same intent persists -> act
    assert controller.driver.current_mode() is PhysicalMode.IDLE


def test_transient_flap_never_issues_a_switch_or_burns_the_cap():
    # The 07-12 pattern: routine idle<->auto flapping at ~1-cycle period. With persistence=2 the
    # idle side is never confirmed, so ZERO writes happen and the daily switch cap is untouched.
    controller = _controlling_controller()  # AUTO
    svc, ctx = _service(controller)
    state = {"i": 0}

    def flapping(now):
        state["i"] += 1
        return _HOLD if state["i"] % 2 else _ASC  # idle, auto, idle, auto, ...

    svc.effective_intent = flapping
    for k in range(12):
        svc.control_tick(NOW + timedelta(seconds=k))
    assert controller.driver.current_mode() is PhysicalMode.AUTO  # never switched to idle
    assert controller.switches_today == 0  # daily cap untouched


def test_committed_grid_charge_is_never_held_for_persistence():
    # First deadline-bearing commitment of the day must not lose a cycle to smoothing.
    # (Catch-up re-entry persistence is covered in test_peak_hold_anti_flap.py — EMS-38.)
    controller = _controlling_controller()  # AUTO
    svc, ctx = _service(controller)
    svc.effective_intent = lambda now: _CHARGE
    svc.control_tick(NOW)
    assert controller.driver.current_mode() is PhysicalMode.CHARGE  # acted on the FIRST cycle


def test_return_to_auto_acts_immediately_not_held():
    # Return-to-AUTO / fail-safe is exempt: AUTO is never held (mirrors _gate).
    controller = _controlling_controller()
    controller.driver.apply(PhysicalMode.IDLE)  # start in IDLE
    svc, ctx = _service(controller)
    svc._current_mode = lambda now: PhysicalMode.IDLE
    svc.effective_intent = lambda now: _ASC
    svc.control_tick(NOW)
    assert controller.driver.current_mode() is PhysicalMode.AUTO  # immediate on cycle 1


def test_manual_override_bypasses_intent_persistence():
    # A manual override is a deliberate priority command — never smoothed (HOLD_RESERVE -> IDLE).
    controller = _controlling_controller()  # AUTO
    svc, ctx = _service(controller)
    svc.effective_intent = lambda now: (  # override_active=True (4th element)
        BatteryIntent.HOLD_RESERVE,
        "override",
        True,
        None,
        None,
        None,
        None,
    )
    svc.control_tick(NOW)
    assert controller.driver.current_mode() is PhysicalMode.IDLE  # acted at once


def test_car_charging_safety_context_bypasses_persistence():
    # While the car charges the final decide runs with priority=True (a safety context) — a routine
    # hold there must act immediately, never be smoothed (car-guard exemption).
    controller = _controlling_controller()  # AUTO
    svc, ctx = _service(controller, car_charging=lambda now: True)
    svc.effective_intent = lambda now: _HOLD  # car_action None -> falls through to the final decide
    svc.control_tick(NOW)
    assert controller.driver.current_mode() is PhysicalMode.IDLE  # acted at once (priority)


def test_persistence_cycles_one_reproduces_legacy_immediate_switch():
    controller = _controlling_controller()  # AUTO
    svc, ctx = _service(controller)
    svc._settings["control.intent_persistence_cycles"] = 1  # legacy: no smoothing
    svc.effective_intent = lambda now: _HOLD
    svc.control_tick(NOW)
    assert controller.driver.current_mode() is PhysicalMode.IDLE  # acted on cycle 1


def test_persistence_hold_is_audited_once_across_the_hold():
    # A multi-cycle hold (persistence=3) is explained ONCE, deduped — not one log per cycle.
    controller = _controlling_controller()  # AUTO
    svc, ctx = _service(controller)
    svc._settings["control.intent_persistence_cycles"] = 3  # observe two cycles, act on the third
    svc.effective_intent = lambda now: _HOLD
    c1 = svc.control_tick(NOW)
    c2 = svc.control_tick(NOW + timedelta(seconds=1))
    c3 = svc.control_tick(NOW + timedelta(seconds=2))  # noqa: F841 — acts here
    pend1 = [r for r in c1 if r["detail"]["outcome"] == "intent_pending"]
    pend2 = [r for r in c2 if r["detail"]["outcome"] == "intent_pending"]
    assert len(pend1) == 1  # explained once...
    assert pend2 == []  # ...deduped on the second observe cycle
    assert controller.driver.current_mode() is PhysicalMode.IDLE  # acted on the third


@pytest.mark.parametrize("mode", ["static_discharge", "match_home_load"])
def test_stable_car_session_preserves_command_budget_for_later_retune(mode):
    from ems.planner.load_profile import LoadProfile

    class RecordingDriver(MockBatteryDriver):
        def __init__(self):
            super().__init__()
            self.writes = []

        def apply(self, mode, *, target_soc=None, power_w=None):
            self.writes.append((mode, target_soc, power_w))
            return super().apply(mode, target_soc=target_soc, power_w=power_w)

    driver = RecordingDriver()
    svc, ctx = _service(
        _controlling_controller(driver),
        car_charging=lambda now: True,
        current_mode=lambda now: driver.current_mode(),
    )
    svc._settings["control.car_charging_battery_mode"] = mode
    svc._settings["control.car_discharge_w"] = 800
    ctx.load_profile_box["profile"] = LoadProfile(dict.fromkeys(range(24), 800), svc._site_tz)
    ctx.override_box["ov"] = Override(
        intent=BatteryIntent.ALLOW_SELF_CONSUMPTION, expires_at=NOW + timedelta(hours=2)
    )
    for minute in range(0, 60, 10):
        svc.control_tick(NOW + timedelta(minutes=minute))
    assert driver.writes == [(PhysicalMode.DISCHARGE, 10.0, 800)]
    assert ctx.car_session["commands"] == 1
    svc._settings["control.car_discharge_w"] = 1400
    ctx.load_profile_box["profile"] = LoadProfile(dict.fromkeys(range(24), 1400), svc._site_tz)
    svc.control_tick(NOW + timedelta(hours=1))
    assert driver.writes == [
        (PhysicalMode.DISCHARGE, 10.0, 800),
        (PhysicalMode.DISCHARGE, 10.0, 1400),
    ]
    assert ctx.car_session["commands"] == 2


def test_storage_lock_does_not_mark_the_cycle_fail_safe(tmp_path, monkeypatch, caplog):
    """F-45: history/audit/gas/carbon lock errors keep the cycle outcome and fail_safe=0."""
    import logging
    import sqlite3

    import ems.storage.sqlite_guard as guard
    from ems.control.loop_counters import LOOP_COUNTERS
    from ems.storage.audit import AuditStore
    from ems.storage.history import HistoryStore

    monkeypatch.setattr(guard, "BACKOFF_S", (0.0, 0.0))
    guard.reset_lock_stats()
    db = str(tmp_path / "ems.sqlite")
    history = HistoryStore(db)
    audit = AuditStore(db)

    async def prime():
        await history.init()
        await audit.init()

    asyncio.run(prime())

    def _hit(sql: object, needles: tuple[str, ...]) -> bool:
        text = str(sql)
        if text.lstrip().upper().startswith("PRAGMA"):
            return False
        return any(needle in text for needle in needles)

    def _patch(connection, needles: tuple[str, ...]) -> None:
        orig_execute = connection.execute
        orig_many = connection.executemany

        async def execute(sql, *args, **kwargs):
            if _hit(sql, needles):
                raise sqlite3.OperationalError("database is locked")
            return await orig_execute(sql, *args, **kwargs)

        async def executemany(sql, *args, **kwargs):
            if _hit(sql, needles):
                raise sqlite3.OperationalError("database is locked")
            return await orig_many(sql, *args, **kwargs)

        connection.execute = execute
        connection.executemany = executemany

    _patch(history._db, ("plan_history", "gas_readings", "carbon_intensity"))
    _patch(audit._db, ("audit_log",))

    controller = _controlling_controller()
    svc, _ctx = _service(controller, audit_store=audit)
    before = guard.storage_write_retries()
    LOOP_COUNTERS.reset()

    async def run():
        await history.record_plan("2026-06-28T12:00:00+00:00", {"strategy": "summer"})
        await history.record_gas("2026-06-28T12:00:00+00:00", 10.0)
        await history.upsert_carbon([("2026-06-28T12:00:00+00:00", 0.2)])
        await audit.append("2026-06-28T12:00:00+00:00", "note", "locked", {})
        await svc.run_cycle()

    with caplog.at_level(logging.INFO, logger="ems.recorder"):
        asyncio.run(run())

    summaries = [
        r.getMessage() for r in caplog.records if "control.cycle_summary" in r.getMessage()
    ]
    assert summaries, "cycle_summary was not logged"
    assert "fail_safe=0" in summaries[-1]
    warns = [
        r for r in caplog.records
        if r.levelno == logging.WARNING and "non-critical sqlite write skipped" in r.getMessage()
    ]
    assert len(warns) == 1
    assert guard.storage_write_retries() >= before + 1
    assert controller.driver.current_mode() is PhysicalMode.AUTO
    assert LOOP_COUNTERS.outcomes["fail_safe"] == 0


def test_unsafe_sensors_and_bad_prices_still_count_as_fail_safe():
    """A storage-lock decoupling must not hide a real sensor or price failure (F-45)."""
    from ems.control.loop_counters import LOOP_COUNTERS
    from ems.price_quality import PriceHorizonStatus

    controller = _controlling_controller()
    svc, _ctx = _service(controller)
    LOOP_COUNTERS.reset()
    svc._data_quality = lambda now: "unsafe"
    svc._observe_cycle_counters(NOW, [], latency_ms=1.0)
    assert LOOP_COUNTERS.outcomes["fail_safe"] == 1

    LOOP_COUNTERS.reset()
    svc._data_quality = lambda now: "fresh"
    svc._observe_cycle_counters(
        NOW, [{"detail": {"outcome": "idempotent", "reason":
                          "holding self-consumption (fail-safe: stale grid); "
                          "sqlite write lock on audit"}}], latency_ms=1.0,
    )
    assert LOOP_COUNTERS.outcomes["fail_safe"] == 1

    LOOP_COUNTERS.reset()
    svc._data_quality = lambda now: "fresh"
    svc._price_horizon_status = PriceHorizonStatus(False, "incomplete", 0, None)
    svc._observe_cycle_counters(
        NOW, [{"detail": {"outcome": "idempotent", "reason": "sqlite write lock on gas"}}],
        latency_ms=1.0,
    )
    assert LOOP_COUNTERS.outcomes["fail_safe"] == 1

    LOOP_COUNTERS.reset()
    svc._price_horizon_status = None
    svc._observe_cycle_counters(
        NOW, [{"detail": {"outcome": "idempotent",
                          "reason": "holding self-consumption (fail-safe: stale grid)"}}],
        latency_ms=1.0,
    )
    assert LOOP_COUNTERS.outcomes["fail_safe"] == 1


def test_control_state_lock_alerts_without_an_extra_battery_write(tmp_path, monkeypatch):
    """control_state give-up: 3 attempts, audit F-45, alert, flag unchanged, no extra write."""
    import sqlite3

    import ems.storage.sqlite_guard as guard
    from ems.storage.control_state import ControlStateStore

    monkeypatch.setattr(guard, "BACKOFF_S", (0.0, 0.0))
    guard.reset_lock_stats()
    store = ControlStateStore(str(tmp_path / "ems.sqlite"))
    store.init()
    attempts = {"n": 0}

    def _boom() -> None:
        attempts["n"] += 1
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(store, "_conn", _boom)
    writes: list[PhysicalMode] = []
    driver = MockBatteryDriver()
    original = driver.apply

    def _spy(mode, **kwargs):
        writes.append(mode)
        return original(mode, **kwargs)

    driver.apply = _spy
    controller = _controlling_controller(driver)
    controller.last_command_unconfirmed = True
    controller._on_state_change = store.save
    store.save(controller.state_snapshot())
    assert attempts["n"] == 3
    assert writes == []
    assert controller.last_command_unconfirmed is True

    class _Audit:
        def __init__(self) -> None:
            self.rows: list[tuple] = []

        async def append(self, ts, category, summary, detail):
            self.rows.append((category, summary, detail))

    class _Notify:
        def __init__(self) -> None:
            self.keys: list[str] = []

        async def send(self, key, title, body, **kwargs):
            self.keys.append(key)
            return 1

    audit = _Audit()
    notify = _Notify()
    svc, _ctx = _service(controller, audit_store=audit)
    svc._storage_notifier = notify
    asyncio.run(svc._report_critical_storage_failures(NOW))
    assert writes == []
    assert len(audit.rows) == 1
    assert audit.rows[0][0] == "control_state_write_failed"
    assert audit.rows[0][2]["audit_id"] == "F-45"
    assert notify.keys == ["control_state_locked"]
    assert controller.last_command_unconfirmed is True

    # A real command still happens once; the failed persist does not add a second write.
    guard.reset_lock_stats()
    attempts["n"] = 0
    controller.decide(BatteryIntent.GRID_CHARGE_TO_TARGET, NOW, target_soc=80)
    assert writes == [PhysicalMode.CHARGE]
    assert attempts["n"] == 3
    asyncio.run(svc._report_critical_storage_failures(NOW))
    assert writes == [PhysicalMode.CHARGE]


class _EnergyTrackingDriver(MockBatteryDriver):
    """Mock driver that accrues grid energy while in CHARGE (for commitment replay tests)."""

    def __init__(self, *, charge_power_w: float = 4000.0) -> None:
        super().__init__()
        self.charge_power_w = charge_power_w
        self.grid_import_kwh = 0.0

    def apply(self, mode, *, target_soc=None, power_w=None):
        pw = power_w or self.charge_power_w
        accepted = super().apply(mode, target_soc=target_soc, power_w=pw)
        return accepted

    def accrue(self, dt_seconds: float) -> None:
        if self.current_mode() is PhysicalMode.CHARGE:
            pw = self.last_power_w or self.charge_power_w
            self.grid_import_kwh += (pw / 1000.0) * (dt_seconds / 3600.0)


def test_oct14_pattern_commitment_charges_after_routine_cap_exhausted():
    """14-okt audit (F-01): 10 routine flaps before the cheap window must not cap-block charging.

    #316 AC5: once #309's separate commitment budget is in place, this replay does not
    increment `charge_blocked_by_cap` (the planned charge is applied, not held).
    """
    from ems.control.loop_counters import LOOP_COUNTERS
    LOOP_COUNTERS.reset()
    window_start = datetime(2026, 10, 14, 2, 0, tzinfo=ZoneInfo("Europe/Amsterdam"))
    driver = _EnergyTrackingDriver(charge_power_w=4000.0)
    controller = _controlling_controller(driver)
    controller.max_switches_per_day = 10
    controller.min_dwell = timedelta(seconds=600)
    controller.switches_today = 10
    controller.last_switch_at = window_start - timedelta(minutes=11)
    svc, _ctx = _service(controller)
    svc._settings["control.min_dwell_seconds"] = 600
    svc.effective_intent = lambda now: _CHARGE

    cap_hits = []
    records = svc.control_tick(window_start)
    for rec in records:
        if rec.get("detail", {}).get("outcome") == "cap_reached":
            cap_hits.append(rec)
    assert not cap_hits
    assert driver.current_mode() is PhysicalMode.CHARGE
    assert any(r.get("detail", {}).get("outcome") == "applied" for r in records)

    prev = window_start
    for hour in range(1, 3):
        now = window_start + timedelta(hours=hour)
        driver.accrue((now - prev).total_seconds())
        prev = now
        recs = svc.control_tick(now)
        cap_hits.extend(r for r in recs if r.get("detail", {}).get("outcome") == "cap_reached")
    driver.accrue((window_start + timedelta(hours=2) - prev).total_seconds())
    assert driver.grid_import_kwh >= 2.0  # ≥1 kWh per started window hour at 4 kW
    assert cap_hits == []
    assert LOOP_COUNTERS.snapshot()["charge_blocked_by_cap"] == 0


def test_floor_hold_plan_tick_does_not_add_mode_writes():
    """#312 AC5: marked floor-hold at the reserve matches DISCHARGE_FOR_LOAD write count."""
    from ems.planner.projection import BatteryModel, mark_floor_holds, project_energy
    from ems.planner.schedule import Plan, PlanSlot

    floor = 10.0
    start = NOW
    model = BatteryModel(
        usable_kwh=10.0, max_charge_w=4000.0, max_discharge_w=4000.0,
        round_trip_efficiency=1.0, reserve_soc_pct=floor,
    )
    dfl_slot = PlanSlot(start, BatteryIntent.DISCHARGE_FOR_LOAD, "peak", floor_soc=floor)
    raw = Plan(created_at=start, slots=(dfl_slot,))
    proj = project_energy(
        raw.slots, start_soc_pct=floor, solar_w_by={start: 0.0},
        load_w_by={start: 800.0}, model=model,
    )
    marked = mark_floor_holds(raw, proj, floor, start_soc_pct=floor)
    assert marked.slots[0].intent is BatteryIntent.HOLD_RESERVE

    def _switches_after_ticks(intent, reason):
        controller = _controlling_controller()
        plan = marked if intent is BatteryIntent.HOLD_RESERVE else raw
        svc, _ctx = _service(controller)
        svc._current_soc = lambda now: floor
        svc.current_plan = lambda now=None: (start, [], plan)
        svc.effective_intent = lambda now: (
            intent, reason, False, None, None, None, None,
        )
        before = controller.switches_today
        for k in range(8):
            svc.control_tick(start + timedelta(seconds=k))
        return controller.switches_today - before, controller.driver.current_mode()

    dfl_delta, dfl_mode = _switches_after_ticks(
        BatteryIntent.DISCHARGE_FOR_LOAD, "peak",
    )
    hold_delta, hold_mode = _switches_after_ticks(
        BatteryIntent.HOLD_RESERVE, marked.slots[0].reason,
    )
    assert hold_delta == dfl_delta == 0
    assert hold_mode is dfl_mode is PhysicalMode.AUTO


def test_current_plan_uses_injected_clock_and_explicit_time_consistently():
    from ems.clock import FrozenClock

    midnight = NOW.astimezone(ZoneInfo("Europe/Amsterdam")).replace(hour=0, minute=0)

    class Prices:
        def slots(self):
            return [PriceSlot(midnight + timedelta(minutes=15 * i), 0.2) for i in range(192)]

    svc, _ = _service(_controlling_controller(), price_source=Prices(), clock=FrozenClock(NOW))
    seen = []
    svc._current_soc = lambda now: seen.append(now) or 50.0
    svc._planner_cfg = svc.planner_cfg
    svc._summer_cfg = svc.summer_cfg
    svc._adaptive_cfg = svc.adaptive_cfg
    for explicit in (None, NOW + timedelta(minutes=30)):
        expected = explicit or NOW
        result = svc.current_plan() if explicit is None else svc.current_plan(explicit)
        assert result is not None
        at, _, plan = result
        assert at == plan.created_at == expected
        assert seen and set(seen) == {expected}
        seen.clear()


def test_cap_block_of_planned_grid_charge_counts_then_clears():
    """#316: a >=15 min GRID_CHARGE held by the commitment cap is tagged and counted per cycle.

    A shorter slot does not count. The next tick that is not blocked clears the alert flag.
    The decision itself is still cap_reached / applied — this only tags and counts.
    """
    from ems.control.loop_counters import LOOP_COUNTERS
    from ems.planner.schedule import SLOT, Plan, PlanSlot

    LOOP_COUNTERS.reset()
    start = NOW
    slot = PlanSlot(
        start, BatteryIntent.GRID_CHARGE_TO_TARGET, "cheap window",
        target_soc=80.0, end=start + SLOT,
    )
    plan = Plan(created_at=start, slots=(slot,), strategy="winter",
                target_soc=80.0, deadline=start + 4 * SLOT)
    controller = _controlling_controller()
    controller.commitment_switches_today = 6  # settings default commitment cap
    svc, _ctx = _service(controller)
    svc.effective_intent = lambda now: _CHARGE
    svc.current_plan = lambda now=None: (now or start, [], plan)

    recs = svc.control_tick(start)
    assert svc.charge_blocked_by_cap is True
    assert LOOP_COUNTERS.snapshot()["charge_blocked_by_cap"] == 1
    tagged = [r for r in recs if r.get("detail", {}).get("charge_blocked_by_cap") is True]
    assert len(tagged) == 1 and tagged[0]["detail"]["outcome"] == "cap_reached"
    assert controller.driver.current_mode() is PhysicalMode.AUTO  # held, not written

    svc.control_tick(start + timedelta(minutes=1))
    assert LOOP_COUNTERS.snapshot()["charge_blocked_by_cap"] == 2  # per cycle, audit stays deduped

    short = PlanSlot(
        start, BatteryIntent.GRID_CHARGE_TO_TARGET, "too short to alert",
        target_soc=80.0, end=start + timedelta(minutes=5),
    )
    short_plan = Plan(created_at=start, slots=(short,), strategy="winter",
                      target_soc=80.0, deadline=start + timedelta(minutes=5))
    svc.current_plan = lambda now=None: (now or start, [], short_plan)
    svc.control_tick(start + timedelta(minutes=1))
    assert svc.charge_blocked_by_cap is False
    assert LOOP_COUNTERS.snapshot()["charge_blocked_by_cap"] == 2

    controller.commitment_switches_today = 0
    svc.current_plan = lambda now=None: (now or start, [], plan)
    svc.control_tick(start + timedelta(minutes=2))
    assert svc.charge_blocked_by_cap is False
    assert controller.driver.current_mode() is PhysicalMode.CHARGE


def test_recovery_call_receives_wear_and_risk_from_settings(monkeypatch):
    """#327: _plan_with_recovery_uncached passes the existing planner wear settings through."""
    from ems.planner.recovery import NOT_APPLICABLE, CompletionStatus
    from ems.planner.schedule import Plan, PlanSlot

    svc, _ctx = _service(_controlling_controller())
    captured: dict = {}

    def fake_recover(plan, now, **kwargs):
        captured.update(kwargs)
        return plan, CompletionStatus(NOT_APPLICABLE, 0.0, "not this cycle"), None

    monkeypatch.setattr("ems.control.service.recover_if_needed", fake_recover)
    plan = Plan(
        created_at=NOW,
        slots=(PlanSlot(NOW, BatteryIntent.ALLOW_SELF_CONSUMPTION, "idle"),),
        strategy="winter",
    )
    svc.build_plan_now = lambda now: (now, [PriceSlot(NOW, 0.20)], plan)
    svc._current_soc = lambda now: 40.0
    svc._plan_with_recovery_uncached(NOW)
    assert captured["degradation_eur_per_kwh"] == float(
        svc._settings["planner.degradation_eur_per_kwh"],
    )
    assert captured["risk_margin_eur_per_kwh"] == float(
        svc._settings["planner.risk_margin_eur_per_kwh"],
    )


def _two_local_days(when: datetime, tz: ZoneInfo) -> list[PriceSlot]:
    local = when.astimezone(tz)
    midnight = datetime(local.year, local.month, local.day, tzinfo=tz)
    start = midnight.astimezone(UTC)
    end = (midnight + timedelta(days=2)).astimezone(UTC)
    out = []
    cursor = start
    step = timedelta(minutes=15)
    while cursor < end:
        hour = cursor.astimezone(tz).hour
        out.append(PriceSlot(cursor, 0.05 if hour < 6 else 0.40))
        cursor += step
    return out


class _PriceCurve:
    def __init__(self, slots) -> None:
        self._slots = slots

    def slots(self):
        return list(self._slots)


def test_large_accepted_bump_stays_inside_daily_and_cycle_ceilings(tmp_path):
    """#334 AC5: a huge accepted load bump cannot lift grid charge past #317/#318."""
    tz = ZoneInfo("Europe/Amsterdam")
    when = datetime(2026, 1, 15, 1, 0, tzinfo=UTC)
    svc, _ctx = _service(
        _controlling_controller(),
        price_source=_PriceCurve(_two_local_days(when, tz)),
        clock=FrozenClock(when),
    )
    svc._planner_cfg = svc.planner_cfg
    svc._summer_cfg = svc.summer_cfg
    svc._adaptive_cfg = svc.adaptive_cfg
    svc._load_by = svc.load_by
    svc._current_soc = lambda now: 5.0
    store = HistoryStore(str(tmp_path / "hist.sqlite"))
    asyncio.run(store.init())
    svc._store = store
    svc._settings["battery.overnight_load_kwh"] = 18.0
    svc._settings["battery.usable_kwh"] = 10.8
    svc._settings["battery.max_charge_w"] = 4000.0
    svc._settings["planner.max_daily_grid_charge_kwh"] = 12.0
    svc._settings["planner.max_cycles_per_day"] = 1.5
    svc._settings["planner.round_trip_efficiency"] = 0.9

    plain = svc.plan_with_recovery(when)
    assert plain is not None
    day = when.astimezone(tz).date()
    per_slot = ac_grid_kwh_per_slot(4000.0)
    assert per_slot == 1.0
    plain_kwh = planned_grid_charge_kwh(plain[2], per_slot, tz=tz, day=day)
    assert plain_kwh > 0.0
    assert plain_kwh <= 12.0

    start = datetime(2026, 1, 15, 1, 0, tzinfo=UTC)
    end = start + timedelta(hours=4)
    remember_accepted_window(
        _Mem(svc), "washer", start, end, 16, 80.0, when,
    )
    # 80 kWh / 16 slots / 0.25 h × 1000 = 20000 W on each accepted slot.
    bumped_load = svc.load_by([start, start + timedelta(minutes=15), end])
    base_load = 18.0 * 1000.0 / 12.0
    assert bumped_load[start] - base_load == 20000.0
    assert bumped_load[end] - base_load == 0.0

    bumped = svc.plan_with_recovery(when)
    assert bumped is not None
    plan = bumped[2]
    bumped_kwh = planned_grid_charge_kwh(plan, per_slot, tz=tz, day=day)
    assert plain_kwh == 10.0
    assert bumped_kwh == 10.0
    charge_slots = [
        s for s in plan.slots
        if s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET
        and s.start.astimezone(tz).date() == day
    ]
    for slot in charge_slots:
        assert slot.power_w == 4000.0
        assert slot.power_w * 0.25 / 1000.0 == 1.0
    efc = plan_day_efc(
        plan, 10.8,
        round_trip_efficiency=0.9,
        charge_fallback_w=4000.0,
        tz=tz,
    )
    assert efc.get(day, 0.0) <= 1.5
    # A tighter daily ceiling still caps the bumped plan. Same frozen instant.
    svc._settings["planner.max_daily_grid_charge_kwh"] = 2.0
    svc._ctx.plan_cache["key"] = None
    tight = svc.plan_with_recovery(when)
    assert tight is not None
    tight_kwh = planned_grid_charge_kwh(tight[2], per_slot, tz=tz, day=day)
    assert tight_kwh <= 2.0
    tight_efc = plan_day_efc(
        tight[2], 10.8,
        round_trip_efficiency=0.9,
        charge_fallback_w=4000.0,
        tz=tz,
    )
    assert tight_efc.get(day, 0.0) <= 1.5


class _Mem:
    def __init__(self, svc) -> None:
        self.values: dict[str, str] = {}
        svc._cache_store = self

    def get(self, key: str):
        return self.values.get(key)

    def set(self, key: str, value: str, ttl_seconds: float) -> None:
        self.values[key] = value

    def _delete_key(self, key: str) -> None:
        self.values.pop(key, None)


def test_a_round_that_fails_counts_as_silence(monkeypatch):
    from ems.control import service as service_module

    svc, _ctx = _service(_controlling_controller())
    touched = []
    monkeypatch.setattr(service_module, "touch_control", lambda: touched.append(1))
    monkeypatch.setattr(svc, "_control_tick_body", lambda now: [])
    svc.control_tick(NOW)
    assert touched == [1]

    def broken(now):
        raise RuntimeError("planner bug")

    monkeypatch.setattr(svc, "_control_tick_body", broken)
    with pytest.raises(RuntimeError):
        svc.control_tick(NOW)
    assert touched == [1]
