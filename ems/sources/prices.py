"""Day-ahead electricity prices normalised to 15-minute slots (SPEC §6.2).

`PriceSource` is the port; `MockPriceSource` synthesises a plausible day/night curve so the
app runs credential-free (dev/mock, SPEC §11.6). A real Tibber adapter implements the same port.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from .ports import PriceSource

SLOT = timedelta(minutes=15)
SLOTS_PER_DAY = 96

__all__ = [
    "PriceSlot", "PriceSource", "MockPriceSource", "current_price", "merge_price_window",
    "price_for_hour", "SLOT", "SLOTS_PER_DAY",
]


@dataclass(frozen=True)
class PriceSlot:
    start: datetime  # tz-aware, start of the 15-min slot
    eur_per_kwh: float
    # Provenance for quality/UI (#118): live Tibber, last-good cache, or fixed backup tariff.
    # Default keeps existing call sites / serialized caches as "live".
    origin: str = "live"
    market_eur_per_kwh: float | None = None  # spot, excluding VAT and supplier charges
    tax_eur_per_kwh: float | None = None  # provider split, not Dutch energy tax alone


def _utcnow() -> datetime:
    return datetime.now(UTC)


def price_for_hour(hour: int) -> float:
    """A deterministic synthetic curve: cheap overnight, morning + evening peaks (€/kWh)."""
    if 0 <= hour < 6:
        return 0.08
    if 7 <= hour < 9:
        return 0.32  # morning peak
    if 17 <= hour < 21:
        return 0.45  # evening peak
    if 9 <= hour < 17:
        return 0.18  # daytime
    return 0.12  # shoulders (06–07, 21–24)


class MockPriceSource:
    def __init__(
        self,
        tz: ZoneInfo,
        clock: Callable[[], datetime] = _utcnow,
        horizon_slots: int | None = None,  # None = two complete local days (DST-aware)
    ) -> None:
        self.tz = tz
        self._clock = clock
        self.horizon_slots = horizon_slots

    def slots(self) -> list[PriceSlot]:
        now_local = self._clock().astimezone(self.tz)
        midnight = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
        start_utc = midnight.astimezone(UTC)
        if self.horizon_slots is None:
            end_utc = (midnight + timedelta(days=2)).astimezone(UTC)
            count = int((end_utc - start_utc) / SLOT)
        else:
            count = self.horizon_slots
        out: list[PriceSlot] = []
        for i in range(count):
            start = (start_utc + i * SLOT).astimezone(self.tz)
            out.append(PriceSlot(start=start, eur_per_kwh=price_for_hour(start.hour)))
        return out


def current_price(slots: list[PriceSlot], now: datetime) -> float | None:
    """The price of the slot covering `now`, or None if `now` is outside the horizon."""
    for s in slots:
        if s.start <= now < s.start + SLOT:
            return s.eur_per_kwh
    return None


def merge_price_window(live: list[PriceSlot], stored: list[PriceSlot]) -> list[PriceSlot]:
    """Merge persisted ``price_slots`` history with the live feed for a past UI window.

    Stored rows fill slots the day-ahead feed no longer carries (e.g. yesterday). On overlap the
    live curve wins so a corrected Tibber fetch replaces stale per-slot history still on disk from
    the old hourly-expansion bug.
    """
    by_start: dict[datetime, PriceSlot] = {}
    for p in stored:
        by_start[p.start.astimezone(UTC)] = p
    for p in live:
        by_start[p.start.astimezone(UTC)] = p
    return sorted(by_start.values(), key=lambda p: p.start)
