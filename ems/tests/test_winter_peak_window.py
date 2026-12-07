"""Winter discharge must cover the dear peak, not stop in the middle of it.

Night 6→7 Dec 2026: the plan discharged 07:30–08:30 and then held, while
08:30–09:15 were the expensive quarters (top €0.965 at 08:45) and the evening
was cheaper. Evening reserve walked the morning forward, so the dear tail was
the part that got held.
"""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from ems.domain import BatteryIntent
from ems.planner.projection import BatteryModel, apply_evening_reserve, project_energy
from ems.planner.rule_based import PlannerConfig, plan_rule_based
from ems.planner.schedule import Plan, PlanSlot
from ems.sources.prices import PriceSlot

AMS = ZoneInfo("Europe/Amsterdam")
DAY = datetime(2026, 12, 7, 0, 0, tzinfo=AMS)
NOW = datetime(2026, 12, 7, 7, 0, tzinfo=AMS)
DISCHARGE = BatteryIntent.DISCHARGE_FOR_LOAD
EVENING_HOLD = "Ochtend ingehouden voor avondpiek"


def _price(dt: datetime) -> float:
    mins = dt.hour * 60 + dt.minute
    if mins < 7 * 60:
        return 0.20
    if mins < 8 * 60 + 30:
        return 0.78  # cheaper shoulder into the peak
    if mins < 9 * 60 + 30:
        return 0.96  # the selected expensive window
    if mins < 17 * 60:
        return 0.50
    if mins < 21 * 60:
        return 0.62  # evening, above break-even, cheaper than the morning peak
    return 0.12


def _prices() -> list[PriceSlot]:
    return [
        PriceSlot(DAY + i * timedelta(minutes=15), _price(DAY + i * timedelta(minutes=15)))
        for i in range(96)
    ]


def _plan(soc: float, *, shoulder_w: float = 1200.0, peak_w: float = 1200.0):
    prices = _prices()

    def load_of(slots: list[PriceSlot]) -> dict[datetime, float]:
        out: dict[datetime, float] = {}
        for p in slots:
            mins = p.start.hour * 60 + p.start.minute
            if 7 * 60 <= mins < 8 * 60 + 30:
                out[p.start] = shoulder_w
            elif 8 * 60 + 30 <= mins < 9 * 60 + 30:
                out[p.start] = peak_w
            elif 17 * 60 <= mins < 21 * 60:
                out[p.start] = 1200.0
            else:
                out[p.start] = 100.0
        return out

    return plan_rule_based(
        prices, NOW, PlannerConfig(), soc_pct=soc, load_w_by=load_of(prices),
        usable_kwh=10.8, reserve_soc_pct=5.0, max_charge_w=4000.0, max_discharge_w=4000.0,
    )


def _at(plan, hour: int, minute: int):
    start = datetime(2026, 12, 7, hour, minute, tzinfo=AMS)
    return next(s for s in plan.slots if s.start == start)


def test_limited_morning_energy_discharges_the_dear_peak_not_the_shoulder():
    """SoC covers only part of the morning. Keep 08:30–09:15; hold the cheaper lead-in."""
    plan = _plan(65.0)
    peak = [_at(plan, h, m) for h, m in ((8, 30), (8, 45), (9, 0), (9, 15))]
    assert all(s.intent is DISCHARGE for s in peak)
    shoulder = [_at(plan, h, m) for h, m in ((7, 0), (7, 15), (7, 30), (7, 45))]
    assert any(s.intent is BatteryIntent.HOLD_RESERVE and s.reason == EVENING_HOLD
               for s in shoulder)
    assert _at(plan, 17, 0).intent is DISCHARGE
    # Same energy budget: do not discharge more morning slots than the forward walk did.
    morning = [
        s for s in plan.slots
        if s.start < datetime(2026, 12, 7, 9, 30, tzinfo=AMS)
        and s.intent is DISCHARGE
    ]
    assert len(morning) <= 6


def test_ample_morning_energy_still_discharges_the_whole_peak():
    plan = _plan(95.0)
    for hour, minute in ((7, 0), (8, 0), (8, 30), (9, 0), (9, 15)):
        assert _at(plan, hour, minute).intent is DISCHARGE


def test_heavier_cheap_shoulder_does_not_cut_the_expensive_tail():
    """2000 W at €0.78 must not outrank 800 W at €0.96. Rank by price, not price × kWh."""
    plan = _plan(65.0, shoulder_w=2000.0, peak_w=800.0)
    peak = [_at(plan, h, m) for h, m in ((8, 30), (8, 45), (9, 0), (9, 15))]
    assert all(s.intent is DISCHARGE for s in peak)
    shoulder = [_at(plan, h, m) for h, m in ((7, 0), (7, 15), (7, 30))]
    assert any(s.intent is BatteryIntent.HOLD_RESERVE and s.reason == EVENING_HOLD
               for s in shoulder)


def test_discharge_budget_does_not_cross_a_grid_charge():
    """A setpoint-limited charge between two runs must not fund the later, dearer run.

    The chronological walk discharges the cheap morning and holds 14:00, because the
    midday charge refills only back to its setpoint. Moving that spent energy onto
    14:00 leaves the evening short: the charge does not store the kilowatt-hours
    that were held in the morning.
    """
    day = datetime(2026, 12, 7, tzinfo=AMS)

    def at(hour: int, minute: int) -> datetime:
        return day.replace(hour=hour, minute=minute)

    slots: list[PlanSlot] = []
    price: dict[datetime, float] = {}
    load: dict[datetime, float] = {}

    def add(start: datetime, intent: BatteryIntent, eur: float, watts: float, **kw) -> None:
        slots.append(PlanSlot(start, intent, "canned", **kw))
        price[start] = eur
        load[start] = watts

    t = at(7, 0)
    while t < at(8, 0):
        add(t, DISCHARGE, 0.42, 2000.0)
        t += timedelta(minutes=15)
    t = at(12, 0)
    while t < at(13, 0):
        add(t, BatteryIntent.GRID_CHARGE_TO_TARGET, 0.20, 100.0, target_soc=55.0)
        t += timedelta(minutes=15)
    t = at(14, 0)
    while t < at(14, 45):
        add(t, DISCHARGE, 0.92, 2000.0)
        t += timedelta(minutes=15)
    t = at(17, 0)
    while t < at(19, 0):
        add(t, DISCHARGE, 0.60, 1900.0)
        t += timedelta(minutes=15)

    plan = Plan(created_at=at(7, 0), slots=tuple(slots), strategy="winter", target_soc=55.0)
    common = dict(
        start_soc_pct=55.0, load_w_by=load, usable_kwh=10.0, reserve_soc_pct=10.0,
        max_charge_w=4000.0, max_discharge_w=4000.0, round_trip_efficiency=0.9,
        site_tz=AMS,
    )
    walked = apply_evening_reserve(plan, **common)
    shifted = apply_evening_reserve(plan, price_by=price, **common)
    model = BatteryModel(10.0, 4000.0, 4000.0, 0.9, 10.0)

    def soc_entering(p: Plan, start: datetime) -> float:
        projected = project_energy(
            p.slots, start_soc_pct=55.0, solar_w_by={}, load_w_by=load,
            model=model, charge_target_soc_pct=55.0,
        )
        prev = 55.0
        for row in projected:
            if row.start == start:
                return prev
            prev = row.soc_pct
        raise AssertionError(f"missing slot {start}")

    evening = at(17, 0)
    assert soc_entering(shifted, evening) >= soc_entering(walked, evening) - 0.2
    for slot in shifted.slots:
        if slot.start.hour == 14:
            assert slot.intent is BatteryIntent.HOLD_RESERVE
