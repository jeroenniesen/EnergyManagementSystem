"""Charge-completion + missed-window recovery (SPEC §8.12, BACKLOG B-16).

Pure planner tests with canned prices/SoC. Plans are FUTURE-only (slots from `now`), exactly like
a live horizon-filtered plan, so the projection gate behaves as it does in production. Covers the
on-pace / behind / missed classification, the cheapest-remaining catch-up (numeric identity against
the shared per-slot sizing), the honest partial when the hours run out, and that a recovered plan
passes the §8.11 validator (incl. the B-22 projection gate)."""
import math
from datetime import UTC, datetime, timedelta

from ems.domain import BatteryIntent, CapabilityReport
from ems.planner.charge_need import stored_kwh_per_slot
from ems.planner.economics import max_buy_for_peak, max_buy_for_planner_config
from ems.planner.projection import BatteryModel, ProjectedSlot, project_energy
from ems.planner.recovery import (
    BEHIND,
    COMPLETE,
    MISSED,
    NOT_APPLICABLE,
    ON_PACE,
    build_catch_up_plan,
    check_charge_completion,
    recover_if_needed,
    warrant_car_session_catchup,
)
from ems.planner.rule_based import PlannerConfig
from ems.planner.schedule import SLOT, Plan, PlanSlot
from ems.planner.validator import validate_plan
from ems.sources.prices import PriceSlot

T0 = datetime(2026, 1, 15, 0, 0, tzinfo=UTC)  # a winter night
DEADLINE = T0 + 30 * SLOT  # 07:30 — the morning peak

USABLE = 10.0
RESERVE = 10.0
MAX_CHARGE_W = 4000.0
RTE = 0.90
SLOT_KWH = stored_kwh_per_slot(MAX_CHARGE_W, RTE)  # ≈0.949 kWh DC per full-power slot


def _price(i: int, eur: float) -> PriceSlot:
    return PriceSlot(start=T0 + i * SLOT, eur_per_kwh=eur)


def _slot(i: int, intent: BatteryIntent, **kw) -> PlanSlot:
    return PlanSlot(T0 + i * SLOT, intent, "x", **kw)


def _committed_plan(*, charge_idx=(), start_idx=0, end_idx=32, peak=(28, 29),
                    target_soc=80.0, deadline=DEADLINE) -> Plan:
    """A committed winter plan over slots [start_idx, end_idx): grid-charge at `charge_idx`,
    discharge the morning peak, else self-consumption. A future-only horizon like the live plan."""
    slots = []
    for i in range(start_idx, end_idx):
        if i in charge_idx:
            slots.append(_slot(i, BatteryIntent.GRID_CHARGE_TO_TARGET, target_soc=target_soc,
                               power_w=MAX_CHARGE_W, floor_soc=RESERVE, deadline=deadline))
        elif i in peak:
            slots.append(_slot(i, BatteryIntent.DISCHARGE_FOR_LOAD))
        else:
            slots.append(_slot(i, BatteryIntent.ALLOW_SELF_CONSUMPTION))
    return Plan(created_at=T0, slots=tuple(slots), strategy="winter",
                target_soc=target_soc, deadline=deadline)


# --------------------------------------------------------------------------------------------------
# check_charge_completion
# --------------------------------------------------------------------------------------------------
def test_not_applicable_without_committed_target():
    plan = Plan(created_at=T0, slots=(_slot(0, BatteryIntent.ALLOW_SELF_CONSUMPTION),),
                strategy="winter")  # no target/deadline
    s = check_charge_completion(plan, T0, 50.0)
    assert s.status == NOT_APPLICABLE and s.needs_recovery is False


def test_complete_when_at_or_above_target():
    plan = _committed_plan(charge_idx=range(8, 16))
    s = check_charge_completion(plan, T0 + 20 * SLOT, 82.0)
    assert s.status == COMPLETE and s.gap_pp == 0.0 and s.needs_recovery is False


def test_on_pace_within_margin():
    plan = _committed_plan(charge_idx=range(8, 16))  # target 80
    s = check_charge_completion(plan, T0 + 20 * SLOT, 77.0, margin_pp=5.0)  # 3 pp short
    assert s.status == ON_PACE and s.needs_recovery is False


def test_behind_within_ramp_passes():
    # Mid-window, still short but future charge slots remain and we're on the tolerated ramp.
    plan = _committed_plan(charge_idx=range(8, 24))  # charges 02:00–06:00
    s = check_charge_completion(plan, T0 + 12 * SLOT, 40.0)  # 03:00, short but early on the ramp
    assert s.status == BEHIND and s.needs_recovery is False


def test_missed_when_deadline_passed_and_short():
    plan = _committed_plan(charge_idx=range(8, 16), end_idx=34)
    s = check_charge_completion(plan, DEADLINE + SLOT, 45.0)  # past 07:30, 35 pp short
    assert s.status == MISSED and s.needs_recovery is True
    assert "deadline" in s.reason


def test_missed_when_nothing_scheduled_before_deadline():
    # Committed target, deadline ahead, but the arbitrage pool was priced out → NO charge slots.
    plan = _committed_plan(charge_idx=())
    s = check_charge_completion(plan, T0 + 4 * SLOT, 30.0)  # 01:00, 50 pp short, nothing planned
    assert s.status == MISSED and s.needs_recovery is True
    assert "nothing scheduled" in s.reason


def test_missed_off_ramp_late_in_window():
    # Charge slots exist but we're near the deadline and still far short → off the ramp.
    plan = _committed_plan(charge_idx=range(8, 16))
    s = check_charge_completion(plan, DEADLINE - SLOT, 45.0)  # 07:15, 35 pp short
    assert s.status == MISSED and s.needs_recovery is True


def test_future_charge_after_morning_deadline_is_not_missed():
    """Regression: afternoon buy after an earlier plan.deadline must not be labeled MISSED.

    Winter multi-peak plans keep ``plan.deadline`` on the first peak while DISCHARGE peaks (and
    catch-up) run until the last peak. Completion must use that same effective horizon — otherwise
    a 10:28 notification claims the still-future 11:30–11:45 window was already missed.
    """
    morning = T0 + 34 * SLOT  # 08:30
    afternoon = T0 + 46 * SLOT  # 11:30
    # Evening peak extends the recovery horizon past the afternoon buy.
    plan = _committed_plan(
        charge_idx=(46,), start_idx=40, end_idx=80, peak=(78,),
        target_soc=80.0, deadline=morning,
    )
    now = T0 + 42 * SLOT + timedelta(minutes=13)  # ~10:28
    assert afternoon > now
    s = check_charge_completion(plan, now, 50.0)
    assert s.status != MISSED, s.reason
    assert s.needs_recovery is False
    prices = [
        PriceSlot(start=T0 + i * SLOT, eur_per_kwh=0.40 if i == 78 else 0.10)
        for i in range(80)
    ]
    out, status, catch = recover_if_needed(
        plan, now, soc_pct=50.0, prices=prices, usable_kwh=USABLE,
        reserve_soc_pct=RESERVE, max_charge_w=MAX_CHARGE_W, round_trip_efficiency=RTE,
    )
    assert catch is None and out is plan
    assert status.status != MISSED
    # Defense in depth: catch-up notes must not name a still-future HH:MM as missed.
    from ems.planner.recovery import _window_label, build_catch_up_plan
    assert "11:30" not in _window_label(plan, now=now)
    forced = build_catch_up_plan(
        plan, now, soc_pct=50.0, prices=prices, usable_kwh=USABLE,
        reserve_soc_pct=RESERVE, max_charge_w=MAX_CHARGE_W, round_trip_efficiency=RTE,
    )
    assert "11:30" not in forced.note


def test_missed_when_no_charge_left_before_last_peak():
    """After the morning deadline, with no buys left before the evening peak → still MISSED."""
    morning = T0 + 34 * SLOT
    plan = _committed_plan(
        charge_idx=(), start_idx=40, end_idx=80, peak=(78,),
        target_soc=80.0, deadline=morning,
    )
    now = T0 + 42 * SLOT  # 10:30, morning deadline already passed
    s = check_charge_completion(plan, now, 50.0)
    assert s.status == MISSED and s.needs_recovery is True
    assert "19:30" in s.reason  # effective horizon, not the stale morning deadline


def test_next_day_only_charge_does_not_block_same_day_catch_up():
    """Tomorrow's overnight buy must not mark today's shortfall BEHIND / skip catch-up.

    Live winter plans often already contain next-night cheap slots while ``plan.deadline`` is
    still today's peak. Completion horizon is same-day peaks only; catch-up can still top up
    before tonight.
    """
    today_peak = T0 + 68 * SLOT  # 17:00
    tomorrow_charge = 24 * 4 + 14  # next day 03:30
    tomorrow_peak = 24 * 4 + 75  # next day 18:45
    peaks = (68, 69, tomorrow_peak)
    plan = _committed_plan(
        charge_idx=(tomorrow_charge,), start_idx=8, end_idx=tomorrow_peak + 2,
        peak=peaks,
        target_soc=80.0, deadline=today_peak,
    )
    now = T0 + 8 * SLOT  # 02:00
    s = check_charge_completion(plan, now, 5.0)
    assert s.status == MISSED and s.needs_recovery is True
    prices = [
        PriceSlot(
            start=T0 + i * SLOT,
            eur_per_kwh=0.40 if i in peaks else 0.10,
        )
        for i in range(tomorrow_peak + 2)
    ]
    out, status, catch = recover_if_needed(
        plan, now, soc_pct=5.0, prices=prices, usable_kwh=USABLE,
        reserve_soc_pct=RESERVE, max_charge_w=MAX_CHARGE_W, round_trip_efficiency=RTE,
    )
    assert status.status == MISSED
    assert catch is not None
    assert catch.slots_used > 0
    assert any(
        s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET and s.start.date() == now.date()
        for s in out.slots
    )


# --------------------------------------------------------------------------------------------------
# honest_partial_from_projection (#162)
# --------------------------------------------------------------------------------------------------
def test_honest_partial_lowers_target_keeps_charge_and_passes_as_warn():
    """Short-of-target recovery must NOT force AUTO: lower target, keep charging, finding=warn."""
    from ems.planner.recovery import honest_partial_from_projection

    plan = _committed_plan(charge_idx=range(8, 14), target_soc=88.0)  # ambitious overnight
    # Projection climbs only to 68% by the morning deadline — classic death-spiral inputs.
    proj = []
    for i, s in enumerate(plan.slots):
        # Rough climb during charge slots 8..13, then flat — tops out ~68%.
        if i < 8:
            soc = 5.0 + i * 0.5
        elif i <= 13:
            soc = 9.0 + (i - 7) * 10.0  # → ~69% by end of slot 13
        else:
            soc = 68.0
        proj.append(ProjectedSlot(
            s.start, s.intent, min(soc, 68.0), 0, 0, 0, 0,
        ))
    # Before resize: warn (not unsafe), and still applicable.
    v0 = validate_plan(plan, soc_pct=5.0, data_quality="complete", min_reserve_soc=RESERVE,
                       capability=CAP, projection=proj, validate_projection=True,
                       min_dwell=timedelta(seconds=0))
    assert v0.ok is True
    assert any(f.code == "projection_short_of_target" and f.severity == "warn"
               for f in v0.findings)

    resized = honest_partial_from_projection(plan, proj, min_reserve_soc=RESERVE)
    assert resized is not plan
    assert resized.target_soc is not None and resized.target_soc <= 68.0 + 1e-6
    assert resized.target_soc >= RESERVE
    charge = [s for s in resized.slots if s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET]
    assert len(charge) == 6  # charge slots kept — best-effort
    assert all(s.target_soc == resized.target_soc for s in charge)
    # After resize the plan is self-consistent vs its own projection.
    v1 = validate_plan(resized, soc_pct=5.0, data_quality="complete", min_reserve_soc=RESERVE,
                       capability=CAP, projection=proj, validate_projection=True,
                       min_dwell=timedelta(seconds=0))
    assert v1.ok is True
    assert not any(f.code == "projection_short_of_target" for f in v1.findings)


def test_honest_partial_leaves_reachable_plan_unchanged():
    from ems.planner.recovery import honest_partial_from_projection

    plan = _committed_plan(charge_idx=range(8, 16), target_soc=80.0)
    proj = [ProjectedSlot(s.start, s.intent, 80.0, 0, 0, 0, 0) for s in plan.slots]
    assert honest_partial_from_projection(plan, proj, min_reserve_soc=RESERVE) is plan


def test_honest_partial_buy_setpoint_not_deadline_soc_after_drain():
    """2026-12-05 10:45: buy climbs then day drains — setpoint is buy peak, not deadline SoC."""
    from ems.planner.recovery import honest_partial_from_projection

    # One afternoon buy slot (idx 10), then ALLOW drain to ~24% by morning-style deadline.
    plan = _committed_plan(charge_idx=(10,), target_soc=100.0)
    proj = []
    for i, s in enumerate(plan.slots):
        if i < 10:
            soc = 51.0
        elif i == 10:
            soc = 58.0  # end of cheap GRID_CHARGE buy
        else:
            # Drain toward deadline — must NOT become the Indevolt P_SOC.
            soc = max(24.0, 58.0 - (i - 10) * 2.0)
        proj.append(ProjectedSlot(s.start, s.intent, soc, 0, 0, 0, 0))
    resized = honest_partial_from_projection(
        plan, proj, min_reserve_soc=RESERVE, soc_pct=51.0,
    )
    assert resized is not plan
    assert resized.target_soc is not None
    assert abs(resized.target_soc - 58.0) < 1e-6
    assert resized.target_soc >= 51.0 - 1e-6
    charge = [s for s in resized.slots if s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET]
    assert len(charge) == 1
    assert charge[0].target_soc == 58.0
    assert "buy target 58%" in charge[0].reason
    assert "deadline projects 24%" in charge[0].reason  # drain figure ≠ buy setpoint


def test_honest_partial_skips_only_when_buy_peak_at_or_below_measured():
    """Flat buy-peak ≤ measured → no kWh to add; skip (HOLD with peak ahead)."""
    from ems.planner.recovery import honest_partial_from_projection

    plan = _committed_plan(charge_idx=range(8, 14), target_soc=88.0)
    # Projection never climbs during charge (already at measured); deadline lower still.
    proj = []
    for i, s in enumerate(plan.slots):
        soc = 51.0 if i <= 13 else 24.0
        proj.append(ProjectedSlot(s.start, s.intent, soc, 0, 0, 0, 0))
    resized = honest_partial_from_projection(
        plan, proj, min_reserve_soc=RESERVE, soc_pct=51.0,
    )
    charge = [s for s in resized.slots if s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET]
    assert charge == []
    held = [s for s in resized.slots if s.intent is BatteryIntent.HOLD_RESERVE]
    assert held
    assert all("skip charge" in s.reason for s in held)
    assert all("buy peak 51%" in s.reason for s in held)


def test_honest_partial_keeps_charge_when_measured_still_below_projected():
    from ems.planner.recovery import honest_partial_from_projection

    plan = _committed_plan(charge_idx=range(8, 14), target_soc=88.0)
    proj = [ProjectedSlot(s.start, s.intent, 68.0, 0, 0, 0, 0) for s in plan.slots]
    resized = honest_partial_from_projection(
        plan, proj, min_reserve_soc=RESERVE, soc_pct=40.0,
    )
    assert resized.target_soc is not None
    assert abs(resized.target_soc - 68.0) < 1e-6
    charge = [s for s in resized.slots if s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET]
    assert len(charge) == 6
    assert all(s.target_soc == 68.0 for s in charge)


def test_truly_unsafe_below_reserve_still_blocks():
    """Écht onveilig (projection under reserve) blijft fail-safe — #162 AC (b)."""
    plan = _committed_plan(charge_idx=range(8, 12), target_soc=80.0)
    # Projection drains below reserve — must stay control-blocking.
    proj = [ProjectedSlot(s.start, BatteryIntent.DISCHARGE_FOR_LOAD, 5.0, 0, 0, 0, 0)
            for s in plan.slots]
    v = validate_plan(plan, soc_pct=50.0, data_quality="complete", min_reserve_soc=RESERVE,
                      capability=CAP, projection=proj, validate_projection=True,
                      min_dwell=timedelta(seconds=0))
    assert v.ok is False and v.status == "unsafe"
    assert any(f.code == "projection_below_reserve" for f in v.findings)


def test_unsafe_data_quality_still_blocks_despite_short_of_target_warn():
    """Incomplete/unsafe inputs still fail-safe to AUTO — #162 AC (b)."""
    plan = _committed_plan(charge_idx=range(8, 12), target_soc=88.0)
    proj = [ProjectedSlot(s.start, s.intent, 40.0, 0, 0, 0, 0) for s in plan.slots]
    v = validate_plan(plan, soc_pct=5.0, data_quality="unsafe", min_reserve_soc=RESERVE,
                      capability=CAP, projection=proj, validate_projection=True,
                      min_dwell=timedelta(seconds=0))
    assert v.ok is False
    assert any(f.code == "stale_inputs" for f in v.findings)


# --------------------------------------------------------------------------------------------------
# build_catch_up_plan
# --------------------------------------------------------------------------------------------------
def _build(soc, plan, prices, now=T0, **kw):
    base = dict(soc_pct=soc, prices=prices, usable_kwh=USABLE, reserve_soc_pct=RESERVE,
                max_charge_w=MAX_CHARGE_W, round_trip_efficiency=RTE)
    base.update(kw)
    return build_catch_up_plan(plan, now, **base)


def test_catch_up_sizes_cheapest_remaining_slots_numeric_identity():
    # 50 pp short of 80% on a 10 kWh pack = 5.0 kWh DC. Each slot stores SLOT_KWH → ceil(5/SLOT).
    plan = _committed_plan(charge_idx=())  # priced out, no charge slots
    # slots 8..13 clearly cheapest; the peak and the rest dear.
    prices = [_price(i, 0.10 if 8 <= i <= 13 else (0.40 if i in (28, 29) else 0.30))
              for i in range(32)]
    r = _build(30.0, plan, prices)  # now=00:00, target 80% → 5.0 kWh short
    expected_slots = math.ceil((80.0 - 30.0) / 100.0 * USABLE / SLOT_KWH)
    assert expected_slots == 6
    assert r.feasible is True
    assert r.slots_used == expected_slots
    assert r.target_soc == 80.0 and r.kwh_short == 0.0
    charge = [s for s in r.plan.slots if s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET]
    assert len(charge) == expected_slots
    assert {s.start for s in charge} == {T0 + i * SLOT for i in range(8, 14)}  # the cheapest six
    assert all(s.power_w == MAX_CHARGE_W and s.target_soc == 80.0 for s in charge)
    assert all(s.deadline == DEADLINE for s in charge)
    assert "catch-up" in r.reason and "80%" in r.reason


def test_catch_up_never_overwrites_a_discharge_peak():
    plan = _committed_plan(charge_idx=())
    # Make the peak slots (28,29) the very cheapest — they must STILL not become charge slots.
    prices = [_price(i, 0.01 if i in (28, 29) else 0.30) for i in range(32)]
    r = _build(30.0, plan, prices)
    charge_starts = {s.start for s in r.plan.slots
                     if s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET}
    assert (T0 + 28 * SLOT) not in charge_starts and (T0 + 29 * SLOT) not in charge_starts


def test_original_charge_slots_are_superseded_not_double_counted():
    # A plan that DID have (now-superseded) charge slots must charge in EXACTLY the chosen set.
    plan = _committed_plan(charge_idx=range(4, 20))  # lots of stale charge slots
    prices = [_price(i, 0.10 if 8 <= i <= 13 else 0.30) for i in range(32)]
    r = _build(30.0, plan, prices)
    charge = [s for s in r.plan.slots if s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET]
    assert {s.start for s in charge} == {T0 + i * SLOT for i in range(8, 14)}


def test_zero_slot_catch_up_omits_target_percentage():
    """#316: no open buy slot → note/reason name no target percentage. Plan slots stay empty."""
    plan = _committed_plan(charge_idx=())
    # Peak is far below every other price, so the recovery buy ceiling excludes them all.
    prices = [_price(i, 0.01 if i in (28, 29) else 0.80) for i in range(32)]
    r = _build(30.0, plan, prices)
    assert r.slots_used == 0
    assert "%" not in r.reason and "%" not in r.note
    assert r.feasible is False
    assert not any(s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET for s in r.plan.slots)
    assert r.plan.target_soc == r.target_soc


def test_impossible_catch_up_is_honest_partial():
    # Deadline very close: from now only two slots remain, far short of the 5 kWh needed.
    near = T0 + 12 * SLOT  # 03:00
    plan = _committed_plan(charge_idx=(), start_idx=10, peak=(), deadline=near, target_soc=80.0)
    prices = [_price(i, 0.10) for i in range(32)]
    r = _build(30.0, plan, prices, now=T0 + 10 * SLOT)  # 02:30 → only slots 10,11 before 03:00
    assert r.slots_used == 2
    assert r.feasible is False
    assert r.target_soc < 80.0 and r.kwh_short > 0.0
    assert "partial" in r.reason and "not 80%" in r.reason
    assert r.target_soc >= RESERVE  # never proposes a target below the reserve floor
    assert "short" in r.note.lower()


# --------------------------------------------------------------------------------------------------
# recovered plan passes the §8.11 validator (incl. B-22 projection gate)
# --------------------------------------------------------------------------------------------------
CAP = CapabilityReport(services=("charge", "discharge"), energy_mode_options=(),
                       has_standby=True, has_grid_charge_switch=True, p1_paired=True,
                       max_charge_w=MAX_CHARGE_W, max_discharge_w=MAX_CHARGE_W)


def _project(plan, soc):
    model = BatteryModel(usable_kwh=USABLE, max_charge_w=MAX_CHARGE_W, max_discharge_w=MAX_CHARGE_W,
                         round_trip_efficiency=RTE, reserve_soc_pct=RESERVE)
    load_by = {s.start: 0.0 for s in plan.slots}  # isolate charge reachability
    return project_energy(plan.slots, start_soc_pct=soc, solar_w_by={}, load_w_by=load_by,
                         model=model, charge_target_soc_pct=plan.target_soc)


def _validate(plan, soc):
    return validate_plan(plan, soc_pct=soc, data_quality="complete", min_reserve_soc=RESERVE,
                         capability=CAP, projection=_project(plan, soc), validate_projection=True,
                         min_dwell=timedelta(seconds=0))


def test_recovered_plan_passes_validator_including_projection_gate():
    plan = _committed_plan(charge_idx=())
    prices = [_price(i, 0.10 if 8 <= i <= 13 else 0.30) for i in range(32)]
    r = _build(30.0, plan, prices)
    v = _validate(r.plan, 30.0)
    assert v.ok, [f.to_dict() for f in v.findings]


def test_partial_recovery_target_is_reachable_by_its_own_projection():
    # The lowered partial target must be self-consistent: check #6 must not reject it.
    near = T0 + 12 * SLOT
    plan = _committed_plan(charge_idx=(), start_idx=10, peak=(), deadline=near, target_soc=80.0)
    prices = [_price(i, 0.10) for i in range(32)]
    r = _build(30.0, plan, prices, now=T0 + 10 * SLOT)
    v = _validate(r.plan, 30.0)
    assert v.ok, [f.to_dict() for f in v.findings]


# --------------------------------------------------------------------------------------------------
# recover_if_needed (the pure control-loop entry point)
# --------------------------------------------------------------------------------------------------
def _recover(soc, plan, prices, now, **kw):
    base = dict(soc_pct=soc, prices=prices, usable_kwh=USABLE, reserve_soc_pct=RESERVE,
                max_charge_w=MAX_CHARGE_W, round_trip_efficiency=RTE)
    base.update(kw)
    return recover_if_needed(plan, now, **base)


def test_recover_if_needed_disabled_is_todays_behaviour():
    plan = _committed_plan(charge_idx=(), end_idx=34)
    prices = [_price(i, 0.10) for i in range(34)]
    out_plan, status, catch = _recover(30.0, plan, prices, DEADLINE + SLOT, enabled=False)
    assert out_plan is plan and catch is None
    assert status.status == MISSED  # still diagnosed, just not acted on


def test_recover_if_needed_on_pace_returns_plan_unchanged():
    plan = _committed_plan(charge_idx=range(8, 16))
    prices = [_price(i, 0.10) for i in range(32)]
    out_plan, status, catch = _recover(78.0, plan, prices, T0 + 20 * SLOT)  # within margin
    assert out_plan is plan and catch is None and status.status == ON_PACE


def test_recover_if_needed_missed_returns_catch_up_plan():
    plan = _committed_plan(charge_idx=())  # priced out: no charge slots
    prices = [_price(i, 0.10 if 8 <= i <= 20 else 0.30) for i in range(32)]
    out_plan, status, catch = _recover(30.0, plan, prices, T0 + 4 * SLOT)
    assert status.status == MISSED and catch is not None
    assert out_plan is catch.plan
    assert any(s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET for s in out_plan.slots)


def test_warrant_car_session_catchup_requires_shortfall_before_last_peak():
    plan = _committed_plan(charge_idx=range(8, 12), target_soc=80.0)
    assert warrant_car_session_catchup(plan, T0 + 10 * SLOT, 50.0)
    assert not warrant_car_session_catchup(plan, T0 + 10 * SLOT, 79.0)
    assert not warrant_car_session_catchup(plan, DEADLINE + SLOT, 50.0)


def test_car_session_catchup_triggers_catch_up_when_behind_but_not_yet_missed():
    # Still on the pace ramp (BEHIND) after a car session blocked the morning buys — force recovery
    # so the cheapest remaining slots before the evening peak are picked up immediately.
    plan = _committed_plan(charge_idx=range(8, 14), target_soc=80.0)
    prices = [_price(i, 0.10 if i < 16 else 0.35) for i in range(32)]
    now = T0 + 10 * SLOT
    status_only = check_charge_completion(plan, now, 62.0, margin_pp=5.0)
    assert status_only.status == BEHIND
    out_plan, status, catch = _recover(
        62.0, plan, prices, now, car_session_catchup=True,
    )
    assert status.status == MISSED
    assert "car session ended" in status.reason
    assert catch is not None
    assert any(s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET for s in out_plan.slots)


def test_recover_if_needed_skips_summer_solar_hoped_target():
    # A summer solar-first target is weather-hoped, NOT a grid-charge commitment — recovery must not
    # grid-charge to "catch it up" (the documented over-buy). Diagnosed missed, but never acted on.
    plan = _committed_plan(charge_idx=())
    plan = Plan(created_at=T0, slots=plan.slots, strategy="summer",
                target_soc=80.0, deadline=DEADLINE)
    prices = [_price(i, 0.10) for i in range(32)]
    out_plan, status, catch = _recover(30.0, plan, prices, T0 + 4 * SLOT)
    assert out_plan is plan and catch is None
    assert status.status == MISSED  # still diagnosed, just not a grid-charge catch-up


def test_catch_up_respects_daily_grid_charge_cap():
    """AC1: a large missed-window catch-up still stays within 12 kWh of new grid charge."""
    deadline = T0 + 60 * SLOT
    plan = _committed_plan(
        charge_idx=(), end_idx=64, peak=(60, 61), target_soc=100.0, deadline=deadline,
    )
    prices = [_price(i, 0.50 if i in (60, 61) else 0.05) for i in range(64)]
    result = _build(
        0.0, plan, prices, usable_kwh=40.0, max_charge_w=4000.0,
        round_trip_efficiency=1.0, max_daily_grid_charge_kwh=12.0,
        already_bought_today_kwh=0.0,
    )
    charged = [s for s in result.plan.slots if s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET]
    assert sum(s.target_kwh or 0.0 for s in charged) <= 12.0 + 1e-6
    assert any(s.reason == "Dagplafond 12 kWh bereikt" for s in result.plan.slots)


def test_catch_up_buy_ceiling_matches_winter_helper():
    """Same peak, wear, risk and RTE: recovery buys only what winter's ceiling allows."""
    peak, rte, deg, risk = 0.40, 0.85, 0.03, 0.01
    ceiling = max_buy_for_peak(peak, rte=rte, deg=deg, risk=risk)
    assert ceiling == max_buy_for_planner_config(
        peak, PlannerConfig(
            round_trip_efficiency=rte, degradation_eur_per_kwh=deg, risk_margin_eur_per_kwh=risk,
        ),
    )
    plan = _committed_plan(charge_idx=(), end_idx=10, peak=(8,), deadline=T0 + 8 * SLOT)
    prices = [_price(i, 0.40 if i == 8 else (0.30 if i == 2 else (0.31 if i == 3 else 0.90)))
              for i in range(10)]
    caught = _build(
        70.0, plan, prices, round_trip_efficiency=rte,
        degradation_eur_per_kwh=deg, risk_margin_eur_per_kwh=risk,
    )
    charge_px = {
        prices[int((s.start - T0) / SLOT)].eur_per_kwh
        for s in caught.plan.slots if s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET
    }
    assert charge_px == {0.30}
    assert all(px <= ceiling for px in charge_px)
