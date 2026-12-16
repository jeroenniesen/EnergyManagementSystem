"""SPEC §8.12 charge completion — stop forcing GRID_CHARGE once measured SoC meets target.

When the planner (or an honest-partial commit) still emits ``GRID_CHARGE_TO_TARGET`` but
measured SoC is already at/above the slot/commitment ``target_soc`` (within the vendor SoC
band — Indevolt often reports whole percent), writing CHARGE is a noop that confuses the UI
and re-persists aborting commitments. Remap to HOLD (peak still ahead) or ALLOW (no peak
left) — same post-buy rule as the daily/cycle budget clamps.
"""
from __future__ import annotations

from datetime import datetime

from ems.control.charge_commitment import charge_target_met, charge_tolerance_pp
from ems.domain import BatteryIntent
from ems.planner.budgets import hold_or_allow_after_buy
from ems.planner.schedule import Plan


def complete_grid_charge_if_target_met(
    intent: BatteryIntent | None,
    reason: str | None,
    target_soc: float | None,
    power_w: float | None,
    *,
    soc_pct: float | None,
    plan: Plan | None,
    now: datetime,
) -> tuple[BatteryIntent | None, str | None, float | None, float | None]:
    """If GRID_CHARGE target is already met, remap to HOLD/ALLOW and clear charge setpoints.

    Pure. Leaves non-charge intents and unknown SoC/target untouched. Manual overrides with a
    still-unmet target continue charging; an override that already meets its target also
    completes (no pointless CHARGE write). Target met includes the Indevolt ~1 pp SoC band.
    """
    if intent is not BatteryIntent.GRID_CHARGE_TO_TARGET:
        return intent, reason, target_soc, power_w
    if soc_pct is None or target_soc is None:
        return intent, reason, target_soc, power_w
    tolerance = charge_tolerance_pp(target_soc, reason)
    if not charge_target_met(soc_pct, float(target_soc), tolerance_pp=tolerance):
        return intent, reason, target_soc, power_w

    after = now
    if plan is not None:
        slot = plan.intent_at(now) if hasattr(plan, "intent_at") else None
        if slot is not None:
            after = slot.start
        next_intent = hold_or_allow_after_buy(plan, after=after)
    else:
        next_intent = BatteryIntent.ALLOW_SELF_CONSUMPTION

    if next_intent is BatteryIntent.HOLD_RESERVE:
        note = (
            f"charge complete — SoC {soc_pct:.0f}% within "
            f"{tolerance:.0f} pp of target {float(target_soc):.0f}%; "
            "holding for a later peak"
        )
    else:
        note = (
            f"charge complete — SoC {soc_pct:.0f}% within "
            f"{tolerance:.0f} pp of target {float(target_soc):.0f}%; "
            "self-consumption"
        )
    return next_intent, note, None, None
