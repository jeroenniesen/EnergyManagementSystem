"""Supplier presets for dynamic contracts (homeowner review gap 7).

A preset fills in what differs per supplier: where prices come from (Tibber's own API, or the
public day-ahead price plus the supplier's markup), the markup per kWh, the export cost per kWh
and, once known, whether the supplier refunds the 2027 double energy tax on battery power.

The list ships with EMS (`ems/presets/supplier_presets.json`) and the relay serves the current
copy (`GET /v1/supplier-presets`), so markups can be corrected without a release. A relay copy is
only used when it parses and validates; otherwise the bundled list stays.
"""
from __future__ import annotations

import json
import logging
import re
import time
from importlib import resources
from typing import Any

_log = logging.getLogger("ems.suppliers")

SUPPLIER_KEY = "prices.supplier"
MARKUP_KEY = "prices.supplier_markup_eur_per_kwh"
EXPORT_FEE_KEY = "grid_fees.export_fee_eur_per_kwh"
REFUND_KEY = "prices.battery_tax_refund"
INCLUDES_ALL_KEY = "grid_fees.price_includes_all_fees"
LIVE_PRICES_KEY = "connection.use_live_prices"

PRICE_SOURCES = ("tibber", "dayahead")
ID_RE = re.compile(r"^[a-z0-9_]{1,40}$")
RELAY_PATH = "/v1/supplier-presets"
RELAY_TTL_S = 24 * 3600
RELAY_RETRY_S = 15 * 60
RELAY_TIMEOUT_S = 4.0


def _valid_supplier(item: Any) -> bool:
    if not isinstance(item, dict):
        return False
    if not isinstance(item.get("id"), str) or not ID_RE.match(item["id"]):
        return False
    if not isinstance(item.get("name"), str) or not item["name"].strip():
        return False
    if item.get("price_source") not in PRICE_SOURCES:
        return False
    for key in ("markup_eur_per_kwh", "export_fee_eur_per_kwh"):
        v = item.get(key)
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not 0.0 <= v <= 0.5:
            return False
    for key in ("name_en", "note_nl", "note_en"):
        if key in item and not isinstance(item[key], str):
            return False
    return item.get("battery_tax_refund") in (None, True, False)


def validate(doc: Any) -> dict | None:
    """The document when it is a usable preset list, else None."""
    if not isinstance(doc, dict) or not isinstance(doc.get("suppliers"), list):
        return None
    if not isinstance(doc.get("last_checked"), str):
        return None
    suppliers = [s for s in doc["suppliers"] if _valid_supplier(s)]
    if not suppliers:
        return None
    return {**doc, "suppliers": suppliers}


def bundled() -> dict:
    text = resources.files("ems.presets").joinpath("supplier_presets.json").read_text("utf-8")
    doc = validate(json.loads(text))
    assert doc is not None, "bundled supplier presets are invalid"
    return doc


def find(doc: dict, supplier_id: str) -> dict | None:
    return next((s for s in doc["suppliers"] if s["id"] == supplier_id), None)


def price_source_for(eff: dict) -> str:
    """'tibber' (legacy default, also when nothing is chosen) or 'dayahead'."""
    chosen = str(eff.get(SUPPLIER_KEY) or "").strip()
    if not chosen or chosen == "tibber":
        return "tibber"
    preset = find(bundled(), chosen)
    if preset is not None:
        return preset["price_source"]
    # A newer relay preset unknown to this build: every non-Tibber supplier uses day-ahead.
    return "dayahead"


def settings_for(preset: dict, markup: float | None = None) -> dict[str, Any]:
    """The settings a preset writes. `markup` overrides the preset's (the 'other' entry).

    The price EMS plans with is all-in (spot × VAT + markup + tax) and export under
    spot-minus-tax is that price minus the tax, so the markup must also come off export:
    the export fee written = markup + what the supplier deducts per exported kWh."""
    m = float(markup if markup is not None else preset["markup_eur_per_kwh"])
    out: dict[str, Any] = {
        SUPPLIER_KEY: preset["id"],
        MARKUP_KEY: m,
        EXPORT_FEE_KEY: round(m + float(preset["export_fee_eur_per_kwh"]), 5),
        # Both Tibber's total and spot + markup + tax already hold every per-kWh cost.
        INCLUDES_ALL_KEY: True,
    }
    if preset["price_source"] == "dayahead":
        out[LIVE_PRICES_KEY] = True  # no token needed: picking the supplier is the opt-in
    if preset.get("battery_tax_refund") is not None:
        out[REFUND_KEY] = bool(preset["battery_tax_refund"])
    return out


# What "Tibber (as before)" restores: the schema defaults a preset overwrote.
LEGACY_SETTINGS: dict[str, Any] = {
    SUPPLIER_KEY: "", EXPORT_FEE_KEY: 0.0, INCLUDES_ALL_KEY: False,
}


class PresetCache:
    """Relay copy with a TTL; the bundled list when the relay is unreachable or invalid."""

    def __init__(self, relay_host: str | None, *, http_get=None,
                 clock=time.monotonic) -> None:
        self._host = relay_host
        self._get = http_get
        self._clock = clock
        self._doc: dict | None = None
        self._next_at = 0.0

    async def get(self) -> dict:
        now = self._clock()
        if self._host and now >= self._next_at:
            self._next_at = now + RELAY_RETRY_S
            try:
                fetched = validate(await self._fetch(f"https://{self._host}{RELAY_PATH}"))
            except Exception as exc:  # noqa: BLE001 - the bundled list is the fallback
                _log.info("supplier presets from relay unavailable (%s)", type(exc).__name__)
                fetched = None
            if fetched is not None:
                self._doc = fetched
                self._next_at = now + RELAY_TTL_S
        if self._doc is not None:
            return {**self._doc, "origin": "relay"}
        return {**bundled(), "origin": "bundled"}

    async def _fetch(self, url: str) -> Any:
        if self._get is not None:
            return await self._get(url)
        import httpx

        async with httpx.AsyncClient(timeout=RELAY_TIMEOUT_S) as client:
            r = await client.get(url, headers={"accept": "application/json"})
            r.raise_for_status()
            return r.json()
