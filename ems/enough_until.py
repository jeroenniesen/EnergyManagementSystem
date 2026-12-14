"""Genoeg tot" — how long the battery carries the house before it needs refilling.

Display only (dashboard redesign phase 2, 2026-12-13): the battery ring on the home screen marks the
moment the current plan says the battery is next refilled (grid charge in a cheap block, or solar
charge), or the moment it runs down to the reserve, whichever comes first. Read from the same
projected plan slots the battery-plan graph draws, so the ring and the graph never disagree. The
planner never reads this.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

# Actions that put energy back into the battery (see api._INTENT_ACTION / _action_from_battery).
REFILL_ACTIONS = frozenset({"grid_charge", "solar_charge"})
RESERVE_MARGIN_PCT = 0.5
# A trickle (60 W of winter sun) is no refill: the battery must take at least this much.
MIN_REFILL_W = 300.0
SLOT = timedelta(minutes=15)


def _is_refill(slot: dict[str, Any]) -> bool:
    if slot.get("action") not in REFILL_ACTIONS:
        return False
    battery_w = slot.get("battery_w")
    # Charging is negative battery power (api._action_from_battery). Unknown power: trust the action.
    return battery_w is None or float(battery_w) <= -MIN_REFILL_W


def _slot_end(slot: dict[str, Any]) -> str:
    # A slot's soc_pct is the SoC at the END of the slot (planner/projection.py).
    return (datetime.fromisoformat(slot["start"]) + SLOT).isoformat()


def enough_until(
    slots: list[dict[str, Any]], current_soc_pct: float | None, reserve_soc_pct: float,
    window_end: str | None,
) -> dict[str, Any] | None:
    """``{"at": iso, "kind": "refill" | "reserve" | "horizon"}`` or ``None``.

    ``None`` when the battery is already at the reserve (nothing to promise) or there is no plan.
    ``refill``: the first planned slot that charges the battery. ``reserve``: the first slot whose
    planned SoC is down at the reserve. ``horizon``: neither happens inside the plan window.
    """
    if not slots or current_soc_pct is None:
        return None
    if current_soc_pct <= reserve_soc_pct + RESERVE_MARGIN_PCT:
        return None
    # Charging right now is not "enough until now": look past the refill under way.
    start = 0
    while start < len(slots) and _is_refill(slots[start]):
        start += 1
    for slot in slots[start:]:
        if _is_refill(slot):
            return {"at": slot["start"], "kind": "refill"}
        soc = slot.get("soc_pct")
        if soc is not None and soc <= reserve_soc_pct + RESERVE_MARGIN_PCT:
            return {"at": _slot_end(slot), "kind": "reserve"}
    if window_end is None:
        return None
    return {"at": window_end, "kind": "horizon"}
