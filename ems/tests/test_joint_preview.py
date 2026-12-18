import itertools
from datetime import UTC, datetime, timedelta
from random import Random
from zoneinfo import ZoneInfo

import pytest

from ems.planner.joint_preview import Goal, Quarter, compare

T = datetime(2026, 12, 18, 2, tzinfo=ZoneInfo("Europe/Amsterdam"))
Q = timedelta(minutes=15)


def test_two_goals_share_capacity_and_conflict_is_explicit():
    car, home = Goal(18000, T + 20 * Q), Goal(4000, T + 10 * Q)
    for cap, missing in ((1500, 0), (500, 2000)):
        slots = [
            Quarter(T + i * Q, 2750, 1000, 2250 if i < 8 else cap, 0, 0.15 if i < 8 else 0.25, 0.05)
            for i in range(12)
        ]
        result = compare(slots, car, home)
        assert result.missing_wh == missing
        if missing:
            assert not result.slots and result.marginal_eur is None
        else:
            assert sum(s.car_wh for s in result.slots) == 18000
            assert sum(s.battery_wh for s in result.slots if s.start + Q <= home.deadline) == 4000
            assert result.marginal_eur == pytest.approx(3.70)
            assert all(s.grid_wh + s.solar_wh == s.car_wh + s.battery_wh for s in result.slots)


def test_surplus_is_used_once_and_limit_is_hard():
    slots = [Quarter(T, 2000, 1000, 2000, 1000, 0.4, 0.06)]
    g = Goal(1000, T + Q)
    assert compare(slots, g, g, import_limit_eur=0.39).missing_wh == 1000
    result = compare(slots, g, g)
    assert result.slots[0].solar_wh == result.slots[0].grid_wh == 1000
    assert result.marginal_eur == pytest.approx(0.46)
    assert compare([Quarter(T, 2000, 1000, 2000, 1000, None, 0.06)], g, g).missing_wh == 1000


def test_dst_and_bad_inputs():
    zone = ZoneInfo("Europe/Amsterdam")
    start = datetime(2026, 10, 25, 0, 45, tzinfo=UTC)
    slots = [Quarter((start + i * Q).astimezone(zone), 1, 0, 1, 0, -0.05, 0) for i in range(2)]
    g = Goal(2, (start + 2 * Q).astimezone(zone))
    assert compare(slots, g, Goal(0, T)).missing_wh == 0
    for bad in (
        slots[::-1],
        slots * 2,
        [Quarter(T, 1, 1, 2, 1, -0.05, 0)],
        [Quarter(T, 1, 1, -1, 0, 0, 0)],
        [Quarter(T, 1, 1, 1, 0, float("nan"), 0)],
    ):
        with pytest.raises(ValueError):
            compare(bad, Goal(1, T + Q), Goal(1, T + Q))


def test_small_cases_match_exhaustive_search():
    rng = Random(26)
    for _ in range(180):
        car = Goal(rng.randrange(6), T + rng.randrange(1, 4) * Q)
        home = Goal(rng.randrange(6), T + rng.randrange(1, 4) * Q)
        slots = [
            Quarter(
                T + i * Q,
                rng.randrange(4),
                rng.randrange(4),
                rng.randrange(4),
                rng.randrange(3),
                rng.choice([0, 0.1, 0.3]),
                -0.01,
            )
            for i in range(3)
        ]
        result = compare(slots, car, home)
        choices = []
        for q in slots:
            a = q.car_wh if q.start + Q <= car.deadline else 0
            b = q.battery_wh if q.start + Q <= home.deadline else 0
            choices.append(
                [(x, y) for x in range(a + 1) for y in range(b + 1) if x + y <= q.shared_wh]
            )
        candidates = []
        for split in itertools.product(*choices):
            a, b = map(sum, zip(*split, strict=True))
            if a > car.required_wh or b > home.required_wh:
                continue
            cost = sum(
                (min(x + y, q.surplus_wh) * q.export_eur + max(0, x + y - q.surplus_wh) * q.buy_eur)
                / 1000
                for (x, y), q in zip(split, slots, strict=True)
            )
            candidates.append((car.required_wh + home.required_wh - a - b, cost))
        missing, cost = min(candidates)
        assert result.missing_wh == missing
        if not missing:
            assert result.marginal_eur == pytest.approx(cost)
            assert sum(s.car_wh for s in result.slots) == car.required_wh
            assert sum(s.battery_wh for s in result.slots) == home.required_wh
