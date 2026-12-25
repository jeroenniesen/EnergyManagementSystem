"""Offline coordination of verified AC charge profiles. No device I/O or control intents.

Energy is stored in 1/4000 Wh, so even a fractional Wh at a given efficiency carries
between quarters. Costs use integer micro-euros/kWh times W, relative to the same house
without discretionary charging. All clock arithmetic runs on the UTC timeline.
"""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import cast

from ems.sources.charger import Reading, State, has_home_balancer

Phases = tuple[int, int, int]  # W in site phase order
ZERO: Phases = (0, 0, 0)
STEP = timedelta(minutes=15)
UNIT = 4000
MAX_TRANSITIONS = 3_000_000
MAX_STATES = 25_000
WEEK_QUARTERS = 7 * 96 + 4  # Up to seven local days including a fall-back hour.


@dataclass(frozen=True)
class Demand:
    stored_wh: int
    target_wh: int
    capacity_wh: int
    deadline: datetime
    levels: tuple[Phases, ...]  # verified stable setpoints, excluding off
    min_w: int
    max_w: int
    efficiency_permille: int
    price_cap: int | None = None  # micro-euro/kWh, imports only
    pause_quarters: int = 0  # minimum idle interval after stopping
    cooldown: int = 0  # remaining idle quarters at the planning boundary
    running: bool = False


@dataclass(frozen=True)
class Connection:
    state: State
    observed_at: datetime
    authorized: bool
    verified: bool
    max_w: int  # current effective limit, not a nominal nameplate value

    per_phase_w: int | None = None
    active_phases: int | None = None
    recovery_phase_w: int | None = None  # conditional scenario, never an immediate setpoint
    has_balancer: bool = False
    balancer_limits_w: Phases | None = None  # verified whole-home import limits per phase

    @classmethod
    def from_meter(
        cls,
        reading: Reading | None,
        observed_at: datetime | None,
        *,
        authorized: bool,
        verified: bool,
        active_phases: int,
        conservative_voltage: int,
        settings: Mapping[str, object] | None = None,
        balancer_limits_w: Phases | None = None,
        verified_phase_ma: int | None = None,  # independently confirmed hard ceiling per phase
    ) -> "Connection | None":
        """The observed current limit may reduce an independently verified vehicle limit.

        Neither the cable state nor the metered power grants authorization. Phase mapping
        and a conservative voltage bound must be provided by the installation profile.
        """
        if (
            reading is None
            or observed_at is None
            or reading.errors
            or reading.warnings
            or type(reading.effective_ma) is not int
            or reading.effective_ma < 0
            or (
                verified_phase_ma is not None
                and (type(verified_phase_ma) is not int or verified_phase_ma <= 0)
            )
            or type(active_phases) is not int
            or active_phases not in (1, 2, 3)
            or type(reading.phase_count) is not int
            or not active_phases <= reading.phase_count <= 3
            or type(conservative_voltage) is not int
            or conservative_voltage <= 0
            or active_phases > 1
            and (
                reading.forced_single
                or reading.force_single_allowed
                and reading.forced_single is None
            )
        ):
            return None
        if balancer_limits_w is not None:
            _phases(balancer_limits_w)
        current = reading.effective_ma
        if reading.requested_ma is not None and (
            type(reading.requested_ma) is not int or current > reading.requested_ma
        ):
            return None  # inconsistent snapshot
        recovery = None
        if verified_phase_ma is not None:
            current = min(current, verified_phase_ma)
            if balancer_limits_w is not None and reading.home_limit(settings) == "confirmed":
                ceiling = min(verified_phase_ma, cast(int, reading.requested_ma))
                if ceiling > current:
                    recovery = ceiling * conservative_voltage // 1000
        if not current and not recovery:
            return None
        return cls(
            reading.state,
            observed_at,
            authorized,
            verified,
            current * conservative_voltage * active_phases // 1000,
            current * conservative_voltage // 1000,
            active_phases,
            recovery,
            reading.household_limited or has_home_balancer(settings),
            balancer_limits_w,
        )


@dataclass(frozen=True)
class Interval:
    start: datetime
    house: Phases  # excluding battery and EV
    solar: Phases
    phase_limits: Phases  # remaining installation constraints expressed in W/phase
    car_limit_w: int  # zero also represents a resident or operator block
    home_limit_w: int
    buy: int | None
    sell: int
    discharge: Phases = ZERO  # fixed, preverified supply to the house only


@dataclass(frozen=True)
class Step:
    start: datetime
    car_w: int
    battery_w: int  # negative for the fixed house supply
    grid: Phases  # signed net import on each phase
    incremental_eur: float


@dataclass(frozen=True)
class Option:
    car_missing_wh: int
    battery_missing_wh: int
    cost_eur: float
    steps: tuple[Step, ...]


@dataclass(frozen=True)
class Result:
    status: str
    plan: Option | None = None
    car_first: Option | None = None
    battery_first: Option | None = None
    latest_start: datetime | None = None  # latest first charge for the two goals together


def _utc(stamp: datetime) -> datetime:
    if stamp.utcoffset() is None:
        raise ValueError("An offset is required")
    return stamp.astimezone(UTC)


def _nonnegative(*values: int) -> None:
    if any(type(n) is not int or n < 0 for n in values):
        raise ValueError("Expected whole non-negative units")


def _phases(p: Phases) -> None:
    if not isinstance(p, tuple) or len(p) != 3:
        raise ValueError("Three site phases required, unused phases are zero")
    _nonnegative(*p)


def _validate(d: Demand) -> None:
    _nonnegative(
        d.stored_wh,
        d.target_wh,
        d.capacity_wh,
        d.min_w,
        d.max_w,
        d.efficiency_permille,
        d.pause_quarters,
        d.cooldown,
    )
    if not (
        0 < d.efficiency_permille <= 1000
        and 0 < d.min_w <= d.max_w
        and max(d.stored_wh, d.target_wh) <= d.capacity_wh
        and not (d.running and d.cooldown)
        and type(d.running) is bool
    ):
        raise ValueError("Invalid charge profile")
    if d.price_cap is not None and type(d.price_cap) is not int:
        raise ValueError("Invalid import limit")
    for p in d.levels:
        _phases(p)
        if not d.min_w <= sum(p) <= d.max_w:
            raise ValueError("Unverified charge level")
    if len({tuple(w > 0 for w in p) for p in d.levels}) > 1:
        raise ValueError("Phase switching requires a separately verified profile")
    if not d.levels or len(d.levels) > 16:
        raise ValueError("Use 1 to 16 verified power levels")


def _levels(d: Demand, start: datetime, limit: int):
    if start + STEP > _utc(d.deadline):
        return (ZERO,)
    return (ZERO, *(p for p in d.levels if sum(p) <= limit))


def _choices(
    q: Interval,
    car: Demand,
    home: Demand,
    connection: Connection,
    wear: int,
    discharge_efficiency: int,
):
    for p in (q.house, q.solar, q.phase_limits, q.discharge):
        _phases(p)
    _nonnegative(q.car_limit_w, q.home_limit_w)
    if type(q.sell) is not int or (q.buy is not None and type(q.buy) is not int):
        raise ValueError("Tariffs must be integer micro-euros per kWh")
    start = _utc(q.start)
    out = sum(q.discharge)
    base = tuple(h - s - b for h, s, b in zip(q.house, q.solar, q.discharge, strict=True))
    net = sum(base)
    if out and (net < 0 or start + STEP > _utc(home.deadline)):
        return  # do not export stored energy or erode a completed goal
    surplus = max(0, -net)
    for a in _levels(car, start, min(connection.max_w, q.car_limit_w)):
        if connection.per_phase_w is not None and max(a) > connection.per_phase_w:
            continue
        if any(a) and connection.active_phases is not None:
            if sum(w > 0 for w in a) != connection.active_phases:
                continue
        for b in _levels(home, start, q.home_limit_w):
            aw, bw = sum(a), sum(b)
            if out and (aw or bw):
                continue  # never discharge into the car or charge and discharge at once
            grid = tuple(x + y + z for x, y, z in zip(base, a, b, strict=True))
            if any(abs(x) > limit for x, limit in zip(grid, q.phase_limits, strict=True)):
                continue
            # The charger can apply a tighter whole-home import threshold than the
            # installation. Check the net load including the proposed battery once.
            # When its threshold is unknown, never assume simultaneous headroom.
            if aw and connection.balancer_limits_w is not None:
                if any(
                    load > cap for load, cap in zip(grid, connection.balancer_limits_w, strict=True)
                ):
                    continue
            elif aw and bw and connection.has_balancer:
                continue
            # Allocate surplus once, first to loads whose import caps rule out grid power.
            blocked = sum(
                w
                for w, d in ((aw, car), (bw, home))
                if q.buy is None or d.price_cap is not None and q.buy > d.price_cap
            )
            if blocked > surplus:
                continue
            used = min(aw + bw, surplus)
            cost = used * q.sell + (aw + bw - used) * (q.buy or 0) + bw * wear
            # Round fixed discharge losses up so the reserve never gains a rounding credit.
            drain = (out * 1_000_000 + discharge_efficiency - 1) // discharge_efficiency
            yield (
                Step(start, aw, bw - out, grid, cost / 4e9),
                cost,
                aw * car.efficiency_permille,
                bw * home.efficiency_permille - drain,
            )


def _cooldown(previous: int, charging: bool, pause: int) -> int:
    # -1 = charging, 0 = free, positive = unavailable for that many quarters.
    if charging:
        return -1
    return max(0, (pause if previous == -1 else previous) - 1)


def _missing(goal: int, actual: int) -> int:
    return max(0, goal - actual + UNIT - 1) // UNIT


def coordinate(
    now: datetime,
    intervals: list[Interval],
    *,
    battery: Demand,
    car: Demand | None = None,
    connection: Connection | None = None,
    reserve_wh: int = 0,
    wear: int = 0,
    discharge_efficiency: int = 1000,
    prefer_surplus: bool = False,
    week_ahead: bool = False,
) -> Result:
    """Recompute from current stored energy. Never substitute this result for the live plan.

    The absence of a usable EV leaves the existing battery plan and manual car advice alone.
    The two conflict options are counterfactuals, never implicit permission to relax a limit.
    """
    now = _utc(now)
    if (
        car is None
        or connection is None
        or connection.verified is not True
        or connection.authorized is not True
        or connection.state not in (State.CONNECTED, State.CHARGING)
        or not timedelta(0) <= now - _utc(connection.observed_at) < timedelta(seconds=90)
        or type(connection.max_w) is not int
        or connection.max_w < 0
        or (not connection.max_w and not connection.recovery_phase_w)
    ):
        return Result("independent")
    _validate(car)
    _validate(battery)
    _nonnegative(reserve_wh, wear, discharge_efficiency)
    if not 0 < discharge_efficiency <= 1000 or reserve_wh > battery.capacity_wh:
        raise ValueError("Invalid battery constraints")
    if car.stored_wh >= car.target_wh:
        return Result("independent")
    if not intervals or len(intervals) > (WEEK_QUARTERS if prefer_surplus or week_ahead else 192):
        return Result("unavailable")
    first = _utc(intervals[0].start)
    if (
        not now <= first < now + STEP
        or first.minute % 15
        or first.second
        or first.microsecond
        or any(_utc(q.start) != first + i * STEP for i, q in enumerate(intervals))
    ):
        raise ValueError("Expected consecutive UTC quarters starting at the next boundary")

    # Keep a feasible plan at the present limit even if waiting for more power
    # could be cheaper. A second scenario is informative only, never a command.
    fixed = _solve(
        intervals,
        car,
        battery,
        connection,
        connection,
        reserve_wh,
        wear,
        discharge_efficiency,
        prefer_surplus,
    )
    limit = connection.recovery_phase_w
    if (
        fixed.status not in ("conflict", "incomplete")
        or not limit
        or not connection.active_phases
        or not connection.has_balancer
        or connection.balancer_limits_w is None
        or len(intervals) < 2
    ):
        return fixed
    later = replace(connection, max_w=limit * connection.active_phases, per_phase_w=limit)
    projected = _solve(
        intervals,
        car,
        battery,
        connection,
        later,
        reserve_wh,
        wear,
        discharge_efficiency,
        prefer_surplus,
    )
    if projected.status != "feasible":
        return fixed
    # Do not advertise a latest safe start that depends on unobserved relief.
    return Result("conditional", plan=projected.plan)


def _solve(
    intervals: list[Interval],
    car: Demand,
    battery: Demand,
    connection: Connection,
    later: Connection,
    reserve_wh: int,
    wear: int,
    discharge_efficiency: int,
    prefer_surplus: bool,
    switch_profile: bool = False,
) -> Result:
    first = _utc(intervals[0].start)
    c_goal = car.target_wh * UNIT
    b_goal = max(reserve_wh, battery.target_wh) * UNIT
    # Keep one cheapest path per reachable state, plus the latest possible first
    # charge across ALL paths to that state. Its prefix need not be the cheapest.
    initial = (
        car.stored_wh * UNIT,
        battery.stored_wh * UNIT,
        -1 if car.running else car.cooldown,
        -1 if battery.running else battery.cooldown,
    )
    horizon = len(intervals)
    # Rank by site import first only in the solar-first simulation. The unchanged
    # cost objective remains the tie breaker. Prefer earlier surplus on equal prices.
    # For separately verified switchable profiles cp encodes -1 or -3 while
    # charging. Returning to zero requires the verified full idle interval.
    phase_count = {sum(p): sum(w > 0 for w in p) for p in car.levels}
    states: dict[tuple, tuple] = {initial: ((0, 0, 0, 0), (), horizon)}
    remaining = MAX_TRANSITIONS
    menu = [
        list(_choices(q, car, battery, connection if i == 0 else later, wear, discharge_efficiency))
        for i, q in enumerate(intervals)
    ]
    if not all(menu):
        return Result("unavailable")
    # Account for fixed house withdrawals still to come before the battery deadline.
    # Otherwise a battery already at target would be prevented from topping up in time.
    needed = [b_goal] * (horizon + 1)
    for i in reversed(range(horizon)):
        needed[i] = needed[i + 1] - min(0, menu[i][0][3])
    for i, choices in enumerate(menu):
        remaining -= len(states) * len(choices)
        if remaining < 0:
            return Result("unavailable")
        following: dict[tuple, tuple] = {}
        for (c, b, cp, bp), (cost, path, latest) in states.items():
            for step, price, dc, db in choices:
                if dc and (cp > 0 or c >= c_goal or c + dc > car.capacity_wh * UNIT):
                    continue
                next_cp = _cooldown(-1 if cp < 0 else cp, dc > 0, car.pause_quarters)
                if dc and switch_profile:
                    next_cp = -phase_count[step.car_w]
                    if cp < 0 and cp != next_cp:
                        continue
                if db > 0 and (bp > 0 or b >= needed[i] or b + db > battery.capacity_wh * UNIT):
                    continue
                if db < 0 and b + db < reserve_wh * UNIT:
                    continue
                key = (
                    c + dc,
                    b + db,
                    next_cp,
                    _cooldown(bp, db > 0, battery.pause_quarters),
                )
                start = i if latest == horizon and (dc or db > 0) else latest
                net = sum(step.grid)
                flexible = step.car_w + max(0, step.battery_w)
                solar = min(flexible, max(0, flexible - net))
                rank = (
                    cost[0] + (max(0, net) if prefer_surplus else 0),
                    cost[1] + price,
                    cost[2] + (i * solar if prefer_surplus else 0),
                    cost[3] + int(dc > 0 and cp >= 0) + int(db > 0 and bp >= 0),
                )
                prev = following.get(key)
                if prev is None:
                    if len(following) >= MAX_STATES:
                        return Result("unavailable")
                    following[key] = rank, path + (step,), start
                elif rank < prev[0]:
                    following[key] = rank, path + (step,), max(prev[2], start)
                elif start > prev[2]:
                    following[key] = prev[0], prev[1], start
        if not following:
            return Result("unavailable")
        states = following

    def choose(home_first: bool) -> Option:
        def score(item):
            (c, b, _, _), (cost, _, _) = item
            gaps = (max(0, c_goal - c), max(0, b_goal - b))
            return (gaps[::-1] if home_first else gaps, cost, c + b)

        (c, b, _, _), (cost, path, _) = min(states.items(), key=score)
        return Option(_missing(c_goal, c), _missing(b_goal, b), cost[1] / 4e9, path)

    best = choose(False)
    if best.car_missing_wh or best.battery_missing_wh:
        # A truncated forecast is not evidence that the actual deadline will be missed.
        end = first + horizon * STEP
        if end < max(_utc(car.deadline), _utc(battery.deadline)):
            return Result("incomplete")
        return Result("conflict", car_first=best, battery_first=choose(True))
    latest = max(v[2] for (c, b, _, _), v in states.items() if c >= c_goal and b >= b_goal)
    return Result("feasible", plan=best, latest_start=_utc(intervals[latest].start))
