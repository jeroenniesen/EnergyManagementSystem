"""GET /api/battery/cycles — battery cycles from history (homeowner review gap 6). Read-only."""
from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter

from ems import cycles
from ems.web.context import AppContext


def build_router(ctx: AppContext) -> APIRouter:
    router = APIRouter()

    @router.get("/api/battery/cycles")
    async def battery_cycles() -> dict:
        s = ctx.settings_cache
        today = datetime.now(UTC).astimezone(ctx.site_tz).date()
        rows: list[dict] = []
        if ctx.store is not None:
            # The rollup is never purged: read all of it.
            rows = await ctx.store.daily_energy_between("0000-01-01", today.isoformat())
        return cycles.summarise(
            rows, today=today, usable_kwh=float(s.get("battery.usable_kwh", 10.8)),
            warranty_cycles=cycles.DEFAULT_WARRANTY_CYCLES)

    return router
