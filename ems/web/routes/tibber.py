"""GET /api/tibber/home — what the household's Tibber account knows about the house.

Read-only suggestions for setup and Settings: location (address coordinates), main fuse
amperage, grid operator, contract status and today's energy/tax split. Nothing is written:
the UI offers each value and the household confirms it through the normal settings path.
Served only when a Tibber token is stored; the call is cached for hours (see tibber_home.py).
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter

from ems.sources.tibber_home import TibberHomeReader
from ems.web.context import AppContext


def build_router(ctx: AppContext, reader: TibberHomeReader | None = None) -> APIRouter:
    router = APIRouter()
    home_reader = reader or TibberHomeReader()

    @router.get("/api/tibber/home")
    async def tibber_home() -> dict:
        token = str(ctx.settings_cache.get("prices.tibber_token") or "")
        home, error = await asyncio.to_thread(home_reader.read, token)
        return {
            "available": home is not None,
            "error": error,
            "home": home.to_dict() if home is not None else None,
        }

    return router
