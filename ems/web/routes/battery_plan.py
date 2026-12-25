"""GET /api/battery-plan — the plan for the homeowner: the answer first, then the graph.

Read-only. Everything it needs from the running app comes in through `BatteryPlanDeps`; the boxes
and the settings are the live objects, not copies.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter

from ems.analysis import _matched_slots
from ems.confidence import plan_confidence
from ems.enough_until import enough_until
from ems.intelligence import estimate_evening_peak_coverage, unavailable_peak_coverage
from ems.planner.reason import PRICE_FALLBACK_SAFETY_MESSAGE, empty_decision_reason
from ems.price_quality import PriceHorizonStatus
from ems.sources.forecast import SolarForecastSource
from ems.storage.history import HistoryStore
from ems.web.charge_goal import charge_goal
from ems.web.context import history_row_cap
from ems.web.models import BatteryPlanResponse
from ems.web.plan_view import (
    action_blocks,
    action_from_intent,
    chart_totals,
    chart_verdict,
    next_headline,
    planned_charge_windows,
    slot_end_iso,
    uslot,
)

_log = logging.getLogger("ems.web.battery_plan")


@dataclass(frozen=True)
class BatteryPlanDeps:
    now_utc: Callable[[], datetime]
    warm_live: Callable[[datetime], Awaitable[None]]
    floor_soc: Callable[[], float]
    data_quality: Callable[[datetime], str]
    solar_forecast_skill: Callable[[datetime], Awaitable[dict | None]]
    freshness_ok: Callable[[datetime], Any]
    battery_reachable: Callable[[datetime], Any]
    chart_projection: Callable[[], Awaitable[dict | None]]
    must_charge_box: dict[str, Any]
    battery_model: Callable[[], Any]
    must_charge_watch_only: Callable[[], bool]
    goal_graph: Callable[[datetime], dict]
    effective_intent: Callable[[datetime], tuple]
    settings: dict[str, Any]
    active_strategy: Callable[[datetime], str]
    recent_actuals: Callable[[datetime], Awaitable[list[dict]]]
    decision_reason: Callable[[datetime], dict]
    goal_model: Callable[[Any], Any]
    provenance: Callable[[str], dict]
    solar_forecast: SolarForecastSource | None
    load_profile_box: dict[str, Any]
    store: HistoryStore | None
    sample_cadence_seconds: Callable[[], float]
    site_tz: ZoneInfo
    price_horizon_status: Callable[[], PriceHorizonStatus | None]


async def _evening_peak_coverage(
    d: BatteryPlanDeps, fp: dict, planned_grid_topup_kwh: float,
) -> dict:
    """B-63 / #88: calibrated-band probability that the battery covers tonight's evening peak.

    Reuses the load profile already learned inside `_forward_projection` (via
    `d.load_profile_box`) and the same 14-day canonical solar matches as forecast skill.
    Fail-soft: any gather error returns an unavailable contract rather than breaking
    `/api/battery-plan`. Never writes to the battery.
    """
    try:
        if d.solar_forecast is None:
            return unavailable_peak_coverage(reason="No solar forecast is available.")
        profile = d.load_profile_box.get("profile")
        if profile is None:
            return unavailable_peak_coverage(
                reason="Household load profile is not ready yet.",
            )
        now = fp["now"]
        solar_matched: list[tuple[float, float, float, float]] = []
        load_pairs: list[tuple[float, float]] = []
        if d.store is not None:
            start = now - timedelta(days=14)
            limit = history_row_cap(
                (now - start).total_seconds(), d.sample_cadence_seconds(),
            )
            raw = await d.store.raw_between(
                start.isoformat(), now.isoformat(), limit=limit,
            )
            forecasts = await d.store.ledger_canonical_between(
                "solar", start.isoformat(), now.isoformat(),
            )
            solar_matched = _matched_slots(forecasts, raw)
            # In-sample relative errors vs the learned profile — enough to widen load bands
            # from observed hour-of-day scatter until a dedicated held-out path is wired here.
            for row in raw:
                ts = row.get("ts")
                if not isinstance(ts, str):
                    continue
                try:
                    dt = datetime.fromisoformat(ts)
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=UTC)
                    if dt >= now:
                        continue
                    grid = float(row.get("grid_power_w", 0.0))
                    solar = float(row.get("solar_power_w", 0.0))
                    battery = float(row.get("battery_power_w", 0.0))
                    ev = float(row.get("ev_power_w", 0.0))
                    house = grid + solar + battery
                    actual = house - (ev if ev > 200.0 else 0.0)
                    if actual < 0.0:
                        continue
                    predicted = float(profile.expected_w(dt))
                    load_pairs.append((actual, predicted))
                except (TypeError, ValueError):
                    continue
        # Only count planned top-up that lands before tonight's first evening-peak hour.
        charge_before = 0.0
        deadline = fp.get("deadline")
        if deadline is not None and planned_grid_topup_kwh > 0:
            local_deadline = deadline.astimezone(d.site_tz)
            if local_deadline.hour <= 17:
                charge_before = float(planned_grid_topup_kwh)
        coverage = estimate_evening_peak_coverage(
            list(d.solar_forecast.slots()),
            profile,
            now=now,
            tz=d.site_tz,
            current_soc_pct=float(fp["current_soc"]),
            reserve_soc_pct=d.floor_soc(),
            usable_kwh=float(d.settings["battery.usable_kwh"]),
            round_trip_efficiency=float(
                d.settings.get("planner.round_trip_efficiency", 0.90),
            ),
            planned_charge_kwh_before_peak=charge_before,
            solar_matched=solar_matched,
            load_actual_predicted=load_pairs,
        )
        return coverage.to_dict()
    except Exception:
        _log.warning("B-63: evening peak coverage failed (non-fatal)", exc_info=True)
        return unavailable_peak_coverage(
            reason="Peak coverage could not be estimated from current evidence.",
        )


async def battery_plan(d: BatteryPlanDeps) -> dict:
    """Homeowner-facing battery confidence contract: the answer first, then graph proof.

    This deliberately reuses the same projection/story helpers as /api/energy-forecast and
    /api/energy-story so the plan sentence, graph and diagnostics cannot drift apart.
    """
    now = d.now_utc()
    await d.warm_live(now)
    reserve_pct = d.floor_soc()
    quality = d.data_quality(now)
    # Plan confidence (B-68): pure synthesis over signals already gathered elsewhere — the
    # data-quality badge above, per-signal freshness, battery reachability (all no-extra-cost
    # reuses of cached reads), plus the 14-day solar forecast skill (the one extra d.store read
    # this endpoint takes on, shared with /api/accuracy via d.solar_forecast_skill).
    confidence = plan_confidence(
        data_quality=quality,
        forecast_skill=await d.solar_forecast_skill(now),
        freshness_ok=d.freshness_ok(now),
        battery_reachable=d.battery_reachable(now),
    )
    fp = await d.chart_projection()
    if fp is None:
        # Even without a forecast the saved deadline is still meaningful.
        pending = charge_goal(
            d.must_charge_box.get("rec"), {"now": d.now_utc()}, d.battery_model(),
            watch_only=d.must_charge_watch_only(), paused=True, warning=None,
        )
        empty_graph = {
            **({"charge_goal": pending} if pending else {}),
            **d.goal_graph(now),
            "forecast_soc": [], "actual_soc": [], "reserve_line": [],
            "target_line": [], "planned_actions": [], "price_windows": [], "solar": [],
        }
        intent, plan_reason, override_active, _tgt, _pw, _val, _car = (
            await asyncio.to_thread(d.effective_intent, now)
        )
        if override_active and intent is not None:
            export = bool(d.settings.get("control.allow_export_discharge"))
            ov_action = action_from_intent(intent, 0.0, allow_export_discharge=export)
            ov_reason = plan_reason or "manual override active"
            return {
                "status": "ok",
                "summary": ov_reason,
                "current_action": ov_action,
                "current_reason": ov_reason,
                "window_start": now.isoformat(),
                "window_end": (now + timedelta(hours=24)).isoformat(),
                "current_soc_pct": None,
                "reserve_soc_pct": reserve_pct,
                "target_soc_pct": None,
                "target_deadline": None,
                "deviation": {"status": "missing", "message": "No forecast to compare yet."},
                "warnings": ["No plan is available yet — following manual override."],
                "graph": empty_graph,
                "confidence": confidence,
                "provenance": d.provenance(d.active_strategy(now)),
                "reason": empty_decision_reason(
                    summary=ov_reason, failsafe=False, action="proceed",
                ).to_dict(),
                "evening_peak_coverage": unavailable_peak_coverage(
                    reason="No current plan or forecast is available.",
                ),
            }
        if quality == "price_fallback":
            return {
                "status": "paused_safely",
                "summary": PRICE_FALLBACK_SAFETY_MESSAGE,
                "current_action": "paused",
                "current_reason": PRICE_FALLBACK_SAFETY_MESSAGE,
                "window_start": now.isoformat(),
                "window_end": (now + timedelta(hours=24)).isoformat(),
                "current_soc_pct": None,
                "reserve_soc_pct": reserve_pct,
                "target_soc_pct": None,
                "target_deadline": None,
                "deviation": {
                    "status": "missing",
                    "message": PRICE_FALLBACK_SAFETY_MESSAGE,
                },
                "warnings": [PRICE_FALLBACK_SAFETY_MESSAGE],
                "graph": empty_graph,
                "confidence": confidence,
                "provenance": d.provenance(d.active_strategy(now)),
                "reason": empty_decision_reason(
                    summary=PRICE_FALLBACK_SAFETY_MESSAGE,
                    validator_code="no_live_prices",
                    failsafe=True,
                    safety_message=PRICE_FALLBACK_SAFETY_MESSAGE,
                ).to_dict(),
                "evening_peak_coverage": unavailable_peak_coverage(
                    reason=PRICE_FALLBACK_SAFETY_MESSAGE,
                ),
            }
        horizon = d.price_horizon_status()
        incomplete = horizon if horizon is not None and not horizon.ok else None
        empty_summary = (
            f"Incomplete prices: {incomplete.reason}" if incomplete
            else "No current plan or forecast is available."
        )
        return {
            "status": "paused_safely",
            "summary": "Plan paused safely — no battery plan is available yet.",
            "current_action": "paused",
            "current_reason": empty_summary,
            "window_start": now.isoformat(),
            "window_end": (now + timedelta(hours=24)).isoformat(),
            "current_soc_pct": None,
            "reserve_soc_pct": reserve_pct,
            "target_soc_pct": None,
            "target_deadline": None,
            "deviation": {"status": "missing", "message": "No forecast to compare yet."},
            "warnings": ["No plan is available yet."],
            "graph": empty_graph,
            "confidence": confidence,
            # No plan exists yet, so there is no plan.strategy to read back — resolve it fresh
            # (idempotent: see _resolve_strategy/apply_hysteresis) just for the provenance line.
            "provenance": d.provenance(d.active_strategy(now)),
            # B-74 / #84: structured reason always present (empty/paused shape).
            "reason": empty_decision_reason(
                summary=empty_summary,
                validator_code="incomplete_prices" if incomplete else None,
                failsafe=True if incomplete else quality == "unsafe",
                safety_message=empty_summary if incomplete else None,
            ).to_dict(),
            # B-63 / #88: stable empty peak-coverage contract when there is no plan yet.
            "evening_peak_coverage": unavailable_peak_coverage(
                reason="No current plan or forecast is available.",
            ),
        }

    projected, price_by, need, deadline = (
        fp["projected"], fp["price_by"], fp["need"], fp["deadline"]
    )
    _intent, reason, _override_active, _target_soc, _power_w, validation, _car_action = (
        await asyncio.to_thread(d.effective_intent, fp["now"])
    )
    # Export ON → planned discharge_for_load slots are full-speed (max-power DISCHARGE).
    # Active car cover is bounded house-load DISCHARGE — keep Nu as zelfconsumptie/`discharge`.
    car_cover = _car_action is not None and _car_action.action == "discharge"
    export = bool(d.settings.get("control.allow_export_discharge"))
    slots = [
        uslot(p.start, p.soc_pct, p.grid_w, p.solar_w, p.battery_w, p.load_w,
               price_by.get(p.start),
               action_from_intent(
                   p.intent, p.battery_w, allow_export_discharge=export,
               ))
        for p in projected
    ]
    totals = chart_totals(fp, slots, d.site_tz)
    recent = await d.recent_actuals(fp["now"])
    grid_charge_kwh = totals["grid_charge_kwh"]

    # "Are we on track?" is derived from the ACTUAL plan (same engine as the story line), NOT a
    # compare of two actual SoC samples — so it measures the plan against target/reserve and
    # cannot false-alarm or sit dead. current_action mirrors the first planned slot so the chip
    # and the graph's action strip speak one vocabulary.
    verdict = chart_verdict(fp, totals, grid_charge_kwh, reserve_pct)
    deviation = {
        "status": "ok" if verdict["status"] in ("ahead", "on_track") else "behind_forecast",
        "message": verdict["message"],
        "actual_soc_pct": verdict["actual_soc_pct"],
        "target_soc_pct": verdict["target_soc_pct"],
    }
    current_action = slots[0]["action"] if slots else "paused"
    # Car cover is bounded house-load DISCHARGE — Nu/graph strip must not say full-speed.
    if car_cover and slots and slots[0]["action"] == "full_speed_discharge":
        slots[0] = {**slots[0], "action": "discharge"}
        current_action = "discharge"

    warnings: list[str] = []
    if quality == "unsafe":
        status = "data_stale"
        summary = "Data stale — EMS is paused safely until critical inputs are fresh again."
        current_action = "paused"
        current_reason = reason or "Critical sensor, price or forecast data is stale."
        warnings.append(current_reason)
        deviation = {"status": "missing",
                     "message": "Plan confidence is unavailable until fresh data returns."}
    elif validation is not None and not validation.ok:
        status = "paused_safely"
        finding = (validation.findings[0].message if validation.findings
                   else "Plan validation failed.")
        summary = f"Paused safely — {finding}"
        current_action = "paused"
        current_reason = finding
        warnings.append(finding)
        deviation = {"status": "missing", "message": finding}
    elif quality == "price_fallback":
        status = "paused_safely"
        summary = PRICE_FALLBACK_SAFETY_MESSAGE
        current_action = "paused"
        current_reason = PRICE_FALLBACK_SAFETY_MESSAGE
        warnings.append(PRICE_FALLBACK_SAFETY_MESSAGE)
        deviation = {
            "status": "missing",
            "message": PRICE_FALLBACK_SAFETY_MESSAGE,
        }
    elif night := fp.get("nightly"):
        summary = verdict["message"]
        current_reason = reason or summary
        status = {"planned": "on_track", "limited": "behind_target"}.get(night["state"], "ok")
        if verdict["status"] == "unknown":
            deviation["status"] = "missing"
        if night["state"] != "planned":
            warnings.append(summary)
    elif verdict["status"] == "behind" and grid_charge_kwh > 0.05:
        status = "needs_topup"
        summary = f"Needs top-up — {verdict['message']}"
        current_reason = reason or "Grid top-up is planned to reach the battery target."
    elif verdict["status"] == "behind":
        status = "behind_target"
        summary = f"Behind target — {verdict['message']}"
        current_reason = reason or "The battery is short of the plan target."
        warnings.append(verdict["message"])
    else:
        status = "on_track"
        summary = next_headline(totals, need, grid_charge_kwh)
        current_reason = reason or "Battery is following the current plan."

    # Factual gate outcomes from the same decide-path preview the control loop uses (#84).
    # Canonical assembler — identical object as diagnostics / export / replay / audit.
    structured = d.decision_reason(fp["now"])

    # window_start must cover the recent ACTUAL history too, not just the forecast — otherwise
    # the actual-SoC line falls entirely left of the plotted domain (finding #2). recent is
    # oldest→now, slots is now→+24h, so the earliest sample is recent[0] when present.
    start = (recent[0]["start"] if recent else
             (slots[0]["start"] if slots else fp["now"].isoformat()))
    end = slot_end_iso(slots[-1]) if slots else (fp["now"] + timedelta(hours=24)).isoformat()
    # Prefer the plan header target when present so battery-plan /api/plan stay consistent.
    plan_tgt = fp.get("plan_target_soc")
    target = round(plan_tgt if plan_tgt is not None else need.target_soc_pct, 1)
    reserve = round(reserve_pct, 1)
    peak_coverage = await _evening_peak_coverage(d, fp, grid_charge_kwh)
    goal = charge_goal(
        d.must_charge_box.get("rec"), fp, d.goal_model(d.must_charge_box.get("rate_w")),
        watch_only=d.must_charge_watch_only(),
        paused=_override_active or status in ("paused_safely", "data_stale"),
        warning=d.must_charge_box.get("warning"),
    )
    return {
        "status": status,
        "summary": summary,
        "current_action": current_action,
        "current_reason": current_reason,
        "window_start": start,
        "window_end": end,
        "current_soc_pct": round(fp["current_soc"], 1),
        "reserve_soc_pct": reserve,
        "target_soc_pct": target,
        "target_deadline": deadline.isoformat() if deadline is not None else None,
        "planned_grid_topup_kwh": round(grid_charge_kwh, 1),
        "deviation": deviation,
        "warnings": warnings,
        "graph": {
            **({"charge_goal": goal} if goal else {}),
            **({"nightly": fp["nightly"]} if "nightly" in fp else {}),
            **d.goal_graph(now),
            "forecast_soc": [{"ts": s["start"], "soc_pct": s["soc_pct"]} for s in slots],
            "actual_soc": [{"ts": s["start"], "soc_pct": s.get("soc_pct")} for s in recent
                           if s.get("soc_pct") is not None],
            "reserve_line": [{"ts": start, "soc_pct": reserve},
                             {"ts": end, "soc_pct": reserve}],
            "target_line": [{"ts": start, "soc_pct": target}, {"ts": end, "soc_pct": target}],
            "planned_actions": action_blocks(slots),
            "price_windows": planned_charge_windows(slots),
            "solar": [{"ts": s["start"], "forecast_w": s["solar_w"],
                       "actual_w": None} for s in slots],
        },
        "confidence": confidence,
        "provenance": d.provenance(fp["strategy"]),
        "reason": structured,
        # B-63 / #88: calibrated-band probability that tonight's evening peak is covered.
        "evening_peak_coverage": peak_coverage,
        # Dashboard redesign phase 2: the ring's "genoeg tot" marker (additive, display only).
        "enough_until": (
            enough_until(slots, fp["current_soc"], reserve, end)
            if status in ("on_track", "needs_topup", "behind_target") else None
        ),
    }


def build_router(d: BatteryPlanDeps) -> APIRouter:
    router = APIRouter()

    @router.get(
        "/api/battery-plan",
        response_model=BatteryPlanResponse,
        response_model_exclude_unset=True,
    )
    async def read_battery_plan() -> dict:
        """Homeowner-facing battery confidence contract: the answer first, then graph proof."""
        return await battery_plan(d)

    return router
