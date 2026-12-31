from __future__ import annotations

import logging
from datetime import date as date_cls
from datetime import timedelta

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

from ems.application.services import ReportService
from ems.reporting import resolve_window
from ems.web.context import AppContext
from ems.web.models import FinanceResponse, ReportResponse, SavingsResponse


def build_router(ctx: AppContext, service: ReportService) -> APIRouter:
    router = APIRouter()

    @router.get("/api/report", response_model=ReportResponse, response_model_exclude_unset=True)
    async def report(
        period: str = Query(default="day", pattern="^(day|week|month|year)$"),
        date: str | None = None,
    ) -> ReportResponse:
        now_local = service.context.clock.now_local(ctx.site_tz)
        if date:
            try:
                anchor = date_cls.fromisoformat(date)
            except ValueError:
                return JSONResponse({"detail": "date must be YYYY-MM-DD"}, status_code=422)  # type: ignore[return-value]
        else:
            anchor = now_local.date()
        start, end, label, partial = resolve_window(period, anchor, ctx.site_tz, now_local)
        data = await service.report(period, start, end, label, partial, now_local)
        if period == "week":
            # Use site dates, including on a phone in a different time zone.
            through = now_local.date() if partial else end.date() - timedelta(days=1)
            data = {**data, "week_dates": [start.date().isoformat(), through.isoformat()]}
        return data

    @router.get("/api/finance", response_model=FinanceResponse, response_model_exclude_unset=True)
    async def finance(
        period: str = Query(default="day", pattern="^(day|week|month|year)$"),
        date: str | None = None,
        rolling: bool = False,
    ) -> FinanceResponse:
        now_local = service.context.clock.now_local(ctx.site_tz)
        if date:
            try:
                anchor = date_cls.fromisoformat(date)
            except ValueError:
                return JSONResponse({"detail": "date must be YYYY-MM-DD"}, status_code=422)  # type: ignore[return-value]
        else:
            anchor = now_local.date()
        start, end, label, partial = resolve_window(period, anchor, ctx.site_tz, now_local)
        if rolling and period == "week":
            # Site midnights, including short and long daylight-saving days.
            _, end, _, _ = resolve_window("day", anchor, ctx.site_tz, now_local)
            start = end - timedelta(days=7)
            label = f"{start.date()} – {anchor}"
            partial = start <= now_local < end
        data = await service.finance(start, end, now_local, period, label, partial)
        if rolling and period == "week" and ctx.store and hasattr(ctx.store, "week_readings"):
            from ems.week_check import week_check
            try:
                data["week_check"] = await week_check(ctx.store, start, end, now_local, ctx.site_tz)
            except Exception:
                logging.getLogger(__name__).warning("Weekly forecast check unavailable")
        return data

    @router.get("/api/savings", response_model=SavingsResponse, response_model_exclude_unset=True)
    def savings_endpoint() -> SavingsResponse:
        return service.savings()

    return router
