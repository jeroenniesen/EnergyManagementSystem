"""Bounded, local learning for the shadow plan. Never a source of control settings."""

from datetime import timedelta
from statistics import median

from ems.household_review import stamp
from ems.trial_evidence import fingerprint

MAX_RECORDS = 64
PROFILE_MIN = 5
REVIEW_MIN = 10
WINDOW = timedelta(days=28)


def installation(ctx, monitor):
    """Match the physical installation across departures, not a particular trip revision."""
    settings = ctx.settings_cache
    vehicle = getattr(ctx, "vehicle", None)
    if not (
        getattr(getattr(vehicle, "reader", None), "trial_identity", None)
        and getattr(monitor, "trial_identity", None)
        and settings.get("ev.soc_source") in ("tibber", "home_assistant")
        and settings.get("ev.car_id")
        and settings.get("meters.car_ip")
    ):
        return None
    fixed = {
        k: settings.get(k)
        for k in (
            "ev.car_id",
            "ev.soc_source",
            "ev.charger_kw",
            "ev.circuit_a",
            "ev.battery_kwh",
            "meters.car_ip",
            "control.grid_fuse",
            "control.grid_limit_w",
            "house.charger_load_balancing",
        )
    }
    layout = getattr(ctx, "house_layout", None)
    wiring = (
        [
            (n.id, n.parent, n.phase, n.limits, n.source, n.balancing)
            for n in layout.nodes
            if n.kind in ("grid", "charger", "meter")
        ]
        if layout
        else []
    )
    return fingerprint(
        fixed,
        monitor,
        vehicle,
        (wiring, getattr(getattr(monitor, "reader", None), "identity", None)),
    )


def active_median(intervals):
    """Duration-weighted median watts. Ignore idle intervals and tiny samples."""
    readings = sorted((w, dt) for w, dt in intervals if round(w) > 150)
    duration = sum(dt for _, dt in readings)
    if duration < 600 or len(readings) < 3:
        return None
    elapsed = 0
    for watts, dt in readings:
        elapsed += dt
        if elapsed >= duration / 2:
            return round(watts)
    return None


def profile(records, now, scope, archive=()):
    rows = [
        r
        for r in records
        if scope
        and r.get("installation") == scope
        and timedelta(0) <= now - stamp(r["departure"]) < WINDOW
    ]
    valid = [
        r
        for r in rows
        if not r.get("reason")
        and r.get("measured_eur") is not None
        and r.get("planned_eur") is not None
        and r.get("level_pct") is not None
        and r["level_pct"] >= r["target"]
    ]
    learning = [
        r
        for r in valid
        # Match the configured efficiency range. An outlier is not a low-power lesson.
        if 70 <= (r.get("efficiency_pct") or 0) <= 100
        and r.get("start_pct") is not None
        and r["level_pct"] - r["start_pct"] >= 10
        and (r.get("active_w") or 0) > 150
        and (r.get("charger_kwh") or 0) > 0
    ]
    energy = sum(r["charger_kwh"] for r in learning)
    efficiency = sum(r["charger_kwh"] * r["efficiency_pct"] for r in learning)
    power = [r["active_w"] for r in learning]
    # The independent session log is informational. A bad archived row must
    # never hide a valid EV forecast or influence the measured efficiency.
    sessions = []
    for row in archive or ():
        if not isinstance(row, dict) or row.get("partial"):
            continue
        wh = row.get("charger_wh")
        if type(wh) is not int or not 0 < wh < 2**63:
            continue
        try:
            age = now - stamp(row.get("end"))
        except (TypeError, ValueError, OverflowError):
            continue
        if timedelta(0) <= age < WINDOW:
            sessions.append(wh)
    comparable = len(valid)
    return dict(
        days=WINDOW.days,
        minimum=PROFILE_MIN,
        review_minimum=REVIEW_MIN,
        departures=len(rows),
        comparable=comparable,
        samples=len(learning),
        sessions=len(sessions),
        wall_kwh=round(energy, 2),
        pack_kwh=round(efficiency / 100, 2),
        session_kwh=round(sum(sessions) / 1000, 2),
        efficiency_pct=round(efficiency / energy, 1) if energy else None,
        active_w=int(median(power)) if power else None,
        low_w=min(power, default=None),
        high_w=max(power, default=None),
        learned=len(learning) >= PROFILE_MIN,
        review=comparable >= REVIEW_MIN and len(learning) >= PROFILE_MIN,
    )
