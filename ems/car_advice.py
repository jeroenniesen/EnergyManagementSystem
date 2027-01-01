"""One departure, with the established home plan as a binding reservation.

The car can use only residual PV and headroom. It cannot change the active
battery plan, earn credit for discharging it or issue a charger command.
"""

from datetime import UTC, timedelta
from hashlib import sha256
from math import ceil

from ems.charger_monitor import MAX_AGE
from ems.ev_planner import SLOT, _slot_fields
from ems.feed_in import FeedIn, component
from ems.planner.car_journey import journey
from ems.settings import GRID_FUSE_PRESET_W
from ems.trial_capture import price_horizon_short


def advice(
    *,
    now,
    deadline,
    settings,
    soc,
    limits,
    prices,
    solar,
    projection,
    load_by,
    reading,
    provisional=False,
    trial_inputs=None,
    preview=None,
    profile=None,
):
    ready = deadline["ready_by"].astimezone(UTC)
    now = now.astimezone(UTC)
    first = now.replace(minute=now.minute // 15 * 15, second=0, microsecond=0)
    count = ceil((ready - first) / SLOT)
    if not 0 < count <= 7 * 96 + 5:
        return None
    starts = [first + i * SLOT for i in range(count)]
    home = {p.start.astimezone(UTC): p for p in (projection or {}).get("projected", [])}
    loads = load_by(starts)
    terms = FeedIn.from_settings(settings)
    slots = {_slot_fields(row)[0].astimezone(UTC): row for row in prices}
    rates = {t: _slot_fields(row)[1] for t, row in slots.items()}
    fuse = settings.get("control.grid_fuse")
    grid = (
        settings.get("control.grid_limit_w") if fuse == "custom" else GRID_FUSE_PRESET_W.get(fuse)
    )
    if limits.phases == 1 and fuse in GRID_FUSE_PRESET_W and fuse.startswith("3x"):
        # No per-line forecast. Budget the whole base load against one line.
        grid /= 3
    watts = int(1000 * limits.kw)
    reading = reading or {}
    age = reading.get("age_s")
    active = (
        reading.get("state") in {"connected", "charging"}
        and not reading.get("warning")
        and type(age) in (int, float)
        and 0 <= age < MAX_AGE
    )
    # Keep the observed cap until a *new* reading indicates recovery.
    cap = reading.get("capacity_w") if active else None
    if active and reading.get("limit_ma") is not None:
        per_line = 230 * reading["limit_ma"] // 1000
        cap = min(cap if cap is not None else watts, per_line * (limits.phases or 1))
    limited = cap is not None and cap < watts
    quarters = []
    estimated_export = False
    for t in starts:
        p = home.get(t)
        buy = rates.get(t) if not provisional else None
        sell = None
        if buy is not None:
            sell, source = terms.quote(buy, t, component(slots.get(t)))
            if source == "estimate" and solar.get(t, 0) > 0:
                estimated_export = True
        quarters.append(
            dict(
                start=t,
                buy=buy,
                sell=sell,
                solar_w=max(0, solar.get(t, 0)),
                house_w=max(0, p.load_w if p else loads[t]),
                battery_w=max(0, -p.battery_w) if p else 0,
                # Never count projected discharge as headroom for the EV.
                # It may be suspended during charging, so its flow is uncertain.
                battery_known=p is not None and p.battery_w <= 0,
                pv_known=t in solar,
            )
        )
    inputs = dict(
        now=now,
        deadline=ready,
        soc_pct=soc["soc_pct"],
        target_pct=deadline["min_pct"],
        capacity_kwh=float(settings["ev.battery_kwh"]),
        efficiency=float(settings["ev.charge_efficiency"]),
        max_w=cap if limited else watts,
        phases=limits.phases,
        grid_limit_w=int(grid) if grid else None,
        quarters=quarters,
    )
    # Learned values only enter the simulation. Neither the configured limits
    # nor the legacy weekly planner, reminder inputs or control loop are mutated.
    personal = bool(profile and profile["learned"] and active)
    if personal:
        inputs["efficiency"] = profile["efficiency_pct"] / 100
        # Never round an observed limit up. journey enforces the phase minimum.
        inputs["max_w"] = min(inputs["max_w"], profile["active_w"])
        for q in quarters:
            # Unknown future demand remains uncertain, not a confirmed discharge.
            if (p := home.get(q["start"])) is not None and p.battery_w > 0:
                q["blocked"] = True
    version = sha256(repr(inputs | {"now": first}).encode()).hexdigest()[:16]
    if preview is not None:
        # Only the requesting client sees this alternative. No settings, frozen
        # evidence, plug-in reminders or battery decisions consume this branch.
        sun, away, zone, *shift = preview
        if shift:
            inputs["deadline"] -= timedelta(minutes=shift[0])
            if inputs["deadline"] <= now:
                return None
        variant = []
        for q in quarters:
            if q["start"] >= inputs["deadline"]:
                break
            local = q["start"].astimezone(zone)
            absent = local.date() in away and 8 <= local.hour < 18
            variant.append(
                q
                | {
                    "solar_w": q["solar_w"] * sun / 100,
                    "blocked": absent
                    or q.get("blocked", False)
                    # Like the frozen household scenarios, protect the home plan
                    # when the preview creates a new deficit in a projected slot.
                    or (personal and q["battery_known"]
                        and q["solar_w"] * sun / 100 < q["house_w"] <= q["solar_w"]),
                }
            )
        return {"version": version, "option": journey(**(inputs | {"quarters": variant}))}
    plan = journey(**inputs)
    if trial_inputs is not None:
        # The shadow pass receives only the frozen, normalized planning inputs.
        trial_inputs.update(inputs)
    return {
        "recommended": plan,
        "immediate": journey(**inputs, immediate=True),
        "version": version,
        "simulation": True,
        "earlier_supported": True,
        "personal": personal,
        "assumed_w": inputs["max_w"],
        "efficiency": inputs["efficiency"],
        "battery_may_supply_car": (
            not settings.get("control.hold_battery_when_car_charging", True)
            or settings.get("control.car_charging_battery_mode") == "static_discharge"
            or not str(settings.get("meters.car_ip") or "").strip()
            or settings.get("control.dry_run", False)
        ),
        "limited": limited,
        "advisory_only": True,
        "home_complete": all(t in home for t in starts),
        "prices_complete": not estimated_export and all(q["buy"] is not None for q in quarters),
        "price_horizon_short": price_horizon_short(quarters),
        "export_estimated": estimated_export,
        "solar_complete": all(t in solar for t in starts),
    }
