"""Charge goal estimates are for display only."""
from datetime import UTC, datetime, timedelta

from ems.control.override_must_charge import MustChargeOverride
from ems.domain import BatteryIntent
from ems.planner.projection import BatteryModel, project_energy
from ems.planner.schedule import SLOT, Plan, PlanSlot
from ems.sources.prices import PriceSlot
from ems.web.charge_goal import charge_goal, price_comparison

START = datetime(2026, 12, 16, 3, 0, tzinfo=UTC)
NOW = START + timedelta(minutes=10)
END = START + SLOT * 2
MODEL = BatteryModel(usable_kwh=10, max_charge_w=4000, max_discharge_w=4000,
                     round_trip_efficiency=1, reserve_soc_pct=5)


def test_observed_charge_excludes_house_use_and_rejects_gaps():
    from ems.web.charge_goal import observed_charge_cost

    rec = MustChargeOverride(80, END, START, END, True)
    prices = [PriceSlot(START, .20), PriceSlot(START + SLOT, .40)]
    rows = [{"ts": (START + n * SLOT).isoformat(), "grid_power_w": grid,
             "battery_power_w": -2000} for n, grid in enumerate((3000, 1000))]
    assert observed_charge_cost(rec, rows, prices, 900) == .20
    # A tap halfway through a sample must only count the remaining part of it.
    partial = MustChargeOverride(80, END, START + timedelta(seconds=450), END, True)
    assert observed_charge_cost(partial, rows, prices, 900) == .15
    assert observed_charge_cost(rec, rows, prices[:1], 900) is None
    assert observed_charge_cost(rec, rows[1:], prices, 900) is None


def _graph(level=45, deadline=END, *, paused=False, watch=False, warning=None, missing=False):
    rec = MustChargeOverride(50, deadline, NOW, deadline, True)
    slots = [PlanSlot(START, BatteryIntent.HOLD_RESERVE, "hold"),
             PlanSlot(START + SLOT, BatteryIntent.GRID_CHARGE_TO_TARGET, "goal",
                      target_soc=50, power_w=4000)]
    plan = Plan(created_at=NOW, slots=tuple(slots))
    projected = project_energy(slots, start_soc_pct=level, solar_w_by={},
                               load_w_by={s.start: 0 for s in slots}, model=MODEL)
    fp = dict(now=NOW, current_soc=level, plan=plan,
              projected=projected[:1] if missing else projected)
    return charge_goal(rec, fp, MODEL, paused=paused, watch_only=watch, warning=warning)


def test_partial_quarter_and_early_finish_are_distinct_from_deadline():
    goal = _graph()
    assert goal["charge_start"] == (START + SLOT).isoformat()
    assert goal["ready_at"] == (START + timedelta(minutes=23)).isoformat()
    assert goal["deadline"] == END.isoformat()
    assert [p["soc_pct"] for p in goal["points"]] == [45, 45, 50, 50]
    assert goal["points"][0]["ts"] == NOW.isoformat()


def test_no_fictitious_finish_when_paused_incomplete_or_unreachable():
    assert _graph(deadline=NOW) is None
    for goal, state in [
        (_graph(level=50), "met"), (_graph(missing=True), "pending"),
        (_graph(paused=True), "paused"), (_graph(watch=True), "watch_only"),
        (_graph(warning="cap"), "limited"), (_graph(level=30), "shortfall"),
        (_graph(deadline=START + timedelta(minutes=16)), "shortfall"),
    ]:
        assert goal["state"] == state
        assert goal["ready_at"] is None


def test_price_comparison_counts_only_remaining_import_and_requires_matching_inputs():
    rec = MustChargeOverride(50, END, NOW, END, True)
    prices = [PriceSlot(START, 0.34), PriceSlot(START + SLOT, 0.34)]

    def run(intent):
        slots = tuple(PlanSlot(p.start, intent, "test", target_soc=50, power_w=4000)
                      for p in prices)
        samples = project_energy(slots, start_soc_pct=40, solar_w_by={},
                                 load_w_by={s.start: 300 for s in slots}, model=MODEL)
        return Plan(created_at=NOW, slots=slots), samples, prices

    base = run(BatteryIntent.HOLD_RESERVE)
    trial = run(BatteryIntent.GRID_CHARGE_TO_TARGET)

    def compare(other):
        return price_comparison(rec, NOW, 40, MODEL, base, other, 0.30, 0.35)

    result = compare(trial)
    assert result["moment"]["ts"] == NOW.isoformat()
    assert result["moment"]["grid_w"] == 4300
    assert result["ready_at"] == (NOW + timedelta(minutes=15)).isoformat()
    assert result["import_delta_kwh"] == 1
    assert result["cost_delta_eur"] == 0.34
    assert compare(base) is None
    assert compare((*trial[:2], prices[1:])) is None
    assert compare((*trial[:2], [PriceSlot(START, 0.33), prices[1]])) is None
