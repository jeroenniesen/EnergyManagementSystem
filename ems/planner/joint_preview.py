"""Offline feasibility and marginal cost for two charging goals. Never a dispatch plan.

Whole AC Wh in a complete 15-minute interval. Inputs already exclude house use, reserves,
losses (targets must include them), unauthorized time and unsafe phase combinations.
A divisible-energy relaxation cannot promise real start times or minimum charging currents.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from math import isfinite


@dataclass(frozen=True)
class Goal:
    required_wh: int
    deadline: datetime


@dataclass(frozen=True)
class Quarter:
    start: datetime
    car_wh: int
    battery_wh: int
    shared_wh: int
    surplus_wh: int
    buy_eur: float | None  # per kWh, None means no imports
    export_eur: float  # foregone export per kWh


@dataclass(frozen=True)
class Allocation:
    start: datetime
    car_wh: int
    battery_wh: int
    solar_wh: int
    grid_wh: int


@dataclass(frozen=True)
class Preview:
    missing_wh: int
    marginal_eur: float | None
    slots: tuple[Allocation, ...]


def _instant(value: datetime) -> datetime:
    if value.utcoffset() is None:
        raise ValueError("An offset is required")
    return value.astimezone(UTC)


def _energy(*values: int) -> None:
    if any(type(n) is not int or n < 0 for n in values):
        raise ValueError("Expected whole non-negative Wh")


def compare(
    quarters: list[Quarter], car: Goal, battery: Goal, *, import_limit_eur: float | None = None
) -> Preview:
    """Fill the cheapest usable tranches first, leaving ownership flexible until the end.

    A chosen total x in a quarter forces at least max(0, x - battery_cap) into the car
    and vice versa. Together with the shared cap and the two demand limits these are
    the complete feasibility constraints for two divisible loads. Delay the split to
    prevent a flexible car slot from taking the battery's only pre-deadline opportunity.
    """
    _energy(car.required_wh, battery.required_wh)
    car_due, home_due = _instant(car.deadline), _instant(battery.deadline)
    if import_limit_eur is not None and not isfinite(import_limit_eur):
        raise ValueError("Invalid import limit")
    previous_end = None
    pieces: list[tuple[float, int, int]] = []
    caps = []
    for i, q in enumerate(quarters):
        _energy(q.car_wh, q.battery_wh, q.shared_wh, q.surplus_wh)
        start = _instant(q.start)
        if previous_end is not None and start < previous_end:
            raise ValueError("Repeated, overlapping or unordered quarters")
        end = previous_end = start + timedelta(minutes=15)
        a = q.car_wh if end <= car_due else 0
        b = q.battery_wh if end <= home_due else 0
        caps.append((a, b))
        cap = min(q.shared_wh, a + b)
        solar = min(q.surplus_wh, cap)
        if not isfinite(q.export_eur) or (q.buy_eur is not None and not isfinite(q.buy_eur)):
            raise ValueError("Invalid tariff")
        if solar:
            pieces.append((q.export_eur, i, solar))
        if q.buy_eur is not None and (import_limit_eur is None or q.buy_eur <= import_limit_eur):
            if solar and solar < cap and q.export_eur > q.buy_eur:
                raise ValueError("Non-convex import/export prices require a different model")
            if cap > solar:
                pieces.append((q.buy_eur, i, cap - solar))

    chosen = [0] * len(quarters)
    remaining = car.required_wh + battery.required_wh
    car_free, battery_free = car.required_wh, battery.required_wh
    cost = 0.0
    for price, i, amount in sorted(pieces):
        a, b = caps[i]
        x = chosen[i]
        take = min(remaining, amount, max(0, b - x) + car_free, max(0, a - x) + battery_free)
        car_free -= max(0, take - max(0, b - x))
        battery_free -= max(0, take - max(0, a - x))
        chosen[i] += take
        remaining -= take
        cost += price * take / 1000

    if remaining:
        # No silent preference between residents' goals.
        return Preview(remaining, None, ())
    slots = []
    for q, (a, b), x in zip(quarters, caps, chosen, strict=True):
        if not x:
            continue
        mandatory = max(0, x - b)
        extra = min(car_free, min(x, a) - mandatory)
        car_free -= extra
        vehicle = mandatory + extra
        solar = min(q.surplus_wh, x)
        slots.append(Allocation(q.start, vehicle, x - vehicle, solar, x - solar))
    return Preview(0, cost, tuple(slots))
