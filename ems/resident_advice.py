"""One timely suggestion. Only use information already visible to this resident."""

from datetime import UTC, timedelta

from ems.charger_monitor import MAX_AGE
from ems.household_review import stamp, valid


def active(data):
    return (
        data.get("enabled")
        and not data.get("paused_for_away")
        and not (data.get("skip_today") or {}).get("active")
    )


def car_focus(data, now):
    if not active(data):
        return None
    journey = data.get("journey") or {}
    plan = journey.get("recommended") or {}
    car = data.get("soc") or {}
    charger = data.get("charger") or {}
    age = charger.get("age_s")
    if (
        car.get("stale")
        or not valid(car.get("soc_pct"))
        or data.get("needs_anchor")
        or not plan.get("ready_by")
        or not now < stamp(plan["ready_by"]) <= now + timedelta(days=7)
        or not valid(age)
        or not 0 <= age < MAX_AGE
        or charger.get("warning")
        or charger.get("state") not in ("connected", "charging", "unplugged")
        or not valid(plan.get("target_pct"))
        or car["soc_pct"] >= plan["target_pct"]
    ):
        return None
    if charger["state"] == "unplugged":
        return "plug"
    if not journey.get("home_complete") or not journey.get("solar_complete"):
        return None
    if plan.get("status") == "shortfall":
        return "risk"
    if (
        plan.get("status") != "planned"
        or not journey.get("prices_complete")
        or data.get("provisional_prices")
    ):
        return None
    if journey.get("limited"):
        return "limited"
    if (
        not journey.get("battery_may_supply_car")
        and valid(plan.get("solar_kwh"))
        and plan["solar_kwh"] >= 1
    ):
        return "solar"
    return None


def diagnosis(parallel):
    """Distinguish a missing prerequisite from an incomplete learning sample."""
    if not parallel.get("declared"):
        return None
    code = (parallel.get("capture") or {}).get("code")
    if code in ("disabled", "paused", "restoring"):
        return None
    if code in (
        "link",
        "soc",
        "counter",
        "meter",
        "reader",
        "access",
        "fuse",
        "charger",
        "source",
        "quality",
        "prices",
    ):
        return "setup"
    p = parallel.get("profile") or {}
    if not p.get("scope_known") or p.get("learned"):
        return None
    rows = sorted(
        (
            r
            for r in parallel.get("sessions", [])
            if r.get("matched") and isinstance(r.get("age_days"), int) and 0 <= r["age_days"] < 28
        ),
        key=lambda r: r["departure"],
        reverse=True,
    )[:3]
    if len(rows) < 3:
        return None
    if all(r.get("reason") in ("gap", "energy") for r in rows):
        return "meters"
    if all(r.get("departure_status") == "unknown" for r in rows):
        return "departure"
    if not p.get("samples") and all(
        not r.get("reason")
        and valid(r.get("start_pct"))
        and valid(r.get("level_pct"))
        and 0 <= r["level_pct"] - r["start_pct"] < 10
        for r in rows
    ):
        return "short"
    return None


def departure_warning(data, now, declared):
    if not declared or car_focus(data, now) != "risk":
        return None
    plan = data["journey"]["recommended"]
    end = stamp(plan["ready_by"])
    if (
        end - now.astimezone(UTC) > timedelta(hours=6)
        or not valid(plan.get("end_pct"))
        or plan["target_pct"] - plan["end_pct"] < 2
    ):
        return None
    return dict(
        key="ev_departure_risk",
        title="Controleer je vertrek in Tibber",
        body="Volgens de EMS-berekening is er mogelijk te weinig laadtijd. "
        "Controleer het doel en de vertrektijd in Tibber.",
        dedupe_key=f"ev_departure_risk:{int(end.timestamp())}",
    )


def confirm_risk(previous, risk, now):
    """Wait for persistent risk, also when the control cycle runs every minute."""
    key = risk["dedupe_key"]
    if previous and previous[0] == key:
        elapsed = now - previous[1]
        if timedelta(0) <= elapsed < timedelta(minutes=3):
            return previous, False
        if timedelta(minutes=3) <= elapsed <= timedelta(minutes=11):
            return (key, now), True
    return (key, now), False


def negative_window(slots, now, fee):
    """Only tomorrow's verified contiguous negative all-in hour, at most once."""
    from ems.detectors import _in_evening_window

    if not _in_evening_window(now) or not valid(fee):
        return None
    tomorrow = now.date() + timedelta(days=1)
    first = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    count = int(
        ((first + timedelta(days=1)).astimezone(UTC) - first.astimezone(UTC))
        / timedelta(minutes=15)
    )
    prices = {}
    for p in slots:
        at = p.start.astimezone(UTC)
        if (
            at in prices
            or not valid(p.eur_per_kwh)
            or at.astimezone(now.tzinfo).date() != tomorrow
            or any(x in str(getattr(p, "origin", "")).lower() for x in ("backup", "fixed", "mock"))
        ):
            return None
        prices[at] = p.eur_per_kwh + fee
    step = timedelta(minutes=15)
    times = [first.astimezone(UTC) + i * step for i in range(count)]
    if set(times) != set(prices):
        return None
    windows = [
        (sum(prices[t] for t in times[i : i + 4]), times[i])
        for i in range(count - 3)
        if all(prices[t] < 0 for t in times[i : i + 4])
    ]
    if not windows:
        return None
    start = min(windows)[1]
    a, b = start.astimezone(now.tzinfo), (start + 4 * step).astimezone(now.tzinfo)
    if a.utcoffset() != b.utcoffset():
        return None
    return dict(
        key="negative_hour",
        title="Een uur negatieve stroomprijzen",
        price_start=a.isoformat(),
        body=f"{a:%d-%m-%Y} · Van {a:%H:%M} tot {b:%H:%M} ligt de stroomprijs onder nul. "
        "Plan dan bijvoorbeeld de vaatwasser.",
        dedupe_key=f"price_opp:{tomorrow.isoformat()}",
    )
