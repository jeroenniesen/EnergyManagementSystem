"""Forecast-only household budget. No device, settings, clock or observation inputs.

The existing joint solver assigns verified charge levels. We then compare the same
schedule with one explicitly verified discharge level, using only excess opening
inventory. This is a conservative counterfactual, never an instruction to discharge.
"""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from ems.planner.joint import (
    UNIT,
    WEEK_QUARTERS,
    ZERO,
    Connection,
    Demand,
    Interval,
    Phases,
    _phases,
    coordinate,
)


class Budget(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    now: datetime
    intervals: tuple[Interval, ...] = Field(min_length=1, max_length=WEEK_QUARTERS)
    battery: Demand
    car: Demand | None
    connection: Connection | None
    reserve_wh: int = Field(ge=0)
    evening_wh: int = Field(ge=0)
    # Micro-euro per kWh of DC inventory. Wear is booked once, on withdrawal.
    stored_value: int = Field(ge=0)
    wear: int = Field(ge=0)
    discharge_efficiency: int = Field(gt=0, le=1000)
    # No extra discharge unless both the mode and the site-specific profile permit it.
    nightly_full: bool
    verified_supply: Phases | None = None


def car_energy(surplus_w, power_w, hours, buy, sell):
    """The house and scheduled battery have first claim on solar. Signed EUR/kWh."""
    solar = min(max(0, surplus_w), power_w) * hours / 1000
    grid = power_w * hours / 1000 - solar
    return dict(solar_kwh=solar, grid_kwh=grid, grid_eur=grid * buy, export_eur=solar * sell)


def _drain(watts, efficiency):
    # Same 1/4000 Wh units and conservative rounding as the joint solver.
    return (watts * 1_000_000 + efficiency - 1) // efficiency


def _bill(watts, slot):
    return watts * (slot.buy if watts >= 0 else slot.sell) / 4e9


def _supply_choices(data, steps):
    """An identical AC block per candidate lets us allocate scarce DC to highest value first."""
    supply = data.verified_supply
    battery = data.battery
    if (
        not supply
        or data.nightly_full
        or battery.running
        or battery.cooldown
        or battery.pause_quarters
    ):
        return {}
    watts = sum(supply)
    if not watts:
        return {}
    # Do not speculate on recharging. Protect the whole future house schedule,
    # including fixed withdrawals, even when the car has an earlier deadline.
    floor = max(data.reserve_wh, data.evening_wh, battery.target_wh)
    spare = (battery.stored_wh - floor) * UNIT - sum(
        _drain(sum(q.discharge), data.discharge_efficiency) for q in data.intervals
    )
    drain = _drain(watts, data.discharge_efficiency)
    if spare < drain:
        return {}
    candidates = []
    later = data.stored_value
    for i in reversed(range(len(steps))):
        q, step = data.intervals[i], steps[i]
        # Value the next unserved house kWh net of the wear it would incur.
        future = later
        if sum(q.house) > sum(q.solar) + sum(q.discharge):
            later = max(later, (q.buy * data.discharge_efficiency + 999) // 1000 - data.wear)
        if step.battery_w or not step.car_w or watts > q.home_limit_w:
            continue
        if data.connection.has_balancer and data.connection.balancer_limits_w is None:
            continue
        # The verified profile must displace grid energy for the car only.
        solar_left = max(0, sum(q.solar) - sum(q.house))
        if watts > step.car_w - solar_left:
            continue
        if any(w > max(0, grid) for w, grid in zip(supply, step.grid, strict=True)):
            continue
        # Score before rounding to cents. Include the value of the lower ending inventory.
        gain = watts * q.buy * 1000 - drain * (future + data.wear)
        if gain > 0:
            candidates.append((gain, i, future))
    selected = sorted(candidates, reverse=True)[: spare // drain]
    return {i: (future, gain / 4e12) for gain, i, future in selected}


def simulate(data: Budget) -> dict:
    """Compare AC purchase, export and storage in signed EUR. No ERE or fixed fees."""
    link = data.connection
    if not data.car or not link or not link.verified or not link.authorized:
        return {"status": "independent"}
    if link.active_phases not in (1, 3) or not link.per_phase_w or link.per_phase_w < 0:
        return {"status": "missing_phases"}
    if data.verified_supply is not None:
        _phases(data.verified_supply)
    if link.balancer_limits_w is not None:
        _phases(link.balancer_limits_w)
    if any(q.buy is None for q in data.intervals):
        return {"status": "missing_price"}
    reserve = max(data.reserve_wh, data.evening_wh)
    result = coordinate(
        data.now,
        list(data.intervals),
        battery=data.battery,
        car=data.car,
        connection=link,
        reserve_wh=reserve,
        discharge_efficiency=data.discharge_efficiency,
        week_ahead=True,
    )
    if result.status != "feasible":
        return {"status": result.status}
    if result.plan is None:
        return {"status": "unavailable"}
    steps = result.plan.steps
    selected = _supply_choices(data, steps)
    stored = data.battery.stored_wh * UNIT
    rows = []
    for i, (q, step) in enumerate(zip(data.intervals, steps, strict=True)):
        # Missing tariffs were rejected before solving. Keep that invariant local too.
        assert q.buy is not None
        supply = data.verified_supply if i in selected and data.verified_supply else ZERO
        transfer = sum(supply)
        charge = max(0, step.battery_w)
        grid = tuple(g - w for g, w in zip(step.grid, supply, strict=True))
        solar = sum(q.solar)
        house = sum(q.house)
        free = max(0, solar - house)
        # Mirror joint._choices: a car above its import cap must get solar first.
        cap = data.car.price_cap
        priority = step.car_w if cap is not None and q.buy > cap else 0
        solar_charge = min(max(0, free - priority), charge)
        car = car_energy(
            free - solar_charge, step.car_w - transfer, 0.25, q.buy / 1e6, q.sell / 1e6
        )
        withdrawn = _drain(transfer + sum(q.discharge), data.discharge_efficiency)
        stored += charge * data.battery.efficiency_permille - withdrawn
        future, gain = selected.get(i, (0, 0))
        # Costs of direct use and storage are alternatives, not extra bill items.
        stored_input = charge * data.battery.efficiency_permille
        acquisition = (solar_charge * q.sell + (charge - solar_charge) * q.buy) / 4e9
        rows.append(
            dict(
                start=step.start.isoformat(),
                grid_w=grid,
                house_w=house,
                solar_w=solar,
                solar_home_w=min(house, solar),
                solar_battery_w=solar_charge,
                car_w=step.car_w,
                battery_w=step.battery_w - transfer,
                stored_wh=stored / UNIT,
                car=car,
                battery_to_car_w=transfer,
                storage_input_eur=acquisition,
                stored_kwh_price_eur=acquisition * 4e6 / stored_input if stored_input else None,
                direct_solar_value_eur=min(house, solar) * (q.buy - q.sell) / 4e9,
                net_eur=_bill(sum(grid), q),
                reference_net_eur=_bill(sum(step.grid), q),
                wear_eur=withdrawn * data.wear / 4e12,
                inventory_eur=withdrawn * future / 4e12,
                advantage_eur=gain,
            )
        )
    return dict(
        status="simulation",
        quarters=rows,
        reference_net_eur=sum(r["reference_net_eur"] for r in rows),
        net_eur=sum(r["net_eur"] for r in rows),
        transfer_advantage_eur=sum(r["advantage_eur"] for r in rows),
        closing_wh=stored / UNIT,
    )
