"""Vacation mode (homeowner review gap 3).

The resident enters the days they are away (`away.start`..`away.end`, local dates, inclusive).
While away the house only uses its always-on base load, so the planner's load forecast for those
slots drops to that base load: EMS buys less from the grid for an evening nobody is home. The car
advice pauses by default (`away.pause_car_advice`): EMS never commands the car, it only stops
advising "plug in now". Everything else (validator, guardrails, fail-safe) is unchanged; a lower
load forecast only ever means less grid charging, never more.

Pure functions; the settings dict is the effective settings.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

START_KEY = "away.start"
END_KEY = "away.end"
PAUSE_CAR_KEY = "away.pause_car_advice"
MAX_DAYS = 60
# No learned profile yet: a typical NL fridge/router/standby base load.
DEFAULT_BASE_W = 150.0


def _parse(value: Any) -> date | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def window_error(start: Any, end: Any) -> str | None:
    """Validation for the two settings together (None = fine). Both empty = off."""
    s_txt, e_txt = str(start or "").strip(), str(end or "").strip()
    if not s_txt and not e_txt:
        return None
    s, e = _parse(s_txt), _parse(e_txt)
    if s is None or e is None:
        return "enter both dates as YYYY-MM-DD"
    if e < s:
        return "the last day is before the first day"
    if (e - s).days + 1 > MAX_DAYS:
        return f"at most {MAX_DAYS} days"
    return None


def window(settings: Mapping[str, Any]) -> tuple[date, date] | None:
    s, e = _parse(settings.get(START_KEY)), _parse(settings.get(END_KEY))
    if s is None or e is None or e < s:
        return None
    return s, e


def is_away(settings: Mapping[str, Any], when: datetime, tz: ZoneInfo) -> bool:
    w = window(settings)
    if w is None:
        return False
    day = when.astimezone(tz).date()
    return w[0] <= day <= w[1]


def car_advice_paused(settings: Mapping[str, Any], now: datetime, tz: ZoneInfo) -> bool:
    return bool(settings.get(PAUSE_CAR_KEY, True)) and is_away(settings, now, tz)


def base_load_w(profile: Any) -> float:
    """The house's always-on load: the lowest learned hourly mean (overnight), else a default."""
    by_hour = getattr(profile, "by_hour", None) or {}
    values = [float(v) for v in by_hour.values() if v is not None and float(v) > 0]
    return min(values) if values else DEFAULT_BASE_W


def apply(settings: Mapping[str, Any], tz: ZoneInfo, load: Mapping[datetime, float],
          profile: Any) -> dict[datetime, float]:
    """The load forecast with away slots lowered to the base load (never raised)."""
    if window(settings) is None:
        return dict(load)
    base = base_load_w(profile)
    return {s: (min(w, base) if is_away(settings, s, tz) else w) for s, w in load.items()}


def status(settings: Mapping[str, Any], now: datetime, tz: ZoneInfo) -> dict | None:
    """For the dashboard: the window while it is coming up (≤ 14 days) or running; None else."""
    w = window(settings)
    if w is None:
        return None
    today = now.astimezone(tz).date()
    if today > w[1] or (w[0] - today) > timedelta(days=14):
        return None
    active = w[0] <= today <= w[1]
    return {
        "start": w[0].isoformat(),
        "end": w[1].isoformat(),
        "active": active,
        "days_until": max(0, (w[0] - today).days),
        "pause_car_advice": bool(settings.get(PAUSE_CAR_KEY, True)),
    }


def days(settings: Mapping[str, Any]) -> Iterable[date]:
    w = window(settings)
    if w is None:
        return []
    return [w[0] + timedelta(days=i) for i in range((w[1] - w[0]).days + 1)]
