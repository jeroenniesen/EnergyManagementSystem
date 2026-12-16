"""Display-only charge milestones, from the recovered plan and its own forecast inputs."""
from datetime import timedelta

from ems.control.override_must_charge import MustChargeOverride
from ems.domain import BatteryIntent
from ems.planner.projection import BatteryModel, project_energy


def charge_goal(
    rec: MustChargeOverride | None, fp: dict, model: BatteryModel, *,
    watch_only: bool, paused: bool, warning: str | None,
) -> dict | None:
    now = fp["now"]
    if rec is None or now >= min(rec.deadline, rec.expires):
        return None
    target, deadline = rec.target_soc, rec.deadline
    goal = {
        "target_soc_pct": target, "deadline": deadline.isoformat(),
        "state": "pending", "charge_start": None, "ready_at": None, "points": [],
    }
    if watch_only or paused:
        goal["state"] = "watch_only" if watch_only else "paused"
        return goal
    level = fp["current_soc"]
    if level >= target:
        goal["state"] = "met"
        return goal
    if warning:
        goal["state"] = "limited"
        return goal

    # End-of-slot estimates belong at the END, not on the price slot's start.
    # Replay only the portion still available. Never interpolate across missing inputs.
    cursor = now
    points = [{"ts": now.isoformat(), "soc_pct": round(level, 2)}]
    first_rise = ready = None
    for slot, sample in zip(fp["plan"].slots, fp["projected"], strict=False):
        if slot.slot_end <= now:
            continue
        if slot.start > cursor or sample.start != slot.start or slot.slot_end <= cursor:
            return goal
        end = min(slot.slot_end, deadline)
        next_level = project_energy(
            [slot], start_soc_pct=level, solar_w_by={slot.start: sample.solar_w},
            load_w_by={slot.start: sample.load_w}, model=model, slot=end - cursor,
        )[0].soc_pct
        # The timed request keeps a reached target protected on later replans.
        if rec.keep_until_deadline and level >= target:
            next_level = max(target, next_level)
        if next_level > level + 1e-6 and first_rise is None:
            first_rise = cursor
        if level < target <= next_level + 1e-8 and next_level > level:
            # At the setpoint the simulated mean is clipped. Use the actual planned
            # charge power to estimate the crossing, rounded up to the next minute.
            power = (min(model.max_charge_w, slot.power_w or model.max_charge_w)
                     if slot.intent is BatteryIntent.GRID_CHARGE_TO_TARGET
                     else min(model.max_charge_w, sample.solar_w - sample.load_w))
            if power <= 0:
                return goal
            seconds = (target - level) * model.usable_kwh * 36000 / (
                power * max(1e-6, model.round_trip_efficiency) ** 0.5
            )
            crossing = cursor + timedelta(seconds=seconds)
            if crossing > end + timedelta(milliseconds=1):
                return goal
            ready = crossing.replace(second=0, microsecond=0)
            if ready < crossing:
                ready += timedelta(minutes=1)
            ready = min(ready, end)
            if ready < end:
                points.append({"ts": ready.isoformat(), "soc_pct": target})
        if next_level < target - 1e-8:
            ready = None
        points.append({"ts": end.isoformat(), "soc_pct": round(next_level, 2)})
        level, cursor = next_level, end
        if cursor == deadline:
            break
    if cursor == deadline:
        goal.update(
            state="planned" if ready else "shortfall",
            charge_start=first_rise.isoformat() if first_rise else None,
            ready_at=ready.isoformat() if ready else None,
            points=points,
        )
    return goal
