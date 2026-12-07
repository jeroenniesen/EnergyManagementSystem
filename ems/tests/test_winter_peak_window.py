"""Winter discharge must cover the dear peak, not stop in the middle of it.

Night 6→7 Dec 2026: the plan discharged 07:30–08:30 and then held, while
08:30–09:15 were the expensive quarters (top €0.965 at 08:45) and the evening
was cheaper. Evening reserve walked the morning forward, so the dear tail was
the part that got held.
"""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from ems.domain import BatteryIntent
from ems.planner.rule_based import PlannerConfig, plan_rule_based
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


def _load(prices: list[PriceSlot]) -> dict[datetime, float]:
    out: dict[datetime, float] = {}
    for p in prices:
        mins = p.start.hour * 60 + p.start.minute
        if 7 * 60 <= mins < 9 * 60 + 30 or 17 * 60 <= mins < 21 * 60:
            out[p.start] = 1200.0
        else:
            out[p.start] = 100.0
    return out


def _plan(soc: float):
    prices = _prices()
    return plan_rule_based(
        prices, NOW, PlannerConfig(), soc_pct=soc, load_w_by=_load(prices),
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
