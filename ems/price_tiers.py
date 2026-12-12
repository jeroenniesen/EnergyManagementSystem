"""Cheap / normal / expensive labels for day-ahead price slots ("dal" / "piek").

A dynamic contract has no fixed off-peak hours any more, so "cheap" and "expensive" are relative to
the local calendar day the slot belongs to: the cheapest quarter of that day's quarter-hours is
``cheap``, the dearest quarter is ``expensive``, the rest ``normal``. One definition, served by the
API, so the web dashboard, the iOS app and anything else label the same hours the same way.

Honest by construction:
  - a day with fewer than ``MIN_SLOTS_PER_DAY`` priced quarter-hours, or whose prices barely move
    (spread under ``MIN_SPREAD_EUR``), is all ``normal`` — no fake peaks on a flat curve;
  - fixed-backup prices (``origin == "fixed_backup"``) get no tier at all (``None``): they are a
    stand-in, not a market signal.

Display only: the planner never reads these labels.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime, timedelta, tzinfo
from typing import Any

CHEAP = "cheap"
NORMAL = "normal"
EXPENSIVE = "expensive"

SLOT = timedelta(minutes=15)
MIN_SLOTS_PER_DAY = 16  # at least 4 hours of prices before a day gets cheap/expensive labels
MIN_SPREAD_EUR = 0.03   # a day whose prices move less than 3 ct/kWh is "normal" throughout
SHARE = 0.25            # cheapest / dearest quarter of the day's quarter-hours


def _price(slot: Any) -> float | None:
    value = getattr(slot, "eur_per_kwh", None)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if value == value and abs(value) != float("inf") else None


def _is_backup(slot: Any) -> bool:
    return getattr(slot, "origin", "live") == "fixed_backup"


def tier_by_start(slots: Iterable[Any], tz: tzinfo) -> dict[datetime, str | None]:
    """Map each slot's ``start`` to ``cheap`` / ``normal`` / ``expensive`` (``None`` = no label)."""
    out: dict[datetime, str | None] = {}
    by_day: dict[Any, list[tuple[datetime, float]]] = defaultdict(list)
    for slot in slots:
        start = slot.start
        price = _price(slot)
        if price is None or _is_backup(slot):
            out[start] = None
            continue
        by_day[start.astimezone(tz).date()].append((start, price))
    for day_slots in by_day.values():
        prices = sorted(p for _, p in day_slots)
        n = len(prices)
        if n < MIN_SLOTS_PER_DAY or prices[-1] - prices[0] < MIN_SPREAD_EUR:
            for start, _ in day_slots:
                out[start] = NORMAL
            continue
        k = max(1, int(n * SHARE))
        low = prices[k - 1]
        high = prices[n - k]
        for start, price in day_slots:
            if price <= low:
                out[start] = CHEAP
            elif price >= high:
                out[start] = EXPENSIVE
            else:
                out[start] = NORMAL
    return out


def price_bands(slots: Iterable[Any], tiers: dict[datetime, str | None]) -> list[dict[str, Any]]:
    """Contiguous runs of the same tier: ``{start, end, tier, min/max_eur_per_kwh}``.

    A gap in the price feed or an unlabelled slot ends a run. Sorted by start."""
    bands: list[dict[str, Any]] = []
    for slot in sorted(slots, key=lambda s: s.start):
        tier = tiers.get(slot.start)
        price = _price(slot)
        if tier is None or price is None:
            continue
        last = bands[-1] if bands else None
        if last is not None and last["tier"] == tier and last["_end"] == slot.start:
            last["_end"] = slot.start + SLOT
            last["min_eur_per_kwh"] = min(last["min_eur_per_kwh"], price)
            last["max_eur_per_kwh"] = max(last["max_eur_per_kwh"], price)
            continue
        bands.append({"_start": slot.start, "_end": slot.start + SLOT, "tier": tier,
                      "min_eur_per_kwh": price, "max_eur_per_kwh": price})
    return [
        {"start": b["_start"].isoformat(), "end": b["_end"].isoformat(), "tier": b["tier"],
         "min_eur_per_kwh": b["min_eur_per_kwh"], "max_eur_per_kwh": b["max_eur_per_kwh"]}
        for b in bands
    ]


def price_now(
    slots: Iterable[Any], tiers: dict[datetime, str | None], now: datetime,
) -> dict[str, Any] | None:
    """The price right now, its tier, until when that tier lasts, and the next cheap window.

    ``None`` when no slot covers ``now``. ``next_cheap`` is the next cheap band that starts
    after the current one (``None`` if there is none in the feed, or we are in it right now and
    no later one is known)."""
    ordered = sorted(slots, key=lambda s: s.start)
    current = next((s for s in ordered if s.start <= now < s.start + SLOT), None)
    if current is None:
        return None
    price = _price(current)
    tier = tiers.get(current.start)
    bands = price_bands(ordered, tiers)
    current_band = next(
        (b for b in bands
         if datetime.fromisoformat(b["start"]) <= now < datetime.fromisoformat(b["end"])),
        None,
    )
    upcoming = [b for b in bands if datetime.fromisoformat(b["start"]) > now]
    next_change = upcoming[0] if upcoming else None
    next_cheap = next((b for b in upcoming if b["tier"] == CHEAP), None)
    next_expensive = next((b for b in upcoming if b["tier"] == EXPENSIVE), None)
    return {
        "eur_per_kwh": price,
        "tier": tier,
        "until": current_band["end"] if current_band else None,
        "next_change": next_change,
        "next_cheap": next_cheap,
        "next_expensive": next_expensive,
    }
