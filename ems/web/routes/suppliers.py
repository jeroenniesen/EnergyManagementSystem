"""GET /api/suppliers — supplier presets + the current choice (homeowner review gap 7).

Read-only. The Settings card writes the chosen preset through POST /api/settings, so auth,
validation and audit stay the shared settings path. The relay serves the current preset list;
the copy bundled with EMS is the fallback (`origin` says which one is shown). EMS only asks
the relay when remote access is enrolled: the relay stays opt-in (SPEC §12), so a household
without it gets the list from its EMS release.
"""
from __future__ import annotations

import os

from fastapi import APIRouter, Request

from ems import suppliers
from ems.web.context import AppContext

_cache: dict[str, suppliers.PresetCache] = {}


def _enrolled_relay(request: Request) -> str | None:
    """The relay host when this EMS enrolled for remote access, else None (no outbound call)."""
    if os.environ.get("EMS_SUPPLIER_PRESETS_OFFLINE"):
        return None
    manager = getattr(request.app.state, "remote_manager", None)
    if manager is None:
        return None
    try:
        st = manager.status()
    except Exception:  # noqa: BLE001 - a damaged remote state only means: bundled list
        return None
    return st.get("relay") if st.get("enrolled") else None


def preset_cache(host: str | None) -> suppliers.PresetCache:
    key = host or ""
    if key not in _cache:
        _cache[key] = suppliers.PresetCache(host)
    return _cache[key]


def build_router(ctx: AppContext) -> APIRouter:
    router = APIRouter()

    @router.get("/api/suppliers")
    async def supplier_presets(request: Request) -> dict:
        s = ctx.settings_cache
        doc = await preset_cache(_enrolled_relay(request)).get()
        from ems.sources.price_factory import live_price_provider

        return {
            **doc,
            "current": {
                "supplier": str(s.get(suppliers.SUPPLIER_KEY) or ""),
                "markup_eur_per_kwh": float(s.get(suppliers.MARKUP_KEY, 0.0) or 0.0),
                "export_fee_eur_per_kwh": float(s.get(suppliers.EXPORT_FEE_KEY, 0.0) or 0.0),
                "battery_tax_refund": bool(s.get(suppliers.REFUND_KEY, False)),
                "price_source": suppliers.price_source_for(s),
                "live_provider": live_price_provider(s),
            },
        }

    return router
