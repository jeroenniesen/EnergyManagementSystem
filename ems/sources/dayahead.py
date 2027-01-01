"""Public day-ahead prices + supplier markup (homeowner review gap 7).

For households on a dynamic contract with a supplier other than Tibber: the all-in price per
quarter is the EPEX day-ahead price (from EnergyZero's public API, no account needed) plus VAT,
plus the supplier's markup and the energy tax (both incl. VAT):

    total = spot × 1.21 + markup + energy tax

Reuses the Tibber adapter's cache, last-good, outage and fixed-backup behaviour; only the fetch
differs. Day-ahead is published around 13:00 for tomorrow, so tomorrow may be empty before that.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from ems.sources.prices import SLOT, PriceSlot
from ems.sources.tibber import TibberPriceSource

_log = logging.getLogger("ems.sources.dayahead")

ENDPOINT = "https://public.api.energyzero.nl/public/v1/prices"
VAT = 1.21
_CACHE_KEY = "dayahead:prices"

HttpGet = Callable[[str, dict], Any]  # (url, params) -> parsed JSON


def _default_get(url: str, params: dict) -> Any:
    from ems.http_client import request

    r = request("GET", url, profile="cloud", params=params,
                headers={"accept": "application/json"})
    r.raise_for_status()
    return r.json()


def _parse_ts(text: str) -> datetime:
    return datetime.fromisoformat(str(text).replace("Z", "+00:00")).astimezone(UTC)


def parse_day(data: Any, *, markup: float, energy_tax: float) -> list[PriceSlot]:
    """EnergyZero `{"base": [{"start", "end", "price": {"value"}}]}` (€/kWh excl. VAT) → slots.
    Hour entries expand to four quarters; quarter entries are kept as they are."""
    rows = data.get("base") if isinstance(data, dict) else None
    out: list[PriceSlot] = []
    for row in rows or []:
        try:
            start = _parse_ts(row["start"])
            end = _parse_ts(row["end"]) if row.get("end") else start + SLOT
            spot = float(row["price"]["value"])
        except (KeyError, TypeError, ValueError):
            continue
        total = round(spot * VAT + markup + energy_tax, 5)
        quarters = max(1, min(4, round((end - start) / SLOT)))
        out.extend(PriceSlot(start=start + i * SLOT, eur_per_kwh=total, market_eur_per_kwh=spot)
                   for i in range(quarters))
    return out


class DayAheadPriceSource(TibberPriceSource):
    """PriceSource: day-ahead spot + markup + energy tax, with Tibber's fail-safe behaviour."""

    provider_label = "Day-ahead (EnergyZero)"

    def __init__(self, *, tz: ZoneInfo | None = None, markup_eur_per_kwh: float = 0.0,
                 energy_tax_eur_per_kwh: float = 0.0, http_get: HttpGet | None = None,
                 endpoint: str = ENDPOINT, **kwargs: Any) -> None:
        self._markup = float(markup_eur_per_kwh)
        self._tax = float(energy_tax_eur_per_kwh)
        self._get = http_get or _default_get
        # The persisted slots are all-in totals: a new markup or tax must not warm-start from them.
        kwargs.setdefault("cache_key", f"{_CACHE_KEY}:{self._markup:.5f}:{self._tax:.5f}")
        # "token" only marks the source as configured; EnergyZero's public API needs none.
        super().__init__("public", tz=tz, endpoint=endpoint, **kwargs)

    def _days(self) -> list[date]:
        now = self._clock()
        local = now.astimezone(self.tz) if self.tz is not None else now
        return [local.date(), local.date() + timedelta(days=1)]

    def _fetch_parsed(self) -> list[PriceSlot]:
        slots: list[PriceSlot] = []
        for i, day in enumerate(self._days()):
            params = {"energyType": "ENERGY_TYPE_ELECTRICITY", "date": day.strftime("%d-%m-%Y"),
                      "interval": "INTERVAL_QUARTER"}
            try:
                data = self._get(self.endpoint, params)
            except Exception:
                if i == 0:
                    raise  # today is required; tomorrow appears around 13:00
                _log.info("day-ahead prices for %s not available yet", day.isoformat())
                continue
            slots.extend(parse_day(data, markup=self._markup, energy_tax=self._tax))
        seen: dict[datetime, PriceSlot] = {}
        for s in slots:
            start = s.start.astimezone(self.tz) if self.tz is not None else s.start
            seen.setdefault(start, replace(s, start=start))
        return [seen[k] for k in sorted(seen)]
