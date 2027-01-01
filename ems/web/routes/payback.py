"""GET /api/savings/since-install — saved since install + payback range (homeowner review gap 5).

Read-only. Sums the persisted daily finance rollups; the purchase price and install date are
optional settings (`battery.purchase_eur`, `battery.install_date`).
"""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from fastapi import APIRouter, Request

from ems import payback
from ems.battery_economics import degradation_eur_per_kwh
from ems.web.context import AppContext

REFRESH_PER_REQUEST = 31


def build_router(ctx: AppContext) -> APIRouter:
    router = APIRouter()

    @router.get("/api/savings/since-install")
    async def savings_since_install(request: Request) -> dict:
        s = ctx.settings_cache
        today = datetime.now(UTC).astimezone(ctx.site_tz).date()
        install = payback.parse_install(s.get(payback.INSTALL_KEY))
        price = payback.purchase(s)
        rows: list[dict] = []
        if ctx.store is not None:
            start = (install or today - timedelta(days=3650)).isoformat()
            rows = await ctx.store.daily_finance_between(start, today.isoformat())
            rows = await _refresh(rows, today)
        out = payback.summarise(rows, today=today, install=install, purchase_eur=price)
        out["purchase_known"] = price is not None
        wear = None
        if price is not None:
            wear = degradation_eur_per_kwh(
                price, float(s["battery.usable_kwh"]), payback.DEFAULT_WARRANTY_CYCLES,
                payback.DEFAULT_END_OF_LIFE_PCT).to_dict()
        out["wear_cost"] = {
            "configured_eur_per_kwh": float(s.get("planner.degradation_eur_per_kwh", 0.05)),
            "suggested": wear,
        }
        if request.scope.get("ems_remote"):
            # Remote phones get derived figures only, never stored settings values (gate policy).
            out["purchase_eur"] = None
            out["install_date"] = None
            out["wear_cost"] = None
            if out.get("payback"):
                for key in ("remaining_eur", "share_paid"):
                    out["payback"].pop(key, None)
        return out

    async def _refresh(rows: list[dict], today) -> list[dict]:
        """Same numbers as /api/finance: recompute rows of an older formula version and fill
        days EMS ran but nobody viewed, through the shared per-day path (it persists, so a few
        requests catch up a long history). Days before the first stored row are not invented."""
        from ems.web.api import finance_version

        if not rows:
            return rows
        by_day = {r["day"]: r for r in rows}
        first = min(date.fromisoformat(d) for d in by_day)
        todo: list[date] = []
        cur = today - timedelta(days=1)
        while cur >= first:
            row = by_day.get(cur.isoformat())
            if row is None or (row.get("data") or {}).get("calc_v") != finance_version(
                    cur.isoformat()):
                todo.append(cur)
            cur -= timedelta(days=1)
        for day in todo[:REFRESH_PER_REQUEST]:
            try:
                data = await ctx.ensure_day_finance(day)
            except Exception:  # noqa: BLE001 - best effort; the stored row stays
                continue
            by_day[day.isoformat()] = {"day": day.isoformat(), "data": data}
        return [by_day[d] for d in sorted(by_day) if d < today.isoformat()]

    return router
