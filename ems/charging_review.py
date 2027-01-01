"""Read-only comparison of frozen EMS plans with declared Tibber charging.

Keep these profile and assessment rules stdlib-only for use on older installations.
The input is the operator's car-plan response. The result contains aggregates only.
Neither a positive difference nor a confirmed departure proves EMS can control a car.
"""

import argparse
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
        and start < deadline
        and start <= observed <= deadline
        and deadline - observed <= timedelta(minutes=15)
        and _number(pct)
        and _number(goal)
        and 0 <= pct <= 100
        and 0 < goal <= 100
    ):
        return "unknown"
    return "confirmed" if pct >= goal else "below"


def assessment(row, deadline):
    """Separate evidence about the goal from eligibility for cost comparison."""
    confirmation = _confirmation(row, deadline)
    reason = row.get("reason")
    if reason is not None:
        return confirmation, reason
    if confirmation != "confirmed":
        return confirmation, "goal"
    if not all(_number(row.get(k)) for k in ("measured_eur", "planned_eur")):
        return confirmation, "price"
    return confirmation, None


def usable_sample(row):
    """Additional evidence for learning, only after comparison eligibility."""
    start = row.get("start_pct")
    efficiency = row.get("efficiency_pct")
    watts = row.get("active_w")
    energy = row.get("charger_kwh")
    return (
        _number(efficiency)
        and 70 <= efficiency <= 100
        and _number(start)
        and 0 <= start <= row["level_pct"] - 10
        and _number(watts)
        and watts > 150
        and _number(energy)
        and energy > 0
    )


def _cents(value):
    return int((Decimal(str(value)) * 100).to_integral_value(rounding=ROUND_HALF_UP))


def _evaluate(parallel):
    """Use only the current installation and the server's own rolling window."""
    profile = parallel["profile"]
    days = profile["days"]
    if parallel["declared"] is not True or not isinstance(days, int) or days != 28:
        raise ValueError("No current trial")
    levels = Counter()
    excluded = Counter()
    seen = set()
    differences = []
    actual = plan = samples = 0
    adaptive = []
    paired = []
    excluded_candidate = Counter()
    revision_exclusions = Counter()
    for row in parallel["sessions"]:
        age = row.get("age_days")
        if row.get("matched") is not True or type(age) is not int or not 0 <= age < days:
            continue
        deadline = _instant(row.get("departure"))
        if not deadline or deadline in seen:
            raise ValueError("Invalid or duplicate departure")
        seen.add(deadline)
        confirmation, reason = assessment(row, deadline)
        levels[confirmation] += 1
        if reason is not None:
            excluded[reason if reason in REASONS else "gap"] += 1
        else:
            measured, planned = _cents(row["measured_eur"]), _cents(row["planned_eur"])
            samples += usable_sample(row)
            actual += measured
            plan += planned
            differences.append(measured - planned)
            candidate = row.get("candidate") or {}
            if (not candidate.get("reason") and _number(candidate.get("cost_eur"))
                    and _number(candidate.get("solar_kwh"))):
                paired.append((measured, planned, _cents(candidate["cost_eur"]),
                               candidate["solar_kwh"], row.get("measured_solar")))
            else:
                why = candidate.get("reason")
                excluded_candidate[why if why in REASONS else "missing"] += 1
            second = row.get("rolling")
            if second and not second.get("reason") and _number(second.get("cost_eur")):
                adaptive.append((measured, planned, _cents(second["cost_eur"])))
            elif second:
                why = second.get("reason")
                revision_exclusions[why if why in REASONS else "gap"] += 1

    if type(profile["departures"]) is not int or len(seen) != profile["departures"]:
        raise ValueError("Incomplete trial archive")
    return samples, dict(
        confirmed=levels["confirmed"],
        below=levels["below"],
        unknown=levels["unknown"],
        **(dict(rolling=dict(
            count=len(adaptive), measured=sum(x[0] for x in adaptive) if adaptive else None,
            initial=sum(x[1] for x in adaptive) if adaptive else None,
            revised=sum(x[2] for x in adaptive) if adaptive else None,
            excluded=dict(sorted(revision_exclusions.items())),
        )) if adaptive or revision_exclusions else {}),
        **(dict(candidate=dict(
            count=len(paired), measured=sum(x[0] for x in paired) if paired else None,
            initial=sum(x[1] for x in paired) if paired else None,
            trial=sum(x[2] for x in paired) if paired else None,
            cheaper=sum(x[2]<x[0] for x in paired), dearer=sum(x[2]>x[0] for x in paired),
            solar_wh=round(1000*sum(x[3] for x in paired)) if paired else None,
            measured_solar_wh=round(1000*sum(x[4] for x in paired))
                if paired and all(_number(x[4]) for x in paired) else None,
            excluded=dict(sorted(excluded_candidate.items())),
        )) if paired or set(excluded_candidate) - {"missing"} else {}),
        compared=len(differences),
        cheaper=sum(v > 0 for v in differences),
        dearer=sum(v < 0 for v in differences),
        measured_cents=actual if differences else None,
        planned_cents=plan if differences else None,
        excluded=dict(sorted(excluded.items())),
    )


def evaluate(parallel):
    return _evaluate(parallel)[1]


# This helper also runs standalone on an older Mini. Never echo arbitrary values,
# including translated messages, identifiers or private installation details.
_CAPTURE = frozenset(
    "saved restoring disabled paused access reader charger unseen ended started meter fuse "
    "source link soc departure met plug counter override error known prices battery horizon "
    "provisional quality changed forecast plan waiting both single phases circuit limit".split()
)
_CHECKS = ("charger", "battery", "meter", "balance", "joulo", "trial")


def audit(data):
    """Recheck counters from one operator snapshot. No device or network access."""
    if data.get("can_operate") is not True:
        raise ValueError("Operator snapshot required")
    parallel = data["parallel"]
    if type(parallel["declared"]) is not bool or type(parallel["tracking"]) is not bool:
        raise ValueError("Invalid trial status")
    capture = parallel.get("capture") or {}
    checks = (data.get("installation_check") or {}).get("items", [])
    statuses = {c["id"]: c["status"] for c in checks}
    summary = dict(
        declared=parallel["declared"],
        tracking=parallel["tracking"],
        capture={
            k: capture.get(k) if capture.get(k) in _CAPTURE else None
            for k in ("code", "missed_code")
        },
        installation={
            k: statuses.get(k) if statuses.get(k) in ("ok", "wait", "warn") else None
            for k in _CHECKS
        },
        profile=None,
    )
    if not parallel["declared"] or not parallel.get("profile"):
        return summary
    p = parallel["profile"]
    samples, outcome = _evaluate(parallel)
    compared = outcome["compared"]
    if any(type(p[k]) is not int or p[k] < 0 for k in ("samples", "comparable", "sessions")):
        raise ValueError("Invalid counts")
    if (p["minimum"], p["review_minimum"]) != (5, 10):
        raise ValueError("Unsupported thresholds")
    known = p.get("scope_known")
    # Legacy profiles used different eligibility rules. Missing evidence is
    # neither agreement nor a discrepancy with this independent computation.
    consistent = None
    if type(known) is bool and p.get("evaluation") is not None:
        consistent = (
            (known or not p["departures"])
            and samples == p["samples"]
            and compared == p["comparable"]
            and p["learned"] is (samples >= 5)
            and p["review"] is (samples >= 5 and compared >= 10)
            and p["evaluation"] == outcome
        )
    summary["profile"] = dict(
        days=28,
        scope_known=known if type(known) is bool else None,
        sessions=p["sessions"],
        departures=p["departures"],
        samples=samples,
        minimum=5,
        comparable=compared,
        review_minimum=10,
        samples_needed=max(0, 5 - samples),
        comparisons_needed=max(0, 10 - compared),
        consistent=consistent,
        enough_for_review=consistent is True and known is True and samples >= 5 and compared >= 10,
        equal=compared - outcome["cheaper"] - outcome["dearer"],
        difference_cents=(
            outcome["measured_cents"] - outcome["planned_cents"] if compared else None
        ),
        evaluation=outcome,
    )
    return summary


def main(argv=()):
    """Offline helper for an operator on a pre-53 installation. Never print raw input."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--audit", action="store_true", help="Include trial and installation checks"
    )
    args = parser.parse_args(argv)
    try:
        data = json.load(sys.stdin)
        if data.get("can_operate") is not True:
            raise ValueError
        result = audit(data) if args.audit else evaluate(data["parallel"])
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        raise SystemExit("Geen volledige vergelijking beschikbaar voor deze beheerder.") from None
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main(sys.argv[1:])
