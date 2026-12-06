"""Expected EV exogenous load for winter UI / slot reasons (#181 / SPEC §4.5 / W-B1).

The learned house baseline deliberately excludes EV charging (`non_ev_load_w`). This module
estimates today's expected car import for **advice only** (plan slot reasons / Car UI). Winter
buy sizing must **not** use the estimate for shortfall / `n_charge` / `target_soc` — the house
battery cannot feed the car. It never commands a charger or the car (B-17 / #105 stays blocked;
see `docs/v2-ev-control.md`).

Priority (first match wins), fail-soft to 0 kWh when nothing is known:

1. Manual `expected_day_kwh` override (> 0)
2. Manual `day_hint` → typical `charge_kwh`
3. Day-type heuristic: today's weekday is enabled on the EV schedule → typical `charge_kwh`
   (when any schedule day is enabled, an off-day stops here — no same-weekday history fallback)
4. Same-weekday history median from `daily_energy.ev_kwh` (when enough significant samples;
   only when the schedule has no enabled days / default opt-out)

`skip_today` always wins (0 kWh) before the sources above.

Pure + unit-testable — callers supply history rows and settings; no I/O here.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from ems.ev_schedule import DAYS, parse_schedule

# Days with less EV than this are treated as non-EV for the same-weekday heuristic.
_SIGNIFICANT_EV_KWH = 5.0
_MIN_WEEKDAY_SAMPLES = 2


@dataclass(frozen=True)
class EvExogenousEstimate:
    """How much EV import (AC kWh) to surface as winter advisory today (not buy sizing)."""

    expected_kwh: float
    source: str  # manual | day_hint | schedule | same_weekday_history | skipped_today | none
    reason: str

    def to_dict(self) -> dict:
        return {
            "expected_kwh": round(self.expected_kwh, 2),
            "source": self.source,
            "reason": self.reason,
        }


def _none(reason: str = "no EV exogenous estimate") -> EvExogenousEstimate:
    return EvExogenousEstimate(expected_kwh=0.0, source="none", reason=reason)


def _schedule_has_enabled_day(schedule: dict) -> bool:
    """True when the operator opted any weekday on — schedule then owns EV-day signalling."""
    return any(bool((schedule.get(d) or {}).get("enabled")) for d in DAYS)


def _weekday_key(d: date) -> str:
    return DAYS[d.weekday()]


def _median_same_weekday_ev(
    daily_rows: list[dict],
    *,
    today: date,
    lookback_days: int = 28,
    min_samples: int = _MIN_WEEKDAY_SAMPLES,
    significant_kwh: float = _SIGNIFICANT_EV_KWH,
) -> float | None:
    """Median `ev_kwh` on the same weekday over recent history, or None if too sparse."""
    want = _weekday_key(today)
    values: list[float] = []
    for row in daily_rows:
        raw_date = row.get("date")
        raw_ev = row.get("ev_kwh")
        if not isinstance(raw_date, str) or raw_ev is None:
            continue
        try:
            d = date.fromisoformat(raw_date[:10])
            ev = float(raw_ev)
        except (TypeError, ValueError):
            continue
        if (today - d).days < 0 or (today - d).days > lookback_days:
            continue
        if d == today:  # don't use an incomplete today as a prior for itself
            continue
        if _weekday_key(d) != want:
            continue
        if ev >= significant_kwh:
            values.append(ev)
    if len(values) < min_samples:
        return None
    return float(statistics.median(values))


def estimate_ev_exogenous_kwh(
    *,
    now: datetime,
    tz: ZoneInfo,
    expected_day_kwh: float | None = None,
    day_hint: bool = False,
    typical_charge_kwh: float = 20.0,
    schedule_raw: str | dict | None = None,
    daily_ev_rows: list[dict] | None = None,
    skip_today: bool = False,
) -> EvExogenousEstimate:
    """Estimate today's expected EV import (AC kWh) for winter advisory reasons / UI.

    Never raises — corrupt inputs fail soft to 0 kWh with an explanatory `source="none"`.
    Callers must not use the result to inflate house-battery buy sizing (W-B1).
    """
    try:
        local_today = now.astimezone(tz).date()
    except Exception:
        return _none("invalid now/tz for EV exogenous estimate")

    if skip_today:
        return EvExogenousEstimate(
            expected_kwh=0.0,
            source="skipped_today",
            reason="Auto laadt vandaag niet (jouw keuze)",
        )

    typical = max(0.0, float(typical_charge_kwh or 0.0))

    # 1) Explicit manual kWh override (highest priority when positive).
    if expected_day_kwh is not None:
        try:
            manual = float(expected_day_kwh)
        except (TypeError, ValueError):
            manual = 0.0
        if manual > 0.0:
            return EvExogenousEstimate(
                expected_kwh=manual,
                source="manual",
                reason=f"EV load expected ~{manual:.0f} kWh (manual day override)",
            )

    # 2) Manual "EV day" toggle → typical charge size (advisory).
    if day_hint and typical > 0.0:
        return EvExogenousEstimate(
            expected_kwh=typical,
            source="day_hint",
            reason=f"EV load expected ~{typical:.0f} kWh (EV day hint)",
        )

    # 3) Day-type heuristic from the weekly charge schedule (enabled today ⇒ expect a charge).
    # When any weekday is opted in, the schedule owns EV-day signalling: an off-day does not
    # fall through to same-weekday history (W-B1: Tue schedule must not lose to Fri history).
    try:
        schedule = parse_schedule(schedule_raw)
        day = schedule.get(_weekday_key(local_today)) or {}
        if bool(day.get("enabled")) and typical > 0.0:
            return EvExogenousEstimate(
                expected_kwh=typical,
                source="schedule",
                reason=f"EV load expected ~{typical:.0f} kWh (schedule day)",
            )
        if _schedule_has_enabled_day(schedule):
            return _none("no EV day on today's schedule")
    except Exception:
        pass  # fail-soft — schedule is advisory only

    # 4) Same-weekday history from daily_energy.ev_kwh (default all-off schedule only).
    if daily_ev_rows:
        try:
            median = _median_same_weekday_ev(daily_ev_rows, today=local_today)
        except Exception:
            median = None
        if median is not None and median > 0.0:
            return EvExogenousEstimate(
                expected_kwh=median,
                source="same_weekday_history",
                reason=f"EV load expected ~{median:.0f} kWh (same-weekday history)",
            )

    return _none("no EV day signal (hint/schedule/history)")


def format_ev_load_reason(expected_kwh: float) -> str:
    """Canonical short reason fragment for plan slots / UI advice."""
    return f"EV load expected ~{expected_kwh:.0f} kWh"
