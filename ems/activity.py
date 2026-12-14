"""Display metadata for the resident timeline, after audit access filtering."""
from datetime import datetime


def describe(entry: dict) -> dict:
    detail = entry["detail"] if isinstance(entry.get("detail"), dict) else {}
    category = entry["category"]
    outcome = detail.get("outcome")
    reason = detail.get("decision_reason") or {}
    why = reason.get("summary") if isinstance(reason, dict) else None
    if not why and category == "battery_decision":
        why = detail.get("reason")
    if category in ("manual_override", "car_departure", "car_soc_anchor", "config_change"):
        state = "manual"
    elif category != "battery_decision":
        state = "recorded"
    elif detail.get("decided_only"):
        state = "not_applied"
    elif outcome == "applied":
        state = "applied"
    elif outcome in ("failed", "error", "command_failed", "unconfirmed", "mismatch",
                     "failed_recovered", "failed_unrecovered"):
        state = "attention"
    elif outcome in ("dry_run", "watch_only", "intent_pending", "deferred", "blocked"):
        state = "not_applied"
    else:
        state = "recorded"
    return {**entry, "state": state, "explanation": why if isinstance(why, str) else None,
            "result": outcome if isinstance(outcome, str) else None}


def upcoming(battery: dict, car: dict, now: datetime) -> list[dict]:
    blocks = []
    if battery.get("status") not in ("data_stale", "paused_safely"):
        for block in (battery.get("graph") or {}).get("planned_actions", []):
            if block["action"] in ("grid_charge", "solar_charge", "discharge",
                                   "full_speed_discharge"):
                blocks.append({k: block[k] for k in ("start", "end", "action")})
    if not (car.get("soc") or {}).get("stale"):
        for window in (car.get("plan") or {}).get("windows", []):
            blocks.append({"start": window["start"], "end": window["end"], "action": "car"})
    future = [b for b in blocks if datetime.fromisoformat(b["start"]) > now]
    return sorted(future, key=lambda b: datetime.fromisoformat(b["start"]))[:5]
