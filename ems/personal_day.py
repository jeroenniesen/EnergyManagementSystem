"""Phase 55/57 personal day: wash windows from real prices and a read-only usage check.

Pure apart from one read-only SQLite connection. No device, service or network calls, no
writes, no control. Called synchronously on ``GET /api/prices``::

    personal_day(db_path=..., slots=..., now=..., zone=..., backup=...)

Contract
--------
Returns a JSON-safe dict::

    {
      "day": "YYYY-MM-DD",                  # local date of `now` in `zone`
      "generated_at": "<aware ISO>",
      "windows": {"free"|"late"|"comfort": Window, ...},   # unavailable keys omitted
      "tomorrow": {"day": "YYYY-MM-DD", "windows": {...}},
      "usage": null | {"actual", "typical", "samples", "start", "end", "unusual"},
    }

    Window = {"start", "end", "cost", "baseline", "saving"}   # ISO in site TZ, EUR floats

Wash windows: one kWh drawn evenly over two hours (0.125 kWh per quarter) on eight contiguous,
real 15-minute prices. A window starts at or after 07:00 local and at or after ``now``, and ends
by 22:00 local. ``free`` is the cheapest such window, ``late`` the cheapest starting at or after
18:00, ``comfort`` the cheapest inside 09:00-17:00. ``baseline`` is the mean cost over every
``free`` start still available that day (not the peak). ``saving = baseline - cost`` as shown
after rounding, signed (``late``/``comfort`` can be negative). Prices are never invented: slots
from a fixed backup tariff, non-finite, misaligned or conflicting duplicates are dropped, any gap
breaks a window, and ``backup=True`` suppresses every window.

Usage: today's most recent complete local hour of house load *excluding the car*
(``derived_samples.non_ev_load_w``) against the median of the same local hour on up to 28 earlier
days of the same day class (weekday/weekend) from ``observations``. Suppressed (``None``) when
there is no database, the hour lies before today, today's samples are stale or sparse, or fewer
than four comparable days are clean. This compares energy only; it does not infer occupancy.
"""

from __future__ import annotations

import math
import sqlite3
import threading
import time
from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime, timedelta, tzinfo
from pathlib import Path

from ems.household_learning import clean_observations

__all__ = ["personal_day", "clear_cache"]

QUARTER = timedelta(minutes=15)
WASH_DURATION = timedelta(hours=2)
WASH_KWH = 1.0
_WASH_QUARTERS = int(WASH_DURATION / QUARTER)
_KWH_PER_QUARTER = WASH_KWH / _WASH_QUARTERS

EARLIEST_START_H = 7
LATEST_END_H = 22
LATE_START_H = 18
COMFORT_START_H = 9
COMFORT_END_H = 17

LOOKBACK_DAYS = 28
MIN_HISTORY_DAYS = 4
MIN_HOUR_COVERAGE = 0.8
NOISE_FLOOR_W = 50.0
MAX_PLAUSIBLE_W = 30_000.0
UNUSUAL_MIN_KWH = 0.25
_MAD_K = 3.0
_MAD_TO_SIGMA = 1.4826

CACHE_TTL_S = 900.0
_CACHE_MAX = 16
_cache: dict[tuple, tuple[float, tuple[float, float, int] | None]] = {}
_cache_lock = threading.Lock()
_clock = time.monotonic  # seam for tests


def clear_cache() -> None:
    """Forget cached usage baselines (tests, or after a history restore)."""
    with _cache_lock:
        _cache.clear()


def personal_day(
    *,
    db_path: str | Path | None,
    slots: Iterable[object] | None,
    now: datetime,
    zone: tzinfo,
    backup: bool,
) -> dict:
    """Build the personal-day payload. ``now`` must be timezone-aware."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    now_utc = now.astimezone(UTC)
    today = now_utc.astimezone(zone).date()
    tomorrow = today + timedelta(days=1)
    prices = {} if backup else _real_prices(slots)
    return {
        "day": today.isoformat(),
        "generated_at": now_utc.isoformat(),
        "windows": _windows(prices, today, zone, not_before=now_utc),
        "tomorrow": {
            "day": tomorrow.isoformat(),
            "windows": _windows(prices, tomorrow, zone, not_before=now_utc),
        },
        "usage": _usage(db_path, now_utc, zone),
    }


# ---------------------------------------------------------------------------------------------
# wash windows
# ---------------------------------------------------------------------------------------------


def _finite(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    f = float(value)
    return f if math.isfinite(f) else None


def _r4(value: float) -> float:
    return round(value, 4) + 0.0  # +0.0 collapses -0.0


def _real_prices(slots: Iterable[object] | None) -> dict[datetime, float]:
    """``{utc_start: eur_per_kwh}`` for trustworthy quarter-hour slots only."""
    seen: dict[datetime, float | None] = {}
    for slot in slots or ():
        origin = str(getattr(slot, "origin", "live") or "live").lower()
        if "backup" in origin or "fixed" in origin:
            continue
        start = getattr(slot, "start", None)
        price = _finite(getattr(slot, "eur_per_kwh", None))
        if not isinstance(start, datetime) or start.utcoffset() is None or price is None:
            continue
        start = start.astimezone(UTC)
        if start.second or start.microsecond or start.minute % 15:
            continue
        if start in seen and seen[start] != price:
            seen[start] = None  # conflicting duplicate: ambiguous, never guess
        elif start not in seen:
            seen[start] = price
    return {s: p for s, p in seen.items() if p is not None}


def _local(day: date, hour: int, zone: tzinfo) -> datetime:
    return datetime(day.year, day.month, day.day, hour, tzinfo=zone).astimezone(UTC)


def _windows(
    prices: Mapping[datetime, float], day: date, zone: tzinfo, *, not_before: datetime
) -> dict:
    earliest = max(_local(day, EARLIEST_START_H, zone), not_before)
    latest_end = _local(day, LATEST_END_H, zone)
    late_from = _local(day, LATE_START_H, zone)
    comfort_from = _local(day, COMFORT_START_H, zone)
    comfort_to = _local(day, COMFORT_END_H, zone)

    candidates: list[tuple[datetime, float]] = []
    for start in sorted(prices):
        if start < earliest or start + WASH_DURATION > latest_end:
            continue
        quarters = [prices.get(start + i * QUARTER) for i in range(_WASH_QUARTERS)]
        if any(p is None for p in quarters):
            continue  # gap: never interpolate a missing price
        candidates.append((start, sum(quarters) * _KWH_PER_QUARTER))
    if not candidates:
        return {}
    baseline = _r4(sum(c for _, c in candidates) / len(candidates))

    def cheapest(pool: list[tuple[datetime, float]]) -> dict | None:
        if not pool:
            return None
        start, cost = min(pool, key=lambda c: (round(c[1], 9), c[0]))
        cost = _r4(cost)
        return {
            "start": start.astimezone(zone).isoformat(),
            "end": (start + WASH_DURATION).astimezone(zone).isoformat(),
            "cost": cost,
            "baseline": baseline,
            "saving": _r4(baseline - cost),
        }

    pools = {
        "free": candidates,
        "late": [c for c in candidates if c[0] >= late_from],
        "comfort": [
            c for c in candidates if c[0] >= comfort_from and c[0] + WASH_DURATION <= comfort_to
        ],
    }
    out = {}
    for key, pool in pools.items():
        window = cheapest(pool)
        if window is not None:
            out[key] = window
    return out


# ---------------------------------------------------------------------------------------------
# usage versus routine
# ---------------------------------------------------------------------------------------------


def _power(value: object) -> float | None:
    f = _finite(value)
    if f is None or f < -NOISE_FLOOR_W or f > MAX_PLAUSIBLE_W:
        return None
    return max(0.0, f)


def _parse_utc(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    if dt.utcoffset() is None:
        return None
    return dt.astimezone(UTC)


def _median(values: list[float]) -> float:
    s = sorted(values)
    m = len(s) // 2
    return s[m] if len(s) % 2 else (s[m - 1] + s[m]) / 2.0


def _connect(db_path: str | Path) -> sqlite3.Connection:
    """Read-only connection; never creates the file."""
    uri = Path(db_path).resolve().as_uri() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True, timeout=1.0)
    con.execute("PRAGMA query_only = ON")
    return con


def _same_class(a: date, b: date) -> bool:
    return (a.weekday() >= 5) == (b.weekday() >= 5)


def _history_starts(start: datetime, zone: tzinfo) -> list[datetime]:
    """UTC starts of the same local hour on earlier comparable days (DST-safe)."""
    start_local = start.astimezone(zone)
    wall = start_local.time().replace(tzinfo=None)
    out = []
    for k in range(1, LOOKBACK_DAYS + 1):
        d = start_local.date() - timedelta(days=k)
        if not _same_class(d, start_local.date()):
            continue
        local = datetime.combine(d, wall, tzinfo=zone)
        utc = local.astimezone(UTC)
        if utc.astimezone(zone).replace(tzinfo=None) != local.replace(tzinfo=None):
            continue  # wall time does not exist that day (spring-forward gap)
        out.append(utc)
    return out


def _baseline(
    con: sqlite3.Connection, start: datetime, zone: tzinfo
) -> tuple[float, float, int] | None:
    """(typical kWh, scaled MAD kWh, days) for the hour starting at ``start``; None if sparse."""
    starts = _history_starts(start, zone)
    if len(starts) < MIN_HISTORY_DAYS:
        return None
    lo, hi = min(starts), max(starts) + timedelta(hours=1)
    rows = con.execute(
        "SELECT slot_start, mean_non_ev_load_w, mean_solar_w, samples, coverage, flags "
        "FROM observations WHERE slot_start >= ? AND slot_start < ?",
        (lo.isoformat(), hi.isoformat()),
    ).fetchall()
    keys = ("slot_start", "mean_non_ev_load_w", "mean_solar_w", "samples", "coverage", "flags")
    clean = clean_observations([dict(zip(keys, r, strict=True)) for r in rows], need_solar=False)
    hours = []
    for s in starts:
        loads = [clean.get(s + i * QUARTER) for i in range(4)]
        if all(v is not None for v in loads):
            hours.append(sum(load for load, _ in loads) * 0.25 / 1000.0)
    if len(hours) < MIN_HISTORY_DAYS:
        return None
    typical = _median(hours)
    mad = _median([abs(h - typical) for h in hours]) * _MAD_TO_SIGMA
    return typical, mad, len(hours)


def _cached_baseline(
    con: sqlite3.Connection, db_path: str | Path, start: datetime, zone: tzinfo
) -> tuple[float, float, int] | None:
    key = (str(db_path), str(zone), start.isoformat())
    now = _clock()
    with _cache_lock:
        hit = _cache.get(key)
        if hit is not None and hit[0] > now:
            return hit[1]
    value = _baseline(con, start, zone)
    with _cache_lock:
        if len(_cache) >= _CACHE_MAX:
            for k in sorted(_cache, key=lambda k: _cache[k][0])[: len(_cache) - _CACHE_MAX + 1]:
                del _cache[k]
        _cache[key] = (now + CACHE_TTL_S, value)
    return value


def _actual(con: sqlite3.Connection, start: datetime, end: datetime) -> float | None:
    """kWh excluding the car over [start, end) from today's samples; None if stale or sparse."""
    rows = con.execute(
        "SELECT ts, non_ev_load_w FROM derived_samples WHERE ts >= ? AND ts < ?",
        (start.isoformat(), end.isoformat()),
    ).fetchall()
    quarters: list[list[float]] = [[] for _ in range(4)]
    readings: dict[datetime, float] = {}
    for ts, load_w in rows:
        dt, w = _parse_utc(ts), _power(load_w)
        if dt is None or w is None or not start <= dt < end:
            continue
        # A replay cannot fill a measurement gap or weight one timestamp twice.
        if readings.setdefault(dt, w) != w:
            return None
    for dt, w in readings.items():
        quarters[int((dt - start) / QUARTER)].append(w)
    if any(not q for q in quarters):
        return None
    times = sorted(readings)
    gaps = sorted(
        g for a, b in zip(times, times[1:], strict=False) if (g := (b - a).total_seconds()) > 0
    )
    if not gaps:
        return None
    # Lower-quartile gap ≈ recorder cadence: robust to jitter, and unlike the median it is not
    # stretched by the very dropouts the coverage check must catch.
    expected = (end - start).total_seconds() / gaps[len(gaps) // 4]
    if len(times) < MIN_HOUR_COVERAGE * expected:
        return None
    return sum(sum(q) / len(q) for q in quarters) * 0.25 / 1000.0


def _usage(db_path: str | Path | None, now: datetime, zone: tzinfo) -> dict | None:
    if not db_path:
        return None
    local_now = now.astimezone(zone)
    end = local_now.replace(minute=0, second=0, microsecond=0).astimezone(UTC)
    start = end - timedelta(hours=1)
    if start.astimezone(zone).date() != local_now.date():
        return None  # no complete hour today yet
    try:
        con = _connect(db_path)
    except (sqlite3.Error, OSError, ValueError):
        return None
    try:
        actual = _actual(con, start, end)
        if actual is None:
            return None
        base = _cached_baseline(con, db_path, start, zone)
    except sqlite3.Error:
        return None
    finally:
        con.close()
    if base is None:
        return None
    typical, mad, days = base
    band = max(UNUSUAL_MIN_KWH, _MAD_K * mad)
    return {
        "actual": round(actual, 3) + 0.0,
        "typical": round(typical, 3) + 0.0,
        "samples": days,
        "start": start.astimezone(zone).isoformat(),
        "end": end.astimezone(zone).isoformat(),
        "unusual": abs(actual - typical) > band,
    }
