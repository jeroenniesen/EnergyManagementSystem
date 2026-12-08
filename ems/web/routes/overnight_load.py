"""Overnight-load suggestion (#82 part 3): GET /api/advisor/overnight-load.

Advice only. The one-tap apply is the normal, audited POST /api/settings write from the UI; this
route never writes settings and never touches the battery.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter

from ems.overnight_load import MAX_NIGHTS, night_windows, nightly_average_w, suggest_overnight_load
from ems.web.context import AppContext, history_row_cap

_log = logging.getLogger(__name__)


def build_router(ctx: AppContext) -> APIRouter:
    router = APIRouter()

    @router.get("/api/advisor/overnight-load")
    async def advisor_overnight_load() -> dict:
        now = datetime.now(UTC)
        settings = ctx.settings_cache
        configured = float(settings["battery.overnight_load_kwh"])
        nights: list[dict] = []
        if ctx.store is not None:
            try:
                windows = night_windows(
                    float(settings.get("site.lat", 52.13)), float(settings.get("site.lon", 5.29)),
                    now.astimezone(ctx.site_tz).date(), ctx.site_tz, MAX_NIGHTS)
                if windows:
                    start = windows[0][0] - timedelta(minutes=30)
                    limit = history_row_cap(
                        (now - start).total_seconds(), ctx.sample_cadence_seconds())
                    # Stored ts are UTC ISO strings compared lexicographically — send UTC, not the
                    # site-local sunset (a +02:00 string would drop the first hours in summer).
                    rows = await ctx.store.derived_between(
                        start.astimezone(UTC).isoformat(), now.isoformat(), limit=limit)
                    nights = await asyncio.to_thread(nightly_average_w, rows, windows)
            except Exception:
                _log.debug("overnight-load suggestion failed (non-fatal)", exc_info=True)
                nights = []
        return {"suggestion": suggest_overnight_load(nights, configured), "automatic": False}

    return router
