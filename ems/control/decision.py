"""Pure control intent decisions.

This module deliberately contains no device, web, or persistence dependencies.  The engine is
fed observations and callbacks by :class:`ControlService`; it owns no mutable control state.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from ems.application.protocols import (
    CarModeActionProvider,
    DataQuality,
    PlanProvider,
    PlanValidator,
)
from ems.control.charge_completion import complete_grid_charge_if_target_met
from ems.control.override import as_plan
from ems.control.safety import SafetyValidator
from ems.domain import BatteryIntent
from ems.planner.validator import ONE_UNIT_POWER_W


class ControlDecisionEngine:
    """Resolve an effective intent and apply the car-charging safety guardrail."""

    def __init__(
        self,
        *,
        data_quality: DataQuality,
        car_mode_action: CarModeActionProvider,
        car_session_active: Callable[[], bool],
        settings: dict[str, Any],
        site_tz=None,
        allow_export_discharge: Callable[[], bool] | None = None,
        validate_plan: PlanValidator | None = None,
        safety: SafetyValidator | None = None,
        current_soc: Callable[[datetime], float | None] | None = None,
    ):
        self._data_quality = data_quality
        self._car_mode_action = car_mode_action
        self._car_session_active = car_session_active
        self._settings = settings
        self._site_tz = site_tz
        self._allow_export_discharge = allow_export_discharge or (lambda: False)
        self._current_soc = current_soc or (lambda _now: None)
        self._safety = safety or SafetyValidator(
            data_quality=data_quality, validate_plan=validate_plan or (lambda plan, now: plan)
        )
        # Diagnostic latch for soak counters (#179): set by effective_intent, consumed only by
        # ControlService.control_tick. Not a control-state input — UI/recorder may call
        # effective_intent without advancing LOOP_COUNTERS.
        self.last_validator_rejected: bool = False

    def _car_guard(
        self,
        now: datetime,
        intent: BatteryIntent | None,
        reason: str | None,
        *,
        current_setpoint_w: float | None = None,
    ):
        if intent is None or intent not in (
            BatteryIntent.DISCHARGE_FOR_LOAD,
            BatteryIntent.ALLOW_SELF_CONSUMPTION,
            # B-108: armed export must not dump into the car / grid during a charge session.
            BatteryIntent.EXPORT_FOR_PROFIT,
        ):
            return intent, reason, None
        action = self._car_mode_action(now, current_setpoint_w=current_setpoint_w)
        if action is None:
            return intent, reason, None
        if intent is BatteryIntent.EXPORT_FOR_PROFIT:
            # Pause deliberate grid export while the car charges — never promote export to a
            # car-session DISCHARGE_FOR_LOAD (that would still force-discharge into the EV).
            return (
                BatteryIntent.HOLD_RESERVE,
                "car charging — holding the battery (export paused so it won't feed the car)",
                None,
            )
        if action.action == "discharge":
            if self._data_quality(now) == "unsafe":
                return (
                    BatteryIntent.HOLD_RESERVE,
                    "car charging — holding the battery so it won't discharge into the car "
                    "(sensor data is unsafe, so EMS won't discharge on an untrusted level)",
                    None,
                )
            return BatteryIntent.DISCHARGE_FOR_LOAD, action.reason, action
        if action.action == "hold":
            if action.reserve_hold and self._car_session_active():
                return BatteryIntent.HOLD_RESERVE, action.reason, action
            return BatteryIntent.HOLD_RESERVE, action.reason, None
        return intent, reason, None

    def effective_intent(
        self,
        now: datetime,
        *,
        override,
        current_plan: PlanProvider,
        price_horizon_status,
        validate_plan: PlanValidator,
        current_setpoint_w: float | None = None,
        prices_unavailable_since=None,
    ):
        """Return the legacy seven-element effective-intent tuple."""
        cur = None
        val = None
        plan_obj = None
        reason: str | None
        self.last_validator_rejected = False
        # Energy contract the override would command (filled below for charge/export intents).
        override_target_soc = override_power_w = None
        if override.active(now):
            assert override.intent is not None and override.expires_at is not None
            until = (
                override.expires_at.astimezone(self._site_tz).strftime("%H:%M")
                if self._site_tz
                else override.expires_at.strftime("%H:%M")
            )
            intent, override_active = override.intent, True
            floor = float(self._settings["battery.min_reserve_soc"])
            if intent is BatteryIntent.GRID_CHARGE_TO_TARGET:
                override_target_soc = 100.0
                override_power_w = float(self._settings["battery.max_charge_w"])
            elif intent is BatteryIntent.EXPORT_FOR_PROFIT and self._allow_export_discharge():
                # E-11: forced export sizing arms EXPORT_FOR_PROFIT only — not DISCHARGE_FOR_LOAD.
                override_target_soc = floor
                override_power_w = float(self._settings["battery.max_discharge_w"])
            # Same §8.11 gate as an automatic plan (#135): materialise the override as a Plan
            # and reject unsafe ones → hold AUTO. ALLOW_SELF_CONSUMPTION is the fail-safe itself,
            # so it still applies even when stale inputs make the synthetic plan `unsafe`.
            plan = as_plan(
                override, now,
                target_soc=override_target_soc, power_w=override_power_w, floor_soc=floor,
            )
            plan_obj = plan
            val = self._safety.validate(plan, now)
            if not val.ok and intent is not BatteryIntent.ALLOW_SELF_CONSUMPTION:
                self.last_validator_rejected = True
                top = next((f for f in val.findings if f.severity == "unsafe"), None)
                note = top.message if top is not None else "override failed validation"
                intent = BatteryIntent.ALLOW_SELF_CONSUMPTION
                reason = (
                    f"manual override held — {note}; holding self-consumption until {until}"
                )
                override_target_soc = override_power_w = None
            else:
                reason = f"manual override: {override.intent.value} until {until}"
        else:
            # #126: live Tibber outage → force self-use while staying operational, but FALL
            # THROUGH to `_car_guard` (never return early). AUTO/self-use while the car charges
            # would discharge into the car; the guard must still force HOLD_RESERVE.
            since = prices_unavailable_since
            if callable(since):
                since = since()
            if since is not None:
                intent = BatteryIntent.ALLOW_SELF_CONSUMPTION
                # F-13 (#313): Dutch homeowner copy is in build_decision_reason(data_quality=…);
                # keep English operator text here for logs and existing outage tests (#126).
                reason = "holding self-consumption — live Tibber prices unavailable"
                override_active = False
            else:
                pp = current_plan(now)
                if pp is None:
                    if callable(price_horizon_status):
                        price_horizon_status = price_horizon_status()
                    if price_horizon_status is not None and not price_horizon_status.ok:
                        # Same fall-through as #126: incomplete prices must still hit the car guard.
                        intent = BatteryIntent.ALLOW_SELF_CONSUMPTION
                        reason = (
                            "holding self-consumption — incomplete prices: "
                            f"{price_horizon_status.reason}"
                        )
                        override_active = False
                    else:
                        return None, None, False, None, None, None, None
                else:
                    plan_obj = pp[2]
                    cur = plan_obj.intent_at(now)
                    if cur is None:
                        return None, None, False, None, None, None, None
                    val = self._safety.validate(plan_obj, now)
                    if not val.ok:
                        self.last_validator_rejected = True
                        top = next((f for f in val.findings if f.severity == "unsafe"), None)
                        note = top.message if top is not None else "plan failed validation"
                        cur = None
                        intent, reason, override_active = (
                            BatteryIntent.ALLOW_SELF_CONSUMPTION,
                            f"holding self-consumption — {note}",
                            False,
                        )
                    else:
                        safe, fs_reason = self._safety.failsafe(cur.intent, now)
                        intent, reason = (
                            (safe, fs_reason) if fs_reason is not None
                            else (cur.intent, cur.reason)
                        )
                        override_active = False
        intent, reason, car_action = self._car_guard(
            now, intent, reason, current_setpoint_w=current_setpoint_w)
        target_soc = power_w = None
        if car_action is not None and car_action.action == "discharge":
            power_w = car_action.power_w
            target_soc = self._settings["battery.min_reserve_soc"]
        elif override_active:
            target_soc, power_w = override_target_soc, override_power_w
        elif cur is not None and intent is cur.intent:
            if intent is BatteryIntent.GRID_CHARGE_TO_TARGET:
                target_soc, power_w = cur.target_soc, cur.power_w
            elif intent is BatteryIntent.EXPORT_FOR_PROFIT and self._allow_export_discharge():
                target_soc, power_w = cur.floor_soc, cur.power_w
        # #85: when validate clamped for unknown capability, command the cautious one-unit
        # ceiling — the waarom copy must match the write (not the unclamped slot).
        if val is not None:
            findings = getattr(val, "findings", None) or ()
            if any(getattr(f, "code", None) == "capability_unknown_conservative" for f in findings):
                if power_w is None and intent is BatteryIntent.GRID_CHARGE_TO_TARGET:
                    power_w = float(self._settings["battery.max_charge_w"])
                elif power_w is None and intent is BatteryIntent.EXPORT_FOR_PROFIT:
                    power_w = float(self._settings["battery.max_discharge_w"])
                if power_w is not None:
                    power_w = min(float(power_w), ONE_UNIT_POWER_W)
        # B-108: plan may emit EXPORT_FOR_PROFIT while live forced discharge is still off —
        # keep the intent for explainability, but say clearly that writes stay plan-only.
        if intent is BatteryIntent.EXPORT_FOR_PROFIT and not self._allow_export_discharge():
            suffix = (
                "export plan-only (live forced discharge not armed); holding vendor AUTO"
            )
            if reason is None or not reason:
                reason = suffix
            elif "plan-only" not in reason:
                reason = f"{reason} — {suffix}"
        # SPEC §8.12: measured SoC already at/above the charge target → do not write CHARGE
        # (honest-partial can leave target ≪ pack SoC; remapping also stops commitment re-persist).
        # Only probe SoC on GRID_CHARGE — other intents must not add an extra current_sample read
        # (fault-injection / car-mode paths count exactly one SoC probe per tick).
        if intent is BatteryIntent.GRID_CHARGE_TO_TARGET:
            before = intent
            intent, reason, target_soc, power_w = complete_grid_charge_if_target_met(
                intent, reason, target_soc, power_w,
                soc_pct=self._current_soc(now),
                plan=plan_obj,
                now=now,
            )
            # Completion can turn GRID_CHARGE into ALLOW (no later peak). `_car_guard` skipped
            # GRID_CHARGE earlier (deliberate buy-through), so re-run when we left charge — else
            # ALLOW→AUTO can feed the car while it charges (Grok #437).
            if intent is not before:
                intent, reason, car_action = self._car_guard(
                    now, intent, reason, current_setpoint_w=current_setpoint_w)
                if car_action is not None and car_action.action == "discharge":
                    power_w = car_action.power_w
                    target_soc = self._settings["battery.min_reserve_soc"]
                elif car_action is not None and car_action.action == "hold":
                    target_soc = power_w = None
        return intent, reason, override_active, target_soc, power_w, val, car_action
