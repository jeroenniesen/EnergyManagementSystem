"""Read-only comparison of frozen EMS plans with declared Tibber charging.

The input is the operator's car-plan response. The result contains aggregates only.
Neither a positive difference nor a confirmed departure proves EMS can control a car.
"""

import json
import math
import sys
from collections import Counter
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

REASONS = {"goal", "gap", "energy", "limit", "changed", "price", "battery"}


def _instant(value):
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value)
        return dt.astimezone(UTC) if dt.tzinfo else None
    except (ValueError, OverflowError):
        return None


def _number(value):
    return type(value) in (float, int) and math.isfinite(value)


def _confirmation(row, deadline):
    observed = _instant(row.get("level_at"))
    start = _instant(row.get("start"))
    pct, goal = row.get("level_pct"), row.get("target")
    if not (
        start
        and observed
        and start <= observed <= deadline
        and deadline - observed <= timedelta(minutes=15)
        and _number(pct)
        and _number(goal)
        and 0 <= pct <= 100
        and 0 < goal <= 100
    ):
        return "unknown"
    return "confirmed" if pct >= goal else "below"


def _cents(value):
    return int((Decimal(str(value)) * 100).to_integral_value(rounding=ROUND_HALF_UP))


def evaluate(parallel):
    """Use only the current installation and the server's own rolling window."""
    profile = parallel["profile"]
    days = profile["days"]
    if parallel["declared"] is not True or not isinstance(days, int) or days != 28:
        raise ValueError("No current trial")
    levels = Counter()
    excluded = Counter()
    seen = set()
    differences = []
    actual = plan = 0
    for row in parallel["sessions"]:
        age = row.get("age_days")
        if row.get("matched") is not True or type(age) is not int or not 0 <= age < days:
            continue
        deadline = _instant(row.get("departure"))
        if not deadline or deadline in seen:
            raise ValueError("Invalid or duplicate departure")
        seen.add(deadline)
        confirmation = _confirmation(row, deadline)
        levels[confirmation] += 1
        reason = row.get("reason")
        if reason is not None:
            excluded[reason if reason in REASONS else "gap"] += 1
        elif confirmation != "confirmed":
            excluded["goal"] += 1
        elif not all(_number(row.get(k)) for k in ("measured_eur", "planned_eur")):
            excluded["price"] += 1
        else:
            measured, planned = _cents(row["measured_eur"]), _cents(row["planned_eur"])
            actual += measured
            plan += planned
            differences.append(measured - planned)
    if len(seen) != profile["departures"]:
        raise ValueError("Incomplete trial archive")
    return dict(
        confirmed=levels["confirmed"],
        below=levels["below"],
        unknown=levels["unknown"],
        compared=len(differences),
        cheaper=sum(v > 0 for v in differences),
        dearer=sum(v < 0 for v in differences),
        measured_cents=actual if differences else None,
        planned_cents=plan if differences else None,
        excluded=dict(sorted(excluded.items())),
    )


def main():
    """Offline helper for an operator on a pre-53 installation. Never print raw input."""
    try:
        data = json.load(sys.stdin)
        if data.get("can_operate") is not True:
            raise ValueError
        result = evaluate(data["parallel"])
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        raise SystemExit("Geen volledige vergelijking beschikbaar voor deze beheerder.") from None
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
