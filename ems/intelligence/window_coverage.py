"""What the battery has to cover today, and what was measured (#130 rework, epic #482).

One read-only answer per season, built from the SAME forward projection the controller's plan
produces (so it cannot drift from what EMS will do):

- **winter** — the evening price peak (local 17:00–22:00, the same window as B-63 evening-peak
  coverage): expected household load, the part the battery delivers, the part bought from the grid.
- **summer** — the coming night (sunset → sunrise): the same split.

Next to it: what the house actually used in that same window over the last days (from raw
samples, EV excluded), so the resident can see whether the planner's expectation is realistic. A
drift note appears only when the expectation and the measurements disagree for several days.

Pure — no I/O, no writes. Never changes control.
"""
from __future__ import annotations

import math
import statistics
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from ems.sky import sun_times

SLOT_H = 0.25
PEAK_START_H, PEAK_END_H = 17, 22  # same evening window as ems.intelligence.peak_coverage
MEASURE_DAYS = 7
MIN_COVERAGE = 0.9      # a window with less sample coverage is skipped (outage ≠ quiet)
MAX_GAP_S = 900.0       # a longer gap is missing data, not zero load
EV_NOISE_W = 200.0      # same EV threshold as the B-63 load pairs
DRIFT_MIN_DAYS = 5
DRIFT_ABS_KWH = 1.0
DRIFT_REL = 0.25


@dataclass(frozen=True)
class Window:
    kind: str  # "evening_peak" | "night"
    start: datetime
    end: datetime


def _aware(ts: datetime) -> datetime:
    return ts if ts.tzinfo is not None else ts.replace(tzinfo=UTC)


def evening_window(day: date, tz: ZoneInfo) -> Window:
    start = datetime(day.year, day.month, day.day, PEAK_START_H, tzinfo=tz)
    end = datetime(day.year, day.month, day.day, PEAK_END_H, tzinfo=tz)
    return Window("evening_peak", start, end)


def night_window(day: date, tz: ZoneInfo, lat: float, lon: float) -> Window | None:
    """Sunset of `day` → sunrise of the next day; None in polar conditions."""
    _, sunset = sun_times(lat, lon, day, tz)
    sunrise, _ = sun_times(lat, lon, day + timedelta(days=1), tz)
    if sunset is None or sunrise is None:
        return None
    return Window("night", sunset, sunrise)


def current_window(season: str, now: datetime, tz: ZoneInfo, lat: float, lon: float
                   ) -> Window | None:
    """The window this card talks about: the one in progress, else the next one."""
    local = _aware(now).astimezone(tz)
    if season == "summer":
        for day in (local.date() - timedelta(days=1), local.date()):
            w = night_window(day, tz, lat, lon)
            if w is not None and now < w.end:
                return w
        return night_window(local.date() + timedelta(days=1), tz, lat, lon)
    w = evening_window(local.date(), tz)
    return w if now < w.end else evening_window(local.date() + timedelta(days=1), tz)


def past_windows(win: Window, tz: ZoneInfo, lat: float, lon: float,
                 days: int = MEASURE_DAYS) -> list[Window]:
    """The `days` completed windows of the same kind before `win`, oldest first."""
    first = win.start.astimezone(tz).date()
    out: list[Window] = []
    for back in range(days, 0, -1):
        d = first - timedelta(days=back)
        w = evening_window(d, tz) if win.kind == "evening_peak" else night_window(d, tz, lat, lon)
        if w is not None:
            out.append(w)
    return out


def expected_split(projected: Iterable, win: Window, now: datetime) -> dict:
    """Sum the forward projection over the (remaining) window: load, battery, grid, solar kWh.

    `projected` items carry `start`, `load_w`, `battery_w` (+ discharge), `grid_w` (+ import),
    `solar_w` — `ems.planner.projection.ProjectedSlot`. `covered_until` < window end means the
    price/plan horizon stops before the window ends (e.g. tomorrow's prices not published yet).
    """
    n_utc = _aware(now).astimezone(UTC)
    slot_now = n_utc.replace(minute=n_utc.minute - n_utc.minute % 15, second=0, microsecond=0)
    lo = max(win.start, slot_now)  # the slot in progress counts; ones that already ended do not
    load = battery = grid = solar = 0.0
    last_end: datetime | None = None
    n = 0
    for s in projected:
        start = _aware(s.start)
        if start < lo or start >= win.end:
            continue
        load += max(0.0, float(s.load_w)) * SLOT_H / 1000.0
        battery += max(0.0, float(s.battery_w)) * SLOT_H / 1000.0
        grid += max(0.0, float(s.grid_w)) * SLOT_H / 1000.0
        solar += max(0.0, float(s.solar_w)) * SLOT_H / 1000.0
        end = start + timedelta(minutes=15)
        last_end = end if last_end is None or end > last_end else last_end
        n += 1
    if n == 0:
        return {"available": False}
    # Grid in the window can include charging the pack; the house part is load − battery − solar.
    from_grid = max(0.0, min(grid, load - battery - min(solar, load)))
    return {
        "available": True,
        "load_kwh": round(load, 2),
        "battery_kwh": round(min(battery, load), 2),
        "grid_kwh": round(from_grid, 2),
        "solar_kwh": round(min(solar, load), 2),
        "covered_until": last_end.isoformat() if last_end else None,
        "partial": bool(last_end is not None and last_end < win.end),
    }


def _samples(rows: Iterable[dict]) -> list[tuple[datetime, float, float]]:
    """(ts, house load W excl. EV, house import W) per raw sample; malformed rows skipped."""
    out: dict[datetime, tuple[float, float]] = {}
    for row in rows:
        try:
            ts = _aware(datetime.fromisoformat(str(row["ts"])))
            grid = float(row.get("grid_power_w") or 0.0)
            solar = float(row.get("solar_power_w") or 0.0)
            battery = float(row.get("battery_power_w") or 0.0)
            ev = float(row.get("ev_power_w") or 0.0)
        except (KeyError, TypeError, ValueError):
            continue
        if not all(math.isfinite(v) for v in (grid, solar, battery, ev)):
            continue
        ev_w = ev if ev > EV_NOISE_W else 0.0
        house = grid + solar + battery - ev_w
        if house < 0:
            continue
        # The house's own import: what solar and a discharging battery did not supply. Grid power
        # that went INTO the battery (charging) or the car is not house import.
        out[ts] = (house, max(0.0, house - max(0.0, solar) - max(0.0, battery)))
    return sorted((t, h, g) for t, (h, g) in out.items())


def measured_windows(rows: Iterable[dict], windows: list[Window]) -> list[dict]:
    """Measured kWh per completed window (house load excl. EV + the part imported from the grid).
    Windows with < 90 % sample coverage are left out."""
    pts = _samples(rows)
    out: list[dict] = []
    for w in windows:
        seg = [p for p in pts if w.start <= p[0] <= w.end]
        load_j = grid_j = covered = 0.0
        for (t0, h0, g0), (t1, _, _) in zip(seg, seg[1:], strict=False):
            dt = (t1 - t0).total_seconds()
            if 0 < dt <= MAX_GAP_S:
                load_j += h0 * dt
                grid_j += g0 * dt
                covered += dt
        span = (w.end - w.start).total_seconds()
        if span <= 0 or covered / span < MIN_COVERAGE:
            continue
        scale = span / covered  # extrapolate the small uncovered share at the measured rate
        out.append({
            "start": w.start.isoformat(),
            "load_kwh": round(load_j * scale / 3.6e6, 2),
            "grid_kwh": round(grid_j * scale / 3.6e6, 2),
        })
    return out


def drift(expected_load_kwh: float | None, measured: list[dict]) -> str | None:
    """"higher" / "lower" when the measured median differs from the expectation by more than
    max(1 kWh, 25 %) over ≥ 5 measured windows; else None."""
    if expected_load_kwh is None or len(measured) < DRIFT_MIN_DAYS:
        return None
    med = statistics.median(m["load_kwh"] for m in measured)
    if abs(med - expected_load_kwh) <= max(DRIFT_ABS_KWH, DRIFT_REL * expected_load_kwh):
        return None
    return "higher" if med > expected_load_kwh else "lower"


def summarize(measured: list[dict]) -> dict | None:
    if not measured:
        return None
    loads = [m["load_kwh"] for m in measured]
    return {
        "days": len(measured),
        "median_load_kwh": round(statistics.median(loads), 1),
        "min_load_kwh": round(min(loads), 1),
        "max_load_kwh": round(max(loads), 1),
        "median_grid_kwh": round(statistics.median(m["grid_kwh"] for m in measured), 1),
    }


__all__ = [
    "Window", "current_window", "drift", "evening_window", "expected_split", "measured_windows",
    "night_window", "past_windows", "summarize",
]
