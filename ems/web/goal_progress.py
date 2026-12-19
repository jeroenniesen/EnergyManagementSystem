"""One household charge request. Keep its original curve immutable across replans/restarts."""
from __future__ import annotations

from datetime import datetime, timedelta
from math import floor

KEY = "charge_goal.progress"
AUDIT_CHANGE = "charge_goal_change"
FINAL = {"reached", "missed", "unknown"}
MIN_SIZING_W = 100  # avoid dividing by zero when a scheduled battery is idle


def begin(rec, risk=True, success=False):
    return {
        "created": rec.created.isoformat(), "target_soc_pct": rec.target_soc,
        "deadline": rec.deadline.isoformat(), "notify_risk": risk, "notify_success": success,
        "original": [], "actual": [], "events": [], "forecast": [],
    }


def restore(raw, rec, now):
    if isinstance(raw, dict):
        valid = all(isinstance(raw.get(k), list) for k in ("actual", "events", "original"))
        if not valid:
            return begin(rec) if rec else None
        if rec and raw.get("created") == rec.created.isoformat():
            return raw
        if not rec and raw.get("state") in FINAL:
            try:
                if now - datetime.fromisoformat(raw["updated"]) < timedelta(days=1):
                    return raw
            except (TypeError, KeyError, ValueError):
                pass
    return begin(rec) if rec else None


def expected(points, now):
    for left, right in zip(points, points[1:], strict=False):
        a, b = datetime.fromisoformat(left["ts"]), datetime.fromisoformat(right["ts"])
        if a <= now <= b and b > a:
            return left["soc_pct"] + (right["soc_pct"] - left["soc_pct"]) * ((now - a) / (b - a))
    return None


def measured_rate(prev, now, watts, maximum, cycle_seconds=300):
    """Only learn from consecutive scheduled grid-charge readings. Do not extrapolate
    across outages, overnight restarts or gaps when the plan deliberately waits.
    """
    last = prev.get("watts")
    if last is None or watts is None or not prev.get("updated"):
        return prev.get("rate_w")
    seconds = (now - datetime.fromisoformat(prev["updated"])).total_seconds()
    if not 30 <= seconds <= 420:
        return prev.get("rate_w")
    # Zero while the first command is still waiting for its control tick is normal.
    # Require a full cycle of scheduled readings before treating it as a stall.
    if watts == 0 or last == 0:
        since = prev.get("zero_since")
        if watts != last or not since:
            return prev.get("rate_w")
        if (now - datetime.fromisoformat(since)).total_seconds() < cycle_seconds:
            return prev.get("rate_w")
    observed = max(0, round((last + watts) / 2))
    if observed >= maximum * .95:
        return None
    # Size for a longer window even if the device has stopped responding.
    # A stalled battery is flagged separately and never promised an arrival.
    return min(maximum, max(MIN_SIZING_W, observed))


def evaluate(rec, now, soc, goal, *, blocked=None, warning=None, minimum=0, start_margin_seconds=0):
    state = goal["state"] if goal else "pending"
    points = goal["points"] if goal else []
    ready = goal.get("ready_at") if goal else None
    start = goal.get("charge_start") if goal else None
    projected = points[-1]["soc_pct"] if points else None
    reason = blocked
    latest = rec.deadline - timedelta(seconds=start_margin_seconds)
    if blocked:
        state = "paused"
        projected = ready = start = None
        points = []
    elif state == "met":
        projected = soc
    elif state == "planned":
        state = "on_track"
        # A theoretical ETA assumes an immediate start. If charging has yet to
        # start, surface a tight deadline before a full missed tick makes it late.
        if ready and start_margin_seconds > 0 and datetime.fromisoformat(ready) > latest:
            state, reason = "risk", "tight"
    elif state == "shortfall" or warning:
        state = "risk"
        if (warning or "").startswith("Prijsplafond"):
            reason = "price"
        elif (warning or "").startswith(("Dagplafond", "Cycle-budget", "Dagteller")):
            reason = "budget"
        elif warning == "geen sturing":
            reason = "data"
        else:
            reason = "time"
    else:
        state, reason = "pending", "data"
    lower = None
    if state == "risk" and projected is not None and soc is not None:
        # A lower suggestion must leave the same start margin. The API still
        # validates it with a separate plan before offering it to the resident.
        buffered = expected(points, latest) if start_margin_seconds > 0 else None
        candidate = floor(min(projected, buffered) if buffered is not None else projected)
        if soc < candidate < rec.target_soc and candidate >= minimum:
            lower = candidate
    return {
        "state": state, "reason": reason, "ready_at": ready, "forecast": points,
        "projected_pct": projected, "suggested_pct": lower, "soc_pct": soc,
        "updated": now.isoformat(), "charge_start": start,
    }


def record(prev, result, *, watts=None, rate=None):
    now = datetime.fromisoformat(result["updated"])
    zero_since = None
    if watts == 0:
        zero_since = result["updated"]
        if (prev.get("zero_since") and
                (now - datetime.fromisoformat(prev["updated"])).total_seconds() <= 420):
            zero_since = prev["zero_since"]
    original = prev["original"] or result["forecast"]
    actual = prev["actual"].copy()
    soc = result["soc_pct"]
    if soc is not None:
        point = {"ts": result["updated"], "soc_pct": soc}
        if actual and actual[-1]["ts"] == point["ts"]:
            actual.pop()
        actual.append(point)
    baseline = expected(original, now)
    state, reason = result["state"], result["reason"]
    stalled = rate == MIN_SIZING_W and watts == 0 and prev.get("watts") == 0
    if state in ("on_track", "risk") and stalled:
        state, reason = "risk", "stalled"
        result = dict(result, forecast=[], ready_at=None, projected_pct=None, suggested_pct=None)
    elif state == "on_track":
        if rate or (baseline is not None and soc is not None and baseline - soc >= 2):
            state, reason = "adjusted", "slow" if rate else "behind"
        elif prev.get("state") in ("risk", "paused", "adjusted"):
            reason = "recovered"
    events = prev["events"].copy()
    charging = watts is not None and watts > 0
    event = {**{k: result[k] for k in ("soc_pct", "ready_at", "projected_pct")},
             "power_w": watts,
             "ts": result["updated"], "state": state, "reason": reason,
             "charge_start": result.get("charge_start")}
    changed = False
    if events and events[-1]["ready_at"] and event["ready_at"]:
        before = datetime.fromisoformat(events[-1]["ready_at"])
        after = datetime.fromisoformat(event["ready_at"])
        changed = abs((after - before).total_seconds()) >= 300
    started = charging and not (prev.get("watts") or 0)
    if not events or started or changed or events[-1]["state"] != state or (
        state in ("risk", "paused", "adjusted") and events[-1]["reason"] != reason
    ):
        events.append(event)
    if len(events) > 40:
        events = events[:1] + events[-39:]
    return {
        **prev, **result, "state": state, "reason": reason, "original": original,
        "actual": actual[-1500:], "expected_pct": round(baseline, 1) if baseline else baseline,
        "events": events, "watts": watts, "rate_w": rate, "zero_since": zero_since,
    }


def finish(prev, rec, now, soc, measured_at):
    # A cached pre-deadline value or a later reading after a restart is not proof.
    if (measured_at is None or not 0 <= (now - measured_at).total_seconds() <= 120
            or (now >= rec.deadline and not
                0 <= (measured_at - rec.deadline).total_seconds() <= 120)
            or now > rec.deadline + timedelta(seconds=120)):
        soc = None
    state = "unknown" if soc is None else "reached" if soc >= rec.target_soc else "missed"
    return record(prev, {
        "updated": now.isoformat(), "soc_pct": soc, "state": state,
        "reason": prev.get("reason") if state == "missed" else None,
        "ready_at": None, "forecast": [], "projected_pct": None, "suggested_pct": None,
        "charge_start": None,
    })
