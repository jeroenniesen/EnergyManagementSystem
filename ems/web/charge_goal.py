"""Display-only charge milestones, from the recovered plan and its own forecast inputs."""
from datetime import timedelta

from ems.control.override_must_charge import MustChargeOverride
from ems.domain import BatteryIntent
from ems.planner.projection import BatteryModel, project_energy


def charge_goal(
    rec: MustChargeOverride | None, fp: dict, model: BatteryModel, *,
    watch_only: bool, paused: bool, warning: str | None,
    import_samples: dict | None = None,
) -> dict | None:
    now = fp["now"]
    if rec is None or now >= min(rec.deadline, rec.expires):
        return None
    target, deadline = rec.target_soc, rec.deadline
    goal = {
        "reference": rec.created.isoformat(),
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
        projected = project_energy(
            [slot], start_soc_pct=level, solar_w_by={slot.start: sample.solar_w},
            load_w_by={slot.start: sample.load_w}, model=model, slot=end - cursor,
        )[0]
        if import_samples is not None:
            # Account only for the remaining part of this quarter through the deadline.
            hours = (end - cursor).total_seconds() / 3600
            import_samples[slot.start] = (max(0, projected.grid_w) * hours / 1000, projected)
        next_level = projected.soc_pct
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


def observed_charge_cost(rec, rows, prices, cadence):
    """Same import attribution as the forecast. Suppress totals for incomplete periods."""
    from ems.timeseries import observed_segments

    tariffs = {p.start: p.eur_per_kwh for p in prices}
    seconds = cost = 0.0
    for segment in observed_segments(
        rows, start=rec.created - timedelta(seconds=cadence), end=rec.deadline,
        fields=("grid_power_w", "battery_power_w"), nominal_interval_seconds=cadence,
        max_hold_seconds=cadence * 1.5,
    ):
        t = max(rec.created, segment.start)
        duration = (segment.end - t).total_seconds()
        if duration <= 0:
            continue
        slot = t.replace(minute=t.minute // 15 * 15, second=0, microsecond=0)
        if slot not in tariffs:
            return None
        watts = max(0, min(segment.values["grid_power_w"], -segment.values["battery_power_w"]))
        seconds += duration
        cost += watts * duration * tariffs[slot] / 3_600_000
    if seconds < (rec.deadline - rec.created).total_seconds() - 0.01:
        return None
    return round(cost, 2)


def charge_option(rec, now, soc, model, plan, samples, prices, limit, kind):
    """Price only grid energy attributed to charging, never unrelated loads across horizons."""
    imports = {}
    graph = charge_goal(
        rec, dict(now=now, current_soc=soc, plan=plan, projected=samples),
        model, watch_only=False, paused=False, warning=None, import_samples=imports,
    )
    if not graph or graph["state"] not in ("planned", "shortfall"):
        return None
    tariffs = {p.start: p.eur_per_kwh for p in prices}
    if not imports.keys() <= tariffs.keys():
        return None
    cost = energy = 0.0
    moments = []
    for t, (kwh, sample) in imports.items():
        charge = max(0, -sample.battery_w)
        bought = kwh * min(1, charge / sample.grid_w) if sample.grid_w > 0 else 0
        cost += bought * tariffs[t]
        energy += bought
        moments.append({
            "ts": max(now, t).isoformat(), "battery_w": sample.battery_w,
            "grid_w": sample.grid_w, "solar_w": sample.solar_w, "load_w": sample.load_w,
            "price": tariffs[t],
        })
    return {
        "kind": kind, "deadline": rec.deadline.isoformat(), "limit": limit,
        "cost_eur": round(cost, 2), "import_kwh": round(energy, 3),
        "ready_at": graph["ready_at"], "forecast": graph["points"], "moments": moments,
    }


def price_comparison(rec, now, soc, model, base, trial, cap, higher):
    """Compare gross imports to the same deadline. Omit incomplete or unequal inputs."""
    runs = []
    for plan, samples, prices in (base, trial):
        if not samples:
            return None
        imports = {}
        graph = charge_goal(
            rec, dict(now=now, current_soc=soc, plan=plan, projected=samples),
            model, watch_only=False, paused=False, warning=None, import_samples=imports,
        )
        if not graph or graph["state"] != ("planned" if runs else "shortfall"):
            return None
        tariffs = {p.start: p.eur_per_kwh for p in prices}
        if not imports.keys() <= tariffs.keys():
            return None
        inputs = {s.start: (tariffs[s.start], s.load_w, s.solar_w)
                  for s in samples if s.start in imports}
        runs.append((imports, inputs, graph))
    (before, inputs, _), (after, other, example) = runs
    if inputs != other:
        return None
    diff = {t: after[t][0] - before[t][0] for t in before}
    start = next((t for t, kwh in diff.items()
                  if kwh > 0 and after[t][1].battery_w < 0 and cap < inputs[t][0] <= higher), None)
    if start is None:
        return None
    sample = after[start][1]
    return {
        "moment": {
            "ts": max(start, now).isoformat(), "battery_w": sample.battery_w,
            "grid_w": sample.grid_w, "solar_w": sample.solar_w, "load_w": sample.load_w,
        },
        "current_limit": cap, "example_limit": higher, "ready_at": example["ready_at"],
        "import_delta_kwh": round(sum(diff.values()), 3),
        "cost_delta_eur": round(sum(diff[t] * inputs[t][0] for t in diff), 2),
        "forecast": example["points"],
    }
