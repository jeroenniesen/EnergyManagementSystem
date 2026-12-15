"""Tibber home details: what the account already knows about the house (read-only).

The price adapter (`tibber.py`) only asks for `total` per quarter. Tibber's GraphQL API also
knows the main fuse size, the address coordinates, the grid operator and the split of each price
into its `energy` and `tax` parts. This module reads those so setup can SUGGEST values the
household would otherwise type in (location, main fuse). Nothing here is applied automatically:
the main fuse stays a user-confirmed setting (#197), and the planner economics keep using the
configured energy tax until the observed `energy`/`tax` split is understood for NL accounts.

Separate query and cache from the price path on purpose: a failure here never touches prices.
Network I/O is injectable so tests use recorded payloads, never the live API.
"""
from __future__ import annotations

import logging
import statistics
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from ems.sources.tibber import ENDPOINT, GraphQLPost, _default_post

_log = logging.getLogger("ems.sources.tibber_home")

HOME_QUERY = (
    "{viewer{homes{timeZone mainFuseSize "
    "address{latitude longitude} "
    "meteringPointData{gridCompany estimatedAnnualConsumption} "
    "currentSubscription{status validFrom validTo "
    "priceInfo(resolution: QUARTER_HOURLY){today{total energy tax startsAt}}}}}}"
)

_CACHE_TTL = timedelta(hours=6)
_RETRY_TTL = timedelta(minutes=5)

# Fuse presets the settings schema offers (`control.grid_fuse`). Tibber reports amps only, not
# the number of phases, so every preset with that amperage is a candidate.
_FUSE_PRESETS = ("1x25", "1x35", "3x25", "3x35")


@dataclass(frozen=True)
class PriceSplit:
    """Today's average split of the Tibber all-in price (€/kWh)."""
    total: float
    energy: float
    tax: float
    slots: int


@dataclass(frozen=True)
class TibberHome:
    time_zone: str | None = None
    main_fuse_a: int | None = None
    fuse_suggestions: list[str] = field(default_factory=list)
    latitude: float | None = None
    longitude: float | None = None
    grid_company: str | None = None
    estimated_annual_kwh: float | None = None
    subscription_status: str | None = None
    subscription_valid_to: str | None = None
    price_split_today: PriceSplit | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def fuse_suggestions(amps: int | None) -> list[str]:
    """Fuse presets matching Tibber's amperage (phases unknown), e.g. 25 → ['1x25', '3x25']."""
    if not amps:
        return []
    return [p for p in _FUSE_PRESETS if p.endswith(f"x{amps}")]


def _float(v: Any) -> float | None:
    if isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None  # drop NaN


def _coord(v: Any, limit: float) -> float | None:
    f = _float(v)
    if f is None or not -limit <= f <= limit or f == 0.0:
        return None
    return round(f, 5)


def _price_split(entries: Any) -> PriceSplit | None:
    totals, energies, taxes = [], [], []
    for e in entries or []:
        if not isinstance(e, dict):
            continue
        t, en, tx = _float(e.get("total")), _float(e.get("energy")), _float(e.get("tax"))
        if t is None or en is None or tx is None:
            continue
        totals.append(t)
        energies.append(en)
        taxes.append(tx)
    if not totals:
        return None
    return PriceSplit(
        total=round(statistics.fmean(totals), 5),
        energy=round(statistics.fmean(energies), 5),
        tax=round(statistics.fmean(taxes), 5),
        slots=len(totals),
    )


def parse_home(data: dict, home_index: int = 0) -> TibberHome | None:
    """Pure parser: GraphQL `data` → TibberHome, or None when the account has no such home.
    Tolerant: a missing or malformed piece becomes None instead of failing the whole read."""
    homes = (((data or {}).get("viewer") or {}).get("homes")) or []
    if not isinstance(homes, list) or not 0 <= home_index < len(homes):
        return None
    home = homes[home_index] or {}
    if not isinstance(home, dict):
        return None
    address = home.get("address") or {}
    mpd = home.get("meteringPointData") or {}
    sub = home.get("currentSubscription") or {}
    fuse_raw = _float(home.get("mainFuseSize"))
    fuse = int(fuse_raw) if fuse_raw and fuse_raw > 0 else None
    annual = _float(mpd.get("estimatedAnnualConsumption"))
    today = ((sub.get("priceInfo") or {}).get("today")) if isinstance(sub, dict) else None
    return TibberHome(
        time_zone=home.get("timeZone") or None,
        main_fuse_a=fuse,
        fuse_suggestions=fuse_suggestions(fuse),
        latitude=_coord(address.get("latitude"), 90.0),
        longitude=_coord(address.get("longitude"), 180.0),
        grid_company=mpd.get("gridCompany") or None,
        estimated_annual_kwh=annual if annual and annual > 0 else None,
        subscription_status=sub.get("status") or None,
        subscription_valid_to=sub.get("validTo") or None,
        price_split_today=_price_split(today),
    )


class TibberHomeReader:
    """Cached reader. One request per `cache_ttl`; failures back off for `retry_ttl`."""

    def __init__(
        self,
        *,
        endpoint: str = ENDPOINT,
        home_index: int = 0,
        http_post: GraphQLPost | None = None,
        cache_ttl: timedelta = _CACHE_TTL,
        retry_ttl: timedelta = _RETRY_TTL,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.endpoint = endpoint
        self.home_index = home_index
        self._post = http_post or _default_post
        self._cache_ttl = cache_ttl
        self._retry_ttl = retry_ttl
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.Lock()
        self._token: str | None = None
        self._home: TibberHome | None = None
        self._error: str | None = None
        self._next_at: datetime | None = None

    def read(self, token: str) -> tuple[TibberHome | None, str | None]:
        """(home, error). `error` is a short code: no_token | no_home | unavailable."""
        token = (token or "").strip()
        if not token:
            return None, "no_token"
        with self._lock:
            now = self._clock()
            fresh = (token == self._token and self._next_at is not None and now < self._next_at)
            if fresh:
                return self._home, self._error
            self._token = token
            try:
                data = self._post(self.endpoint, token, {"query": HOME_QUERY})
                self._home = parse_home(data, self.home_index)
                self._error = None if self._home else "no_home"
                self._next_at = now + self._cache_ttl
            except Exception as exc:  # noqa: BLE001 - a suggestion source, never fatal
                _log.warning("Tibber home read failed (%s)", type(exc).__name__)
                self._home, self._error = None, "unavailable"
                self._next_at = now + self._retry_ttl
            return self._home, self._error
