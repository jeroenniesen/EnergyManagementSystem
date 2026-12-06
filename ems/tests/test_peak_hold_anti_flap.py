"""EMS-38 — peak-hold anti-flap + commitment re-entry persistence.

Morning HOLD↔ALLOW thrash after overnight buy drained SoC in vendor AUTO and burned
commitment switches on catch-up CHARGE (Mini 2026-12-06: 4/4 by midday). Prefer HOLD while a
later peak remains; require intent persistence for catch-up CHARGE re-entry.
"""
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from ems.control.mode_controller import ModeController
from ems.control.safety import plan_has_later_peak, resolve_peak_hold_anti_flap
from ems.control.service import ControlContext, ControlService
from ems.domain import BatteryIntent, PhysicalMode
from ems.lifecycle import Lifecycle
from ems.planner.schedule import Plan, PlanSlot
from ems.planner.validator import PlanValidation
from ems.settings import effective_settings
from ems.sources.battery import MockBatteryDriver

NOW = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)
PEAK = NOW + timedelta(hours=8)
_HOLD = (BatteryIntent.HOLD_RESERVE, "hold for peak", False, None, None, None, None)
_ASC = (BatteryIntent.ALLOW_SELF_CONSUMPTION, "self-consumption", False, None, None, None, None)
_CHARGE = (BatteryIntent.GRID_CHARGE_TO_TARGET, "catch-up", False, 94.0, 4000.0, None, None)
_DISCHARGE = (BatteryIntent.DISCHARGE_FOR_LOAD, "evening peak", False, None, None, None, None)


def _peak_plan(*, now: datetime = NOW) -> Plan:
    return Plan(
        created_at=now,
        slots=(
            PlanSlot(now, BatteryIntent.HOLD_RESERVE, "hold"),
            PlanSlot(PEAK, BatteryIntent.DISCHARGE_FOR_LOAD, "peak"),
        ),
        strategy="winter",
        target_soc=94.0,
        deadline=PEAK,
    )


# --- pure helper ---------------------------------------------------------------------------------

def test_plan_has_later_peak_true_when_discharge_ahead():
    assert plan_has_later_peak(_peak_plan(), NOW) is True


def test_plan_has_later_peak_false_when_peak_passed():
    assert plan_has_later_peak(_peak_plan(), PEAK + timedelta(minutes=1)) is False


def test_allow_remapped_to_hold_at_high_soc_with_peak():
    intent, reason, holding = resolve_peak_hold_anti_flap(
        BatteryIntent.ALLOW_SELF_CONSUMPTION,
        soc_pct=90.0,
        min_reserve_soc=5.0,
        observed_mode=PhysicalMode.IDLE,
        has_later_peak=True,
        holding=False,
    )
    assert intent is BatteryIntent.HOLD_RESERVE
    assert holding is True
    assert reason is not None and "peak-hold anti-flap" in reason


def test_hold_arms_latch_quietly():
    intent, reason, holding = resolve_peak_hold_anti_flap(
        BatteryIntent.HOLD_RESERVE,
        soc_pct=90.0,
        min_reserve_soc=5.0,
        observed_mode=PhysicalMode.AUTO,
        has_later_peak=True,
        holding=False,
    )
    assert intent is BatteryIntent.HOLD_RESERVE
    assert reason is None and holding is True


def test_no_peak_leaves_allow_unchanged():
    intent, reason, holding = resolve_peak_hold_anti_flap(
        BatteryIntent.ALLOW_SELF_CONSUMPTION,
        soc_pct=90.0,
        min_reserve_soc=5.0,
        observed_mode=PhysicalMode.AUTO,
        has_later_peak=False,
        holding=True,
    )
    assert intent is BatteryIntent.ALLOW_SELF_CONSUMPTION
    assert reason is None and holding is False


def test_floor_band_not_owned_by_peak_latch():
    intent, reason, holding = resolve_peak_hold_anti_flap(
        BatteryIntent.ALLOW_SELF_CONSUMPTION,
        soc_pct=6.0,  # within floor+3 of reserve 5
        min_reserve_soc=5.0,
        observed_mode=PhysicalMode.AUTO,
        has_later_peak=True,
        holding=False,
    )
    assert intent is BatteryIntent.ALLOW_SELF_CONSUMPTION
    assert reason is None and holding is False


def test_grid_charge_clears_peak_latch():
    intent, reason, holding = resolve_peak_hold_anti_flap(
        BatteryIntent.GRID_CHARGE_TO_TARGET,
        soc_pct=90.0,
        min_reserve_soc=5.0,
        observed_mode=PhysicalMode.IDLE,
        has_later_peak=True,
        holding=True,
    )
    assert intent is BatteryIntent.GRID_CHARGE_TO_TARGET
    assert reason is None and holding is False


def test_discharge_clears_peak_latch():
    intent, reason, holding = resolve_peak_hold_anti_flap(
        BatteryIntent.DISCHARGE_FOR_LOAD,
        soc_pct=90.0,
        min_reserve_soc=5.0,
        observed_mode=PhysicalMode.IDLE,
        has_later_peak=True,
        holding=True,
    )
    assert intent is BatteryIntent.DISCHARGE_FOR_LOAD
    assert holding is False


# --- control-tick integration --------------------------------------------------------------------

def _controlling_controller(driver=None) -> ModeController:
    lc = Lifecycle(dry_run=False, startup_grace_seconds=0.0)
    lc.start(NOW)
    lc.mark_sensors_validated()
    lc.mark_probe_ok()
    lc.mark_plan_loaded()
    lc.tick(NOW)
    return ModeController(
        driver or MockBatteryDriver(), lc, dry_run=False, min_dwell_seconds=0.0,
    )


def _service(controller: ModeController, *, soc: float = 90.0, plan: Plan | None = None):
    ctx = ControlContext()
    settings = effective_settings({})
    plan = plan or _peak_plan()
    svc = ControlService(
        ctx=ctx, settings=settings, controller=controller, store=None, audit_store=None,
        price_source=None, solar_forecast=None,
        site_tz=ZoneInfo("Europe/Amsterdam"), dry_run=False, clock=None,
        current_soc=lambda now: soc,
        current_mode=lambda now: controller.driver.current_mode(),
        current_towers=lambda now: None,
        data_quality=lambda now: "fresh",
        car_charging=lambda now: False,
        load_by=lambda starts: {s: 0.0 for s in starts},
        active_strategy=lambda now: "winter",
        validate_plan_obj=lambda p, now: PlanValidation(status="valid"),
        planner_cfg=lambda: None,
        summer_cfg=lambda s: None,
        adaptive_cfg=lambda: None,
    )
    svc.current_plan = lambda now=None: (plan.created_at, [], plan)
    return svc, ctx


def test_high_soc_hold_allow_flap_stays_idle_without_commitment_burn():
    """Synthetic morning flap at ~90% SoC with evening peak → stay IDLE; no CHARGE burns."""
    controller = _controlling_controller()
    controller.driver.apply(PhysicalMode.IDLE)
    controller.last_requested_action = PhysicalMode.IDLE
    controller.last_confirmed_action = PhysicalMode.IDLE
    svc, ctx = _service(controller, soc=90.0)
    state = {"i": 0}

    def flapping(now):
        state["i"] += 1
        return _ASC if state["i"] % 2 else _HOLD

    svc.effective_intent = flapping
    audits = []
    for k in range(12):
        audits.extend(svc.control_tick(NOW + timedelta(seconds=k)))

    assert controller.driver.current_mode() is PhysicalMode.IDLE
    assert controller.commitment_switches_today == 0
    assert controller.switches_today == 0
    peak_rows = [r for r in audits if r["detail"].get("outcome") == "peak_hold_anti_flap"]
    assert len(peak_rows) == 1
    assert "peak-hold anti-flap" in peak_rows[0]["detail"]["reason"]
    assert ctx.peak_hold_anti_flap_box["holding"] is True


def test_peak_hold_does_not_block_evening_discharge():
    controller = _controlling_controller()
    controller.driver.apply(PhysicalMode.IDLE)
    controller.last_requested_action = PhysicalMode.IDLE
    controller.last_confirmed_action = PhysicalMode.IDLE
    svc, ctx = _service(controller, soc=90.0)
    ctx.peak_hold_anti_flap_box["holding"] = True
    svc.effective_intent = lambda now: _DISCHARGE
    # DISCHARGE_FOR_LOAD → AUTO; return-to-AUTO is immediate.
    svc.control_tick(NOW)
    assert controller.driver.current_mode() is PhysicalMode.AUTO
    assert ctx.peak_hold_anti_flap_box["holding"] is False


def test_first_commitment_still_immediate():
    """Overnight first GRID_CHARGE (commitment_switches_today==0) is not delayed."""
    controller = _controlling_controller()  # starts AUTO
    svc, _ctx = _service(controller, soc=20.0)
    svc.effective_intent = lambda now: _CHARGE
    svc.control_tick(NOW)
    assert controller.driver.current_mode() is PhysicalMode.CHARGE
    assert controller.commitment_switches_today == 1


def test_catchup_commitment_reentry_requires_persistence():
    """After a prior commitment write, catch-up CHARGE from IDLE must persist N cycles."""
    controller = _controlling_controller()
    controller.driver.apply(PhysicalMode.IDLE)
    controller.last_requested_action = PhysicalMode.IDLE
    controller.last_confirmed_action = PhysicalMode.IDLE
    controller.commitment_switches_today = 1  # overnight charge already spent one
    controller._counter_date = NOW.astimezone(ZoneInfo("Europe/Amsterdam")).date()
    svc, _ctx = _service(controller, soc=86.0)
    svc._settings["control.intent_persistence_cycles"] = 2
    svc.effective_intent = lambda now: _CHARGE

    first = svc.control_tick(NOW)
    assert controller.driver.current_mode() is PhysicalMode.IDLE
    assert controller.commitment_switches_today == 1
    assert first and first[0]["detail"]["outcome"] == "intent_pending"

    svc.control_tick(NOW + timedelta(seconds=1))
    assert controller.driver.current_mode() is PhysicalMode.CHARGE
    assert controller.commitment_switches_today == 2


def test_catchup_commitment_flap_does_not_burn_budget():
    """One-cycle CHARGE↔HOLD flaps after a prior commitment never spend another switch."""
    controller = _controlling_controller()
    controller.driver.apply(PhysicalMode.IDLE)
    controller.last_requested_action = PhysicalMode.IDLE
    controller.last_confirmed_action = PhysicalMode.IDLE
    controller.commitment_switches_today = 2
    controller._counter_date = NOW.astimezone(ZoneInfo("Europe/Amsterdam")).date()
    svc, _ctx = _service(controller, soc=88.0)
    svc._settings["control.intent_persistence_cycles"] = 2
    state = {"i": 0}

    def flap(now):
        state["i"] += 1
        return _CHARGE if state["i"] % 2 else _HOLD

    svc.effective_intent = flap
    for k in range(10):
        svc.control_tick(NOW + timedelta(seconds=k))

    assert controller.driver.current_mode() is PhysicalMode.IDLE
    assert controller.commitment_switches_today == 2  # no catch-up write landed
