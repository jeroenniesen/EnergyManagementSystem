"""SPEC §8.12 charge completion — skip CHARGE when measured SoC already meets target."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from ems.control.car_mode import CarModeAction
from ems.control.charge_commitment import ABORT_TARGET_REACHED, ChargeCommitment
from ems.control.charge_completion import complete_grid_charge_if_target_met
from ems.control.decision import ControlDecisionEngine
from ems.control.mode_controller import ModeController
from ems.control.override import NONE as OVERRIDE_NONE
from ems.control.service import ControlContext, ControlService
from ems.domain import BatteryIntent, PhysicalMode
from ems.lifecycle import Lifecycle, OwnershipState
from ems.planner.schedule import SLOT, Plan, PlanSlot
from ems.planner.validator import PlanValidation
from ems.settings import effective_settings

AMS = ZoneInfo("Europe/Amsterdam")
NOW = datetime(2026, 12, 5, 9, 45, tzinfo=UTC)  # 10:45 CET — matches diagnose window
DEADLINE = NOW + timedelta(hours=8)


class _WritesDriver:
    def __init__(self, mode=PhysicalMode.AUTO, *, armed: bool = True):
        self._mode = mode
        self.writes: list[tuple[PhysicalMode, float | None, float | None]] = []
        self._armed = armed

    @property
    def armed(self) -> bool:
        return self._armed

    def current_mode(self):
        return self._mode

    def configure_power_limits(self, *, max_charge_w: float, max_discharge_w: float) -> None:
        return None

    def apply(self, mode, *, target_soc=None, power_w=None):
        self.writes.append((mode, target_soc, power_w))
        self._mode = mode
        return True

    def probe(self):
        raise RuntimeError("no probe")


def _plan(*, target: float = 24.0, with_peak: bool = True) -> Plan:
    charge = PlanSlot(
        NOW, BatteryIntent.GRID_CHARGE_TO_TARGET, "honest partial: target lowered to 24%",
        target_soc=target, power_w=4800.0, deadline=DEADLINE,
    )
    slots: list[PlanSlot] = [charge]
    if with_peak:
        slots.append(PlanSlot(
            NOW + 30 * SLOT, BatteryIntent.DISCHARGE_FOR_LOAD, "evening peak",
        ))
    else:
        slots.append(PlanSlot(
            NOW + SLOT, BatteryIntent.ALLOW_SELF_CONSUMPTION, "after buy",
        ))
    return Plan(
        created_at=NOW, strategy="winter", slots=tuple(slots),
        target_soc=target, deadline=DEADLINE,
    )


def test_complete_holds_when_peak_ahead():
    plan = _plan(with_peak=True)
    intent, reason, tgt, pw = complete_grid_charge_if_target_met(
        BatteryIntent.GRID_CHARGE_TO_TARGET, "charge", 24.0, 4800.0,
        soc_pct=51.0, plan=plan, now=NOW,
    )
    assert intent is BatteryIntent.HOLD_RESERVE
    assert tgt is None and pw is None
    assert reason is not None and "charge complete" in reason
    assert "51%" in reason and "24%" in reason
    assert "holding for a later peak" in reason


def test_complete_allows_when_no_peak_ahead():
    plan = _plan(with_peak=False)
    intent, reason, tgt, pw = complete_grid_charge_if_target_met(
        BatteryIntent.GRID_CHARGE_TO_TARGET, "charge", 24.0, 4800.0,
        soc_pct=51.0, plan=plan, now=NOW,
    )
    assert intent is BatteryIntent.ALLOW_SELF_CONSUMPTION
    assert tgt is None and pw is None
    assert reason is not None and "self-consumption" in reason


def test_complete_leaves_unmet_charge_alone():
    plan = _plan()
    out = complete_grid_charge_if_target_met(
        BatteryIntent.GRID_CHARGE_TO_TARGET, "charge", 80.0, 4800.0,
        soc_pct=51.0, plan=plan, now=NOW,
    )
    assert out == (
        BatteryIntent.GRID_CHARGE_TO_TARGET, "charge", 80.0, 4800.0,
    )


def test_complete_near_fractional_target_within_tolerance():
    """Night 7→8 Dec: pack at 80.0% vs plan target 80.807% → hold, not CHARGE."""
    plan = _plan(target=80.807, with_peak=True)
    intent, reason, tgt, pw = complete_grid_charge_if_target_met(
        BatteryIntent.GRID_CHARGE_TO_TARGET, "charge", 80.807, 4800.0,
        soc_pct=80.0, plan=plan, now=NOW,
    )
    assert intent is BatteryIntent.HOLD_RESERVE
    assert tgt is None and pw is None
    assert reason is not None and "charge complete" in reason
    assert "within 1 pp" in reason


def test_complete_more_than_tolerance_short_stays_charging():
    plan = _plan(target=80.807, with_peak=True)
    out = complete_grid_charge_if_target_met(
        BatteryIntent.GRID_CHARGE_TO_TARGET, "charge", 80.807, 4800.0,
        soc_pct=79.0, plan=plan, now=NOW,
    )
    assert out == (
        BatteryIntent.GRID_CHARGE_TO_TARGET, "charge", 80.807, 4800.0,
    )


def test_complete_noop_for_non_charge():
    out = complete_grid_charge_if_target_met(
        BatteryIntent.ALLOW_SELF_CONSUMPTION, "self", None, None,
        soc_pct=51.0, plan=_plan(), now=NOW,
    )
    assert out[0] is BatteryIntent.ALLOW_SELF_CONSUMPTION


def _service(controller, *, soc: float, plan: Plan):
    ctx = ControlContext()
    svc = ControlService(
        ctx=ctx,
        settings=effective_settings({}),
        controller=controller,
        store=None,
        audit_store=None,
        price_source=None,
        solar_forecast=None,
        site_tz=AMS,
        dry_run=False,
        current_soc=lambda now: soc,
        current_mode=lambda now: controller.driver.current_mode(),
        current_towers=lambda now: None,
        data_quality=lambda now: "fresh",
        car_charging=lambda now: False,
        validate_plan_obj=lambda _plan, _now: PlanValidation(status="valid"),
    )
    # Pin the plan so effective_intent sees GRID_CHARGE @ 24% without price wiring.
    svc.current_plan = lambda now: (now, (), plan)
    return svc, ctx


def test_measured_above_target_skips_charge_write():
    """Safety net: SoC ~51% vs write-target ~24% → no CHARGE write (symptom floor)."""
    driver = _WritesDriver(PhysicalMode.AUTO, armed=True)
    lc = Lifecycle(dry_run=False, startup_grace_seconds=0.0)
    ctl = ModeController(driver, lc, dry_run=False)
    lc.start(NOW)
    lc.mark_sensors_validated()
    lc.mark_probe_ok()
    lc.mark_plan_loaded()
    lc.tick(NOW)
    assert lc.state is OwnershipState.CONTROLLING

    plan = _plan(target=24.0, with_peak=True)
    svc, _ = _service(ctl, soc=51.0, plan=plan)
    intent, reason, *_ = svc.effective_intent(NOW)
    assert intent is BatteryIntent.HOLD_RESERVE
    assert reason is not None and "charge complete" in reason

    svc.control_tick(NOW)
    charge_writes = [w for w in driver.writes if w[0] is PhysicalMode.CHARGE]
    assert charge_writes == []
    assert ctl.charge_commitment is None
    # HOLD → IDLE write is fine; must not be CHARGE @ 24%.
    assert all(w[0] is not PhysicalMode.CHARGE for w in driver.writes)


def test_cheap_buy_with_headroom_writes_charge_toward_buy_peak():
    """2026-12-05 energy intent: measured 51%, buy setpoint 58% → real CHARGE, not HOLD."""
    driver = _WritesDriver(PhysicalMode.AUTO, armed=True)
    lc = Lifecycle(dry_run=False, startup_grace_seconds=0.0)
    ctl = ModeController(driver, lc, dry_run=False)
    lc.start(NOW)
    lc.mark_sensors_validated()
    lc.mark_probe_ok()
    lc.mark_plan_loaded()
    lc.tick(NOW)
    assert lc.state is OwnershipState.CONTROLLING

    plan = _plan(target=58.0, with_peak=True)
    svc, _ = _service(ctl, soc=51.0, plan=plan)
    intent, reason, _ov, tgt, pw, *_ = svc.effective_intent(NOW)
    assert intent is BatteryIntent.GRID_CHARGE_TO_TARGET
    assert tgt == 58.0
    assert pw == 4800.0
    assert reason is not None and "charge complete" not in reason

    svc.control_tick(NOW)
    charge_writes = [w for w in driver.writes if w[0] is PhysicalMode.CHARGE]
    assert charge_writes
    assert charge_writes[0][1] == 58.0  # P_SOC = buy peak, not deadline-drain SoC


def test_complete_with_car_charging_no_peak_holds_not_auto():
    """Grok #437: completion → ALLOW with no later peak must re-hit car guard (no AUTO→car)."""
    hold = CarModeAction(
        action="hold", power_w=None,
        reason="car charging — holding the battery", recommand=True,
    )
    engine = ControlDecisionEngine(
        data_quality=lambda _now: "complete",
        car_mode_action=lambda _now, current_setpoint_w=None: hold,
        car_session_active=lambda: False,
        settings={
            "battery.min_reserve_soc": 10.0,
            "battery.max_charge_w": 4800.0,
            "battery.max_discharge_w": 4800.0,
        },
        current_soc=lambda _now: 51.0,
        validate_plan=lambda _plan, _now: PlanValidation(status="valid"),
    )
    plan = _plan(target=24.0, with_peak=False)
    intent, reason, _ov, tgt, pw, _val, car_action = engine.effective_intent(
        NOW,
        override=OVERRIDE_NONE,
        current_plan=lambda _now: (None, None, plan),
        price_horizon_status=None,
        validate_plan=lambda _plan, _now: PlanValidation(status="valid"),
    )
    assert intent is BatteryIntent.HOLD_RESERVE
    assert tgt is None and pw is None
    # Ordinary car-hold returns car_action=None (session discharge only carries the action).
    assert car_action is None
    assert reason is not None and "holding the battery" in reason
    assert intent is not BatteryIntent.ALLOW_SELF_CONSUMPTION


def test_commitment_completes_once_no_repersist_spam():
    """After target_reached abort, planner GRID_CHARGE must not re-persist a commitment."""
    driver = _WritesDriver(PhysicalMode.CHARGE, armed=True)
    lc = Lifecycle(dry_run=False, startup_grace_seconds=0.0)
    ctl = ModeController(driver, lc, dry_run=False)
    ctl.last_confirmed_action = PhysicalMode.CHARGE
    ctl.set_charge_commitment(ChargeCommitment(
        target_soc=24.0, deadline=DEADLINE, reason="honest partial",
        applied_at=NOW - timedelta(minutes=5), power_w=4800.0,
    ))
    lc.start(NOW)
    lc.mark_sensors_validated()
    lc.mark_probe_ok()
    lc.mark_plan_loaded()
    lc.tick(NOW)

    plan = _plan(target=24.0, with_peak=True)
    svc, _ = _service(ctl, soc=51.0, plan=plan)

    first = svc.control_tick(NOW)
    assert ctl.charge_commitment is None
    assert any(ABORT_TARGET_REACHED in (r.get("detail") or {}).get("reason", "")
               for r in first)

    n_writes = len(driver.writes)
    second = svc.control_tick(NOW + timedelta(seconds=60))
    assert ctl.charge_commitment is None  # no re-persist
    # No further CHARGE writes (may IDLE once on first tick).
    assert not any(w[0] is PhysicalMode.CHARGE and i >= n_writes
                   for i, w in enumerate(driver.writes))
    # Second tick must not spam another target_reached abort (commitment already gone).
    assert not any(ABORT_TARGET_REACHED in (r.get("detail") or {}).get("reason", "")
                   for r in second)


def test_tick_car_charging_no_peak_writes_idle_not_auto_or_charge():
    """Car charging + target already met + no later peak → HOLD/IDLE, never AUTO or CHARGE."""
    driver = _WritesDriver(PhysicalMode.AUTO, armed=True)
    lc = Lifecycle(dry_run=False, startup_grace_seconds=0.0)
    ctl = ModeController(driver, lc, dry_run=False)
    lc.start(NOW)
    lc.mark_sensors_validated()
    lc.mark_probe_ok()
    lc.mark_plan_loaded()
    lc.tick(NOW)
    assert lc.state is OwnershipState.CONTROLLING

    plan = _plan(target=24.0, with_peak=False)
    svc, _ = _service(ctl, soc=51.0, plan=plan)
    # Force the car-charging path (settings default hold_battery_when_car_charging=on).
    svc._car_charging = lambda now: True
    svc._settings["control.car_charging_battery_mode"] = "hold"
    svc._settings["control.hold_battery_when_car_charging"] = True

    svc.control_tick(NOW)
    modes = [w[0] for w in driver.writes]
    assert PhysicalMode.CHARGE not in modes
    assert PhysicalMode.AUTO not in modes
    assert PhysicalMode.IDLE in modes or modes == []  # IDLE write or already idle/idempotent
