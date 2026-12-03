"""Only-charge car mode: hold unless planned grid buy; never discharge while the car charges."""
from __future__ import annotations

from datetime import UTC, datetime

import pytest

from ems.control.car_mode import CarModeAction, decide_car_mode_action
from ems.control.decision import ControlDecisionEngine
from ems.control.override import NONE as OVERRIDE_NONE
from ems.domain import BatteryIntent
from ems.planner.schedule import Plan, PlanSlot
from ems.planner.validator import PlanValidation

NOW = datetime(2026, 10, 2, 12, 0, tzinfo=UTC)

_ONLY_CHARGE_HOLD = CarModeAction(
    action="hold",
    power_w=None,
    reason=(
        "car charging — holding the battery except during planned grid buy "
        "(no discharge while the car charges)"
    ),
    recommand=True,
)


def _engine(*, car_action: CarModeAction | None = _ONLY_CHARGE_HOLD, allow_export: bool = False):
    return ControlDecisionEngine(
        data_quality=lambda _now: "complete",
        car_mode_action=lambda _now, current_setpoint_w=None: car_action,
        car_session_active=lambda: False,
        settings={
            "battery.min_reserve_soc": 10.0,
            "battery.max_charge_w": 4000.0,
            "battery.max_discharge_w": 4000.0,
        },
        allow_export_discharge=lambda: allow_export,
        validate_plan=lambda _plan, _now: PlanValidation("valid"),
    )


def _resolve(engine: ControlDecisionEngine, intent: BatteryIntent, reason: str = "plan"):
    slot_kw: dict = {}
    if intent is BatteryIntent.GRID_CHARGE_TO_TARGET:
        slot_kw = {"target_soc": 80.0, "power_w": 3000.0}
    plan = Plan(
        created_at=NOW,
        slots=(PlanSlot(NOW, intent, reason, **slot_kw),),  # type: ignore[arg-type]
    )
    return engine.effective_intent(
        NOW,
        override=OVERRIDE_NONE,
        current_plan=lambda _now: (None, None, plan),
        price_horizon_status=None,
        validate_plan=lambda _plan, _now: PlanValidation("valid"),
    )


def test_only_charge_pure_core_matches_guard_fixture():
    act = decide_car_mode_action(
        "only_charge",
        car_charging=True,
        soc_pct=55.0,
        min_reserve_soc=10.0,
        max_discharge_w=4000.0,
        static_w=800.0,
        predicted_house_w=800.0,
    )
    assert act == _ONLY_CHARGE_HOLD


def test_only_charge_no_buy_window_holds_self_consumption():
    intent, reason, *_rest = _resolve(
        _engine(), BatteryIntent.ALLOW_SELF_CONSUMPTION, "self-use",
    )
    assert intent is BatteryIntent.HOLD_RESERVE
    assert reason is not None and "planned grid buy" in reason
    assert "no discharge" in reason.lower()


def test_only_charge_buy_window_allows_grid_charge():
    intent, reason, override_active, target, power, _val, car_action = _resolve(
        _engine(), BatteryIntent.GRID_CHARGE_TO_TARGET, "cheap night buy",
    )
    assert intent is BatteryIntent.GRID_CHARGE_TO_TARGET
    assert reason == "cheap night buy"
    assert override_active is False
    assert target == 80.0 and power == 3000.0
    assert car_action is None  # buy window never enters the car-mode discharge path


@pytest.mark.parametrize(
    "intent",
    [
        BatteryIntent.DISCHARGE_FOR_LOAD,
        BatteryIntent.EXPORT_FOR_PROFIT,
        BatteryIntent.ALLOW_SELF_CONSUMPTION,
    ],
)
def test_only_charge_suppresses_discharge_shaped_intents(intent: BatteryIntent):
    resolved, reason, *_rest = _resolve(_engine(allow_export=True), intent, "would discharge")
    assert resolved is BatteryIntent.HOLD_RESERVE
    assert reason is not None
    # EXPORT uses the dedicated export-paused copy; others use the only_charge hold reason.
    if intent is BatteryIntent.EXPORT_FOR_PROFIT:
        assert "export paused" in reason
    else:
        assert "planned grid buy" in reason
