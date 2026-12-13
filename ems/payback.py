"""Saved since install + payback range (homeowner review gap 5).

Sums the persisted per-day finance rollups (`daily_finance.saved_eur`: what the household paid
versus the same days without a battery). The purchase price is optional: without it only the
total saved is shown. With it, a payback RANGE is given, never a single date, because savings
swing with the season and with prices. The same price feeds the wear-cost estimate
(ems/battery_economics.py), so the planner's degradation setting can be checked against it.

Pure functions; no I/O.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, timedelta
from typing import Any

PURCHASE_KEY = "battery.purchase_eur"
INSTALL_KEY = "battery.install_date"
# Payback needs enough history to annualise: a winter fortnight says little about a year.
MIN_DAYS_FOR_PAYBACK = 30
# Spread around the annualised rate: savings differ by season and price level.
RANGE_LOW, RANGE_HIGH = 0.75, 1.25
# Indevolt SolidFlex 2000 datasheet values, used only for the wear-cost suggestion.
MAX_PAYBACK_YEARS = 25
DEFAULT_WARRANTY_CYCLES = 6000.0
DEFAULT_END_OF_LIFE_PCT = 70.0


def parse_install(value: Any) -> date | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def purchase(settings: Mapping[str, Any]) -> float | None:
    try:
        value = float(settings.get(PURCHASE_KEY) or 0.0)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def summarise(rows: Iterable[Mapping[str, Any]], *, today: date, install: date | None,
              purchase_eur: float | None) -> dict:
    """`rows` = daily_finance rows ({"day": "YYYY-MM-DD", "data": {...}}), completed days only."""
    days: list[tuple[date, float]] = []
    for row in rows:
        try:
            day = date.fromisoformat(str(row.get("day")))
        except ValueError:
            continue
        if install is not None and day < install:
            continue
        saved = (row.get("data") or {}).get("saved_eur")
        if isinstance(saved, (int, float)) and not isinstance(saved, bool):
            days.append((day, float(saved)))
    days.sort()
    total = sum(s for _, s in days)
    first = days[0][0] if days else None
    out: dict[str, Any] = {
        "saved_eur": round(total, 2),
        "days_counted": len(days),
        "since": first.isoformat() if first else None,
        "install_date": install.isoformat() if install else None,
        # EMS only knows the days it ran: before that, nothing is counted.
        "since_install": bool(install and first and first <= install + timedelta(days=2)),
        "purchase_eur": purchase_eur,
        "payback": None,
    }
    if purchase_eur is None:
        return out
    remaining = purchase_eur - total
    per_day = total / len(days) if days else 0.0
    if days and remaining <= 0:
        out["payback"] = {"status": "paid_back", "per_year_eur": round(per_day * 365, 0)}
        return out
    if len(days) < MIN_DAYS_FOR_PAYBACK:
        out["payback"] = {"status": "too_early", "days_needed": MIN_DAYS_FOR_PAYBACK - len(days)}
        return out
    if per_day <= 0:
        out["payback"] = {"status": "not_saving", "per_year_eur": round(per_day * 365, 0)}
        return out
    fast = remaining / (per_day * RANGE_HIGH)
    slow = remaining / (per_day * RANGE_LOW)
    if slow > MAX_PAYBACK_YEARS * 365:
        # Longer than any battery lasts: a year range would be noise (and dates can overflow).
        out["payback"] = {"status": "beyond_lifetime", "per_year_eur": round(per_day * 365, 0)}
        return out
    out["payback"] = {
        "status": "estimate",
        "per_year_eur": round(per_day * 365, 0),
        "remaining_eur": round(remaining, 2),
        "share_paid": round(total / purchase_eur, 3),
        "earliest": (today + timedelta(days=int(fast))).isoformat(),
        "latest": (today + timedelta(days=int(slow))).isoformat(),
        "earliest_year": (today + timedelta(days=int(fast))).year,
        "latest_year": (today + timedelta(days=int(slow))).year,
    }
    return out
