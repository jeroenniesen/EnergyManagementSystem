from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from ems.domain import BatteryIntent
from ems.planner.rule_based import plan_rule_based
from ems.planner.schedule import Plan, PlanSlot
from ems.savings import estimate_daily_savings_eur
from ems.sources.prices import MockPriceSource, PriceSlot
from ems.tariffs import TariffPolicy

AMS = ZoneInfo("Europe/Amsterdam")
MIDNIGHT = datetime(2026, 6, 27, 0, 0, tzinfo=AMS)


def _arb_pair(charge: float = 0.10, peak: float = 0.40) -> tuple[Plan, dict]:
    """One charge + one discharge slot with a clear positive margin."""
    s0, s1 = MIDNIGHT, MIDNIGHT + timedelta(minutes=15)
    plan = Plan(
        created_at=MIDNIGHT,
        slots=(
            PlanSlot(s0, BatteryIntent.GRID_CHARGE_TO_TARGET, "charge"),
            PlanSlot(s1, BatteryIntent.DISCHARGE_FOR_LOAD, "discharge"),
        ),
    )
    return plan, {s0: charge, s1: peak}


def test_arbitrage_day_has_positive_savings():
    prices = MockPriceSource(AMS, clock=lambda: MIDNIGHT).slots()
    plan = plan_rule_based(prices, MIDNIGHT)
    by_start = {p.start: p.eur_per_kwh for p in prices}
    assert estimate_daily_savings_eur(plan, by_start) > 0


def test_no_trade_day_has_zero_savings():
    flat = [PriceSlot(MIDNIGHT + i * timedelta(minutes=15), 0.20) for i in range(96)]
    plan = plan_rule_based(flat, MIDNIGHT)
    by_start = {p.start: p.eur_per_kwh for p in flat}
    assert estimate_daily_savings_eur(plan, by_start) == 0.0


def test_thin_spread_killed_by_efficiency_and_wear_is_zero():
    # Discharge above charge but below charge/eff + degradation + risk -> 0 net (no overclaim).
    s0, s1 = MIDNIGHT, MIDNIGHT + timedelta(minutes=15)
    plan = Plan(
        created_at=MIDNIGHT,
        slots=(
            PlanSlot(s0, BatteryIntent.GRID_CHARGE_TO_TARGET, "charge"),
            PlanSlot(s1, BatteryIntent.DISCHARGE_FOR_LOAD, "discharge"),
        ),
    )
    by_start = {s0: 0.20, s1: 0.21}  # 0.21 < 0.20/0.9 + 0.05 + 0.02 = 0.292
    assert estimate_daily_savings_eur(plan, by_start) == 0.0


def test_savings_uses_effective_import_fee():
    prices = MockPriceSource(AMS, clock=lambda: MIDNIGHT).slots()
    plan = plan_rule_based(prices, MIDNIGHT)
    raw = {p.start: p.eur_per_kwh for p in prices}
    base = estimate_daily_savings_eur(plan, raw)
    with_fee = estimate_daily_savings_eur(
        plan, raw, tariff_policy=TariffPolicy(import_fee_eur_per_kwh=0.10))
    assert with_fee <= base


def test_load_based_savings_scales_with_house_load_not_fixed_kw():
    """W-B2: with a load profile, energy is house load × 15 min — not fixed 1.5 kW."""
    plan, by_start = _arb_pair()
    s1 = MIDNIGHT + timedelta(minutes=15)
    # Legacy fixed 1.5 kW × 0.25 h = 0.375 kWh → €0.08 on this pair.
    fixed = estimate_daily_savings_eur(plan, by_start)
    assert fixed == 0.08
    # 800 W house load → 0.2 kWh → 0.2/0.375 of the fixed figure.
    low = estimate_daily_savings_eur(
        plan, by_start, load_w_by={s1: 800.0}, max_discharge_w=4000.0,
    )
    assert low == 0.04
    # 3000 W → 0.75 kWh → twice the fixed figure.
    high = estimate_daily_savings_eur(
        plan, by_start, load_w_by={s1: 3000.0}, max_discharge_w=4000.0,
    )
    assert high == 0.16
    assert high > fixed > low


def test_load_based_savings_respects_max_discharge_cap():
    """W-B2: peak load above the power cap is clipped (evening-reserve / peak basis)."""
    plan, by_start = _arb_pair()
    s1 = MIDNIGHT + timedelta(minutes=15)
    # 8000 W load but 4000 W cap → 1.0 kWh AC (same as 4000 W load).
    capped = estimate_daily_savings_eur(
        plan, by_start, load_w_by={s1: 8000.0}, max_discharge_w=4000.0,
    )
    at_cap = estimate_daily_savings_eur(
        plan, by_start, load_w_by={s1: 4000.0}, max_discharge_w=4000.0,
    )
    assert capped == at_cap == 0.22
    # Missing slot in the profile → 0 W assumed → no credit for that discharge.
    missing = estimate_daily_savings_eur(
        plan, by_start, load_w_by={}, max_discharge_w=4000.0,
    )
    assert missing == 0.0


def test_without_load_profile_keeps_legacy_fixed_kw():
    """No profile → discharge_kw fallback (API / digests without a learned curve)."""
    plan, by_start = _arb_pair()
    assert estimate_daily_savings_eur(plan, by_start) == 0.08
    assert estimate_daily_savings_eur(plan, by_start, discharge_kw=3.0) == 0.16
