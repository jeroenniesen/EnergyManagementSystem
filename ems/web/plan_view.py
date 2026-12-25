"""The words and slots that turn a projected plan into what the homeowner sees.

Pure functions shared by /api/battery-plan and /api/energy-story, so the sentence, the chart and
the verdict cannot drift apart. No I/O and no settings: callers pass what is needed.
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from ems.domain import BatteryIntent
from ems.energy_flow import charge_kind
from ems.web.nightly import nightly_message

_log = logging.getLogger("ems.web.plan_view")

# --- Unified energy-story slot/totals (shared by the past + next windows so they never drift) ---
_INTENT_ACTION = {
    "grid_charge_to_target": "grid_charge",
    "discharge_for_load": "discharge",
    "export_for_profit": "full_speed_discharge",
    "hold_reserve": "hold",
    "allow_self_consumption": "self_consume",
}


def action_from_intent(
    intent: object,
    battery_w: float,
    *,
    allow_export_discharge: bool = False,
) -> str:
    """Map planner intent → homeowner action token for Nu/Now + energy-story slots.

    `discharge_for_load` is always vendor AUTO self-consumption → `"discharge"`.
    `export_for_profit` is deliberate max-power grid export → `"full_speed_discharge"`
    (E-11 / SPEC §7.1). `allow_export_discharge` is retained for callers but no longer
    promotes DISCHARGE_FOR_LOAD to full-speed export.
    """
    del allow_export_discharge  # kept for call-site compat; DFL is never promoted
    action = _INTENT_ACTION.get(str(intent), "self_consume")
    # In self-consumption the battery only ever charges from solar surplus (the vendor never
    # grid-charges in this mode — that needs GRID_CHARGE_TO_TARGET), so a charging slot here is a
    # SOLAR charge. Surface it as its own block instead of the generic "use solar first".
    if action == "self_consume" and battery_w < -50.0:
        return "solar_charge"
    return action


def action_from_battery(battery_w: float, solar_w: float, load_w: float) -> str:
    # What the battery actually did this slot (+discharge / −charge); a small dead-band = idle.
    # A charge is split by its dominant source (grid import vs solar surplus), NOT by whether the
    # grid happened to be importing for the house at the time. Shared with the Sankey (B-27).
    if battery_w < -50.0:
        return charge_kind(battery_w, solar_w, load_w)
    if battery_w > 50.0:
        return "discharge"
    return "idle"


def matched_solar(recent: list[dict], forecast: dict[int, float]) -> dict | None:
    """Compare only recorded quarters with a corresponding forecast, including real zeroes."""
    pairs = [(slot["solar_w"], forecast[bucket]) for slot in recent
             if (bucket := int(datetime.fromisoformat(slot["start"]).timestamp()) // 900)
             in forecast]
    if not pairs:
        return None
    return {
        "samples": len(pairs),
        "actual_kwh": round(sum(actual for actual, _ in pairs) / 4000, 2),
        "forecast_kwh": round(sum(expected for _, expected in pairs) / 4000, 2),
    }


def uslot(start, soc, grid, solar, batt, load, price, action) -> dict:
    return {
        "start": start.isoformat(),
        "soc_pct": round(soc, 1) if soc is not None else None,
        "grid_w": round(grid, 1), "solar_w": round(solar, 1), "battery_w": round(batt, 1),
        "load_w": round(load, 1), "eur_per_kwh": price, "action": action,
    }


def uslot_totals(slots: list[dict]) -> dict:
    """Integrate the unified slots into kWh totals + cost + self-sufficiency (zero-order hold)."""
    def kwh(power_w: float) -> float:
        return power_w * 0.25 / 1000.0

    imp = sum(kwh(max(0.0, s["grid_w"])) for s in slots)
    exp = sum(kwh(max(0.0, -s["grid_w"])) for s in slots)
    load = sum(kwh(s["load_w"]) for s in slots)
    priced = [s for s in slots if s["eur_per_kwh"] is not None]
    cost = sum(
        (kwh(max(0.0, s["grid_w"])) - kwh(max(0.0, -s["grid_w"]))) * s["eur_per_kwh"]
        for s in priced
    )
    ss = min(100.0, (load - imp) / load * 100.0) if load > 0 and load >= imp else None
    cost_eur = round(cost, 2) + 0.0  # +0.0 collapses -0.0 to 0.0 (no "€-0.00")
    socs = [s["soc_pct"] for s in slots if s["soc_pct"] is not None]
    return {
        "import_kwh": round(imp, 2), "export_kwh": round(exp, 2),
        "solar_kwh": round(sum(kwh(s["solar_w"]) for s in slots), 2),
        "charge_kwh": round(sum(kwh(max(0.0, -s["battery_w"])) for s in slots), 2),
        # The charge total, split by source (grid top-up vs solar surplus) using the slot action.
        "grid_charge_kwh": round(
            sum(kwh(max(0.0, -s["battery_w"])) for s in slots if s["action"] == "grid_charge"), 2),
        "solar_charge_kwh": round(
            sum(kwh(max(0.0, -s["battery_w"])) for s in slots if s["action"] == "solar_charge"), 2),
        "discharge_kwh": round(sum(kwh(max(0.0, s["battery_w"])) for s in slots), 2),
        "load_kwh": round(load, 2),
        "grid_cost_eur": cost_eur if priced else None,
        "self_sufficiency_pct": round(ss, 1) if ss is not None else None,
        "soc_start_pct": socs[0] if socs else None,
        "soc_end_pct": socs[-1] if socs else None,
        "soc_min_pct": min(socs) if socs else None,
        "soc_max_pct": max(socs) if socs else None,
    }



# How much recorded history to show as "actuals" leading into the next-24h plan, so the operator can
# see whether reality is following the plan ("am I on track?"). 3 hours = 12 quarter-hour slots.
RECENT_HOURS = 3


def next_headline(totals: dict, need, grid_charge_kwh: float) -> str:
    # IMPORTANT: only a GRID charge is a "top up". totals["charge_kwh"] also counts SOLAR
    # charging the battery, which is not a grid top-up — using it would over-claim (the bug
    # where the headline promised a top-up the plan didn't contain).
    imp = totals["import_kwh"]
    ss = totals["self_sufficiency_pct"]
    peak = totals["soc_max_pct"]
    if grid_charge_kwh > 0.1:
        head = (f"Next 24h — top up {grid_charge_kwh:.1f} kWh from the grid toward the "
                f"{need.target_soc_pct:.0f}% plan target, then run the evening on battery.")
    elif peak is not None:
        head = (f"Next 24h — your solar fills the battery (peaking near {peak:.0f}%), then "
                "runs the evening on it — no grid charging.")
    else:
        head = "Next 24h — running on solar + battery; no grid charging."
    head += f" Projected {imp:.1f} kWh imported"
    head += f", {ss:.0f}% self-sufficient." if ss is not None else "."
    return head


def trust_markers(projected, totals: dict, reserve_pct: float, target_pct: float) -> list[str]:
    """A few quiet, TRUE-only confirmations the plan is taking care of the home (emotional
    review): reserve respected, on track for the target, no needless grid top-up, peak covered.
    Only true markers are returned — no hype, no false positives."""
    markers: list[str] = []
    socs = [p.soc_pct for p in projected]
    if socs and min(socs) >= reserve_pct - 1e-6:
        markers.append("Reserve respected")
    if socs and target_pct > 0 and socs[-1] >= target_pct - 1.0:
        markers.append("On track for tonight's target")
    # "No grid top-up needed" iff there's no GRID charge slot — NOT total charge (which counts
    # solar filling the battery too).
    if not any(p.intent is BatteryIntent.GRID_CHARGE_TO_TARGET for p in projected):
        markers.append("No grid top-up needed")
    if any(p.intent is BatteryIntent.DISCHARGE_FOR_LOAD for p in projected):
        markers.append("Battery covers the evening peak")
    return markers


def slot_end_iso(slot: dict) -> str:
    if end := slot.get("end"):
        return end
    try:
        return (datetime.fromisoformat(slot["start"]) + timedelta(minutes=15)).isoformat()
    except Exception:
        _log.debug("slot end-time parse failed; using slot start (non-fatal)", exc_info=True)
        return slot["start"]


def action_blocks(slots: list[dict]) -> list[dict]:
    blocks: list[dict] = []
    for s in slots:
        action = s["action"]
        if blocks and blocks[-1]["action"] == action:
            blocks[-1]["end"] = slot_end_iso(s)
            continue
        blocks.append({"start": s["start"], "end": slot_end_iso(s), "action": action})
    return blocks


def planned_charge_windows(slots: list[dict]) -> list[dict]:
    """The windows the PLANNER actually grid-charges in (not a naive cheapest-percentile), so
    the highlighted band on the chart always matches where the EMS really buys. Contiguous
    `grid_charge` slots are merged; the band carries the min/max price it buys at. Windows with
    no stored price are dropped (the chart needs numeric bounds)."""
    windows: list[dict] = []
    for s in slots:
        if s.get("action") != "grid_charge":
            continue
        price = s.get("eur_per_kwh")
        if windows and windows[-1]["end"] == s["start"]:
            windows[-1]["end"] = slot_end_iso(s)
            if price is not None:
                lo, hi = windows[-1]["min_eur_per_kwh"], windows[-1]["max_eur_per_kwh"]
                windows[-1]["min_eur_per_kwh"] = price if lo is None else min(lo, price)
                windows[-1]["max_eur_per_kwh"] = price if hi is None else max(hi, price)
            continue
        windows.append({"start": s["start"], "end": slot_end_iso(s),
                        "min_eur_per_kwh": price, "max_eur_per_kwh": price})
    return [w for w in windows if w["min_eur_per_kwh"] is not None]



def on_track(current_soc: float, need, totals: dict, grid_charge_kwh: float,
              reserve_pct: float) -> dict:
    """Verdict derived from the ACTUAL plan (not a separate heuristic), so it can never claim a
    top-up the plan doesn't contain. `need` is the committed plan target when present (#180),
    else the advisory overnight ceiling — what matters is staying self-sufficient and above
    reserve:
      ahead       — the plan reaches the committed target;
      on_track    — projected self-sufficient (≈no import) AND above reserve (even if below the
                    target — that's fine, no grid power needed);
      behind      — short AND either a grid top-up IS planned (say so, truthfully) or the
                    home will import / dip toward reserve (don't promise a phantom top-up)."""
    target = need.target_soc_pct
    proj_min, proj_max = totals.get("soc_min_pct"), totals.get("soc_max_pct")
    imp = totals.get("import_kwh")
    above_reserve = proj_min is None or proj_min >= reserve_pct - 0.5
    self_sufficient = imp is not None and imp < 0.1
    if proj_max is not None and proj_max >= target - 0.5:
        status = "ahead"
        msg = f"On track — projected to reach the {target:.0f}% plan target."
    elif self_sufficient and above_reserve:
        status = "on_track"
        msg = (f"On track — solar covers the home: projected self-sufficient and above the "
               f"{reserve_pct:.0f}% reserve. Below the {target:.0f}% plan target, but no grid "
               "power is needed.")
    elif grid_charge_kwh > 0.05:
        status = "behind"
        msg = (f"Behind the {target:.0f}% target — EMS tops up {grid_charge_kwh:.1f} kWh from "
               "the grid in the cheapest window before the deadline.")
    elif imp and imp > 0.05:
        status = "behind"
        msg = (f"Short of the {target:.0f}% target with no grid top-up planned — about "
               f"{imp:.1f} kWh will come from the grid.")
    else:
        status = "behind"
        msg = (f"Short of the {target:.0f}% target — the battery may dip toward its "
               f"{reserve_pct:.0f}% reserve before morning.")
    return {"status": status, "actual_soc_pct": round(current_soc, 1),
            "target_soc_pct": round(target, 1), "deficit_kwh": round(need.deficit_kwh, 1),
            "message": msg}


def recent_review(recent: list[dict], fc_slots) -> dict | None:
    """'Did the last few hours go as expected?' — actual solar produced vs the FORECAST for the
    same slots (was the sun as predicted?) and what the battery actually did (in/out). Honest,
    no hype. None when there's no recent history yet."""
    if not recent:
        return None
    dh = 0.25 / 1000.0  # 15-min slot, W → kWh
    solar_actual = sum(s["solar_w"] for s in recent) * dh
    # Match the forecast to the actuals on the 15-min epoch bucket, NOT the ISO string — the two
    # sources can carry different tz reps/precision for the same instant. timestamp() is
    # tz-agnostic, so flooring to 900 s lines them up regardless.
    def _bucket(dt: datetime) -> int:
        return int(dt.timestamp()) // 900
    fc_by = {_bucket(f.start): f.p50_w for f in fc_slots}
    fc_vals = [fc_by[k] for s in recent
               if (k := _bucket(datetime.fromisoformat(s["start"]))) in fc_by]
    solar_fc = sum(fc_vals) * dh if fc_vals else None
    charged = sum(max(0.0, -s["battery_w"]) for s in recent) * dh
    discharged = sum(max(0.0, s["battery_w"]) for s in recent) * dh
    pct = round(solar_actual / solar_fc * 100) if solar_fc and solar_fc > 0.05 else None
    head = f"Last {RECENT_HOURS}h: {solar_actual:.1f} kWh solar"
    if pct is not None:
        head += f" ({pct}% of the {solar_fc:.1f} kWh forecast)"
    parts = [head]
    if charged > 0.05 or discharged > 0.05:
        parts.append(f"battery +{charged:.1f}/−{discharged:.1f} kWh")
    return {
        "hours": RECENT_HOURS,
        "matched_solar": matched_solar(recent, fc_by),
        "solar_actual_kwh": round(solar_actual, 1),
        "solar_forecast_kwh": round(solar_fc, 1) if solar_fc is not None else None,
        "solar_pct_of_forecast": pct,
        "battery_charged_kwh": round(charged, 1),
        "battery_discharged_kwh": round(discharged, 1),
        "message": "; ".join(parts) + ".",
    }


def chart_totals(fp, slots, site_tz):
    # Integrate only the minutes still available in an in-progress night slot.
    if slots and "nightly" in fp:
        first = fp["projected"][0].start.astimezone(UTC)
        fraction = (fp["now"] - first) / timedelta(minutes=15)
        if 0 < fraction < 1 and first.astimezone(site_tz).hour not in range(7, 23):
            scaled = dict(slots[0])
            for key in ("grid_w", "battery_w", "load_w", "solar_w"):
                scaled[key] *= 1 - fraction
            return uslot_totals([scaled, *slots[1:]])
    return uslot_totals(slots)


def chart_verdict(fp, totals, grid_charge_kwh, reserve_pct):
    verdict = on_track(fp["current_soc"], fp["need"], totals, grid_charge_kwh, reserve_pct)
    if night := fp.get("nightly"):
        # A daytime peak cannot prove that the battery will be full at the deadline.
        verdict["status"] = {"planned": "ahead", "limited": "behind"}.get(
            night["state"], "unknown"
        )
        verdict["message"] = nightly_message(night)
    return verdict
