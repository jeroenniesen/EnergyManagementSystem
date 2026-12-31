"""Read-only Tibber account views.

GET /api/tibber/home — what the household's Tibber account knows about the house: suggestions
for setup and Settings (location, main fuse amperage), grid operator, contract status and today's
energy/tax split. Nothing is written: the UI offers each value and the household confirms it
through the normal settings path.

GET /api/tibber/bill — what Tibber billed per day for a report period (kWh, cost, feed-in
profit), for Insights next to EMS's own estimate. Tibber's data lags about a day.

Both are served only when a Tibber token is stored and are cached (see tibber_home.py /
tibber_usage.py).
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import date as date_cls
from datetime import datetime, timedelta

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

from ems.bill_check import check_bill
from ems.reporting import resolve_window
from ems.sources.tibber_home import TibberHomeReader
from ems.sources.tibber_usage import TibberUsageReader, summarize
from ems.web.context import AppContext


def build_router(
    ctx: AppContext,
    reader: TibberHomeReader | None = None,
    usage_reader: TibberUsageReader | None = None,
    clock: Callable[[], datetime] | None = None,
    finance_window: Callable | None = None,
) -> APIRouter:
    router = APIRouter()
    home_reader = reader or TibberHomeReader()
    usage = usage_reader or TibberUsageReader(tz=ctx.site_tz, cache_store=ctx.cache_store)
    now_fn = clock or (lambda: datetime.now(ctx.site_tz))

    def _token() -> str:
        return str(ctx.settings_cache.get("prices.tibber_token") or "").strip()

    @router.get("/api/tibber/home")
    async def tibber_home() -> dict:
        home, error = await asyncio.to_thread(home_reader.read, _token())
        return {
            "available": home is not None,
            "error": error,
            "home": home.to_dict() if home is not None else None,
        }

    @router.get("/api/tibber/bill")
    async def tibber_bill(
        period: str = Query(default="month", pattern="^(day|week|month|year)$"),
        date: str | None = None,
    ):
        now_local = now_fn().astimezone(ctx.site_tz)
        try:
            anchor = date_cls.fromisoformat(date) if date else now_local.date()
        except ValueError:
            return JSONResponse({"detail": "date must be YYYY-MM-DD"}, status_code=422)
        start, end, label, partial = resolve_window(period, anchor, ctx.site_tz, now_local)
        first, last = start.date(), (end - timedelta(days=1)).date()
        base = {"period": period, "label": label, "partial": partial}
        token = _token()
        if not token:
            return {**base, "available": False, "error": "no_token"}
        try:
            days = await asyncio.to_thread(usage.days, token, first, last, now_local.date())
        except Exception:  # noqa: BLE001 - Insights shows EMS's own numbers without it
            return {**base, "available": False, "error": "unavailable"}
        data = summarize(days, (last - first).days + 1)
        if finance_window and days:
            try:
                # Cut the query off at local midnight. Never compare a live day
                # or silently score a missing value as zero.
                stop = min(end, now_local.replace(hour=0, minute=0, second=0, microsecond=0))
                local = await finance_window(start, stop, now_local) if stop > start else []
                data["comparison"] = check_bill(days, local, now_local.date().isoformat())
            except Exception:
                # Optional evidence must not hide the supplier's own figures.
                data["comparison"] = {"matched": 0, "excluded": {"unavailable": len(days)}}
        return {**base, "available": True, "error": None, **data}

    return router
