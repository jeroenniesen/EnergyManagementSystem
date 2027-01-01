"""Car / EV advisory routes (BACKLOG B-25 slice, extracted from create_app).

GET /api/cars · GET /api/car/plan · POST /api/car/soc, plus the `gather_car_plan` gathering helper
that `_run_detector_cycle` (B-75 `ev_plug_in_reminder`) in api.py also calls — so it is a
module-level function taking the ctx, not a closure, exactly like `_run_weekly_digest`.

AUTH: POST /api/car/soc is a write; it is gated centrally by `_AccessMiddleware` in api.py, whose
`_WRITE_API_PATHS` set includes "/api/car/soc" and "/api/ev/skip-today". Moving a handler here does
NOT change its path, so the middleware still guards it — keep the path in that set if renamed.
"""
from __future__ import annotations

import asyncio
import logging
import sqlite3
from datetime import UTC, date, datetime, timedelta

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from ems.car_advice import advice
from ems.cars import CARS
from ems.cars import brands as car_brands
from ems.cars import by_id as car_by_id
from ems.cars import to_dict as car_to_dict
from ems.charge_profile import installation
from ems.departure import after_departure, local_departure, preview_id
from ems.ev_limits import charging_limits
from ems.ev_planner import plan_car_charging
from ems.ev_schedule import DAYS, materialize_deadlines, parse_schedule
from ems.ev_session import detect_sessions, estimate_soc
from ems.feed_in import FeedIn
from ems.saldering import ENERGY_TAX_2027_EUR_PER_KWH as ETAX_2027
from ems.settings import effective_settings, ev_skip_date_active, validate_settings
from ems.web.authz import Tier, effective_rank
from ems.web.context import AppContext, history_row_cap


def request_trial_capture(request: Request, settings: dict) -> None:
    """Optional wake-up after a committed edit. A missed wake falls back to the normal loop."""
    try:
        state = request.app.state
        trial = getattr(state, "ev_comparison", None)
        if trial:
            trial.request_capture(settings, getattr(state, "charger", None))
    except Exception:
        logging.getLogger(__name__).warning("Car trial wake-up unavailable")


async def car_soc_estimate(
    ctx: AppContext, now: datetime, anchor_pct: float, anchor_ts: str
) -> dict | None:
    """Estimate the car SoC from a manual anchor + charging measured over the last 14 days of
    recorded samples (ems/ev_session.estimate_soc). Shared by GET /api/car/plan and the block
    POST /api/car/soc echoes back. `store` must not be None (both call sites guard it). Returns
    None only for a degenerate anchor/capacity (estimate_soc's own contract)."""
    start = now - timedelta(days=14)
    limit = history_row_cap((now - start).total_seconds(), ctx.sample_cadence_seconds())
    rows = await ctx.store.raw_between(start.isoformat(), now.isoformat(), limit=limit)
    return estimate_soc(
        rows,
        anchor_pct=anchor_pct,
        anchor_ts=anchor_ts,
        battery_net_kwh=float(ctx.settings_cache["ev.battery_kwh"]),
        now=now,
        charge_efficiency=float(ctx.settings_cache["ev.charge_efficiency"]),
    )


def _skip_today_payload(ctx: AppContext, now: datetime) -> dict:
    return {
        "active": ev_skip_date_active(ctx.settings_cache.get("ev.skip_date"), now, ctx.site_tz),
    }


class NextTrip(BaseModel):
    ready_by: datetime
    min_pct: int = Field(ge=0, le=100, strict=True)
    revision: int | None = Field(default=None, ge=0, strict=True)


def _trip_deadlines(
    weekly: list[dict], trip: NextTrip, ctx: AppContext,
) -> list[dict]:
    # The one-off replaces the regular departure on its local calendar day.
    # All other occurrences (including next week's) retain their weekly settings.
    ready = trip.ready_by.astimezone(ctx.site_tz)
    updated = [d for d in weekly if d["ready_by"].date() != ready.date()]
    updated.append({"ready_by": ready, "min_pct": trip.min_pct, "day": "once"})
    return sorted(updated, key=lambda d: d["ready_by"].astimezone(UTC))


def _optional_profile(ctx: AppContext, now: datetime) -> dict | None:
    read = getattr(ctx, "charge_profile", None)
    if read is None or not ctx.settings_cache.get("ev.tibber_smart_charging"):
        return None
    try:
        return read(now)
    except Exception:
        logging.getLogger(__name__).warning("EV profile unavailable, using configured values")
        return None


async def gather_car_plan(
    ctx: AppContext, now: datetime, trip: NextTrip | None = None,
    *, proposal: tuple[str, str | None] | None = None,
    trial_inputs: dict | None = None,
    preview=None,
    personal=False,
) -> dict:
    """The EV feature's main read (design 2026-07-12): when to plug in the car to meet the
    weekly minimum-charge schedule as cheaply as possible. Advisory only — never commands
    anything. Wires ems/ev_schedule + ems/ev_session + ems/ev_planner to settings, the manual
    SoC anchor, and the SAME price/forecast access as /api/advisor/ev-charge.

    Progressive states so the UI can prompt for what's missing: `enabled:false` (feature off),
    `needs_anchor` (no SoC set — "set your car's charge level"), `needs_schedule` (nothing
    enabled in the weekly schedule), else the full plan. `soc.stale` (>72 h) is carried in the
    soc block and does NOT stop planning — the plan is still shown with the staleness flag.

    Extracted from the GET /api/car/plan handler (`now` is the only thing that varies) so
    `_run_detector_cycle` (B-75 `ev_plug_in_reminder`) reuses the EXACT same gathering instead
    of duplicating it."""
    s = dict(ctx.settings_cache)
    if not s.get("ev.advice_enabled"):
        return {
            "enabled": False, "plan": None, "soc": None,
            "skip_today": _skip_today_payload(ctx, now),
            "next_trip_supported": ctx.store is not None,
        }

    car_meter_configured = bool(str(s.get("meters.car_ip") or "").strip())

    # Vacation mode (homeowner review gap 3): no plug-in or charging advice while away.
    from ems import vacation

    # An explicit departure (preview/save of the return day) is still planned.
    if trip is None and vacation.car_advice_paused(s, now, ctx.site_tz):
        return {
            "enabled": True, "plan": None, "soc": None,
            "paused_for_away": True, "away": vacation.status(s, now, ctx.site_tz),
            "car_meter_configured": car_meter_configured,
            "skip_today": _skip_today_payload(ctx, now),
            "next_trip_supported": ctx.store is not None,
        }

    # Provider percentages already include charging. Only extend manual anchors with meter Wh.
    anchor = await ctx.store.get_car_soc_anchor() if ctx.store is not None else None
    vehicle = getattr(ctx, "vehicle", None)
    soc, issue = vehicle.snapshot(now, anchor) if vehicle else (None, None)
    if soc is None and anchor is not None and not issue:
        soc = await car_soc_estimate(ctx, now, anchor_pct=anchor[0], anchor_ts=anchor[1])
    if soc is None:
        return {
            "enabled": True, "plan": None, "soc": None, "needs_anchor": True,
            **({"vehicle_issue": issue} if issue else {}),
            "car_meter_configured": car_meter_configured,
            "skip_today": _skip_today_payload(ctx, now),
            "next_trip_supported": ctx.store is not None,
        }

    soc = soc | {"estimated": soc.get("source") in (None, "manual")}

    # --- weekly schedule → concrete, tz-aware deadlines (empty ⇒ prompt to set a schedule) ---
    schedule = parse_schedule(s.get("ev.schedule"))
    deadlines = materialize_deadlines(schedule, now, ctx.site_tz)
    saved, revision = await ctx.store.car_trip_state() if ctx.store else (None, 0)
    today = now.astimezone(ctx.site_tz).date()
    tomorrow = today + timedelta(days=1)
    cfg = schedule[DAYS[tomorrow.weekday()]]
    if trip is None and saved:
        ready = datetime.fromisoformat(saved[0]).astimezone(ctx.site_tz)
        if ready > now:
            trip = NextTrip(ready_by=ready, min_pct=saved[1])
        elif ready.date() == today:
            # An earlier one-off already passed. Do not revive today's later weekly time.
            deadlines = after_departure(schedule, now, ctx.site_tz)
    options = []
    if ctx.store and cfg["enabled"] and (
        trip is None or trip.ready_by.astimezone(ctx.site_tz).date() == tomorrow
    ):
        target = trip.min_pct if trip else cfg["min_pct"]
        options.append({
            "day": tomorrow.isoformat(), "tomorrow": True, "regular": cfg["ready_by"],
            "override": trip.ready_by.astimezone(ctx.site_tz).strftime("%H:%M") if trip else None,
            "revision": revision, "target": target,
        })
        if proposal:
            day, clock = proposal
            if day == tomorrow.isoformat():
                trip = NextTrip(ready_by=local_departure(tomorrow, clock, ctx.site_tz),
                                min_pct=target) if clock else None
    if trip is not None:
        deadlines = _trip_deadlines(deadlines, trip, ctx)
    if not deadlines:
        return {
            "enabled": True, "soc": soc, "plan": None, "needs_schedule": True,
            "car_meter_configured": car_meter_configured,
            "skip_today": _skip_today_payload(ctx, now),
            "next_trip_supported": ctx.store is not None,
        }

    skip = _skip_today_payload(ctx, now)
    projection = None
    use_journey = bool(
        getattr(ctx, "car_load", None) and not soc.get("stale") and not skip["active"]
    )
    if use_journey and ctx.car_projection:
        # The same cached projection as the battery dashboard. Never lose the
        # weekly view or prevent a departure edit on a missing home forecast.
        try:
            projection = (trial_inputs["projection"] if trial_inputs is not None
                          else await ctx.car_projection())
        except Exception:
            logging.getLogger(__name__).warning("Home projection unavailable", exc_info=True)
        if ctx.store and (
            (await ctx.store.car_trip_state())[1] != revision
            or await ctx.store.get_car_soc_anchor() != anchor
        ):
            use_journey = False
        if s != ctx.settings_cache:
            use_journey = False

    # Static charging advice. Dynamic headroom remains the responsibility of the charger.
    car = car_by_id(str(s.get("ev.car_id") or ""))
    limits = charging_limits(s, car, getattr(ctx, "house_layout", None))
    effective_kw = limits.kw

    # --- prices + solar P50, gathered exactly like /api/advisor/ev-charge ---
    prices = ctx.price_source.slots() if ctx.price_source is not None else []
    provisional_prices = not prices or bool(
        getattr(ctx.price_source, "serving_fixed_backup", False))
    forecast = ctx.solar_forecast.slots() if ctx.solar_forecast is not None else []
    p50_map = {f.start: f.p50_w for f in forecast}

    # Only treat a slot as solar when it reaches the nominal start threshold for
    # the configured phases. Preserve the legacy 1 kW heuristic for unknown wiring.
    plan = plan_car_charging(
        now,
        deadlines,
        prices,
        p50_map,
        soc_pct=soc["soc_pct"],
        battery_net_kwh=float(s["ev.battery_kwh"]),
        charge_efficiency=float(s["ev.charge_efficiency"]),
        power_kw=effective_kw,
        surplus_threshold_w=1000 * (limits.minimum_kw or 1.0),
        feed_in=FeedIn.from_settings(s),
        export_model=str(s.get("prices.export_price_model", "spot_minus_tax")),
        energy_tax_eur_per_kwh=float(s.get("prices.energy_tax_eur_per_kwh", ETAX_2027)),
        fixed_feed_in_eur_per_kwh=float(s.get("prices.fixed_feed_in_eur_per_kwh", 0.01)),
    )
    if getattr(ctx.price_source, "serving_fixed_backup", False):
        for goal in plan["deadlines"]:
            goal["cost_eur"] = None
    extra = {}
    if use_journey:
        try:
            reading = ctx.charger_snapshot(now, s) if ctx.charger_snapshot else None
            if trial_inputs is not None:
                trial_inputs["charger"] = reading
                trial_inputs["p10"] = {f.start: getattr(f, "p10_w", None) for f in forecast}
            simulate = personal or trial_inputs is not None or preview is not None
            extra["journey"] = advice(
                profile=_optional_profile(ctx, now) if simulate else None,
                now=now, deadline=deadlines[0], settings=s, soc=soc, limits=limits,
                prices=prices, solar=p50_map, projection=projection, load_by=ctx.car_load,
                reading=reading, provisional=provisional_prices,
                trial_inputs=trial_inputs, preview=preview,
            )
        except Exception:
            logging.getLogger(__name__).exception("Car journey unavailable")
    if preview is not None:
        return extra
    return {
        **extra,
        "enabled": True,
        "time_zone": str(ctx.site_tz),
        "departures": options,
        "trip_revision": revision,
        "soc": soc,
        "plan": plan,
        "schedule": schedule,
        "effective_kw": effective_kw,
        "charging_phases": limits.phases,
        "minimum_kw": limits.minimum_kw,
        "provisional_prices": provisional_prices,
        "next_trip_supported": ctx.store is not None,
        "next_trip": trip.model_dump(mode="json", exclude={"revision"}) if trip else None,
        "car": car_to_dict(car) if car is not None else None,
        "car_meter_configured": car_meter_configured,
        "skip_today": _skip_today_payload(ctx, now),
        "battery_hold_recommendation": {
            "enabled": bool(s.get("control.hold_battery_when_car_charging", True)),
            "mode": str(s.get("control.car_charging_battery_mode", "hold")),
            "message": (
                "Hold the home battery while the car charges so solar and grid cover the car."
                if s.get("control.hold_battery_when_car_charging", True)
                else "Battery hold is disabled; the normal battery planner remains active "
                "during car charging."
            ),
        },
    }


def build_router(ctx: AppContext) -> APIRouter:
    router = APIRouter()

    @router.get("/api/cars")
    def cars_endpoint() -> dict:
        """Static car-picker data (ems/cars.py) for the Settings "Car" group: sorted brand list
        + every model as a plain dict. Read-only and cacheable — the dataset never changes at
        runtime, so this never touches settings/store."""
        return {"brands": car_brands(), "cars": [car_to_dict(c) for c in CARS]}

    def can_export_trial(request: Request) -> bool:
        principal = request.scope.get("auth_principal")
        if principal is None:
            return ctx.auth_store is None and request.scope.get("trial_legacy_authorized") is True
        rank = effective_rank(principal.role, principal.kind, principal.token_tier)
        return rank >= int(Tier.OPERATE)

    @router.get("/api/car/trial-export")
    async def trial_export(request: Request) -> Response:
        from ems.trial_export import build_trial_zip, snapshot

        if not can_export_trial(request):
            raise HTTPException(403, "Operator required")
        trial = getattr(request.app.state, "ev_comparison", None)
        if trial is None or not ctx.settings_cache.get("ev.tibber_smart_charging"):
            raise HTTPException(409, "Trial unavailable")
        monitor = getattr(request.app.state, "charger", None)
        now = datetime.now(UTC)
        scope = installation(ctx, monitor)
        # Take one coherent snapshot without yielding or touching the live devices.
        try:
            data = snapshot(trial, monitor, scope, now, str(ctx.site_tz))
            if scope and hasattr(ctx.store, "replay_points"):
                from ems.planner.personal_trial import validation
                accuracy, points = await validation(ctx.store, now)
                data.update(forecast_accuracy=accuracy, forecast_points=points)
            content = await asyncio.to_thread(build_trial_zip, data)
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError, sqlite3.Error):
            raise HTTPException(409, "Trial data unavailable") from None
        return Response(content, media_type="application/zip", headers={
            "Content-Disposition": 'attachment; filename="EMS-laadproef.zip"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        })

    @router.get("/api/car/plan")
    async def car_plan(
        request: Request, sun_pct: int | None = None, away: str = Query(default="", max_length=87),
        earlier: int = 0, review: bool = False,
    ) -> dict:
        if earlier not in (0, 60, 120):
            raise HTTPException(422, "Unsupported departure change")
        if sun_pct is not None or away or earlier:
            if sun_pct is None:
                sun_pct = 100
            if sun_pct not in (0, 50, 100, 125):
                raise HTTPException(422, "Unsupported solar scenario")
            try:
                days = {date.fromisoformat(d) for d in away.split(",")} if away else set()
            except ValueError as exc:
                raise HTTPException(422, "Invalid local date") from exc
            if len(days) > 8:
                raise HTTPException(422, "Too many dates")
            view = await gather_car_plan(
                ctx, datetime.now(UTC), preview=(sun_pct, days, ctx.site_tz, earlier)
            )
            if not view.get("journey"):
                raise HTTPException(409, "Refresh charging advice")
            return view["journey"]
        now = datetime.now(UTC)
        result = await gather_car_plan(ctx, now, personal=True)
        # Today uses the installation's calendar even without a car or a schedule.
        result["time_zone"] = str(ctx.site_tz)
        principal = request.scope.get("auth_principal")
        can_operate = principal is None or effective_rank(
            principal.role, principal.kind, principal.token_tier
        ) >= int(Tier.OPERATE)
        if (ctx.vehicle and ctx.vehicle.selection() == "tibber"
                and not result.get("paused_for_away")):
            details = ctx.vehicle.details(datetime.now(UTC))
            result["tibber_vehicle"] = {key: value for key, value in details.items()
                                        if key not in ("revision", "managed")}
        charger = getattr(request.app.state, "charger", None)
        if charger is not None:
            result["charger"] = charger.snapshot(datetime.now(UTC), ctx.settings_cache)
        report = getattr(request.app.state, "charge_report", None)
        # Historical transaction amounts and account-wide Joulo payouts are private.
        if report is not None and can_operate:
            result["charging_costs"] = {
                **report.snapshot(datetime.now(UTC)),
                "access": "blocked" if getattr(charger.reader, "needs_read_only", False)
                else (charger.latest.access_mode or "unknown"),
            }
        comparison = getattr(request.app.state, "ev_comparison", None)
        settings = ctx.settings_cache
        declared = bool(settings.get("ev.tibber_smart_charging"))
        source = settings.get("ev.soc_source", "manual")
        if comparison and (declared or source == "tibber" or (charger and result["enabled"])):
            result["parallel"] = {
                "declared": declared,
                "source": source,
                "balancing": bool(settings.get("house.charger_load_balancing")),
                "fuse": settings.get("control.grid_fuse"),
                "meter": bool(str(settings.get("meters.car_ip") or "").strip()),
                "reader": bool(charger and getattr(charger, "reader", None)),
                "needs_read_only": getattr(
                    getattr(charger, "reader", None), "needs_read_only", False
                ) is True,
                **({"profile": profile} if declared and can_operate
                   and (profile := _optional_profile(ctx, now)) else {}),
                **(comparison.summary(result.get("charging_costs"), now=now,
                                      scope=installation(ctx, charger), archive=can_operate,
                                      review=review and can_operate)
                   if declared
                   else {"tracking": False, "sessions": []}),
            }
        if can_operate:
            from ems.charging_review import evaluate
            from ems.installation_check import installation_check

            parallel = result.get("parallel")
            if parallel and parallel.get("profile"):
                try:
                    parallel["profile"] = {**parallel["profile"], "evaluation": evaluate(parallel)}
                except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
                    parallel["export_available"] = False
                    logging.getLogger(__name__).warning("EV charging review unavailable")
                else:
                    parallel["export_available"] = can_export_trial(request)

            if parallel and declared:
                from ems import trial_capture
                try:
                    code = trial_capture.reason(result, charger, comparison, datetime.now(UTC))
                    missed = comparison.missed_reason(charger, datetime.now(UTC))
                    parallel["capture"] = trial_capture.describe(code, missed)
                    from ems.trial_learning import installation_issue

                    issue = installation_issue(settings, getattr(ctx, "house_layout", None))
                    if code == "saved" and comparison.active:
                        code = "both" if comparison.active.get("candidate") else "single"
                        parallel["capture"] = trial_capture.describe(code)
                    parallel["learning"] = {
                        **comparison.history.summary(now),
                        "setup": trial_capture.describe(issue) if issue else None,
                        "nightly": bool(settings.get("strategy.nightly_full")),
                    }
                except Exception:
                    logging.getLogger(__name__).warning("EV trial status unavailable")

            # An optional diagnostic must never take down the existing plan.
            try:
                result["installation_check"] = installation_check(
                    result, settings, ctx.house_observations or {}, datetime.now(UTC), ctx.site_tz,
                    requested_ma=getattr(getattr(charger, "latest", None), "requested_ma", None),
                )
            except Exception:
                logging.getLogger(__name__).warning("EV installation check unavailable")
        from ems.resident_advice import car_focus, diagnosis

        try:
            if focus := car_focus(result, now):
                result["focus"] = focus
            if can_operate and declared and result.get("parallel"):
                if diagnostic := diagnosis(result["parallel"]):
                    result["parallel"]["diagnosis"] = diagnostic
        except (ValueError, KeyError, TypeError, OverflowError):
            logging.getLogger(__name__).warning("Car advice unavailable")
        result["can_operate"] = can_operate
        result["can_edit_departure"] = can_operate
        if not can_operate:
            result["next_trip_supported"] = False
        return result

    async def evaluate_trip(trip: NextTrip, now: datetime) -> dict:
        if trip.ready_by.utcoffset() is None or not now < trip.ready_by <= now + timedelta(days=7):
            raise HTTPException(422, "Departure must be within the next seven days")
        result = await gather_car_plan(ctx, now, trip=trip)
        if result.get("plan") is None or (result.get("soc") or {}).get("stale"):
            raise HTTPException(409, "A recent charge level is required")
        return result

    @router.get("/api/car/next-trip")
    async def preview_next_trip(ready_by: datetime, min_pct: int = Query(ge=0, le=100)) -> dict:
        return await evaluate_trip(NextTrip(ready_by=ready_by, min_pct=min_pct), datetime.now(UTC))

    @router.put("/api/car/next-trip")
    async def save_next_trip(request: Request, trip: NextTrip) -> dict:
        if ctx.store is None:
            raise HTTPException(503, "History store not configured")
        now = datetime.now(UTC)
        result = await evaluate_trip(trip, now)
        ready = trip.ready_by.astimezone(UTC)
        deadline = next(d for d in result["plan"]["deadlines"]
                        if datetime.fromisoformat(d["ready_by"]).astimezone(UTC) == ready)
        if not deadline["feasible"]:
            raise HTTPException(409, "Choose a later departure or a lower charge target")
        if not await ctx.store.update_car_trip((ready.isoformat(), trip.min_pct), trip.revision):
            raise HTTPException(409, "Departure changed, refresh the plan")
        principal = request.scope.get("auth_principal")
        if ctx.audit_store is not None:
            await ctx.audit_store.append(
                now.isoformat(), "config_change", "Changed the next car departure",
                {"ready_by": ready.isoformat(), "min_pct": trip.min_pct,
                 "actor": getattr(principal, "username", None)},
            )
        request_trial_capture(request, ctx.settings_cache)
        return result

    @router.delete("/api/car/next-trip")
    async def clear_next_trip(request: Request, revision: int | None = None) -> dict:
        if ctx.store is None:
            raise HTTPException(503, "History store not configured")
        if not await ctx.store.update_car_trip(None, revision):
            raise HTTPException(409, "Departure changed, refresh the plan")
        now = datetime.now(UTC)
        if ctx.audit_store is not None:
            principal = request.scope.get("auth_principal")
            await ctx.audit_store.append(
                now.isoformat(), "config_change", "Restored the regular car schedule",
                {"actor": getattr(principal, "username", None)},
            )
        request_trial_capture(request, ctx.settings_cache)
        return await gather_car_plan(ctx, now)

    @router.post("/api/car/departure")
    async def departure(request: Request, body: dict) -> JSONResponse:
        """Re-plan one date and require a fresh preview before applying or undoing it."""
        if ctx.store is None:
            return JSONResponse({"detail": "history unavailable"}, 503)
        now = datetime.now(UTC)
        today = now.astimezone(ctx.site_tz).date()
        tomorrow = today + timedelta(days=1)
        day = body.get("day")
        clock = body.get("ready_by")
        if (day != tomorrow.isoformat()
                or "ready_by" not in body or type(body.get("revision")) is not int):
            return JSONResponse({"detail": "invalid departure date or revision"}, 422)
        if clock is not None:
            try:
                local_departure(tomorrow, clock, ctx.site_tz)
            except ValueError:
                return JSONResponse({"detail": "invalid local departure time"}, 422)
        data = await gather_car_plan(ctx, now, proposal=(day, clock))
        option = next((o for o in data.get("departures", []) if o["day"] == day), None)
        if (not option or option["revision"] != body["revision"]
                or (clock is None and not option["override"])
                or (clock is not None and data["soc"]["stale"])):
            return JSONResponse({"detail": "refresh charge level and schedule"}, 409)
        goal = next((d for d in data["plan"]["deadlines"] if d["ready_by"][:10] == day), None)
        if clock and goal is None:
            return JSONResponse({"detail": "no departure for this date"}, 409)
        preview = preview_id(option, clock, goal)
        if "confirm" not in body:
            return JSONResponse({"preview": preview, "goal": goal})
        if clock and not goal["feasible"]:
            return JSONResponse({"detail": "unreachable target"}, 409)
        updated = (datetime.fromisoformat(goal["ready_by"]).astimezone(UTC).isoformat(),
                   option["target"]) if clock else None
        if (body["confirm"] != preview or datetime.now(ctx.site_tz).date() != today
                or not await ctx.store.update_car_trip(updated, option["revision"])):
            return JSONResponse({"detail": "preview expired"}, 409)
        if ctx.audit_store is not None:
            await ctx.audit_store.append(
                now.isoformat(), "car_departure",
                f"Car departure {day} · {clock or 'weekly schedule'}",
                {"actor": getattr(request.scope.get("auth_principal"), "username", None),
                 "day": day, "ready_by": clock, "previous": option["override"],
                 "regular": option["regular"], "target": option["target"]},
            )
        request_trial_capture(request, ctx.settings_cache)
        return JSONResponse({"saved": True})

    @router.get("/api/car/sessions")
    async def car_sessions(days: int = Query(default=14, ge=1, le=90)) -> dict:
        """Detected EV charging sessions over the last `days`, newest-first, for the Car tab's
        history table. Sessions are computed ON DEMAND from the already-recorded raw samples
        (ems/ev_session.detect_sessions — no recorder state machine), reusing the SAME gathering
        the export package does. Read-only; returns an empty list (never an error) when there is no
        history store or no charging in the window, so the UI can render an honest empty state.
        Shape: [{start, end, kwh, avg_kw, peak_kw}]."""
        if ctx.store is None:
            return {"sessions": [], "days": days}
        now = datetime.now(UTC)
        start = now - timedelta(days=days)
        limit = history_row_cap((now - start).total_seconds(), ctx.sample_cadence_seconds())
        rows = await ctx.store.raw_between(start.isoformat(), now.isoformat(), limit=limit)
        sessions = [
            {"start": s["start"], "end": s["end"], "kwh": s["kwh"],
             "avg_kw": s["avg_kw"], "peak_kw": s["peak_kw"]}
            for s in detect_sessions(rows)
        ]
        sessions.reverse()  # detect_sessions is chronological; the history table reads newest-first
        return {"sessions": sessions, "days": days}

    @router.post("/api/car/soc")
    async def set_car_soc(request: Request, body: dict | None = None) -> JSONResponse:
        """Set the manual car-SoC anchor (a percent, timestamped now) — the app's SoC "ground
        truth" it estimates forward from. Auth is enforced centrally by _AccessMiddleware (this
        path is in _WRITE_API_PATHS) and the write is audited exactly like POST /api/override."""
        if ctx.store is None:
            return JSONResponse({"detail": "history store not configured"}, status_code=503)
        body = body or {}
        pct = body.get("pct")
        if isinstance(pct, bool) or not isinstance(pct, (int, float)):
            return JSONResponse(
                {"detail": "invalid car soc", "errors": {"pct": "must be a number"}},
                status_code=422)
        if not (0 <= pct <= 100):
            return JSONResponse(
                {"detail": "invalid car soc", "errors": {"pct": "must be between 0 and 100"}},
                status_code=422)
        now = datetime.now(UTC)
        await ctx.store.set_car_soc_anchor(float(pct), now.isoformat())
        if ctx.audit_store is not None:
            await ctx.audit_store.append(
                now.isoformat(), "car_soc_anchor",
                f"Car SoC anchored at {pct:g}%",
                {"pct": float(pct), "ts": now.isoformat()},
            )
        soc = await car_soc_estimate(ctx, now, anchor_pct=float(pct), anchor_ts=now.isoformat())
        return JSONResponse({"soc": soc})

    @router.post("/api/ev/skip-today")
    async def ev_skip_today(request: Request, body: dict | None = None) -> JSONResponse:
        """No-EV-load day for winter advisory (#320 / F-28 / W-B1). Resets at local midnight."""
        body = body or {}
        skip = body.get("skip")
        if not isinstance(skip, bool):
            return JSONResponse(
                {"detail": "invalid skip-today", "errors": {"skip": "must be true or false"}},
                status_code=422,
            )
        storage = getattr(getattr(request.app.state, "application_context", None), "storage", None)
        settings_store = storage.settings if storage is not None else None
        if settings_store is None:
            return JSONResponse({"detail": "settings store not configured"}, status_code=503)
        now = datetime.now(UTC)
        local_today = now.astimezone(ctx.site_tz).date().isoformat()
        clean, errors = validate_settings(
            {"ev.skip_date": local_today if skip else ""},
            dev_mode=ctx.dev_mode,
        )
        if errors:
            return JSONResponse(
                {"detail": "invalid skip-today", "errors": errors}, status_code=422,
            )
        await settings_store.set_many(clean)
        ctx.settings_cache.update(effective_settings(await settings_store.all()))
        control = request.app.state.control_service
        control.invalidate_cycle_caches()
        if ctx.audit_store is not None:
            await ctx.audit_store.append(
                now.isoformat(),
                "config_change",
                "Changed 1 setting(s): ev.skip_date",
                {"keys": ["ev.skip_date"], "secrets": []},
            )
        return JSONResponse({
            "skip_today": _skip_today_payload(ctx, now),
            "ev.skip_date": ctx.settings_cache.get("ev.skip_date", ""),
        })

    return router
