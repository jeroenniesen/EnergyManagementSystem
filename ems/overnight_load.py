"""Overnight-load self-calibration (#82 part 3): suggest `battery.overnight_load_kwh` from what the
house actually used at night. Suggest-first: this module only computes; the resident applies the
proposal with one tap through the normal (audited) settings write. Nothing here writes settings or
touches the battery.

The setting is read as "average night load × 12 h" by the planner (`summer_cfg.expected_load_w =
kWh / 12 h`), so the proposal normalises the measured AVERAGE night-time power to 12 h instead of
summing a 16-hour winter night. A winter measurement is still a winter value: the response says
which season the nights came from so the UI can explain it (user decision 08-12-2026: always
suggest, with that explanation).
"""
from __future__ import annotations

import math
import statistics
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from ems.sky import sun_times

NORMALISED_HOURS = 12.0
MIN_NIGHTS = 5
MAX_NIGHTS = 14
MAX_GAP_S = 900.0  # a gap longer than this is not integrated (missing data, not zero load)
MIN_COVERAGE = 0.9
_SETTING_MIN, _SETTING_MAX, _SETTING_STEP = 0.0, 50.0, 0.5


def night_windows(lat: float, lon: float, today: date, tz: ZoneInfo,
                  count: int = MAX_NIGHTS) -> list[tuple[datetime, datetime]]:
    """The last `count` complete nights (sunset of day d → sunrise of d+1) before `today`."""
    out: list[tuple[datetime, datetime]] = []
    for back in range(count, 0, -1):
        d = today - timedelta(days=back)
        _, sunset = sun_times(lat, lon, d, tz)
        sunrise, _ = sun_times(lat, lon, d + timedelta(days=1), tz)
        if sunset is not None and sunrise is not None and sunrise > sunset:
            out.append((sunset, sunrise))
    return out


def _points(rows: list[dict], field: str) -> list[tuple[datetime, float]]:
    pts: dict[datetime, float] = {}
    for row in rows:
        try:
            ts = datetime.fromisoformat(str(row["ts"]))
            value = float(row[field])
        except (KeyError, TypeError, ValueError):
            continue
        if ts.tzinfo is None or not math.isfinite(value):
            continue
        pts[ts] = max(0.0, value)
    return sorted(pts.items())


def nightly_average_w(
    rows: list[dict], windows: list[tuple[datetime, datetime]], *,
    field: str = "non_ev_load_w",
) -> list[dict]:
    """Average power per night from reconstructed samples. A night with < 90 % sample coverage is
    skipped (an outage night must not look like a quiet one). Pure."""
    pts = _points(rows, field)
    nights: list[dict] = []
    for start, end in windows:
        seg = [(t, w) for t, w in pts if start <= t <= end]
        if len(seg) < 2:
            continue
        energy_j = 0.0
        covered = 0.0
        for (t0, w0), (t1, _) in zip(seg, seg[1:], strict=False):
            dt = (t1 - t0).total_seconds()
            if 0 < dt <= MAX_GAP_S:
                energy_j += w0 * dt
                covered += dt
        span = (end - start).total_seconds()
        if span <= 0 or covered / span < MIN_COVERAGE:
            continue
        nights.append({
            "start": start.isoformat(), "hours": round(span / 3600.0, 1),
            "avg_w": round(energy_j / covered, 0),
        })
    return nights


def _round_setting(kwh: float) -> float:
    kwh = min(_SETTING_MAX, max(_SETTING_MIN, kwh))
    return round(round(kwh / _SETTING_STEP) * _SETTING_STEP, 1)


def suggest_overnight_load(nights: list[dict], configured_kwh: float) -> dict:
    """Proposal for `battery.overnight_load_kwh`. `suggest` is False with too few nights or when the
    proposal is within max(0.5 kWh, 15 %) of the configured value (no nagging over noise)."""
    out: dict = {
        "configured_kwh": round(float(configured_kwh), 1),
        "nights": len(nights),
        "min_nights": MIN_NIGHTS,
        "measured_avg_w": None,
        "night_hours": None,
        "season": None,
        "proposed_kwh": None,
        "suggest": False,
    }
    if len(nights) < MIN_NIGHTS:
        return out
    avg_w = statistics.median(float(n["avg_w"]) for n in nights)
    hours = statistics.mean(float(n["hours"]) for n in nights)
    proposed = _round_setting(avg_w * NORMALISED_HOURS / 1000.0)
    diff = abs(proposed - float(configured_kwh))
    out.update(
        measured_avg_w=round(avg_w),
        night_hours=round(hours, 1),
        # Long nights → winter-ish measurement; short → summer-ish; else in between.
        season="winter" if hours >= 13.0 else ("summer" if hours <= 10.0 else "shoulder"),
        proposed_kwh=proposed,
        suggest=diff >= max(0.5, 0.15 * float(configured_kwh)),
    )
    return out
