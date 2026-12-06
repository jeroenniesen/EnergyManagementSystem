"""Pure safety checks for the control decision path."""
from __future__ import annotations

from datetime import datetime, timedelta

from ems.application.protocols import DataQuality, Plan, PlanValidation, PlanValidator
from ems.control.failsafe import failsafe_intent
from ems.domain import BatteryIntent, PhysicalMode

# Floor anti-flap (#165 / SPEC §8.8): HOLD_RESERVE↔ALLOW_SELF_CONSUMPTION oscillation at/below
# min_reserve_soc burned the daily switch budget overnight (Mac Mini 2026-09-27: 8 idle↔auto
# switches at 5% SoC, then cap_reached on the cheap midday window). Intent-persistence alone is
# not enough because return-to-AUTO is exempt and acts immediately. Once latched, stay until SoC
# recovers this many pp above the reserve (same resume margin as the car-mode floor hysteresis).
_FLOOR_RESUME_PP = 3.0
_FLOOR_ROUTINE_INTENTS = frozenset({
    BatteryIntent.HOLD_RESERVE,
    BatteryIntent.ALLOW_SELF_CONSUMPTION,
})
_FLOOR_SAFE_MODES = frozenset({PhysicalMode.AUTO, PhysicalMode.IDLE})

# Peak-hold anti-flap (EMS-38 / Mini 2026-12-06): after overnight buy, HOLD↔ALLOW thrash at high
# SoC drained the pack in vendor AUTO and re-triggered catch-up GRID_CHARGE until the commitment
# switch budget hit 4/4 — afternoon HOLD/charge then could not apply. Opposite of the floor latch:
# prefer HOLD (idle) while a later peak remains and SoC is well above reserve. Floor band is
# owned by resolve_floor_anti_flap; this latch only arms above floor+resume.
_PEAK_HOLD_INTENTS = frozenset({
    BatteryIntent.HOLD_RESERVE,
    BatteryIntent.ALLOW_SELF_CONSUMPTION,
})
_PEAK_INTENTS = frozenset({
    BatteryIntent.DISCHARGE_FOR_LOAD,
    BatteryIntent.EXPORT_FOR_PROFIT,
})


def plan_has_later_peak(plan: Plan | None, now: datetime) -> bool:
    """True when a DISCHARGE_FOR_LOAD / EXPORT_FOR_PROFIT slot starts after ``now``."""
    if plan is None or not getattr(plan, "slots", None):
        return False
    return any(s.intent in _PEAK_INTENTS and s.start > now for s in plan.slots)


def resolve_floor_anti_flap(
    intent: BatteryIntent,
    *,
    soc_pct: float | None,
    min_reserve_soc: float,
    observed_mode: PhysicalMode | None,
    holding: bool,
    resume_pp: float = _FLOOR_RESUME_PP,
) -> tuple[BatteryIntent, str | None, bool]:
    """Latch to one safe mode at/below the SoC floor — no hold_reserve↔AUTO oscillation (#165).

    Returns ``(effective_intent, reason_or_None, new_holding)``.

    **Choice (documented vs SPEC §7.1 intent table):** when already in ``AUTO`` or ``IDLE``,
    *stay* there (zero writes). When entering from a non-safe mode (e.g. charge just ended),
    prefer ``ALLOW_SELF_CONSUMPTION`` → ``AUTO`` over ``HOLD_RESERVE`` → ``IDLE``: at the floor
    both are discharge-safe (nothing left to protect by idling), AUTO matches the fail-safe
    ("never worse than vendor self-consumption") and still lets solar fill, and forcing IDLE
    would spend a switch for no SoC-protection gain. Commitments / overrides / non-routine
    intents are not remapped here (caller skips overrides; charge clears the latch).

    Unknown SoC (``None``, #134) never latches. Enter at ``soc ≤ min_reserve_soc``; resume when
    ``soc ≥ min_reserve_soc + resume_pp`` so noise around the floor cannot re-enable flapping.
    """
    if intent not in _FLOOR_ROUTINE_INTENTS:
        return intent, None, False
    if soc_pct is None:
        return intent, None, False

    floor = float(min_reserve_soc)
    in_band = (soc_pct < floor + resume_pp) if holding else (soc_pct <= floor)
    if not in_band:
        return intent, None, False

    if observed_mode is PhysicalMode.IDLE:
        latched, mode_name = BatteryIntent.HOLD_RESERVE, "idle"
    elif observed_mode is PhysicalMode.AUTO:
        latched, mode_name = BatteryIntent.ALLOW_SELF_CONSUMPTION, "auto"
    else:
        # Not yet in a floor-safe mode — prefer AUTO (see docstring).
        latched, mode_name = BatteryIntent.ALLOW_SELF_CONSUMPTION, "auto"

    if latched is intent and observed_mode in _FLOOR_SAFE_MODES:
        # Already aligned with the latched safe mode — quiet (idempotent decide downstream).
        return latched, None, True

    if observed_mode in _FLOOR_SAFE_MODES:
        reason = (
            f"SoC at reserve floor ({soc_pct:.0f}% ≤ {floor:.0f}%) — staying in {mode_name} "
            f"(floor anti-flap); not switching hold_reserve↔self-consumption"
        )
    else:
        reason = (
            f"SoC at reserve floor ({soc_pct:.0f}% ≤ {floor:.0f}%) — entering {mode_name} as "
            f"the single floor-safe mode (anti-flap; prefer AUTO over idle at the floor)"
        )
    return latched, reason, True


def resolve_peak_hold_anti_flap(
    intent: BatteryIntent,
    *,
    soc_pct: float | None,
    min_reserve_soc: float,
    observed_mode: PhysicalMode | None,
    has_later_peak: bool,
    holding: bool,
    no_peak_streak: int = 0,
    clear_after: int = 2,
    failsafe: bool = False,
    floor_resume_pp: float = _FLOOR_RESUME_PP,
    solar_soak: bool = False,
) -> tuple[BatteryIntent, str | None, bool, int]:
    """Keep high-SoC energy on HOLD while a later peak remains — no HOLD↔ALLOW thrash (EMS-38).

    Returns ``(effective_intent, reason_or_None, new_holding, new_no_peak_streak)``.

    **Winter-only latch, not a blanket ALLOW→HOLD.** Arms only when the planner already emits
    ``HOLD_RESERVE`` with a later peak above the floor band (winter rule-based already HOLDs
    before the evening peak). Fresh ``ALLOW_SELF_CONSUMPTION`` is never remapped — summer
    adaptive solar-first / house-on-battery stay AUTO, and fail-safe / unsafe-plan ALLOW must
    stay vendor self-consumption (SPEC §8.8 / §8.11). While latched, ALLOW flaps (including a
    one-cycle no-trade plan blip) remap back to HOLD. Sustained no-peak for ``clear_after``
    consecutive cycles releases so #442 no-trade preserve is not frozen into IDLE. Real winter
    transitions stay open: ``GRID_CHARGE_TO_TARGET``, ``DISCHARGE_FOR_LOAD``, and
    ``EXPORT_FOR_PROFIT`` clear the latch. ``failsafe=True`` clears immediately and never
    remaps. ``solar_soak=True`` (B3: the planner deliberately runs AUTO so a P10 solar surplus
    charges the pack) passes ALLOW through and keeps the latch armed for the HOLD after it.
    ``observed_mode`` keeps the floor-style call shape for callers.
    """
    if failsafe:
        return intent, None, False, 0
    if intent not in _PEAK_HOLD_INTENTS:
        return intent, None, False, 0
    if soc_pct is None:
        return intent, None, False, 0

    floor = float(min_reserve_soc)
    # Stay out of the floor latch band so the two remappers never fight.
    above_floor = soc_pct >= floor + floor_resume_pp
    if not above_floor:
        return intent, None, False, 0

    # Planner HOLD with a later peak — arm (or refresh) the latch. Quiet: persistence / decide
    # still perform the real winter charge→HOLD write when leaving AUTO/CHARGE.
    if intent is BatteryIntent.HOLD_RESERVE and has_later_peak:
        return BatteryIntent.HOLD_RESERVE, None, True, 0

    # While latched, remap ALLOW → HOLD so HOLD↔ALLOW thrash (and brief no-trade blips) cannot
    # drain bought energy in vendor AUTO. Fresh ALLOW (not latched) passes through unchanged —
    # summer adaptive + intentional self-consumption must not be idled just because a later
    # DISCHARGE_FOR_LOAD exists.
    if holding and intent is BatteryIntent.ALLOW_SELF_CONSUMPTION and solar_soak:
        return intent, None, True, 0
    if holding and intent is BatteryIntent.ALLOW_SELF_CONSUMPTION:
        reason = (
            f"SoC {soc_pct:.0f}% held for a later peak (peak-hold anti-flap); "
            f"not switching hold_reserve↔self-consumption"
        )
        if has_later_peak:
            return BatteryIntent.HOLD_RESERVE, reason, True, 0
        streak = max(0, int(no_peak_streak)) + 1
        if streak < max(1, int(clear_after)):
            return BatteryIntent.HOLD_RESERVE, reason, True, streak
        # Sustained no-peak → release (#442 no-trade / flat-day preserve).
        return intent, None, False, 0

    # HOLD without a later peak: keep the latch briefly so a peak/no-peak plan flap cannot clear
    # on the HOLD half-cycle, then release.
    if holding and intent is BatteryIntent.HOLD_RESERVE and not has_later_peak:
        streak = max(0, int(no_peak_streak)) + 1
        if streak < max(1, int(clear_after)):
            return BatteryIntent.HOLD_RESERVE, None, True, streak
        return intent, None, False, 0

    # Fresh ALLOW, or HOLD with no peak and not latched — pass through, do not arm.
    return intent, None, False, 0


class SafetyValidator:
    """Safety façade; command admission and writer fencing remain in ModeController."""
    def __init__(
        self,
        *,
        data_quality: DataQuality,
        validate_plan: PlanValidator,
    ):
        self._data_quality = data_quality
        self._validate_plan = validate_plan
    def data_is_safe(self, now: datetime) -> bool:
        return self._data_quality(now) != "unsafe"
    def validate(self, plan: Plan, now: datetime) -> PlanValidation:
        return self._validate_plan(plan, now)
    def failsafe(self, intent: BatteryIntent, now: datetime) -> tuple[BatteryIntent, str | None]:
        return failsafe_intent(intent, self._data_quality(now))
    @staticmethod
    def reserve_reached(soc_pct: float, reserve_pct: float, *, margin_pp: float = 0.0) -> bool:
        return soc_pct <= reserve_pct + margin_pp
    @staticmethod
    def dwell_elapsed(now: datetime, last_at: datetime | None, dwell: timedelta) -> bool:
        return last_at is None or now - last_at >= dwell
    @staticmethod
    def switch_cap_reached(switches_today: int, max_switches: int) -> bool:
        return switches_today >= max_switches
