"""Display-only projection of the next local overnight charge. Never changes the live plan."""
from __future__ import annotations

import math
from dataclasses import replace
from datetime import UTC, datetime, time

from ems.domain import BatteryIntent
from ems.planner.adaptive import AdaptiveConfig
from ems.planner.budgets import ac_grid_kwh_per_slot, clamp_cycle_budget, clamp_grid_charge
from ems.planner.charge_need import charge_need_from_target
from ems.planner.must_charge import apply_nightly_full, nightly_deadline
from ems.planner.projection import BatteryModel, project_energy
from ems.planner.schedule import SLOT
from ems.sources.prices import PriceSlot


def nightly_message(night: dict) -> str:
    if night["state"] == "pending":
        return "Waiting for overnight prices to plan the charge by 07:00."
    if night["state"] == "unavailable":
        return "Grid charging is unavailable."
    if night["state"] == "limited":
        return f"Expected {night['projected_pct']}% by 07:00 due to time or charging limits."
    if night.get("mode"):
        return f"Expected {night['projected_pct']}% by 07:00."
    return "Full every night — the battery is expected to be full at 07:00."


def nightly_projection(
    fp: dict, prices: list[PriceSlot], cfg: AdaptiveConfig, model: BatteryModel,
    *, bought: float | None, throughput: tuple[float, float] | None, watch_only: bool,
) -> dict:
    """Keep the daytime prefix. Size the night at its boundary, then replay through morning."""
    now = fp["now"].astimezone(UTC)
    plan = fp["plan"]
    zone = cfg.site_tz
    start = now if nightly_deadline(now, zone) else datetime.combine(
        now.astimezone(zone).date(), time(23), zone,
    ).astimezone(UTC)
    due = nightly_deadline(start, zone)
    assert due is not None
    meta = {"deadline": due.isoformat(), "state": "pending", "watch_only": watch_only}
    target = 100.0
    if cfg.resident_mode in ("safe", "cheap"):
        if cfg.resident_mode == "safe":
            target = max(cfg.resident_value, cfg.reserve_soc_pct,
                         cfg.must_charge_device_min_target_soc or 0)
        meta.update(mode=cfg.resident_mode, target_pct=target)
    view = dict(fp, nightly=meta, deadline=due, plan_target_soc=target,
                need=charge_need_from_target(
                    soc_pct=fp["current_soc"], usable_kwh=model.usable_kwh,
                    min_reserve_soc=model.reserve_soc_pct, target_soc_pct=target,
                ))
    first = start.replace(minute=start.minute // 15 * 15, second=0, microsecond=0)
    prefix = [p for p in fp["projected"] if p.start < first]
    series = {p.start.astimezone(UTC) for p in fp["projected"]}
    known = {p.start.astimezone(UTC) for p in prices
             if p.origin != "fixed_backup" and math.isfinite(p.eur_per_kwh)}
    quarters = [first + i * SLOT for i in range((due - first) // SLOT)]
    ready = cfg.must_charge_capability_ready and cfg.must_charge_device_min_target_soc is not None
    if not ready or not all(t in known and t in series for t in quarters):
        if not ready:
            meta["state"] = "unavailable"
        # Do not present an old seasonal night as a promise while awaiting prices.
        if start > now:
            view["projected"] = prefix
        return view

    level = prefix[-1].soc_pct if prefix else fp["current_soc"]
    if start > now:
        # Keep created_at and the daytime slots for the local-day energy and cycle budgets.
        plan = apply_nightly_full(plan, prices, start, soc_pct=level, adaptive_cfg=cfg)
        plan = clamp_grid_charge(
            plan, bought, cfg.max_daily_grid_charge_kwh,
            ac_grid_kwh_per_slot(cfg.max_charge_w), tz=zone,
        )
        charged, discharged = throughput or (None, None)
        plan = clamp_cycle_budget(
            plan, charged, discharged, cfg.max_cycles_per_day, cfg.usable_kwh,
            round_trip_efficiency=cfg.round_trip_efficiency,
            charge_fallback_w=cfg.max_charge_w, tz=zone,
        )
    # During the night use the already validated, budgeted plan, including stalls/replans.
    rows = list(prefix)
    windows = []
    for slot, sample in zip(plan.slots, fp["projected"], strict=False):
        t = slot.start.astimezone(UTC)
        if t < first:
            continue
        duration = min(SLOT, t + SLOT - now)
        battery = model
        if slot.intent == BatteryIntent.GRID_CHARGE_TO_TARGET and slot.power_w:
            battery = replace(model, max_charge_w=min(model.max_charge_w, slot.power_w))
        point = project_energy(
            [slot], start_soc_pct=level, solar_w_by={slot.start: sample.solar_w},
            load_w_by={slot.start: sample.load_w}, model=battery, slot=duration,
        )[0]
        if t < due and slot.intent == BatteryIntent.GRID_CHARGE_TO_TARGET:
            if point.battery_w < 0:
                if windows and windows[-1][1] == t:
                    windows[-1][1] = t + SLOT
                else:
                    windows.append([max(t, start), t + SLOT])
            else:
                point = replace(point, intent=BatteryIntent.HOLD_RESERVE)
        level = point.soc_pct
        rows.append(point)
        if t + SLOT == due:
            meta["projected_pct"] = math.floor(level + 1e-8)
            meta["state"] = "planned" if level >= target - 1e-8 else "limited"
    meta["windows"] = [
        {"start": a.isoformat(), "end": b.isoformat()} for a, b in windows
    ]
    view["projected"] = rows
    return view
