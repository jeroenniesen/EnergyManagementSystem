"""EMS-38 — peak-hold anti-flap + commitment re-entry persistence.

Morning HOLD↔ALLOW thrash after overnight buy drained SoC in vendor AUTO and burned
commitment switches on catch-up CHARGE (Mini 2026-12-06: 4/4 by midday). Arm on planner HOLD
with a later peak; remap ALLOW only while latched; never remap fail-safe / summer fresh ALLOW.
"""
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from ems.control.mode_controller import ModeController
from ems.control.safety import plan_has_later_peak, resolve_peak_hold_anti_flap
from ems.control.service import ControlContext, ControlService
from ems.domain import BatteryIntent, PhysicalMode
from ems.lifecycle import Lifecycle
from ems.planner.schedule import Plan, PlanSlot
from ems.planner.validator import Finding, PlanValidation
from ems.settings import effective_settings
from ems.sources.battery import MockBatteryDriver

NOW = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)
PEAK = NOW + timedelta(hours=8)
TZ = ZoneInfo("Europe/Amsterdam")
_HOLD = (BatteryIntent.HOLD_RESERVE, "hold for peak", False, None, None, None, None)
_ASC = (BatteryIntent.ALLOW_SELF_CONSUMPTION, "self-consumption", False, None, None, None, None)
_CHARGE = (BatteryIntent.GRID_CHARGE_TO_TARGET, "catch-up", False, 94.0, 4000.0, None, None)
_DISCHARGE = (BatteryIntent.DISCHARGE_FOR_LOAD, "evening peak", False, None, None, None, None)
_FS_ALLOW = (
    BatteryIntent.ALLOW_SELF_CONSUMPTION,
    "data quality unsafe — holding self-consumption (fail-safe)",
    False, None, None, None, None,
)
_UNSAFE_ALLOW = (
    BatteryIntent.ALLOW_SELF_CONSUMPTION,
    "holding self-consumption — projection below reserve",
    False, None, None, None, None,
)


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


def _no_trade_plan(*, now: datetime = NOW) -> Plan:
    return Plan(
        created_at=now,
        slots=(PlanSlot(now, BatteryIntent.ALLOW_SELF_CONSUMPTION, "no-trade"),),
        strategy="winter",
        target_soc=None,
        deadline=None,
    )


def _summer_allow_then_peak(*, now: datetime = NOW) -> Plan:
    """Summer adaptive shape: solar-first / house-on-battery ALLOW, later DISCHARGE_FOR_LOAD."""
    return Plan(
        created_at=now,
        slots=(
            PlanSlot(now, BatteryIntent.ALLOW_SELF_CONSUMPTION, "solar-first"),
            PlanSlot(PEAK, BatteryIntent.DISCHARGE_FOR_LOAD, "peak shave"),
        ),
        strategy="adaptive",
        target_soc=None,
        deadline=PEAK,
    )


# --- pure helper ---------------------------------------------------------------------------------

def test_plan_has_later_peak_true_when_discharge_ahead():
    assert plan_has_later_peak(_peak_plan(), NOW) is True


def test_plan_has_later_peak_false_when_peak_passed():
    assert plan_has_later_peak(_peak_plan(), PEAK + timedelta(minutes=1)) is False


def test_fresh_allow_not_remapped_even_with_peak():
    """Summer / intentional ALLOW before a later discharge must stay ALLOW (not IDLE)."""
    intent, reason, holding, streak = resolve_peak_hold_anti_flap(
        BatteryIntent.ALLOW_SELF_CONSUMPTION,
        soc_pct=90.0,
        min_reserve_soc=5.0,
        observed_mode=PhysicalMode.AUTO,
        has_later_peak=True,
        holding=False,
    )
    assert intent is BatteryIntent.ALLOW_SELF_CONSUMPTION
    assert reason is None and holding is False and streak == 0


def test_latched_allow_remapped_to_hold_with_peak():
    intent, reason, holding, streak = resolve_peak_hold_anti_flap(
        BatteryIntent.ALLOW_SELF_CONSUMPTION,
        soc_pct=90.0,
        min_reserve_soc=5.0,
        observed_mode=PhysicalMode.IDLE,
        has_later_peak=True,
        holding=True,
    )
    assert intent is BatteryIntent.HOLD_RESERVE
    assert holding is True and streak == 0
    assert reason is not None and "peak-hold anti-flap" in reason


def test_hold_arms_latch_quietly():
    intent, reason, holding, streak = resolve_peak_hold_anti_flap(
        BatteryIntent.HOLD_RESERVE,
        soc_pct=90.0,
        min_reserve_soc=5.0,
        observed_mode=PhysicalMode.AUTO,
        has_later_peak=True,
        holding=False,
    )
    assert intent is BatteryIntent.HOLD_RESERVE
    assert reason is None and holding is True and streak == 0


def test_no_peak_while_latched_keeps_hold_until_clear_after():
    """One-cycle no-trade blip must not clear; sustained no-peak releases (#442)."""
    intent, reason, holding, streak = resolve_peak_hold_anti_flap(
        BatteryIntent.ALLOW_SELF_CONSUMPTION,
        soc_pct=90.0,
        min_reserve_soc=5.0,
        observed_mode=PhysicalMode.IDLE,
        has_later_peak=False,
        holding=True,
        no_peak_streak=0,
        clear_after=2,
    )
    assert intent is BatteryIntent.HOLD_RESERVE
    assert holding is True and streak == 1
    assert reason is not None

    intent, reason, holding, streak = resolve_peak_hold_anti_flap(
        BatteryIntent.ALLOW_SELF_CONSUMPTION,
        soc_pct=90.0,
        min_reserve_soc=5.0,
        observed_mode=PhysicalMode.IDLE,
        has_later_peak=False,
        holding=True,
        no_peak_streak=1,
        clear_after=2,
    )
    assert intent is BatteryIntent.ALLOW_SELF_CONSUMPTION
    assert reason is None and holding is False and streak == 0


def test_failsafe_clears_latch_and_keeps_allow():
    intent, reason, holding, streak = resolve_peak_hold_anti_flap(
        BatteryIntent.ALLOW_SELF_CONSUMPTION,
        soc_pct=90.0,
        min_reserve_soc=5.0,
        observed_mode=PhysicalMode.IDLE,
        has_later_peak=True,
        holding=True,
        failsafe=True,
    )
    assert intent is BatteryIntent.ALLOW_SELF_CONSUMPTION
    assert reason is None and holding is False and streak == 0


def test_floor_band_not_owned_by_peak_latch():
    intent, reason, holding, streak = resolve_peak_hold_anti_flap(
        BatteryIntent.ALLOW_SELF_CONSUMPTION,
        soc_pct=6.0,  # within floor+3 of reserve 5
        min_reserve_soc=5.0,
        observed_mode=PhysicalMode.AUTO,
        has_later_peak=True,
        holding=False,
    )
    assert intent is BatteryIntent.ALLOW_SELF_CONSUMPTION
    assert reason is None and holding is False and streak == 0


def test_grid_charge_clears_peak_latch():
    intent, reason, holding, streak = resolve_peak_hold_anti_flap(
        BatteryIntent.GRID_CHARGE_TO_TARGET,
        soc_pct=90.0,
        min_reserve_soc=5.0,
        observed_mode=PhysicalMode.IDLE,
        has_later_peak=True,
        holding=True,
    )
    assert intent is BatteryIntent.GRID_CHARGE_TO_TARGET
    assert reason is None and holding is False and streak == 0


def test_discharge_clears_peak_latch():
    intent, reason, holding, streak = resolve_peak_hold_anti_flap(
        BatteryIntent.DISCHARGE_FOR_LOAD,
        soc_pct=90.0,
        min_reserve_soc=5.0,
        observed_mode=PhysicalMode.IDLE,
        has_later_peak=True,
        holding=True,
    )
    assert intent is BatteryIntent.DISCHARGE_FOR_LOAD
    assert holding is False and streak == 0


# --- control-tick integration --------------------------------------------------------------------

def _controlling_controller(driver=None) -> ModeController:
    lc = Lifecycle(dry_run=False, startup_grace_seconds=0.0)
    lc.start(NOW)
    lc.mark_sensors_validated()
    lc.mark_probe_ok()
    lc.mark_plan_loaded()
    lc.tick(NOW)
    return ModeController(
        driver or MockBatteryDriver(), lc, dry_run=False, min_dwell_seconds=0.0, tz=TZ,
    )


def _service(
    controller: ModeController,
    *,
    soc: float = 90.0,
    plan: Plan | None = None,
    data_quality="fresh",
    validate_plan_obj=None,
):
    ctx = ControlContext()
    settings = effective_settings({})
    plan = plan or _peak_plan()
    svc = ControlService(
        ctx=ctx, settings=settings, controller=controller, store=None, audit_store=None,
        price_source=None, solar_forecast=None,
        site_tz=TZ, dry_run=False, clock=None,
        current_soc=lambda now: soc,
        current_mode=lambda now: controller.driver.current_mode(),
        current_towers=lambda now: None,
        data_quality=lambda now: data_quality,
        car_charging=lambda now: False,
        load_by=lambda starts: {s: 0.0 for s in starts},
        active_strategy=lambda now: "winter",
        validate_plan_obj=validate_plan_obj or (lambda p, now: PlanValidation(status="valid")),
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
        # HOLD first so the latch arms; then ALLOW flaps remapped while latched.
        return _HOLD if state["i"] % 2 else _ASC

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


def test_hold_plan_no_trade_plan_flap_stays_idle():
    """Dec 6 shape: HOLD+peak plan alternating with no-trade ALLOW must not return to AUTO."""
    controller = _controlling_controller()
    controller.driver.apply(PhysicalMode.IDLE)
    controller.last_requested_action = PhysicalMode.IDLE
    controller.last_confirmed_action = PhysicalMode.IDLE
    peak = _peak_plan()
    no_trade = _no_trade_plan()
    svc, ctx = _service(controller, soc=90.0, plan=peak)
    state = {"i": 0}

    def flip(now):
        state["i"] += 1
        if state["i"] % 2:
            svc.current_plan = lambda now=None: (peak.created_at, [], peak)
            return _HOLD
        svc.current_plan = lambda now=None: (no_trade.created_at, [], no_trade)
        return _ASC

    svc.effective_intent = flip
    for k in range(12):
        svc.control_tick(NOW + timedelta(seconds=k))

    assert controller.driver.current_mode() is PhysicalMode.IDLE
    assert controller.commitment_switches_today == 0
    assert ctx.peak_hold_anti_flap_box["holding"] is True


def test_sustained_no_trade_releases_latch():
    """After clear_after consecutive no-peak cycles, #442 no-trade may return to AUTO."""
    controller = _controlling_controller()
    controller.driver.apply(PhysicalMode.IDLE)
    controller.last_requested_action = PhysicalMode.IDLE
    controller.last_confirmed_action = PhysicalMode.IDLE
    svc, ctx = _service(controller, soc=90.0, plan=_no_trade_plan())
    ctx.peak_hold_anti_flap_box["holding"] = True
    svc._settings["control.intent_persistence_cycles"] = 2
    svc.effective_intent = lambda now: _ASC

    svc.control_tick(NOW)
    assert controller.driver.current_mode() is PhysicalMode.IDLE
    assert ctx.peak_hold_anti_flap_box["holding"] is True

    svc.control_tick(NOW + timedelta(seconds=1))
    assert controller.driver.current_mode() is PhysicalMode.AUTO
    assert ctx.peak_hold_anti_flap_box["holding"] is False


def test_summer_allow_with_later_peak_stays_auto():
    """Summer adaptive solar-first ALLOW must not be idled just because evening discharge exists."""
    controller = _controlling_controller()  # starts AUTO
    plan = _summer_allow_then_peak()
    svc, ctx = _service(controller, soc=60.0, plan=plan)
    svc.effective_intent = lambda now: _ASC
    svc.control_tick(NOW)
    assert controller.driver.current_mode() is PhysicalMode.AUTO
    assert ctx.peak_hold_anti_flap_box["holding"] is False
    assert controller.switches_today == 0


def test_failsafe_unsafe_data_stays_auto_not_idle():
    controller = _controlling_controller()
    controller.driver.apply(PhysicalMode.IDLE)
    controller.last_requested_action = PhysicalMode.IDLE
    controller.last_confirmed_action = PhysicalMode.IDLE
    svc, ctx = _service(controller, soc=90.0, data_quality="unsafe")
    ctx.peak_hold_anti_flap_box["holding"] = True
    svc.effective_intent = lambda now: _FS_ALLOW
    svc.control_tick(NOW)
    assert controller.driver.current_mode() is PhysicalMode.AUTO
    assert ctx.peak_hold_anti_flap_box["holding"] is False


def test_unsafe_validation_stays_auto_not_idle():
    controller = _controlling_controller()
    controller.driver.apply(PhysicalMode.IDLE)
    controller.last_requested_action = PhysicalMode.IDLE
    controller.last_confirmed_action = PhysicalMode.IDLE
    unsafe = PlanValidation(
        status="unsafe",
        findings=(Finding(
            severity="unsafe", code="projection", message="projection below reserve",
        ),),
    )
    svc, ctx = _service(
        controller, soc=90.0,
        validate_plan_obj=lambda p, now: unsafe,
    )
    # Mimic decision.py: validator rejected → ALLOW, and last_validator_rejected sticky.
    svc._decision_engine.last_validator_rejected = True
    ctx.peak_hold_anti_flap_box["holding"] = True
    svc.effective_intent = lambda now: _UNSAFE_ALLOW
    svc.control_tick(NOW)
    assert controller.driver.current_mode() is PhysicalMode.AUTO
    assert ctx.peak_hold_anti_flap_box["holding"] is False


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


def test_first_commitment_after_midnight_not_delayed_by_yesterday_count():
    """Yesterday's commitment count must not make today's first GRID_CHARGE look like re-entry."""
    controller = _controlling_controller()
    controller.driver.apply(PhysicalMode.IDLE)
    controller.last_requested_action = PhysicalMode.IDLE
    controller.last_confirmed_action = PhysicalMode.IDLE
    controller.commitment_switches_today = 2
    controller._counter_date = date(2026, 12, 5)  # yesterday local
    svc, _ctx = _service(controller, soc=20.0)
    svc._settings["control.intent_persistence_cycles"] = 2
    svc.effective_intent = lambda now: _CHARGE
    svc.control_tick(NOW)  # 2026-12-06 local
    assert controller.driver.current_mode() is PhysicalMode.CHARGE
    assert controller.commitment_switches_today == 1
    assert controller._counter_date == date(2026, 12, 6)


def test_catchup_commitment_reentry_requires_persistence():
    """After a prior commitment write, catch-up CHARGE from IDLE must persist N cycles."""
    controller = _controlling_controller()
    controller.driver.apply(PhysicalMode.IDLE)
    controller.last_requested_action = PhysicalMode.IDLE
    controller.last_confirmed_action = PhysicalMode.IDLE
    controller.commitment_switches_today = 1  # overnight charge already spent one
    controller._counter_date = NOW.astimezone(TZ).date()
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
    controller._counter_date = NOW.astimezone(TZ).date()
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


def test_spent_commitment_cap_surfaces_cap_reached():
    controller = _controlling_controller()
    controller.driver.apply(PhysicalMode.IDLE)
    controller.last_requested_action = PhysicalMode.IDLE
    controller.last_confirmed_action = PhysicalMode.IDLE
    cap = int(controller.max_commitment_switches_per_day)  # default 6 after #445
    controller.commitment_switches_today = cap
    controller._counter_date = NOW.astimezone(TZ).date()
    svc, _ctx = _service(controller, soc=86.0)
    svc._settings["control.intent_persistence_cycles"] = 2
    svc.effective_intent = lambda now: _CHARGE
    rows = svc.control_tick(NOW)
    assert controller.driver.current_mode() is PhysicalMode.IDLE
    assert controller.commitment_switches_today == cap
    assert rows and rows[0]["detail"]["outcome"] == "cap_reached"
