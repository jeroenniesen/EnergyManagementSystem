from __future__ import annotations

from collections.abc import Awaitable, Callable

from fastapi import APIRouter

from ems.application.services import DiagnosticsService
from ems.web.context import AppContext
from ems.web.models import DiagnosticsResponse


def build_router(
    ctx: AppContext, service: DiagnosticsService, *,
    meter_check: Callable[[], Awaitable[dict]],
) -> APIRouter:
    router = APIRouter()

    @router.get(
        "/api/diagnostics", response_model=DiagnosticsResponse, response_model_exclude_unset=True
    )
    async def diagnostics_endpoint() -> DiagnosticsResponse:
        return await service.get_snapshot()

    @router.get("/api/diagnostics/meter-check")
    async def meter_check_endpoint() -> dict:
        """Compare the money figures from power samples with the meter readings (read-only)."""
        return await meter_check()

    return router
