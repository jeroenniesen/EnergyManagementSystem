"""Battery cycles from history (homeowner review gap 6).

Counts equivalent full cycles (EFC) from the never-purged `daily_energy` rollups, with the same
EFC formula the planner's cycle budget uses (`planner.budgets.equivalent_full_cycles`). The rollup
is built from 15-minute slot means, so charge and discharge flips inside one slot cancel out:
the total is a lower bound, not a device counter. State of health is not shown: the Indevolt
OpenData surface EMS probes reports no SOH value.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, timedelta
from typing import Any

from ems.planner.budgets import equivalent_full_cycles

# Typical LFP home-battery cycle rating; shown as a yardstick, not as this battery's warranty.
DEFAULT_WARRANTY_CYCLES = 6000
MIN_DAYS_FOR_PROJECTION = 30
# Days EMS watched for less than this share count toward the total but not toward the pace.
FULL_DAY_COVERAGE = 0.8


def _kwh(value: Any) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return max(0.0, float(value))
    return 0.0


def summarise(rows: Iterable[Mapping[str, Any]], *, today: date, usable_kwh: float,
              warranty_cycles: float) -> dict:
    """`rows` = daily_energy rows ({"date", "battery_charge_kwh", "battery_discharge_kwh",
    "coverage"}). Leading days without any battery energy (history from before the battery) are
    skipped; today is not counted (still running)."""
    days: list[tuple[date, float, bool]] = []
    for row in rows:
        try:
            day = date.fromisoformat(str(row.get("date")))
        except ValueError:
            continue
        if day >= today:
            continue
        efc = equivalent_full_cycles(_kwh(row.get("battery_charge_kwh")),
                                     _kwh(row.get("battery_discharge_kwh")), usable_kwh)
        cov = row.get("coverage")
        full = not isinstance(cov, (int, float)) or float(cov) >= FULL_DAY_COVERAGE
        days.append((day, efc, full))
    days.sort()
    while days and days[0][1] <= 0.0:
        days.pop(0)
    total = sum(e for _, e, _ in days)
    full_days = [e for _, e, f in days if f]
    pace = sum(full_days) / len(full_days) if full_days else None
    recent_from = today - timedelta(days=30)
    out: dict[str, Any] = {
        "total_efc": round(total, 1),
        "days_counted": len(days),
        "full_days": len(full_days),
        "since": days[0][0].isoformat() if days else None,
        "avg_per_day": round(pace, 2) if pace is not None else None,
        "last_30_days_efc": round(sum(e for d, e, _ in days if d >= recent_from), 1),
        "warranty_cycles": warranty_cycles,
        "warranty_used": round(total / warranty_cycles, 4) if warranty_cycles > 0 else None,
        "years_to_warranty": None,
    }
    if len(full_days) >= MIN_DAYS_FOR_PROJECTION and warranty_cycles > 0 and pace:
        left = max(0.0, warranty_cycles - total)
        out["years_to_warranty"] = round(left / (pace * 365), 1)
    return out
