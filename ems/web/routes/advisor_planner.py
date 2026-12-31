"""Read-only planner advice (review V1/V3/V4).

GET /api/advisor/optimizer         — shadow DP optimiser plan + € comparison vs the rule-based
                                     plan on the same inputs. Advice only: never applied.
GET /api/advisor/battery-economics — measured round-trip efficiency + suggested wear cost next to
                                     the configured planner values. Never writes settings.

Neither endpoint calls ModeController.decide, a battery driver, or the settings store.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Query

from ems.battery_economics import degradation_eur_per_kwh, estimate_rte_from_raw
from ems.feed_in import FeedIn
from ems.planner.advisory import advisory_comparison, optimizer_config_from
from ems.saldering import ENERGY_TAX_2027_EUR_PER_KWH as ETAX_2027
from ems.web.context import AppContext, history_row_cap

_log = logging.getLogger(__name__)

_RTE_WINDOW_DAYS = 14
_MEMO_TTL = timedelta(seconds=60)
_RTE_BASIS_NOTE = (
    "Gemeten op battery_power_w. Is dat aan de DC-kant gemeten, dan ligt de schatting te hoog "
    "(richting 1,0): controleer dat eerst voordat je de instelling aanpast."
)


def build_router(
    ctx: AppContext,
    *,
    current_plan: Callable[[datetime], Any],
    current_soc: Callable[[datetime], float | None],
    load_by: Callable[[list[datetime]], dict[datetime, float]],
    planner_cfg: Callable[[], Any],
    adaptive_cfg: Callable[[], Any],
    bought_today: Callable[[datetime], float | None],
) -> APIRouter:
    router = APIRouter()
    memo: dict[str, Any] = {"at": None, "body": None}

    @router.get("/api/advisor/optimizer")
    async def advisor_optimizer() -> dict:
        """Shadow optimiser vs the plan the controller acts on. Display only."""
        now = datetime.now(UTC)
        base: dict[str, Any] = {"automatic": False, "applied": False}
        # Each call runs the DP; reuse the last answer for a minute (any VIEW client can poll).
        if memo["at"] is not None and now - memo["at"] < _MEMO_TTL and memo["body"]:
            return memo["body"]
        try:
            # The memoised, applied plan (recovery included) — the same read /api/plan does.
            # Not build_plan_now: that mutates control-service state (price-horizon status,
            # backup→live plan-cache clear) from a GET without the plan lock.
            built = current_plan(now)
        except Exception:
            _log.debug("advisor optimizer: current plan lookup failed", exc_info=True)
            built = None
        soc = current_soc(now)
        if built is None or soc is None:
            return {**base, "available": False,
                    "reason": "Geen plan of SoC beschikbaar — vergelijking niet mogelijk."}
        plan_now, prices, rule_plan = built
        s = ctx.settings_cache
        try:
            adaptive = adaptive_cfg()
            winter = planner_cfg()
            winter = replace(winter, already_bought_today_kwh=bought_today(now))
            cfg = optimizer_config_from(
                usable_kwh=adaptive.usable_kwh,
                max_charge_w=adaptive.max_charge_w,
                max_discharge_w=float(s.get("battery.max_discharge_w", adaptive.max_charge_w)),
                reserve_soc_pct=adaptive.reserve_soc_pct,
                winter_cfg=winter,
                export_price_model=str(s.get("prices.export_price_model", "spot_minus_tax")),
                energy_tax_eur_per_kwh=float(s.get("prices.energy_tax_eur_per_kwh", ETAX_2027)),
                fixed_feed_in_eur_per_kwh=float(s.get("prices.fixed_feed_in_eur_per_kwh", 0.01)),
            )
            cfg = replace(cfg, feed_in=FeedIn.from_settings(s))
            forecast = ctx.solar_forecast.slots() if ctx.solar_forecast is not None else []
            loads = load_by([p.start for p in prices])
            result = await asyncio.to_thread(
                lambda: advisory_comparison(
                    now=plan_now, prices=prices, rule_plan=rule_plan, soc_pct=float(soc),
                    load_w_by=loads, forecast=forecast, cfg=cfg, tz=ctx.site_tz,
                )
            )
        except Exception:
            _log.warning("advisor optimizer: comparison failed", exc_info=True)
            return {**base, "available": False, "reason": "Vergelijking mislukt (zie log)."}
        body = {**base, "available": True, "strategy": rule_plan.strategy, **result}
        memo["at"], memo["body"] = now, body
        return body

    @router.get("/api/advisor/battery-economics")
    async def advisor_battery_economics(
        purchase_eur: float | None = Query(default=None, gt=0),
        warranty_cycles: float | None = Query(default=None, gt=0),
        end_of_life_pct: float = Query(default=70.0, gt=0, le=100),
        calendar_life_years: float | None = Query(default=None, gt=0),
        cycles_per_year: float | None = Query(default=None, gt=0),
    ) -> dict:
        """Measured RTE (last 14 days) + optional wear-cost suggestion. Advice only."""
        now = datetime.now(UTC)
        s = ctx.settings_cache
        usable = float(s["battery.usable_kwh"])
        measured: dict | None = None
        if ctx.store is not None:
            try:
                start = now - timedelta(days=_RTE_WINDOW_DAYS)
                limit = history_row_cap(
                    (now - start).total_seconds(), ctx.sample_cadence_seconds()
                )
                rows = await ctx.store.raw_between(
                    start.isoformat(), now.isoformat(), limit=limit
                )
                measured = (await asyncio.to_thread(
                    estimate_rte_from_raw, rows, usable_kwh=usable,
                )).to_dict()
                measured["window_days"] = _RTE_WINDOW_DAYS
                measured["basis_note"] = _RTE_BASIS_NOTE
            except Exception:
                _log.debug("battery economics: RTE estimate failed", exc_info=True)
                measured = None
        degradation = None
        if purchase_eur is not None and warranty_cycles is not None:
            degradation = degradation_eur_per_kwh(
                purchase_eur, usable, warranty_cycles, end_of_life_pct,
                calendar_life_years=calendar_life_years, cycles_per_year=cycles_per_year,
            ).to_dict()
        return {
            "automatic": False,
            "round_trip_efficiency": {
                "configured": float(s["planner.round_trip_efficiency"]),
                "measured": measured,
            },
            "degradation_eur_per_kwh": {
                "configured": float(s["planner.degradation_eur_per_kwh"]),
                "suggested": degradation,
                "hint": None if degradation is not None else (
                    "Geef purchase_eur en warranty_cycles mee (optioneel end_of_life_pct, "
                    "calendar_life_years, cycles_per_year) voor een suggestie."
                ),
            },
        }

    return router
