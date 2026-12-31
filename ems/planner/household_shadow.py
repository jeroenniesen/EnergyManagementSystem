"""Phase 31. Advisory plan for one car plus the home battery, up to seven days. Read-only.

Every call replans from the current forecast snapshot through the existing joint planner
(`ems.joint_shadow._auto_plan` -> `ems.planner.joint.coordinate`). Observed values are only
scored afterwards by `ems.joint_shadow.compare`, in a separate `hindsight` block, and never
select, change or explain the forecast plan. No device I/O, settings, wall clock or randomness.
Bounded by `Session` (<= WEEK_QUARTERS) and the planner's own transition/state limits.
"""

import hashlib
import json
from dataclasses import replace
from typing import Any, cast
from zoneinfo import ZoneInfo

from ems.joint_shadow import (
    Quarter,
    Session,
    _auto_plan,
    _intent,
    _profile_issues,
    _score,
    compare,
    interruptions,
)
from ems.planner.car_journey import journey
from ems.planner.joint import STEP, UNIT, Demand, _utc

SCHEMA = 1


def evaluate_reserved(
    inputs: dict, *, solar_floor_pct: int = 60, stress: dict | None = None
) -> dict:
    """Aggregate shadow pass when verified per-phase flex profiles are unavailable.

    Preserve the binding home reservation, limits and tariffs from car_advice. Compare
    two preferences and an immediate start, never grant control privileges or invent
    phase mappings. A lower solar forecast must meet the same departure goal.
    """
    if type(solar_floor_pct) is not int or not 0 <= solar_floor_pct <= 100:
        raise ValueError("Invalid solar floor")
    if not 0 < len(inputs["quarters"]) <= 7 * 96 + 5:
        raise ValueError("Expected up to one week")
    low = []
    for q in (stress or inputs)["quarters"]:
        pv = q.get("p10_w")
        if pv is None:
            pv = q["solar_w"] * solar_floor_pct / 100
        pv = max(0, min(pv, q["solar_w"]))
        # A deficit could activate home discharge, so do not allocate it twice.
        low.append(
            q
            | {
                "solar_w": pv,
                "blocked": q.get("blocked", False) or pv < q["house_w"] <= q["solar_w"],
            }
        )
    result = {}
    modes: tuple[tuple[str, dict[str, Any]], ...] = (
        ("economic", {}),
        ("solar_first", {"solar_first": True}),
        ("immediate", {"immediate": True}),
    )
    stress_inputs: dict[str, Any] = inputs | {"quarters": low}
    for mode, flags in modes:
        base = journey(**inputs, **flags, include_export=True)
        low_plan = journey(**stress_inputs, **flags, include_export=True)
        result[mode] = base | {
            "low_pv_status": low_plan["status"],
            "low_pv_cost": low_plan["cost_eur"],
            "low_latest": low_plan["latest_start"],
            "low_grid": low_plan["grid_kwh"],
        }
    return result


SITE_TZ = ZoneInfo("Europe/Amsterdam")
MODES = ("solar_first", "economic")
KEEP = "keep_existing_plans"
CAR_REASON = {"solar": "car_solar", "mixed": "car_solar_and_grid", "grid": "car_grid"}
METRICS = (
    "status",
    "car_missing_wh",
    "home_missing_wh",
    "net_eur",
    "import_wh",
    "export_wh",
    "solar_used_wh",
    "departure_wh",
    "home_wh",
)


def _digest(value) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _inputs(s: Session, floor: int) -> dict:
    """Fingerprints of planning inputs only. Observations, meters and old advice are excluded."""
    d = s.model_dump(mode="json")
    hardware = ("connection", "verified_single_phase", "verified_switch_pause", "layout")
    return {
        "clock": _digest(d["now"]),
        "forecast": _digest([q["forecast"] for q in d["quarters"]]),
        "goals": _digest([d[k] for k in ("car", "battery", "reserve_wh", "discharge_efficiency")]),
        "hardware": _digest([d[k] for k in hardware]),
        "settings": _digest([d["economic"], floor, SCHEMA]),
    }


def _snapshot(s: Session, pct: int = 100) -> Session:
    """The session as known before the horizon: observed := forecast (PV scaled), no meters."""
    rows = []
    for r in s.quarters:
        f = replace(r.forecast, solar=cast(Any, tuple(w * pct // 100 for w in r.forecast.solar)))
        rows.append(Quarter(forecast=f, observed=f, advice_car_w=0, advice_home_w=0))
    return s.model_copy(update={"quarters": tuple(rows)})


def _fallback(status: str, reason: str, **extra) -> dict:
    """Honest no-advice result. The existing car advice and home battery plan stay in charge."""
    return {"status": status, "fallback": {"action": KEEP, "reason": reason, **extra}}


def _candidate(snap: Session, low: Session, economic: bool):
    profile, result = _auto_plan(
        snap.model_copy(update={"economic": economic}), [r.forecast for r in snap.quarters]
    )
    out = {"forecast_status": result.status}
    if result.status == "conflict":
        out["options"] = {
            label: {"car_missing_wh": o.car_missing_wh, "home_missing_wh": o.battery_missing_wh}
            for label, o in (("car_first", result.car_first), ("home_first", result.battery_first))
        }
    if result.status != "feasible":  # "conditional" relies on unobserved relief: never assumed
        return out, None
    deadlines = [_utc(d.deadline) for d in (cast(Demand, snap.car), snap.battery)]
    if (
        min(deadlines) < _utc(snap.quarters[0].forecast.start)
        or max(deadlines) > _utc(snap.quarters[-1].forecast.start) + STEP
    ):
        return {"forecast_status": "incomplete"}, None
    requests = [(x.car_w, x.battery_w) for x in result.plan.steps]
    # Replay the frozen steps on the forecast itself and on a lower-PV forecast.
    blind = profile.model_copy(update={"layout": None})
    expected = _score(blind, requests)
    stressed = _score(blind.model_copy(update={"quarters": low.quarters}), requests)
    out |= {
        **interruptions(profile, result.plan.steps),
        "phases": profile.connection.active_phases,
        "latest_start": result.latest_start.isoformat(),
        "expected": {k: expected.get(k) for k in METRICS},
        "low_pv": {k: stressed.get(k) for k in METRICS},
    }
    return out, (profile, result, stressed)


def _rank(mode: str, cand: dict, preferred: str):
    """Robust at low PV first, then the home goal, then the car, then the user's mode."""
    low = cand["low_pv"]

    def gap(key):
        return 10**12 if low[key] is None else low[key]

    return low["status"] != "met", gap("home_missing_wh"), gap("car_missing_wh"), mode != preferred


def _why(chosen: str, accepted: list[str], cands: dict) -> str:
    others = [m for m in accepted if m != chosen]
    if not others:
        return "only_verified_option"
    a, b = cands[chosen]["low_pv"], cands[others[0]]["low_pv"]
    if (a["status"] == "met") != (b["status"] == "met"):
        return "robust_at_low_pv"
    for key in ("home_missing_wh", "car_missing_wh"):
        if a[key] != b[key]:
            return f"less_{key.removesuffix('_wh')}_at_low_pv"
    return "preferred_mode"


def _tradeoff(cands: dict) -> dict | None:
    """Only comparable when both plans deliver the identical energy goals."""
    s, e = (cands[m].get("expected") for m in MODES)
    if not (s and e and s["status"] == e["status"] == "met"):
        return None
    if any(s[k] != e[k] for k in ("departure_wh", "home_wh")):
        return None  # Discrete charge levels may overshoot a target by different amounts.
    known = None not in (s["net_eur"], e["net_eur"])
    return {
        "solar_first_extra_eur": round(s["net_eur"] - e["net_eur"], 6) if known else None,
        "solar_first_import_change_wh": s["import_wh"] - e["import_wh"],
        "solar_first_solar_gain_wh": s["solar_used_wh"] - e["solar_used_wh"],
    }


def _timeline(s: Session, profile: Session, result, stressed: dict, zone: ZoneInfo) -> list[dict]:
    """Merge equal consecutive quarters. Levels stop once delivery depends on uncertain PV."""
    forecast = [r.forecast for r in profile.quarters]
    first_day = forecast[0].start.astimezone(zone).date()
    car = cast(Demand, profile.car)  # a trial always has a car
    phases = {sum(p): sum(w > 0 for w in p) for p in car.levels}
    risky = {a["at"] for a in stressed.get("alerts", ())}
    c, b = cast(Demand, s.car).stored_wh * UNIT, s.battery.stored_wh * UNIT
    reliable = True
    blocks: list[dict] = []
    keys: list = []
    intents = _intent(result, forecast)
    for q, step, intent in zip(forecast, result.plan.steps, intents, strict=True):
        start = _utc(q.start)
        charge, supply = max(0, step.battery_w), max(0, -step.battery_w)
        c += step.car_w * car.efficiency_permille
        b += charge * s.battery.efficiency_permille
        b -= (supply * 1_000_000 + s.discharge_efficiency - 1) // s.discharge_efficiency
        reasons = [CAR_REASON[intent["strategy"]]] if step.car_w else []
        if charge:
            solar = min(max(0, sum(q.solar) - sum(q.house)), charge)
            reasons.append("home_solar" if solar == charge else "home_grid")
        if supply:
            reasons.append("home_supplies_house")
        if q.buy is None and sum(step.grid) > 0:
            reasons.append("unknown_tariff")
        if intent["at"] in risky:
            reasons.append("low_pv_risk")
            reliable = False
        local_day = start.astimezone(zone).date()
        key = (step.car_w, step.battery_w, tuple(reasons or ["wait"]), local_day)
        if not keys or keys[-1] != key:
            keys.append(key)
            blocks.append(
                {
                    "from": start.isoformat(),
                    "day": (local_day - first_day).days,
                    "date": local_day.isoformat(),
                    "car_phases": phases.get(step.car_w),
                    "car": intent["strategy"],
                    "car_w": step.car_w,
                    "battery": "charge" if charge else "supply_house" if supply else "idle",
                    "battery_w": step.battery_w,
                    "car_solar_wh": 0.0,
                    "car_grid_wh": 0.0,
                    "reasons": list(key[2]),
                }
            )
        block = blocks[-1]
        block["to"] = (start + STEP).isoformat()
        block["car_solar_wh"] += intent["car_solar_wh"]
        block["car_grid_wh"] += intent["car_grid_wh"]
        block["car_wh"] = c // UNIT if reliable else None
        block["home_wh"] = b // UNIT if reliable else None
    return blocks


def _risks(s: Session, cand: dict) -> list[str]:
    risks = []
    if any(r.forecast.buy is None for r in s.quarters):
        risks.append("unknown_tariff")
    if cand["low_pv"]["status"] != "met":
        risks.append("low_pv_shortfall")
    if cand["latest_start"] == _utc(s.quarters[0].forecast.start).isoformat():
        risks.append("no_slack")
    if s.layout and any(n.limits for n in s.layout.nodes):
        risks.append("layout_limits_unchecked")  # branch loads are not forecast
    return risks


def _advise(s: Session, floor: int, zone: ZoneInfo) -> dict:
    if s.car is None or s.connection is None:
        # House-only: the home battery plan stays fully independent.
        return _fallback("independent", "no_car" if s.car is None else "no_charger")
    for demand in (s.car, s.battery):
        if len(set(map(sum, demand.levels))) != len(demand.levels):
            return _fallback("invalid", "ambiguous_phase_profile")
    snap = _snapshot(s)
    if s.layout and (issues := sorted(set(_profile_issues(snap)))):
        return _fallback("invalid_layout", "layout_mismatch", issues=issues)
    low = _snapshot(s, floor)
    cands, plans = {}, {}
    for mode in MODES:
        cands[mode], plans[mode] = _candidate(snap, low, mode == "economic")
    preferred = "economic" if s.economic else "solar_first"
    accepted = [m for m in MODES if plans[m] and cands[m]["expected"]["status"] == "met"]
    if not accepted:
        status = cands[preferred]["forecast_status"]
        status = "unverified" if status == "feasible" else status
        if status == "independent":
            reason = "car_goal_met" if s.car.stored_wh >= s.car.target_wh else "charger_not_ready"
            return _fallback(status, reason)
        extra = {}
        if "options" in cands[preferred]:
            extra = {"options": cands[preferred]["options"], "suggested": "home_first"}
        return _fallback(status, status, **extra) | {"candidates": cands}
    chosen = min(accepted, key=lambda m: _rank(m, cands[m], preferred))
    profile, result, stressed = plans[chosen]
    cand = cands[chosen]
    return {
        "status": "advice",
        "recommendation": {
            "mode": chosen,
            "preferred": preferred,
            "why": _why(chosen, accepted, cands),
            "phases": cand["phases"],
            "pauses": cand["pauses"],
            "phase_changes": cand["phase_changes"],
            "latest_start": cand["latest_start"],
            "cost_eur": cand["expected"]["net_eur"],
            "cost_known": cand["expected"]["net_eur"] is not None,
        },
        "candidates": cands,
        "comparison": _tradeoff(cands),
        "timeline": _timeline(s, profile, result, stressed, zone),
        "risks": _risks(s, cand),
    }


def _mode(report: dict):
    rec = report.get("recommendation")
    return rec.get("mode") if isinstance(rec, dict) else None


def _change(previous, out: dict) -> dict:
    """Explain what moved since the previous advice. The previous plan is never reused."""
    if previous is None:
        return {"since": None, "reasons": ["first_plan"]}
    old = previous.get("inputs") if isinstance(previous, dict) else None
    if not isinstance(old, dict):
        return {"since": None, "reasons": ["previous_unreadable"]}
    reasons = [f"{k}_changed" for k, v in out["inputs"].items() if old.get(k) != v]
    if previous.get("status") != out["status"]:
        reasons.append("status_changed")
    if _mode(previous) != _mode(out):
        reasons.append("recommendation_changed")
    elif previous.get("plan_digest") != out["plan_digest"]:
        reasons.append("actions_changed")
    since = previous.get("version")
    since = since if isinstance(since, str) else None
    return {"since": since, "reasons": reasons or ["unchanged"]}


def _hindsight(s: Session) -> dict:
    """Observed evaluation only. Reported next to the advice, never fed back into it."""
    try:
        r = compare(s)
    except ValueError:
        return {"status": "invalid_trace"}
    errors = r.get("forecast_errors", [])

    def worst(key):
        return max((abs(e[key]) for e in errors), default=None)

    return {
        "status": r["status"],
        "balance": r.get("balance"),
        "existing": r.get("existing", {}).get("status"),
        "joint": r.get("joint", {}).get("status"),
        "net_difference_eur": r.get("net_difference_eur"),
        "max_house_error_w": worst("house_error_w"),
        "max_solar_error_w": worst("solar_error_w"),
    }


def evaluate(
    session: Session,
    *,
    previous: dict | None = None,
    solar_floor_pct: int = 60,
    zone: ZoneInfo = SITE_TZ,
) -> dict:
    """JSON-ready advisory comparison of economic versus solar-first. Never a command."""
    if type(solar_floor_pct) is not int or not 0 <= solar_floor_pct <= 100:
        raise ValueError("solar_floor_pct must be a whole percentage")
    inputs = _inputs(session, solar_floor_pct)
    inputs["settings"] = _digest([inputs["settings"], str(zone)])
    first = _utc(session.quarters[0].forecast.start)
    out = {
        "schema": SCHEMA,
        "version": _digest(inputs),
        "inputs": inputs,
        "horizon": {
            "from": first.isoformat(),
            "to": (first + len(session.quarters) * STEP).isoformat(),
            "quarters": len(session.quarters),
        },
        "status": None,
        "recommendation": None,
        "candidates": {},
        "comparison": None,
        "timeline": [],
        "risks": [],
        "fallback": None,
    }
    try:
        out |= _advise(session, solar_floor_pct, zone)
    except ValueError:
        out |= _fallback("invalid", "invalid_input")
    out["plan_digest"] = _digest(out["timeline"]) if out["timeline"] else None
    out["change"] = _change(previous, out)
    # Replay the actual recommendation even if the stress test changed the mode.
    replay = session
    if out["recommendation"]:
        replay = session.model_copy(update={"economic": _mode(out) == "economic"})
    out["hindsight"] = None if out["status"] == "independent" else _hindsight(replay)
    return out
