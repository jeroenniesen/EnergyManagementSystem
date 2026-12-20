"""One comparison for the web and iOS, built without changing the live plan."""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import replace
from datetime import UTC, date, datetime, time

from ems.domain import BatteryIntent
from ems.planner.must_charge import nightly_deadline
from ems.planner.programs import (
    ADVICE,
    FULL,
    KEY,
    KEYS,
    RESERVE,
    Program,
    new_state,
    selection,
)
from ems.planner.projection import project_energy
from ems.planner.schedule import SLOT
from ems.planner.strategy import own_power_plan
from ems.web.nightly import nightly_projection


def revision(stored: dict, today: date) -> str:
    from ems.planner.programs import ACCEPTED
    state = stored.get(KEY)
    day = today.isoformat() if isinstance(state, dict) and state.get("mode") == "trip" else None
    payload = [day, ACCEPTED, *(stored.get(k) for k in KEYS)]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def snapshot(settings: dict, today: date) -> dict:
    return dict(selection(settings, today).fields(), reserve=settings[RESERVE],
                advice=settings[ADVICE])


def updates(body: dict, settings: dict, now: datetime) -> dict:
    if body.keys() != {"mode", "value", "revision", "reserve", "advice"}:
        raise ValueError("invalid fields")
    p = Program(body["mode"], body["value"])
    reserve = body["reserve"]
    if (type(reserve) not in (int, float) or not 0 <= reserve <= 20
            or type(body["advice"]) is not bool):
        raise ValueError("invalid preference")
    today = now.date()
    current = snapshot(settings, today)
    history = settings.get(KEY, {}).get("history", [])
    old = dict(current, at=now.isoformat())
    state = new_state(settings, today, p, [old, *history])
    # Editing only the independent preferences cannot activate a stored trial.
    if p == selection(settings, today) and settings.get(KEY, {}).get("trial"):
        state["trial"] = True
    patch = {KEY: state, RESERVE: reserve, ADVICE: body["advice"]}
    # Trial modes and temporary absences preserve the actual overnight switch.
    if p.mode in ("full", "auto"):
        patch[FULL] = p.mode == "full"
    elif not state["trial"] and p.mode != "trip":
        patch[FULL] = False
    return patch


def forecast(
    control, model, solar, now: datetime, program: Program, *, priority=False, current=False,
):
    """Use a private planner request with the same prices, device, caps and consumption."""
    cfg = control.adaptive_cfg()
    soc = control.current_soc(now)
    if soc is None:
        return {"state": "unavailable"}
    if not priority and not current:
        cap = control.device_charge_limit()
        cfg = replace(cfg, resident_mode=program.mode, resident_value=program.value,
                      nightly_full=program.nightly, nightly_power_limit_w=cap,
                      nightly_commitment_deadline=None)
    built = control.build_plan_now(now, preview=True, preview_config=cfg)
    zone = cfg.site_tz
    start = now if nightly_deadline(now, zone) else datetime.combine(
        now.astimezone(zone).date(), time(23), zone).astimezone(UTC)
    due = nightly_deadline(start, zone)
    if due is None:
        return {"state": "pending", "soc": soc}
    result = {"state": "pending", "soc": soc, "due": due.astimezone(zone).isoformat()}
    if not built:
        return result
    _, prices, plan = built
    if cfg.resident_mode == "room" and start > now:
        plan = own_power_plan(plan, "room", start=start, due=due)
    load = control.load_by([s.start for s in plan.slots])
    if cfg.resident_mode == "trip":
        load = control.vacation_load(load)
    projected = []
    level = soc
    for slot in plan.slots:
        duration = min(SLOT, slot.start.astimezone(UTC) + SLOT - now)
        if duration.total_seconds() <= 0:
            continue
        battery = model
        if slot.intent == BatteryIntent.GRID_CHARGE_TO_TARGET and slot.power_w:
            battery = replace(model, max_charge_w=min(model.max_charge_w, slot.power_w))
        point = project_energy(
            [slot], start_soc_pct=level, solar_w_by=solar, load_w_by=load,
            model=battery, slot=duration,
        )[0]
        projected.append(point)
        level = point.soc_pct
    plan = replace(plan, slots=plan.slots[-len(projected):] if projected else ())
    if cfg.nightly_full and not priority:
        night = nightly_projection(
            {"now": now, "current_soc": soc, "plan": plan, "projected": projected},
            prices, cfg, model, bought=control.already_bought_today_kwh(now),
            throughput=control.cycle_throughput_today(now), watch_only=True,
        )
        result["target"] = night["plan_target_soc"]
        result["state"] = night["nightly"]["state"]
        if result["state"] not in ("planned", "limited"):
            return result
        projected = night["projected"]
    rates = {p.start.astimezone(UTC): p.eur_per_kwh for p in prices
             if p.origin != "fixed_backup" and math.isfinite(p.eur_per_kwh)}
    return summarize(result, projected, rates, start, due, zone)


def summarize(result, projected, rates, start, due, zone):
    # Local labels, elapsed UTC slots, including both occurrences of a repeated hour.
    first = start.replace(minute=start.minute // 15 * 15, second=0, microsecond=0)
    by_time = {p.start.astimezone(UTC): p for p in projected}
    points = []
    cost = energy = 0.0
    ts = first
    level = result["soc"]
    if ts - SLOT in by_time:
        level = by_time[ts - SLOT].soc_pct
    while ts < due:
        if ts not in rates or ts not in by_time:
            return dict(result, state="pending")
        row = by_time[ts]
        kwh = 0.0
        if row.intent == BatteryIntent.GRID_CHARGE_TO_TARGET:
            hours = (ts + SLOT - max(ts, start)).total_seconds() / 3600
            kwh = max(0, min(row.grid_w, -row.battery_w)) * hours / 1000
        points.append({"time": max(ts, start).astimezone(zone).strftime("%H:%M"),
                       "pct": round(level, 1), "price": rates[ts], "buy": kwh > 0})
        cost += kwh * rates[ts]
        energy += kwh
        level = row.soc_pct
        ts += SLOT
    points.append({"time": due.astimezone(zone).strftime("%H:%M"),
                   "pct": round(level, 1), "buy": False})
    return dict(result, state="limited" if result["state"] == "limited" else "planned",
                points=points, cost=round(cost, 2), kwh=round(energy, 2),
                pct=math.floor(level + 1e-8))
