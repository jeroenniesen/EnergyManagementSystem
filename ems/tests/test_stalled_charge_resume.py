"""A stalled GRID_CHARGE commitment must resume. It is not an intent flap.

Night 6→7 Dec 2026: the pack stopped at 59.5% / 0 W while the commitment still
wanted 87% until 07:30. Plan slots alternated hold and grid-charge, so the
two-cycle anti-flap never confirmed, and the idle-during-charge hold treated a
previous CHARGE as still in effect. No second charge command went out.
"""
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from ems.control.charge_commitment import ChargeCommitment, grid_charge_stalled
from ems.control.mode_controller import ModeController
from ems.control.service import ControlContext, ControlService
from ems.domain import BatteryIntent, PhysicalMode, RawSample
from ems.lifecycle import Lifecycle
from ems.planner.schedule import Plan, PlanSlot
from ems.planner.validator import PlanValidation
from ems.settings import effective_settings
from ems.sources.battery import MockBatteryDriver
from ems.sources.indevolt import signed_battery_power

NOW = datetime(2026, 12, 7, 4, 5, tzinfo=UTC)
TZ = ZoneInfo("Europe/Amsterdam")
DEADLINE = datetime(2026, 12, 7, 6, 30, tzinfo=UTC)  # 07:30 CET
_CHARGE = (
    BatteryIntent.GRID_CHARGE_TO_TARGET, "grid charge", False, 87.0, 2200.0, None, None,
)
_HOLD = (BatteryIntent.HOLD_RESERVE, "hold", False, None, None, None, None)


def test_grid_charge_stalled_only_when_commitment_is_open_and_power_is_idle():
    kwargs = dict(soc_pct=59.5, target_soc=87.0, deadline=DEADLINE, now=NOW)
    assert grid_charge_stalled(battery_power_w=0.0, **kwargs) is True
    assert grid_charge_stalled(battery_power_w=-50.0, **kwargs) is True
    assert grid_charge_stalled(battery_power_w=-2230.0, **kwargs) is False
    assert grid_charge_stalled(battery_power_w=None, **kwargs) is False
    assert grid_charge_stalled(battery_power_w=0.0, soc_pct=87.0, target_soc=87.0,
                               deadline=DEADLINE, now=NOW) is False
    assert grid_charge_stalled(battery_power_w=0.0, soc_pct=59.5, target_soc=87.0,
                               deadline=NOW, now=NOW) is False
    # Near-target whole-percent SoC (80.0 vs 80.807) is met — not a stall.
    assert grid_charge_stalled(
        battery_power_w=0.0, soc_pct=80.0, target_soc=80.807,
        deadline=DEADLINE, now=NOW,
    ) is False
    # Static state signs a live register to 0 W. Magnitude, not that 0, decides.
    assert signed_battery_power(800, 1000) == 0.0
    assert grid_charge_stalled(
        battery_power_w=0.0, power_magnitude_w=800.0, **kwargs,
    ) is False
    assert grid_charge_stalled(
        battery_power_w=0.0, power_magnitude_w=0.0, **kwargs,
    ) is True
    assert grid_charge_stalled(
        battery_power_w=0.0, power_magnitude_w=100.0, **kwargs,
    ) is True


def test_near_target_zero_watts_does_not_resume_or_burn_cap():
    """Night 7→8 Dec regression: idle at 80% with target 80.807% must not stall-resume."""
    from ems.control.charge_commitment import ABORT_TARGET_REACHED

    target = 80.807
    controller = _controller()
    controller.driver.apply(PhysicalMode.IDLE)
    controller.last_requested_action = PhysicalMode.CHARGE
    controller.last_confirmed_action = PhysicalMode.CHARGE
    controller.commitment_switches_today = 1
    controller._counter_date = NOW.astimezone(TZ).date()
    controller.last_switch_at = NOW - timedelta(hours=3)
    controller.set_charge_commitment(ChargeCommitment(
        target_soc=target, deadline=DEADLINE, reason="cheap window",
        applied_at=NOW - timedelta(hours=2), power_w=4500.0,
    ))
    plan = Plan(
        created_at=NOW,
        slots=(
            PlanSlot(NOW, BatteryIntent.GRID_CHARGE_TO_TARGET, "grid charge",
                     target_soc=target, power_w=4500.0, deadline=DEADLINE),
            PlanSlot(NOW + timedelta(hours=8), BatteryIntent.DISCHARGE_FOR_LOAD, "peak"),
        ),
        strategy="winter", target_soc=target, deadline=DEADLINE,
    )
    svc, ctx = _service(controller, soc=80.0)
    svc.current_plan = lambda now=None: (plan.created_at, [], plan)
    ctx.sample_cache["sample"] = RawSample(
        grid_power_w=1500.0, solar_power_w=0.0, battery_power_w=0.0,
        ev_power_w=0.0, soc_pct=80.0,
    )
    ctx.sample_cache["at"] = NOW
    rows = svc.control_tick(NOW)
    assert controller.charge_commitment is None
    assert any(ABORT_TARGET_REACHED in (r.get("detail") or {}).get("reason", "") for r in rows)
    n_switches = controller.commitment_switches_today
    for k in range(1, 5):
        svc.control_tick(NOW + timedelta(minutes=10 * k))
    assert controller.driver.current_mode() is not PhysicalMode.CHARGE
    assert controller.commitment_switches_today == n_switches
    assert controller.charge_commitment is None


def _controller(*, dwell: float = 0.0, driver=None) -> ModeController:
    lc = Lifecycle(dry_run=False, startup_grace_seconds=0.0)
    lc.start(NOW)
    lc.mark_sensors_validated()
    lc.mark_probe_ok()
    lc.mark_plan_loaded()
    lc.tick(NOW)
    drv = driver or MockBatteryDriver(armed=True)
    return ModeController(drv, lc, dry_run=False, min_dwell_seconds=dwell, tz=TZ)


def _arm_stopped_charge(controller: ModeController, *, switches: int = 1) -> None:
    controller.driver.apply(PhysicalMode.IDLE)
    controller.last_requested_action = PhysicalMode.CHARGE
    controller.last_confirmed_action = PhysicalMode.CHARGE
    controller.commitment_switches_today = switches
    controller._counter_date = NOW.astimezone(TZ).date()
    controller.last_switch_at = NOW - timedelta(hours=3)
    controller.set_charge_commitment(ChargeCommitment(
        target_soc=87.0, deadline=DEADLINE, reason="cheap window",
        applied_at=NOW - timedelta(hours=2), power_w=2200.0,
    ))


def test_stalled_resume_still_honours_commitment_cap():
    controller = _controller()
    cap = int(controller.max_commitment_switches_per_day)
    _arm_stopped_charge(controller, switches=cap)
    dec = controller.decide(
        BatteryIntent.GRID_CHARGE_TO_TARGET, NOW, target_soc=87.0,
        observed_mode=PhysicalMode.IDLE, commitment=True, charge_stalled=True,
    )
    assert dec.outcome == "cap_reached"
    assert controller.driver.current_mode() is PhysicalMode.IDLE
    assert controller.commitment_switches_today == cap


def test_stalled_charge_mode_still_recommands_when_watts_are_zero():
    """Mode can still say CHARGE after the pack has stopped. That is not 'already charging'."""
    controller = _controller()
    _arm_stopped_charge(controller)
    controller.driver.apply(PhysicalMode.CHARGE)
    dec = controller.decide(
        BatteryIntent.GRID_CHARGE_TO_TARGET, NOW, target_soc=87.0, power_w=2200.0,
        observed_mode=PhysicalMode.CHARGE, commitment=True, charge_stalled=True,
    )
    assert dec.outcome == "applied"
    assert controller.commitment_switches_today == 2


def test_stalled_idle_recommands_charge_past_the_active_charge_hold():
    controller = _controller()
    _arm_stopped_charge(controller)
    dec = controller.decide(
        BatteryIntent.GRID_CHARGE_TO_TARGET, NOW, target_soc=87.0, power_w=2200.0,
        observed_mode=PhysicalMode.IDLE, commitment=True, charge_stalled=True,
    )
    assert dec.outcome == "applied"
    assert controller.driver.current_mode() is PhysicalMode.CHARGE
    assert controller.commitment_switches_today == 2


def test_active_charge_idle_report_stays_idempotent_when_not_stalled():
    controller = _controller()
    _arm_stopped_charge(controller)
    dec = controller.decide(
        BatteryIntent.GRID_CHARGE_TO_TARGET, NOW, target_soc=87.0, power_w=2200.0,
        observed_mode=PhysicalMode.IDLE, commitment=True, charge_stalled=False,
    )
    assert dec.outcome == "idempotent"
    assert "holding active charge" in dec.reason
    assert controller.commitment_switches_today == 1


def test_car_draw_does_not_bypass_dwell_on_stalled_resume():
    """Car charging sets priority, which skips dwell and the commitment cap.

    A stalled GRID_CHARGE is a buy-through the car guard leaves in place. That
    resume must still wait out min dwell, or a stopped pack is re-commanded
    every cycle while the car draws.
    """
    controller = _controller(dwell=600.0)
    _arm_stopped_charge(controller)
    controller.last_switch_at = NOW - timedelta(seconds=30)
    svc, ctx = _service(controller)
    svc._car_charging = lambda now: True
    _set_power(ctx, 0.0)
    svc.effective_intent = lambda now: _CHARGE
    svc.control_tick(NOW)
    assert controller.driver.current_mode() is PhysicalMode.IDLE
    assert controller.commitment_switches_today == 1


def test_stalled_resume_during_car_draw_still_honours_cap():
    controller = _controller()
    cap = int(controller.max_commitment_switches_per_day)
    _arm_stopped_charge(controller, switches=cap)
    dec = controller.decide(
        BatteryIntent.GRID_CHARGE_TO_TARGET, NOW, target_soc=87.0,
        observed_mode=PhysicalMode.IDLE, commitment=True, charge_stalled=True,
        priority=True,
    )
    assert dec.outcome == "cap_reached"
    assert controller.driver.current_mode() is PhysicalMode.IDLE
    assert controller.commitment_switches_today == cap


def test_stalled_resume_still_honours_dwell():
    controller = _controller(dwell=600.0)
    _arm_stopped_charge(controller)
    controller.last_switch_at = NOW - timedelta(seconds=30)
    dec = controller.decide(
        BatteryIntent.GRID_CHARGE_TO_TARGET, NOW, target_soc=87.0,
        observed_mode=PhysicalMode.IDLE, commitment=True, charge_stalled=True,
    )
    assert dec.outcome == "dwell"
    assert controller.driver.current_mode() is PhysicalMode.IDLE
    assert controller.commitment_switches_today == 1


def _service(controller: ModeController, *, soc: float = 59.5):
    ctx = ControlContext()
    settings = effective_settings({})
    plan = Plan(
        created_at=NOW,
        slots=(PlanSlot(NOW, BatteryIntent.GRID_CHARGE_TO_TARGET, "charge",
                        target_soc=87.0, deadline=DEADLINE),),
        strategy="winter", target_soc=87.0, deadline=DEADLINE,
    )
    svc = ControlService(
        ctx=ctx, settings=settings, controller=controller, store=None, audit_store=None,
        price_source=None, solar_forecast=None, site_tz=TZ, dry_run=False,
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
    svc._settings["control.intent_persistence_cycles"] = 2
    return svc, ctx


def _set_power(ctx: ControlContext, watts: float) -> None:
    ctx.sample_cache["sample"] = RawSample(
        grid_power_w=1500.0, solar_power_w=0.0, battery_power_w=watts,
        ev_power_w=0.0, soc_pct=59.5,
    )
    ctx.sample_cache["at"] = NOW


def test_open_commitment_at_zero_watts_sends_resume_despite_slot_flap():
    controller = _controller()
    _arm_stopped_charge(controller)
    svc, ctx = _service(controller)
    _set_power(ctx, 0.0)
    state = {"i": 0}

    def flap(now):
        state["i"] += 1
        # First cycle is HOLD, same shape as the live hold↔charge slot flip.
        return _HOLD if state["i"] % 2 else _CHARGE

    svc.effective_intent = flap
    rows = svc.control_tick(NOW)
    assert controller.driver.current_mode() is PhysicalMode.CHARGE
    assert controller.commitment_switches_today == 2
    assert not any(r["detail"].get("outcome") == "intent_pending" for r in rows)


def test_static_state_with_live_register_does_not_resume():
    """Vendor IDLE + a large K_POWER is the #163 case, not the 04:04 stop.

    signed_battery_power(800, static) is 0 W. The resume must follow the
    register magnitude, or every open commitment re-commands CHARGE on dwell.
    """
    assert signed_battery_power(800, 1000) == 0.0
    controller = _controller()
    _arm_stopped_charge(controller)
    svc, ctx = _service(controller)
    _set_power(ctx, signed_battery_power(800, 1000))
    svc._current_towers = lambda now: [SimpleNamespace(
        online=True, role="master", mode="standby",
        power_w=0.0, power_magnitude_w=800.0,
    )]
    svc.effective_intent = lambda now: _CHARGE
    for k in range(4):
        svc.control_tick(NOW + timedelta(seconds=k))
    assert controller.driver.current_mode() is PhysicalMode.IDLE
    assert controller.commitment_switches_today == 1


def test_real_charge_power_does_not_recommand_on_idle_report():
    controller = _controller()
    _arm_stopped_charge(controller)
    svc, ctx = _service(controller)
    _set_power(ctx, -2230.0)
    svc.effective_intent = lambda now: _CHARGE
    for k in range(4):
        svc.control_tick(NOW + timedelta(seconds=k))
    assert controller.driver.current_mode() is PhysicalMode.IDLE
    assert controller.commitment_switches_today == 1


def test_zero_watts_without_commitment_still_anti_flaps():
    controller = _controller()
    controller.driver.apply(PhysicalMode.IDLE)
    controller.last_requested_action = PhysicalMode.IDLE
    controller.last_confirmed_action = PhysicalMode.IDLE
    controller.commitment_switches_today = 1
    controller._counter_date = NOW.astimezone(TZ).date()
    svc, ctx = _service(controller)
    _set_power(ctx, 0.0)
    state = {"i": 0}

    def flap(now):
        state["i"] += 1
        return _CHARGE if state["i"] % 2 else _HOLD

    svc.effective_intent = flap
    for k in range(6):
        svc.control_tick(NOW + timedelta(seconds=k))
    assert controller.driver.current_mode() is PhysicalMode.IDLE
    assert controller.commitment_switches_today == 1


def test_nightly_hold_does_not_resume_a_previous_seasonal_buy():
    controller = _controller()
    _arm_stopped_charge(controller)
    svc, ctx = _service(controller)
    svc._settings["strategy.nightly_full"] = True
    svc.effective_intent = lambda now: _HOLD
    _set_power(ctx, 0.0)
    svc.control_tick(NOW)
    assert controller.charge_commitment is None
    assert controller.driver.current_mode() is not PhysicalMode.CHARGE
