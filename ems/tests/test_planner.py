import hashlib
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from ems.domain import BatteryIntent
from ems.planner.reason import build_decision_reason
from ems.planner.rule_based import PlannerConfig, late_pack_charge_starts, plan_rule_based
from ems.planner.schedule import SLOT
from ems.sources.prices import MockPriceSource, PriceSlot

AMS = ZoneInfo("Europe/Amsterdam")
MIDNIGHT = datetime(2026, 6, 27, 0, 0, tzinfo=AMS)


def _flat(now, n=96, price=0.20):
    return [PriceSlot(start=now + i * timedelta(minutes=15), eur_per_kwh=price) for i in range(n)]


def _arbitrage_prices():
    return MockPriceSource(AMS, clock=lambda: MIDNIGHT).slots()


def test_mark_floor_holds_leaves_winter_arbitrage_structure_intact():
    """#312: floor-hold rewrite is a pure post-pass — planner output shape unchanged."""
    from ems.planner.projection import BatteryModel, mark_floor_holds, project_energy

    prices = _arbitrage_prices()
    plan = plan_rule_based(prices, MIDNIGHT + timedelta(hours=18), soc_pct=10.5)
    assert plan.slots
    model = BatteryModel(
        usable_kwh=10.0, max_charge_w=4000.0, max_discharge_w=4000.0,
        round_trip_efficiency=0.9, reserve_soc_pct=10.0,
    )
    load_by = {s.start: 1000.0 for s in plan.slots}
    proj = project_energy(
        plan.slots, start_soc_pct=10.5, solar_w_by={}, load_w_by=load_by, model=model,
    )
    marked = mark_floor_holds(plan, proj, 10.0, start_soc_pct=10.5)
    assert len(marked.slots) == len(plan.slots)
    for ps, ms, pj in zip(plan.slots, marked.slots, proj, strict=True):
        if pj.battery_w > 0:
            assert ms.intent is ps.intent  # real discharge — never floor-hold (#312 r1 / AC5)


def test_arbitrage_day_has_charge_discharge_and_hold():
    plan = plan_rule_based(_arbitrage_prices(), MIDNIGHT)
    intents = {s.intent for s in plan.slots}
    assert BatteryIntent.GRID_CHARGE_TO_TARGET in intents
    assert BatteryIntent.DISCHARGE_FOR_LOAD in intents
    assert BatteryIntent.HOLD_RESERVE in intents
    # Peak serve-load slots use homeowner "self-consumption:" — not bare "discharge:".
    peak = [s for s in plan.slots if s.intent is BatteryIntent.DISCHARGE_FOR_LOAD]
    assert peak and all(s.reason.lower().startswith("self-consumption:") for s in peak)
    assert all(not s.reason.lower().startswith("discharge:") for s in peak)


def test_flat_prices_is_no_trade():
    plan = plan_rule_based(_flat(MIDNIGHT), MIDNIGHT)
    assert plan.slots  # non-empty
    assert all(s.intent is BatteryIntent.ALLOW_SELF_CONSUMPTION for s in plan.slots)


def test_charge_slots_are_cheaper_than_discharge_slots():
    prices = _arbitrage_prices()
    plan = plan_rule_based(prices, MIDNIGHT)
    price_by_start = {p.start: p.eur_per_kwh for p in prices}
    charge = [price_by_start[s.start] for s in plan.slots
              if s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET]
    discharge = [price_by_start[s.start] for s in plan.slots
                 if s.intent is BatteryIntent.DISCHARGE_FOR_LOAD]
    assert max(charge) < min(discharge)  # never buy dearer than we sell


def test_intent_at_returns_covering_slot():
    plan = plan_rule_based(_arbitrage_prices(), MIDNIGHT)
    s = plan.intent_at(MIDNIGHT)
    assert s is not None
    assert s.start <= MIDNIGHT < s.start + timedelta(minutes=15)


def test_empty_prices_gives_empty_plan():
    plan = plan_rule_based([], MIDNIGHT)
    assert plan.slots == ()


def test_replanned_mid_peak_buys_the_valley_before_the_next_peak():
    # Live bug (B-30, 2026-07-02): replanned while the evening peak was already in progress, the
    # planner only shopped for charge slots BEFORE the first profitable peak — an empty window —
    # and skipped a deeply profitable €0.14 valley ahead of the NEXT evening's peak.
    start = datetime(2026, 7, 1, 21, 0, tzinfo=AMS)  # first peak starts 21:00
    now = start + timedelta(minutes=20)  # replan at 21:20, mid-peak

    def block(offset_h, n, price):
        return [PriceSlot(start + timedelta(hours=offset_h, minutes=15 * i), price)
                for i in range(n)]

    prices = (
        block(0, 12, 0.30)  # 21:00-23:45 — first peak, in progress
        + block(3, 40, 0.25)  # 00:00-09:45 — shoulder (unprofitable to arbitrage)
        + block(13, 32, 0.14)  # 10:00-17:45 — the valley
        + block(21, 12, 0.30)  # 18:00-20:45 — the next evening peak
    )
    load = {p.start: 1000.0 for p in prices}  # ~1 kW house load, incl. through both peaks
    plan = plan_rule_based(
        prices, now, PlannerConfig(), soc_pct=50.0, load_w_by=load,
        usable_kwh=10.8, reserve_soc_pct=10.0, max_charge_w=4000.0,
    )
    charge = [s for s in plan.slots if s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET]
    assert charge, "mid-peak replan must still buy the upcoming valley for the next peak"
    valley_lo, valley_hi = start + timedelta(hours=13), start + timedelta(hours=21)
    assert all(valley_lo <= s.start < valley_hi for s in charge), (
        "top-up must land in the cheap valley, not the shoulder or a peak")
    last_peak_start = prices[-12].start
    assert all(s.deadline is not None and s.deadline >= s.start for s in charge), (
        "a charge slot's deadline (the peak it feeds) must not lie in the past")
    assert all(s.deadline <= last_peak_start for s in charge)


def test_no_charge_after_last_discharge():
    # A cheap slot that occurs AFTER all profitable peaks must not be scheduled to charge
    # (nothing to discharge into -> no wasted cycle).
    slots = [
        PriceSlot(MIDNIGHT + timedelta(minutes=0), 0.05),  # cheap A -> charge
        PriceSlot(MIDNIGHT + timedelta(minutes=15), 0.05),  # cheap A -> charge
        PriceSlot(MIDNIGHT + timedelta(minutes=30), 0.50),  # peak -> discharge
        PriceSlot(MIDNIGHT + timedelta(minutes=45), 0.05),  # cheap B AFTER peak -> must be AUTO
    ]
    plan = plan_rule_based(slots, MIDNIGHT, PlannerConfig(charge_slots=3, discharge_slots=1))
    by_start = {s.start: s.intent for s in plan.slots}
    assert by_start[MIDNIGHT] is BatteryIntent.GRID_CHARGE_TO_TARGET
    assert by_start[MIDNIGHT + timedelta(minutes=30)] is BatteryIntent.DISCHARGE_FOR_LOAD
    assert by_start[MIDNIGHT + timedelta(minutes=45)] is BatteryIntent.ALLOW_SELF_CONSUMPTION


def test_import_fee_changes_planner_break_even_without_changing_raw_slots():
    prices = _arbitrage_prices()
    baseline = plan_rule_based(prices, MIDNIGHT, PlannerConfig(charge_slots=3, discharge_slots=1))
    fee = plan_rule_based(
        prices, MIDNIGHT,
        PlannerConfig(charge_slots=3, discharge_slots=1, import_fee_eur_per_kwh=0.20),
    )
    assert baseline.slots != fee.slots


def test_negative_raw_price_stays_charge_eligible_with_import_fee():
    prices = [PriceSlot(MIDNIGHT + timedelta(minutes=15 * i), -0.02) for i in range(4)]
    plan = plan_rule_based(
        prices, MIDNIGHT,
        PlannerConfig(charge_slots=2, discharge_slots=1, negative_price_soak=True,
                      import_fee_eur_per_kwh=0.01),
    )
    assert any(s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET for s in plan.slots)


def test_undercharge_commits_honest_partial_target_not_unreachable_shortfall():
    """#162: when too few cheap slots remain before the peak, target_soc is what those slots
    can store — not the full peak shortfall (which used to trip B-22 → AUTO with zero charge)."""
    # Two cheap slots, then an expensive peak with high load; more cheap slots AFTER the peak
    # (so breakeven stays low) but they cannot feed this peak — pool before peak = 2 only.
    prices = []
    for i in range(24):
        if i < 2 or i >= 10:
            price = 0.05
        else:
            price = 0.55
        prices.append(PriceSlot(MIDNIGHT + timedelta(minutes=15 * i), price))
    load = {
        p.start: (4000.0 if 2 <= i < 10 else 300.0) for i, p in enumerate(prices)
    }
    plan = plan_rule_based(
        prices, MIDNIGHT,
        PlannerConfig(charge_slots=12, discharge_slots=12),
        soc_pct=10.0, load_w_by=load, usable_kwh=10.0, reserve_soc_pct=10.0,
        max_charge_w=4000.0,
    )
    charge = [s for s in plan.slots if s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET]
    assert len(charge) == 2, "must still schedule best-effort charge on the 2 pre-peak slots"
    assert plan.target_soc is not None
    # Full shortfall for the 8-slot peak @ 4 kW would need ~94% — honest partial is ~29%.
    assert plan.target_soc < 40.0
    assert all(abs((s.target_soc or 0) - plan.target_soc) < 1e-6 for s in charge)


def test_winter_ev_exogenous_advisory_only_does_not_inflate_target():
    """W-B1 / #181: EV exogenous stays in slot reasons but must not raise n_charge / target SoC.
    House battery cannot feed the car (SPEC §4.5) — size buy for house peak load only."""
    t0 = datetime(2026, 1, 10, 12, 0, tzinfo=AMS)
    prices = [
        PriceSlot(t0 + i * timedelta(minutes=15), 0.10 if i < 12 else 0.40)
        for i in range(16)
    ]
    # Modest evening peak (~3 kW × 1 h) with low SoC so house shortfall still needs a buy;
    # a 20 kWh EV addend used to inflate n_charge / target SoC toward the day cap.
    load = {p.start: (200.0 if i < 12 else 3000.0) for i, p in enumerate(prices)}
    baseline = plan_rule_based(
        prices, t0, PlannerConfig(), soc_pct=20.0, load_w_by=load,
        usable_kwh=10.0, reserve_soc_pct=10.0, max_charge_w=4000.0,
    )
    with_ev = plan_rule_based(
        prices, t0, PlannerConfig(), soc_pct=20.0, load_w_by=load,
        usable_kwh=10.0, reserve_soc_pct=10.0, max_charge_w=4000.0,
        expected_ev_kwh=20.0,
    )
    assert baseline.target_soc is not None and with_ev.target_soc is not None
    assert with_ev.target_soc == baseline.target_soc
    base_charge = [s for s in baseline.slots if s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET]
    ev_charge = [s for s in with_ev.slots if s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET]
    assert len(ev_charge) == len(base_charge)
    assert ev_charge
    assert any("EV load expected ~20 kWh" in s.reason for s in ev_charge)
    # Fail-soft: 0 kWh matches baseline (no EV fragment in reasons).
    zero = plan_rule_based(
        prices, t0, PlannerConfig(), soc_pct=20.0, load_w_by=load,
        usable_kwh=10.0, reserve_soc_pct=10.0, max_charge_w=4000.0,
        expected_ev_kwh=0.0,
    )
    assert zero.target_soc == baseline.target_soc
    assert not any("EV load expected" in s.reason for s in zero.slots)


def test_winter_ev_alone_does_not_invent_peak_discharge():
    """EV addend must not create a discharge plan when house peak load is zero (car-guard §4.5)."""
    t0 = datetime(2026, 1, 10, 12, 0, tzinfo=AMS)
    prices = [
        PriceSlot(t0 + i * timedelta(minutes=15), 0.10 if i < 12 else 0.40)
        for i in range(16)
    ]
    load = {p.start: (3000.0 if i < 12 else 0.0) for i, p in enumerate(prices)}
    plan = plan_rule_based(
        prices, t0, PlannerConfig(), soc_pct=20.0, load_w_by=load,
        usable_kwh=10.0, reserve_soc_pct=10.0, max_charge_w=4000.0,
        expected_ev_kwh=30.0,
    )
    assert all(s.intent is BatteryIntent.ALLOW_SELF_CONSUMPTION for s in plan.slots)


def test_late_pack_prefers_later_equal_cost_window():
    """Pure helper: equal-cost contiguous windows tie-break toward the deadline (later)."""
    t0 = datetime(2026, 10, 5, 12, 0, tzinfo=AMS)
    # Two equal valleys of 4 slots separated by a dearer shoulder — both cost the same.
    prices = (
        [PriceSlot(t0 + i * SLOT, 0.20) for i in range(4)]
        + [PriceSlot(t0 + (4 + i) * SLOT, 0.35) for i in range(4)]
        + [PriceSlot(t0 + (8 + i) * SLOT, 0.20) for i in range(4)]
    )
    starts = late_pack_charge_starts(
        prices, 4, price_of=lambda p: p.eur_per_kwh, max_buy=0.30,
    )
    assert starts == {p.start for p in prices[8:12]}, (
        "equal-cost windows must late-pack toward the later valley"
    )


def test_late_pack_prefers_strictly_cheaper_early_window():
    """Pure helper: a unique cheaper early valley beats a later plateau
    (cost order, not always-late)."""
    t0 = datetime(2026, 10, 5, 8, 0, tzinfo=AMS)
    prices = (
        [PriceSlot(t0 + i * SLOT, 0.10) for i in range(4)]
        + [PriceSlot(t0 + (4 + i) * SLOT, 0.20) for i in range(12)]
    )
    starts = late_pack_charge_starts(
        prices, 4, price_of=lambda p: p.eur_per_kwh, max_buy=0.30,
    )
    assert starts == {p.start for p in prices[:4]}, (
        "strictly cheaper early window must win over a later plateau"
    )


def test_winter_late_pack_shifts_charge_past_early_medium_cheap():
    """Live pattern 2026-10-05: early medium-cheap (€0.23) + deeper midday valley (€0.17).

    Cheapest-first marks both; execution then starts at 12:00 @ max_charge_w and finishes
    before the deepest hour is fully used. Late-pack must choose the cost-minimal contiguous
    ~10-slot window 12:30–14:45 (slot-price sum minimum on this curve). No battery I/O.
    """
    day = datetime(2026, 10, 5, 8, 0, tzinfo=AMS)  # morning replan, before the valley

    def block(hour: int, n: int, price: float) -> list[PriceSlot]:
        start = datetime(2026, 10, 5, hour, 0, tzinfo=AMS)
        return [PriceSlot(start + i * SLOT, price) for i in range(n)]

    prices = (
        block(8, 16, 0.32)   # morning shoulder (above useful buy)
        + block(12, 4, 0.228)  # early "cheap" — 12:00/12:15 must stay out of the window
        + block(13, 4, 0.172)  # deepest valley
        + block(14, 4, 0.182)  # second valley
        + block(15, 8, 0.239)  # afternoon shoulder (still buyable vs peak)
        + block(17, 8, 0.30)   # pre-peak
        + block(19, 8, 0.449)  # evening peak
    )
    # Peak load sized for demand-sized n_charge == 10 (~2.5 h @ 4 kW / ~9.5 kWh DC shortfall)
    # — locks the live early-start bug shape (not the weaker 5-slot / 13:00-only case).
    load = {
        p.start: (4500.0 if p.eur_per_kwh >= 0.40 else 400.0) for p in prices
    }
    plan = plan_rule_based(
        prices, day, PlannerConfig(charge_slots=12, discharge_slots=24),
        soc_pct=8.0, load_w_by=load, usable_kwh=10.8, reserve_soc_pct=10.0,
        # 4.5 kW discharge so the 4.5 kW peak load is fully servable (B6 caps per-slot
        # need at max_discharge_w; with 4 kW the shortfall would be 9 slots).
        max_charge_w=4000.0, max_discharge_w=4500.0,
    )
    charge = [s for s in plan.slots if s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET]
    assert len(charge) == 10, f"expected 10-slot late-pack window, got {len(charge)}"
    first = min(s.start for s in charge)
    last = max(s.start for s in charge)
    expect_first = datetime(2026, 10, 5, 12, 30, tzinfo=AMS)
    expect_last = datetime(2026, 10, 5, 14, 45, tzinfo=AMS)
    assert first == expect_first, (
        f"10-slot cost-min window must start 12:30 (not 12:00/13:00), got {first:%H:%M}"
    )
    assert last == expect_last, (
        f"10-slot cost-min window must end 14:45, got {last:%H:%M}"
    )
    # 12:00 and 12:15 stay out of the packed charge window (HOLD for the later peak — W-A1).
    by_start = {s.start: s for s in plan.slots}
    for hhmm in ((12, 0), (12, 15)):
        t = datetime(2026, 10, 5, hhmm[0], hhmm[1], tzinfo=AMS)
        assert by_start[t].intent is not BatteryIntent.GRID_CHARGE_TO_TARGET, (
            f"{t:%H:%M} must not be GRID_CHARGE (early medium-cheap left out)"
        )
        assert by_start[t].intent is BatteryIntent.HOLD_RESERVE
    # Contiguous window (mode-switch model still: intent + target + deadline, no power loop).
    starts = sorted(s.start for s in charge)
    assert all(starts[i] + SLOT == starts[i + 1] for i in range(len(starts) - 1))
    assert all(s.deadline is not None and s.target_soc is not None for s in charge)


def _control_signature(plan):
    return [
        (s.intent, s.target_soc, s.target_kwh, s.power_w)
        for s in plan.slots
    ]


def test_buy_pool_golden_plan_slots_unchanged_fixed_arbitrage():
    """AC4: intents/targets pinned on the fixed-count arbitrage fixture (#315).

    B1 (per-day discharge budget) re-pinned this: both days' €0.32 mornings and the
    second evening's €0.45 hours now discharge instead of HOLD / ALLOW.
    """
    plan = plan_rule_based(_arbitrage_prices(), MIDNIGHT)
    digest = hashlib.sha256(repr(_control_signature(plan)).encode()).hexdigest()
    assert digest == (
        "a32d15c9470402b34f94d82343c1264a2364a203083d8c6403f5284d06c7f032"
    )


def test_buy_pool_golden_plan_slots_unchanged_late_pack_demand():
    """AC4: demand-sized late-pack fixture — control payload identical (#315)."""
    day = datetime(2026, 10, 5, 8, 0, tzinfo=AMS)

    def block(hour: int, n: int, price: float) -> list[PriceSlot]:
        start = datetime(2026, 10, 5, hour, 0, tzinfo=AMS)
        return [PriceSlot(start + i * SLOT, price) for i in range(n)]

    prices = (
        block(8, 16, 0.32)
        + block(12, 4, 0.228)
        + block(13, 4, 0.172)
        + block(14, 4, 0.182)
        + block(15, 8, 0.239)
        + block(17, 8, 0.30)
        + block(19, 8, 0.449)
    )
    load = {p.start: (4500.0 if p.eur_per_kwh >= 0.40 else 400.0) for p in prices}
    plan = plan_rule_based(
        prices, day, PlannerConfig(charge_slots=12, discharge_slots=24),
        soc_pct=8.0, load_w_by=load, usable_kwh=10.8, reserve_soc_pct=10.0,
        max_charge_w=4000.0,
    )
    digest = hashlib.sha256(repr(_control_signature(plan)).encode()).hexdigest()
    # W-A1: pre-peak non-charge slots are HOLD_RESERVE (not ALLOW) when charge_set is sparse.
    # B6 re-pinned this: 4.5 kW peak load is capped at the 4 kW discharge limit, so the
    # window is 9 slots (12:45–14:45, target 88%) instead of 10 (target 98%).
    assert digest == (
        "df527d1a75382ce1db297c4593c9ab3c24d9de70a66ae5012f9e490777d213c3"
    )


def test_empty_buy_pool_fixture_summary_in_decision_reason():
    """AC1: empty pool + shortfall → one Dutch summary with max buy and cheapest slot."""
    t0 = datetime(2026, 10, 16, 6, 0, tzinfo=AMS)
    # Pre-peak slots above max_buy, profitable peak, cheap post-peak slots lower break-even only.
    prices = (
        [PriceSlot(t0 + i * SLOT, 0.37) for i in range(32)]
        + [PriceSlot(t0 + 32 * SLOT + i * SLOT, 0.45) for i in range(8)]
        + [PriceSlot(t0 + 40 * SLOT + i * SLOT, 0.05) for i in range(12)]
    )
    load = {p.start: (3500.0 if p.eur_per_kwh >= 0.44 else 500.0) for p in prices}
    plan = plan_rule_based(
        prices, t0, PlannerConfig(horizon_slots=52), soc_pct=5.5, load_w_by=load,
        usable_kwh=10.8, reserve_soc_pct=10.0, max_charge_w=4000.0,
    )
    assert plan.buy_pool is not None
    assert plan.buy_pool.state == "empty"
    assert plan.buy_pool.shortfall_kwh > 0
    assert plan.buy_pool.pool_size == 0
    price_by = {p.start: p.eur_per_kwh for p in prices}
    summary = build_decision_reason(plan, price_by=price_by).summary
    assert "Geen koopmoment" in summary
    assert "max-inkoopprijs" in summary
    assert plan.buy_pool.cheapest_slot is not None
    assert plan.buy_pool.next_chance_start is None
    assert f"{plan.buy_pool.cheapest_slot.eur_per_kwh:.2f}".replace(".", ",") in summary
    # Wall clock of the Amsterdam slot, not UTC.
    assert plan.buy_pool.cheapest_slot.start.strftime("%H:%M") in summary
    assert "€0,34" in summary
    from ems.planner.economics import max_buy_for_peak

    # Merit order (B4): nothing is bought, so the reported ceiling is what the dearest
    # unmet peak could pay — €0.45, rte 0.90, wear €0.05, risk €0.02 → €0.34 — not the
    # cheapest discharge slot (€0.37 → €0.27). €0.37 pre-peak still sits above it.
    assert plan.buy_pool.max_buy_eur_per_kwh == max_buy_for_peak(
        0.45, rte=0.90, deg=0.05, risk=0.02,
    )
    assert summary.count("Geen koopmoment") == 1
    assert all("Geen koopmoment" not in s.reason for s in plan.slots)


def test_buy_pool_not_needed_when_nothing_to_buy_and_absent_without_prices():
    """n_charge == 0 → not_needed; an empty future price list leaves buy_pool unset."""
    t0 = datetime(2026, 10, 16, 6, 0, tzinfo=AMS)
    prices = (
        [PriceSlot(t0 + i * SLOT, 0.10) for i in range(20)]
        + [PriceSlot(t0 + 20 * SLOT + i * SLOT, 0.50) for i in range(8)]
    )
    load = {p.start: (800.0 if p.eur_per_kwh >= 0.40 else 200.0) for p in prices}
    full = plan_rule_based(
        prices, t0, PlannerConfig(horizon_slots=28), soc_pct=100.0, load_w_by=load,
        usable_kwh=10.8, reserve_soc_pct=10.0, max_charge_w=4000.0,
    )
    assert full.buy_pool is not None
    assert full.buy_pool.state == "not_needed"
    assert full.buy_pool.shortfall_kwh <= 1e-9
    assert not any(s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET for s in full.slots)
    empty = plan_rule_based([], t0, PlannerConfig())
    assert empty.slots == ()
    assert empty.buy_pool is None


def test_full_soc_empty_charge_set_still_holds_before_evening_peak():
    """W-A1: overnight fill → n_charge=0 → HOLD bridge before the peak (not daytime ALLOW)."""
    t0 = datetime(2026, 10, 16, 6, 0, tzinfo=AMS)
    prices = (
        [PriceSlot(t0 + i * SLOT, 0.10) for i in range(20)]
        + [PriceSlot(t0 + 20 * SLOT + i * SLOT, 0.50) for i in range(8)]
    )
    load = {p.start: (800.0 if p.eur_per_kwh >= 0.40 else 200.0) for p in prices}
    plan = plan_rule_based(
        prices, t0, PlannerConfig(horizon_slots=28), soc_pct=100.0, load_w_by=load,
        usable_kwh=10.8, reserve_soc_pct=10.0, max_charge_w=4000.0, max_discharge_w=4000.0,
    )
    assert plan.buy_pool is not None and plan.buy_pool.state == "not_needed"
    assert not any(s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET for s in plan.slots)
    peak_starts = {
        s.start for s in plan.slots if s.intent is BatteryIntent.DISCHARGE_FOR_LOAD
    }
    assert peak_starts
    first_peak = min(peak_starts)
    pre_peak = [s for s in plan.slots if s.start < first_peak]
    assert pre_peak
    assert all(s.intent is BatteryIntent.HOLD_RESERVE for s in pre_peak)
    assert all("hold cheap energy for the coming peak" in s.reason for s in pre_peak)


def test_midday_replan_preserves_bought_energy_for_evening_peak():
    """Live Mini 2026-12-06 ~13:00: high SoC + evening peak must not wipe to all-ALLOW.

    Overnight energy is already in the pack. Remaining midday valleys are too dear for a
    *new* buy versus break-even, but the €0.53 peak still beats draining now at ~€0.43.
    Collapsing to whole-horizon ALLOW spends bought kWh before the peak.
    """
    day = datetime(2026, 12, 6, tzinfo=AMS)
    now = day.replace(hour=13, minute=0)
    prices: list[PriceSlot] = []
    for i in range(96):
        t = day + i * SLOT
        h = t.hour + t.minute / 60.0
        if 17 <= h < 19:
            eur = 0.5347
        elif 13 <= h < 17:
            eur = 0.432 + (h - 13) * 0.01
        else:
            eur = 0.45
        prices.append(PriceSlot(t, eur))
    load = {
        p.start: (
            2500.0
            if p.start.date() == day.date() and 17 <= p.start.hour + p.start.minute / 60.0 < 20
            else 400.0
        )
        for p in prices
    }
    # charge_slots=12 matches production; on this fixture preserve also binds at 8–10.
    cfg = PlannerConfig(
        degradation_eur_per_kwh=0.03,
        risk_margin_eur_per_kwh=0.01,
        charge_slots=12,
        discharge_slots=24,
        horizon_slots=96,
        daily_min_savings_eur=0.20,
    )
    plan = plan_rule_based(
        prices, now, cfg, soc_pct=87.0, load_w_by=load,
        usable_kwh=10.8, reserve_soc_pct=5.0, max_charge_w=4000.0, max_discharge_w=4000.0,
    )
    assert not any(
        s.intent is BatteryIntent.ALLOW_SELF_CONSUMPTION and "no-trade" in s.reason
        for s in plan.slots
    ), "must not collapse bought energy to whole-horizon no-trade ALLOW"
    assert not any(s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET for s in plan.slots)
    peak_starts = {
        s.start for s in plan.slots if s.intent is BatteryIntent.DISCHARGE_FOR_LOAD
    }
    assert peak_starts
    assert min(peak_starts).hour >= 17
    first_peak = min(peak_starts)
    pre_peak = [s for s in plan.slots if s.start < first_peak]
    assert pre_peak
    assert all(s.intent is BatteryIntent.HOLD_RESERVE for s in pre_peak)
    peaks = [s for s in plan.slots if s.intent is BatteryIntent.DISCHARGE_FOR_LOAD]
    # B5: the gate is priced from the 1 h this plan would need, not a 3 h window, so the
    # €0.53 peak now clears break-even outright (the pack already covers it — still no buy).
    assert all(s.reason.startswith("self-consumption") for s in peaks)
    # Shortfall 0 → peak-preserving target equals planning SoC (not a recovery footgun).
    assert plan.target_soc == pytest.approx(87.0)


def test_midday_preserve_keeps_today_when_tomorrow_peak_is_dearer():
    """EMS-39 / Grok #442: tomorrow's max must not IDLE today's evening; preserve today only."""
    from ems.planner.horizon import end_of_next_local_day

    day = datetime(2026, 12, 6, tzinfo=AMS)
    tomorrow = day + timedelta(days=1)
    now = day.replace(hour=13, minute=0)
    end = end_of_next_local_day(now, AMS)
    assert end is not None
    # Complete contiguous prices through end of next local day so #329 keeps tomorrow evening.
    prices: list[PriceSlot] = []
    t = day  # from local midnight so the series is contiguous
    while t < end:
        h = t.hour + t.minute / 60.0
        if t.date() == day.date() and 17 <= h < 19:
            eur = 0.53
        elif t.date() == tomorrow.date() and 17 <= h < 19:
            eur = 0.56  # dearer than today by > risk — global-max bug
        else:
            eur = 0.47
        prices.append(PriceSlot(t, eur))
        t += SLOT
    load = {
        p.start: (
            2500.0
            if 17 <= p.start.hour + p.start.minute / 60.0 < 20
            else 400.0
        )
        for p in prices
    }
    cfg = PlannerConfig(
        degradation_eur_per_kwh=0.05,
        risk_margin_eur_per_kwh=0.02,
        charge_slots=12,
        discharge_slots=24,
        horizon_slots=96,  # fallback unused when next-day series is complete
        daily_min_savings_eur=0.20,
    )
    plan = plan_rule_based(
        prices, now, cfg, soc_pct=87.0, load_w_by=load,
        usable_kwh=10.8, reserve_soc_pct=5.0, max_charge_w=4000.0, max_discharge_w=4000.0,
    )
    today_peak = [
        s for s in plan.slots
        if s.start.date() == day.date() and 17 <= s.start.hour < 19
    ]
    assert today_peak
    assert all(s.intent is BatteryIntent.DISCHARGE_FOR_LOAD for s in today_peak), (
        "today's €0.53 cluster must discharge, not HOLD for tomorrow's €0.56"
    )
    # Preserve is today-only: do not HOLD overnight / DISCHARGE tomorrow for uneconomic peak.
    assert not any(
        s.intent is BatteryIntent.DISCHARGE_FOR_LOAD and s.start.date() == tomorrow.date()
        for s in plan.slots
    )
    overnight = [
        s for s in plan.slots
        if s.start.date() == day.date() and s.start.hour >= 19
    ]
    assert overnight and all(
        s.intent is BatteryIntent.ALLOW_SELF_CONSUMPTION for s in overnight
    )


def test_midday_build_plan_floor_still_holds_bought_energy():
    """Same 13:00 shape through build_plan + daily_min floor — HOLD then evening DISCHARGE."""
    from ems.planner.adaptive import AdaptiveConfig
    from ems.planner.strategy import build_plan
    from ems.planner.summer import SummerConfig

    day = datetime(2026, 12, 6, tzinfo=AMS)
    now = day.replace(hour=13, minute=0)
    prices = []
    for i in range(96):
        t = day + i * SLOT
        h = t.hour + t.minute / 60.0
        if 17 <= h < 19:
            eur = 0.5347
        elif 13 <= h < 17:
            eur = 0.432 + (h - 13) * 0.01
        else:
            eur = 0.45
        prices.append(PriceSlot(t, eur))
    load = {
        p.start: (
            2500.0
            if p.start.date() == day.date() and 17 <= p.start.hour + p.start.minute / 60.0 < 20
            else 400.0
        )
        for p in prices
    }
    plan = build_plan(
        "winter",
        prices=prices,
        forecast=[],
        now=now,
        soc_pct=87.0,
        winter_cfg=PlannerConfig(
            degradation_eur_per_kwh=0.03,
            risk_margin_eur_per_kwh=0.01,
            charge_slots=12,
            discharge_slots=24,
            horizon_slots=96,
            daily_min_savings_eur=0.20,
        ),
        summer_cfg=SummerConfig(usable_kwh=10.8, target_soc_pct=80.0),
        load_w_by=load,
        adaptive_cfg=AdaptiveConfig(
            usable_kwh=10.8,
            reserve_soc_pct=5.0,
            degradation_eur_per_kwh=0.03,
            risk_margin_eur_per_kwh=0.01,
            max_charge_w=4000.0,
        ),
    )
    assert not any("no-trade" in s.reason for s in plan.slots)
    assert not any(s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET for s in plan.slots)
    peaks = [s for s in plan.slots if s.intent is BatteryIntent.DISCHARGE_FOR_LOAD]
    assert peaks and min(s.start for s in peaks).hour >= 17
    first_peak = min(s.start for s in peaks)
    assert all(
        s.intent is BatteryIntent.HOLD_RESERVE for s in plan.slots if s.start < first_peak
    )


def _dec6_mini_horizon_prices() -> tuple[datetime, list[PriceSlot], dict[datetime, float]]:
    """Mini 2026-12-06 shape: tonight €0.53, tomorrow morning dearer+long (fills top-24)."""
    from ems.planner.horizon import end_of_next_local_day

    day = datetime(2026, 12, 6, tzinfo=AMS)
    tomorrow = day + timedelta(days=1)
    end = end_of_next_local_day(day.replace(hour=13), AMS)
    assert end is not None
    prices: list[PriceSlot] = []
    t = day
    while t < end:
        h = t.hour + t.minute / 60.0
        if t.date() == day.date() and 3 <= h < 6:
            eur = 0.395
        elif t.date() == day.date() and 13 <= h < 17:
            eur = 0.432 + (h - 13) * 0.01
        elif t.date() == day.date() and 17 <= h < 19:
            eur = 0.5347
        elif t.date() == tomorrow.date() and 2 <= h < 4:
            eur = 0.40
        elif t.date() == tomorrow.date() and 7 <= h < 13:
            # Dearer + long enough to consume discharge_slots=24 alone (EMS-47 bug).
            eur = 0.56
        else:
            eur = 0.45
        prices.append(PriceSlot(t, eur))
        t += SLOT

    def _load_w(slot: PriceSlot) -> float:
        h = slot.start.hour + slot.start.minute / 60.0
        if 17 <= h < 20:
            return 2500.0
        if 7 <= h < 13:
            return 1800.0
        return 400.0

    load = {p.start: _load_w(p) for p in prices}
    return day, prices, load


def test_tomorrow_long_peak_must_not_skip_tonight_discharge():
    """EMS-47: tomorrow morning filling discharge_slots must not HOLD through tonight's peak.

    Live Mini 2026-12-06 offline rebuild: current=HOLD, first DISCHARGE tomorrow ~07:30,
    tonight 17–19 stayed HOLD while Tibber was already €0.53.
    """
    day, prices, load = _dec6_mini_horizon_prices()
    cfg = PlannerConfig(
        degradation_eur_per_kwh=0.03,
        risk_margin_eur_per_kwh=0.01,
        charge_slots=12,
        discharge_slots=24,
        horizon_slots=96,
        daily_min_savings_eur=0.20,
    )
    for hour, minute, soc in ((13, 0, 94.0), (14, 0, 86.0), (17, 45, 38.5)):
        now = day.replace(hour=hour, minute=minute)
        plan = plan_rule_based(
            prices, now, cfg, soc_pct=soc, load_w_by=load,
            usable_kwh=10.8, reserve_soc_pct=5.0,
            max_charge_w=4000.0, max_discharge_w=4000.0,
        )
        today_peak = [
            s for s in plan.slots
            if s.start.date() == day.date() and 17 <= s.start.hour < 19
        ]
        assert today_peak, f"missing tonight slots at {now}"
        assert all(s.intent is BatteryIntent.DISCHARGE_FOR_LOAD for s in today_peak), (
            f"tonight must DISCHARGE_FOR_LOAD at {now}, got "
            f"{[(s.start.strftime('%H:%M'), s.intent.value) for s in today_peak]}"
        )
        peaks = [s for s in plan.slots if s.intent is BatteryIntent.DISCHARGE_FOR_LOAD]
        assert peaks and min(s.start for s in peaks).date() == day.date()
        if now.hour < 17:
            pre = [s for s in plan.slots if s.start < min(p.start for p in peaks)]
            assert pre and all(s.intent is BatteryIntent.HOLD_RESERVE for s in pre)
        else:
            cur = next(s for s in plan.slots if s.start <= now < s.start + SLOT)
            assert cur.intent is BatteryIntent.DISCHARGE_FOR_LOAD


def test_in_peak_replan_discharges_remaining_bought_energy():
    """EMS-47: already inside tonight's €0.53 window with SoC left → DISCHARGE, not no-trade."""
    day, prices, load = _dec6_mini_horizon_prices()
    # Drop tomorrow's dear band so only the in-peak preserve gate is under test.
    prices = [
        PriceSlot(p.start, 0.45 if p.start.date() != day.date() else p.eur_per_kwh)
        for p in prices
    ]
    now = day.replace(hour=17, minute=45)
    plan = plan_rule_based(
        prices, now,
        PlannerConfig(
            degradation_eur_per_kwh=0.03,
            risk_margin_eur_per_kwh=0.01,
            charge_slots=12,
            discharge_slots=24,
            horizon_slots=96,
            daily_min_savings_eur=0.20,
        ),
        soc_pct=38.5, load_w_by=load,
        usable_kwh=10.8, reserve_soc_pct=5.0,
        max_charge_w=4000.0, max_discharge_w=4000.0,
    )
    cur = next(s for s in plan.slots if s.start <= now < s.start + SLOT)
    assert cur.intent is BatteryIntent.DISCHARGE_FOR_LOAD
    assert not any("no-trade" in s.reason for s in plan.slots)
    remaining = [
        s for s in plan.slots
        if s.start.date() == day.date() and 17 <= s.start.hour < 19
    ]
    assert remaining and all(s.intent is BatteryIntent.DISCHARGE_FOR_LOAD for s in remaining)


def test_dec6_midday_to_evening_build_plan_arc():
    """EMS-47: build_plan winter midday→evening arc matches Mini expected HOLD→DISCHARGE."""
    from ems.planner.adaptive import AdaptiveConfig
    from ems.planner.strategy import build_plan
    from ems.planner.summer import SummerConfig

    day, prices, load = _dec6_mini_horizon_prices()
    winter = PlannerConfig(
        degradation_eur_per_kwh=0.03,
        risk_margin_eur_per_kwh=0.01,
        charge_slots=12,
        discharge_slots=24,
        horizon_slots=96,
        daily_min_savings_eur=0.20,
    )
    summer = SummerConfig(usable_kwh=10.8, target_soc_pct=80.0)
    adaptive = AdaptiveConfig(
        usable_kwh=10.8,
        reserve_soc_pct=5.0,
        degradation_eur_per_kwh=0.03,
        risk_margin_eur_per_kwh=0.01,
        max_charge_w=4000.0,
    )
    midday = build_plan(
        "winter", prices=prices, forecast=[], now=day.replace(hour=13),
        soc_pct=94.0, winter_cfg=winter, summer_cfg=summer, load_w_by=load,
        adaptive_cfg=adaptive,
    )
    evening = build_plan(
        "winter", prices=prices, forecast=[], now=day.replace(hour=17, minute=45),
        soc_pct=38.5, winter_cfg=winter, summer_cfg=summer, load_w_by=load,
        adaptive_cfg=adaptive,
    )
    mid_peaks = [s for s in midday.slots if s.intent is BatteryIntent.DISCHARGE_FOR_LOAD]
    assert mid_peaks and min(s.start for s in mid_peaks).date() == day.date()
    assert min(s.start for s in mid_peaks).hour >= 17
    assert all(
        s.intent is BatteryIntent.HOLD_RESERVE
        for s in midday.slots if s.start < min(p.start for p in mid_peaks)
    )
    eve_cur = next(
        s for s in evening.slots
        if s.start <= day.replace(hour=17, minute=45) < s.start + SLOT
    )
    assert eve_cur.intent is BatteryIntent.DISCHARGE_FOR_LOAD
    assert not any("no-trade" in s.reason for s in midday.slots)
    assert not any("no-trade" in s.reason for s in evening.slots)


def test_dec6_midday_recovery_does_not_afternoon_grid_charge():
    """Grok #449: tomorrow fill must not raise target_soc → recover_if_needed afternoon buy."""
    from ems.planner.recovery import recover_if_needed

    day, prices, load = _dec6_mini_horizon_prices()
    cfg = PlannerConfig(
        degradation_eur_per_kwh=0.03,
        risk_margin_eur_per_kwh=0.01,
        charge_slots=12,
        discharge_slots=24,
        horizon_slots=96,
        daily_min_savings_eur=0.20,
    )
    for hour, minute, soc in ((13, 0, 94.0), (14, 0, 86.0)):
        now = day.replace(hour=hour, minute=minute)
        plan = plan_rule_based(
            prices, now, cfg, soc_pct=soc, load_w_by=load,
            usable_kwh=10.8, reserve_soc_pct=5.0,
            max_charge_w=4000.0, max_discharge_w=4000.0,
        )
        assert plan.target_soc == pytest.approx(soc)
        assert plan.deadline is not None and plan.deadline.date() == day.date()
        recovered, status, catch = recover_if_needed(
            plan, now, soc_pct=soc, prices=prices, usable_kwh=10.8,
            reserve_soc_pct=5.0, max_charge_w=4000.0, round_trip_efficiency=0.9,
            degradation_eur_per_kwh=0.03, risk_margin_eur_per_kwh=0.01,
        )
        assert not status.needs_recovery
        assert catch is None
        afternoon_buy = [
            s for s in recovered.slots
            if s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET
            and s.start.date() == day.date()
            and s.start >= now
            and s.start.hour < 17
        ]
        assert not afternoon_buy, (
            f"no afternoon GRID_CHARGE at {now}: {[s.start for s in afternoon_buy]}"
        )


def test_long_uneconomic_plateau_still_preserves_when_cheaper_load_remains():
    """Grok #449: day_floor from all remaining loaded today — 6 h plateau must not wipe."""
    from ems.planner.horizon import end_of_next_local_day

    day = datetime(2026, 12, 6, tzinfo=AMS)
    now = day.replace(hour=13, minute=0)
    end = end_of_next_local_day(now, AMS)
    assert end is not None
    prices: list[PriceSlot] = []
    t = day
    while t < end:
        h = t.hour + t.minute / 60.0
        # Exactly discharge_slots=24 of uneconomic peak; cheaper load remains after.
        if t.date() == day.date() and 17 <= h < 23:
            eur = 0.53
        else:
            eur = 0.45
        prices.append(PriceSlot(t, eur))
        t += SLOT
    load = {p.start: 800.0 for p in prices}  # loaded through the cheap shoulder too
    plan = plan_rule_based(
        prices, now,
        PlannerConfig(
            degradation_eur_per_kwh=0.05,
            risk_margin_eur_per_kwh=0.02,
            charge_slots=12,
            discharge_slots=24,
            horizon_slots=96,
            daily_min_savings_eur=0.20,
        ),
        soc_pct=87.0, load_w_by=load,
        usable_kwh=10.8, reserve_soc_pct=5.0,
        max_charge_w=4000.0, max_discharge_w=4000.0,
    )
    assert not any("no-trade" in s.reason for s in plan.slots)
    peaks = [s for s in plan.slots if s.intent is BatteryIntent.DISCHARGE_FOR_LOAD]
    assert peaks and min(s.start for s in peaks).hour >= 17
    first_peak = min(s.start for s in peaks)
    assert all(
        s.intent is BatteryIntent.HOLD_RESERVE for s in plan.slots if s.start < first_peak
    )


def test_short_cheap_pool_stays_open_not_daily_cap():
    """A partial cheap window is ``open``. ``cap`` is the daily kWh ceiling (#317), not this."""
    t0 = datetime(2026, 10, 16, 6, 0, tzinfo=AMS)
    # One pre-peak slot under max_buy (~€0.27); the rest sit above it. Post-peak €0.05
    # does not refill the pool. n_charge stays above that single slot.
    prices = (
        [PriceSlot(t0, 0.20)]
        + [PriceSlot(t0 + (i + 1) * SLOT, 0.37) for i in range(31)]
        + [PriceSlot(t0 + 32 * SLOT + i * SLOT, 0.45) for i in range(8)]
        + [PriceSlot(t0 + 40 * SLOT + i * SLOT, 0.05) for i in range(12)]
    )
    load = {p.start: (3500.0 if p.eur_per_kwh >= 0.44 else 500.0) for p in prices}
    plan = plan_rule_based(
        prices, t0, PlannerConfig(horizon_slots=52), soc_pct=5.5, load_w_by=load,
        usable_kwh=10.8, reserve_soc_pct=10.0, max_charge_w=4000.0,
    )
    assert plan.buy_pool is not None
    assert plan.buy_pool.pool_size == 1
    assert plan.buy_pool.shortfall_kwh > 1
    assert plan.buy_pool.state == "open"
    assert plan.buy_pool.next_chance_start is not None


def test_winter_daily_grid_charge_cap_is_12_kwh():
    """AC1: cap 12 → the winter plan never schedules more than 12 kWh of grid charge."""
    t0 = datetime(2026, 1, 15, 0, 0, tzinfo=AMS)
    prices = (
        [PriceSlot(t0 + i * SLOT, 0.05) for i in range(40)]
        + [PriceSlot(t0 + (40 + i) * SLOT, 0.80) for i in range(16)]
    )
    cfg = PlannerConfig(
        charge_slots=30, discharge_slots=8, round_trip_efficiency=1.0,
        degradation_eur_per_kwh=0.0, risk_margin_eur_per_kwh=0.0,
        max_daily_grid_charge_kwh=12.0,
    )
    plan = plan_rule_based(prices, t0, cfg, max_charge_w=4000.0)
    charged = [s for s in plan.slots if s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET]
    # Fixed-count path has no target_kwh; 4 kW × 0.25 h × η=1 = 1 kWh/slot.
    assert len(charged) * 1.0 <= 12.0 + 1e-9
    assert len(charged) == 12
    dropped = [s for s in plan.slots if s.reason.startswith("Dagplafond")]
    assert dropped
    # Later expensive discharge remains → hold capped leftovers for the peak (not self-consume).
    assert all(s.intent is BatteryIntent.HOLD_RESERVE for s in dropped)
    assert "Dagplafond 12 kWh bereikt" in dropped[0].reason


def test_winter_already_bought_8_kwh_leaves_at_most_4():
    """AC2: injected already-bought history of 8 kWh, cap 12 → ≤ 4 kWh new."""
    t0 = datetime(2026, 1, 15, 0, 0, tzinfo=AMS)
    prices = (
        [PriceSlot(t0 + i * SLOT, 0.05) for i in range(40)]
        + [PriceSlot(t0 + (40 + i) * SLOT, 0.80) for i in range(16)]
    )
    cfg = PlannerConfig(
        charge_slots=30, discharge_slots=8, round_trip_efficiency=1.0,
        degradation_eur_per_kwh=0.0, risk_margin_eur_per_kwh=0.0,
        max_daily_grid_charge_kwh=12.0, already_bought_today_kwh=8.0,
    )
    plan = plan_rule_based(prices, t0, cfg, max_charge_w=4000.0)
    charged = [s for s in plan.slots if s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET]
    assert len(charged) <= 4
    assert len(charged) == 4


def test_winter_refuses_new_charge_when_the_cycle_budget_is_spent():
    """#318: after 1.5 EFC today the winter planner names 'Cycle-budget op' and stops buying."""
    t0 = datetime(2026, 1, 15, 0, 0, tzinfo=AMS)
    prices = (
        [PriceSlot(t0 + i * SLOT, 0.05) for i in range(40)]
        + [PriceSlot(t0 + (40 + i) * SLOT, 0.80) for i in range(16)]
    )
    common = dict(
        charge_slots=30, discharge_slots=8, round_trip_efficiency=1.0,
        degradation_eur_per_kwh=0.0, risk_margin_eur_per_kwh=0.0,
        max_daily_grid_charge_kwh=80.0,
    )

    def _n(max_cycles: float, charged: float = 0.0) -> int:
        plan = plan_rule_based(
            prices, t0, PlannerConfig(
                **common, max_cycles_per_day=max_cycles,
                charged_today_kwh=charged, discharged_today_kwh=0.0,
            ),
            max_charge_w=4000.0, usable_kwh=10.0,
        )
        return sum(s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET for s in plan.slots)

    assert _n(2.0) > _n(1.0) > _n(0.5)
    spent = plan_rule_based(
        prices, t0, PlannerConfig(
            **common, max_cycles_per_day=1.5, charged_today_kwh=30.0,
        ),
        max_charge_w=4000.0, usable_kwh=10.0,
    )
    assert not any(s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET for s in spent.slots)
    assert any(s.reason == "Cycle-budget op (1,5 EFC)" for s in spent.slots)


# --- #326 evening reserve (F-17 / F-24) -----------------------------------------------------------
_EVENING_HOLD = "Ochtend ingehouden voor avondpiek"
_EMS326_NOW = datetime(2026, 1, 15, 0, 0, tzinfo=AMS)


def _ems326_price(dt: datetime, *, evening: bool) -> float:
    hour = dt.hour
    if 7 <= hour < 9:
        return 0.40
    if evening and 18 <= hour < 21:
        return 0.45
    if hour < 7:
        return 0.05
    if hour >= 21:
        return 0.08
    return 0.12


def _ems326_load_shaped(dt: datetime) -> float:
    hour = dt.hour
    if 7 <= hour < 9:
        return 3000.0
    if 18 <= hour < 21:
        return 1000.0
    return 0.0


def _ems326_load_evening_only(dt: datetime) -> float:
    hour = dt.hour
    if 18 <= hour < 21:
        return 200.0
    return 0.0


def _ems326_plan(price_of, load_of, soc_pct: float):
    prices = [
        PriceSlot(_EMS326_NOW + i * SLOT, price_of(_EMS326_NOW + i * SLOT))
        for i in range(96)
    ]
    load = {p.start: load_of(p.start) for p in prices}
    plan = plan_rule_based(
        prices, _EMS326_NOW, PlannerConfig(round_trip_efficiency=0.90, site_tz=AMS),
        soc_pct=soc_pct, load_w_by=load, usable_kwh=10.0, reserve_soc_pct=10.0,
        max_charge_w=4000.0, max_discharge_w=4000.0,
    )
    return prices, load, plan


def _ems326_row(slot) -> dict:
    return {
        "start": slot.start.isoformat(),
        "intent": slot.intent.value,
        "reason": slot.reason,
        "target_soc": slot.target_soc,
        "power_w": slot.power_w,
        "floor_soc": slot.floor_soc,
        "deadline": slot.deadline.isoformat() if slot.deadline else None,
    }


def test_morning_discharge_holds_energy_for_the_evening_peak():
    """#326 AC1: morning peak must not spend the energy the evening peak still needs."""
    import json
    from pathlib import Path

    from ems.planner.projection import BatteryModel, evening_reserve_kwh, project_energy

    _prices, load, plan = _ems326_plan(
        lambda dt: _ems326_price(dt, evening=True), _ems326_load_shaped, 60.0,
    )
    golden = json.loads(
        Path("ems/tests/fixtures/evening_reserve_golden.json").read_text()
    )
    charge = [_ems326_row(s) for s in plan.slots
              if s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET]
    assert charge == golden["multi_peak_charge_slots"]
    assert not any(s.intent is BatteryIntent.EXPORT_FOR_PROFIT for s in plan.slots)
    held = [s for s in plan.slots if s.reason == _EVENING_HOLD]
    assert [s.start.strftime("%H:%M") for s in held] == ["08:45"]
    assert all(s.intent is BatteryIntent.HOLD_RESERVE for s in held)
    morning = [
        s for s in plan.slots
        if s.start.astimezone(AMS).hour in (7, 8) and s.reason != _EVENING_HOLD
    ]
    assert morning and all(s.intent is BatteryIntent.DISCHARGE_FOR_LOAD for s in morning)
    need, evening_start = evening_reserve_kwh(
        plan.slots, load_w_by=load, usable_kwh=10.0, reserve_soc_pct=10.0,
        max_discharge_w=4000.0, round_trip_efficiency=0.90, site_tz=AMS,
    )
    assert evening_start == datetime(2026, 1, 15, 18, 0, tzinfo=AMS)
    model = BatteryModel(
        usable_kwh=10.0, max_charge_w=4000.0, max_discharge_w=4000.0,
        round_trip_efficiency=0.90, reserve_soc_pct=10.0,
    )
    proj = project_energy(
        plan.slots, start_soc_pct=60.0, solar_w_by={}, load_w_by=load, model=model,
        charge_target_soc_pct=plan.target_soc,
    )
    entering = next(
        p for p in proj
        if p.start.astimezone(AMS).hour == 17 and p.start.astimezone(AMS).minute == 45
    )
    soc_kwh = entering.soc_pct / 100.0 * 10.0
    assert soc_kwh >= 1.0 + need
    assert soc_kwh == 4.466014094705338


def test_evening_reserve_leaves_no_peak_and_enough_soc_plans_unchanged():
    """#326 AC2: no evening peak, or enough SoC, keeps today's full slot list."""
    import json
    from pathlib import Path

    golden = json.loads(
        Path("ems/tests/fixtures/evening_reserve_golden.json").read_text()
    )
    _, _, no_eve = _ems326_plan(
        lambda dt: _ems326_price(dt, evening=False), _ems326_load_shaped, 60.0,
    )
    _, _, enough = _ems326_plan(
        lambda dt: _ems326_price(dt, evening=True), _ems326_load_evening_only, 100.0,
    )
    assert [_ems326_row(s) for s in no_eve.slots] == golden["no_evening_peak"]
    assert [_ems326_row(s) for s in enough.slots] == golden["enough_soc"]
    assert not any(s.reason == _EVENING_HOLD for s in no_eve.slots)
    assert not any(s.reason == _EVENING_HOLD for s in enough.slots)
