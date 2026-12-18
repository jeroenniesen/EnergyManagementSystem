"""Offline planner invariants. Test profiles are synthetic and never installation defaults."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from itertools import product
from random import Random

import pytest

from ems.planner.joint import ZERO, Connection, Demand, Interval, coordinate
from ems.sources.charger import State

T = datetime(2026, 12, 18, 1, tzinfo=UTC)
Q = timedelta(minutes=15)
PLUG = Connection(State.CONNECTED, T, True, True, 11000)
CAR = Demand(0, 1000, 50000, T + Q, ((4000, 0, 0),), 4000, 11000, 1000)
HOME = replace(CAR, capacity_wh=10000)
SLOT = Interval(T, ZERO, ZERO, (8000, 4000, 3000), 11000, 4000, 200000, 50000)


def plan(slots=(SLOT,), car=CAR, home=HOME, plug=PLUG, **kw):
    return coordinate(T, list(slots), battery=home, car=car, connection=plug, **kw)


@pytest.mark.parametrize(
    "plug",
    [
        None,
        replace(PLUG, authorized=False),
        replace(PLUG, verified=False),
        replace(PLUG, observed_at=T - timedelta(seconds=90)),
        replace(PLUG, observed_at=T + timedelta(seconds=1)),
        replace(PLUG, max_w=0),
        *(
            replace(PLUG, state=s)
            for s in (State.UNPLUGGED, State.FAULT, State.OFFLINE, State.UNKNOWN)
        ),
    ],
)
def test_unusable_charger_never_returns_a_replacement_plan(plug):
    result = plan(plug=plug)
    assert result.status == "independent" and result.plan is None
    assert result.battery_first is result.car_first is None


def test_no_car_never_needs_a_forecast_or_charger():
    assert coordinate(T, [], battery=HOME).status == "independent"
    assert plan(car=None).status == "independent"
    assert plan(car=replace(CAR, stored_wh=1000)).status == "independent"


def test_conflicting_phase_and_explicit_priority():
    # More than enough total power, insufficient L1.
    result = plan([replace(SLOT, house=(1200, 0, 0))])
    assert result.status == "conflict" and result.plan is None
    assert result.car_first.car_missing_wh == result.battery_first.battery_missing_wh == 0
    assert result.car_first.battery_missing_wh == result.battery_first.car_missing_wh == 1000
    assert result.car_first.steps[0].grid == (5200, 0, 0)
    other_phase = replace(HOME, levels=((0, 4000, 0),))
    assert plan([replace(SLOT, house=(1200, 0, 0))], home=other_phase).plan


def test_price_caps_surplus_wear_and_missing_tariffs():
    sunny = replace(SLOT, solar=(4000, 0, 0))
    limited = replace(CAR, price_cap=199999)
    assert plan([sunny], car=limited, home=limited).status == "conflict"
    assert plan([replace(sunny, buy=None)]).status == "conflict"
    result = plan([sunny], car=limited, wear=30000)
    assert result.plan.cost_eur == pytest.approx(0.28)
    assert result.plan.steps[0].grid == (4000, 0, 0)
    assert plan([replace(SLOT, buy=-50000)]).plan.cost_eur == pytest.approx(-0.1)


def test_latest_possible_start_can_differ_from_cheapest_start():
    later = replace(SLOT, start=T + Q, buy=500000)
    car = replace(CAR, deadline=T + 2 * Q)
    both = plan([SLOT, later], car=car, home=car)
    assert both.latest_start == later.start
    assert both.plan.steps[0].car_w == both.plan.steps[0].battery_w == 4000
    urgent = plan([SLOT, later], car=car, home=HOME)
    assert urgent.latest_start == T
    assert plan([SLOT], car=replace(car, target_wh=2000)).status == "incomplete"


def test_no_unintended_discharge_and_reserve():
    slot = replace(SLOT, house=(3000, 0, 0), discharge=(2000, 0, 0))
    home = replace(HOME, stored_wh=1600, target_wh=1000)
    result = plan([slot], home=home, reserve_wh=1000)
    assert result.car_first.steps[0].car_w == 0
    assert result.car_first.steps[0].battery_w == -2000
    assert result.car_first.steps[0].grid == (1000, 0, 0)
    assert (
        plan([slot], home=home, reserve_wh=1000, discharge_efficiency=800).status == "unavailable"
    )


def test_efficiency_minimum_capacity_and_manual_limits():
    assert plan(car=replace(CAR, efficiency_permille=900)).car_first.car_missing_wh == 100
    assert plan(plug=replace(PLUG, max_w=3999)).car_first.car_missing_wh == 1000
    assert plan([replace(SLOT, car_limit_w=0)]).car_first.car_missing_wh == 1000
    assert plan([replace(SLOT, home_limit_w=0)]).battery_first.battery_missing_wh == 1000
    full = replace(CAR, stored_wh=49500, target_wh=50000)
    assert plan(car=full).car_first.car_missing_wh == 500
    with pytest.raises(ValueError):
        plan(car=replace(CAR, levels=((3999, 0, 0),)))


def test_pause_between_charges_and_replan_from_measurement():
    slots = [SLOT, replace(SLOT, start=T + Q, car_limit_w=0), replace(SLOT, start=T + 2 * Q)]
    car = replace(CAR, deadline=T + 3 * Q, target_wh=2000, pause_quarters=2)
    assert plan(slots, car=car).car_first.car_missing_wh == 1000
    assert plan(slots, car=replace(car, pause_quarters=1)).plan
    assert plan(slots, car=replace(car, stored_wh=1000, cooldown=2)).plan.steps[2].car_w == 4000
    assert plan(slots, car=replace(car, deadline=T + 2 * Q)).status == "conflict"
    assert plan(slots, car=car, plug=replace(PLUG, state=State.OFFLINE)).status == "independent"


def test_quarter_boundaries():
    for q in (
        replace(SLOT, start=T + Q),
        replace(SLOT, start=T + timedelta(seconds=30)),
        replace(SLOT, start=T.replace(tzinfo=None)),
        replace(SLOT, buy=0.1),
    ):
        with pytest.raises(ValueError):
            plan([q])
    with pytest.raises(ValueError):
        plan([SLOT, SLOT])


def test_small_schedules_against_exhaustive_search():
    rng = Random(27)
    for _ in range(80):
        a, b = (rng.randint(1, 3) for _ in range(2))
        end_a, end_b = (rng.randint(1, 4) for _ in range(2))
        slots = [
            replace(
                SLOT,
                start=T + i * Q,
                buy=rng.randint(-1, 4) * 100000,
                solar=(rng.choice([0, 2000, 4000]), 0, 0),
                phase_limits=(rng.choice([4000, 8000]), 4000, 3000),
            )
            for i in range(4)
        ]
        result = plan(
            slots,
            replace(CAR, target_wh=1000 * a, deadline=T + end_a * Q),
            replace(HOME, target_wh=1000 * b, deadline=T + end_b * Q),
        )
        outcomes = []
        for x in product((0, 1), repeat=8):
            if sum(x[:4]) > a or sum(x[4:]) > b or any(x[end_a:4]) or any(x[4 + end_b :]):
                continue
            cost = 0
            for i, q in enumerate(slots):
                load = (x[i] + x[i + 4]) * 4000
                pv = q.solar[0]
                if load - pv > q.phase_limits[0]:
                    break
                cost += min(pv, load) * q.sell + max(0, load - pv) * q.buy
            else:
                first = next((i for i in range(4) if x[i] + x[4 + i]), 4)
                outcomes.append((a - sum(x[:4]), b - sum(x[4:]), cost, first))
        ca, ba, price, _ = min(outcomes)
        selected = result.plan or result.car_first
        assert (selected.car_missing_wh, selected.battery_missing_wh) == (ca * 1000, ba * 1000)
        assert selected.cost_eur == pytest.approx(price / 4e9)
        if ca or ba:
            ba, ca, price = min((b, a, p) for a, b, p, _ in outcomes)
            assert result.battery_first.car_missing_wh == ca * 1000
            assert result.battery_first.battery_missing_wh == ba * 1000
            assert result.battery_first.cost_eur == pytest.approx(price / 4e9)
        else:
            assert result.latest_start == T + max(i for a, b, _, i in outcomes if not a + b) * Q


def test_night_and_lost_connection():
    from ems.joint_sim import night

    assert night(6, vehicle=False).status == night(6, charger=False).status == "independent"
    enough = night(6)
    assert enough.latest_start == T
    assert enough.plan.cost_eur == pytest.approx(3.70)
    assert sum(s.car_w for s in enough.plan.steps) == 4 * 18000
    assert sum(s.battery_w for s in enough.plan.steps[:10]) == 4 * 4000
    tight = night(2)
    assert tight.status == "conflict" and tight.plan is None
    assert tight.battery_first.car_missing_wh == tight.car_first.battery_missing_wh == 2000


def test_generic_meter_alone_cannot_authorize_or_override_a_phase_limit():
    from ems.sources.charger import Reading

    measured = Reading(State.CHARGING, effective_ma=10000, phase_count=3, forced_single=False)

    def meter(r, allowed=True):
        return Connection.from_meter(
            r, T, authorized=allowed, verified=True, active_phases=3, conservative_voltage=220
        )

    assert plan(plug=meter(None)).status == "independent"
    assert plan(plug=meter(measured, False)).status == "independent"
    assert meter(replace(measured, forced_single=True)) is None
    assert meter(replace(measured, warnings=(1,))) is None
    assert meter(measured).max_w == 6600
    assert plan(plug=meter(measured)).car_first.car_missing_wh == 1000
    for phases, missing in (((2500, 1500, 1000), 1000), ((2000, 1500, 1500), 0)):
        result = plan(car=replace(CAR, levels=(phases,)), plug=meter(measured))
        assert (result.plan or result.car_first).car_missing_wh == missing


def test_preplanned_house_usage_and_boundary_of_coverage():
    home = replace(HOME, stored_wh=1000, deadline=T + 2 * Q)
    last = replace(SLOT, start=T + Q, house=(4000, 0, 0), discharge=(4000, 0, 0))
    result = plan([SLOT, last], home=home, reserve_wh=1000)
    assert result.plan.steps[0].battery_w == 4000
    assert result.plan.steps[1].battery_w == -4000
    # The car could move into a later quarter beyond this truncated forecast.
    result = plan([replace(SLOT, phase_limits=(4000, 0, 0))], car=replace(CAR, deadline=T + 2 * Q))
    assert result.status == "incomplete" and result.car_first is None


def test_incompatible_phase_switching_requires_new_profile():
    with pytest.raises(ValueError):
        plan(car=replace(CAR, levels=((4000, 0, 0), (0, 4000, 0))))


def test_complexity_limits_never_publish_half_a_schedule(monkeypatch):
    from ems.planner import joint

    monkeypatch.setattr(joint, "MAX_STATES", 1)
    result = plan()
    assert result.status == "unavailable" and result.plan is None


def test_load_balancing_only_projects_recovery_after_first_quarter():
    from ems.joint_sim import balanced

    fixed = balanced(enabled=False)
    assert fixed.status == "conflict" and fixed.car_first.car_missing_wh == 1380
    result = balanced(enabled=True)
    assert result.status == "conditional" and result.latest_start is None
    assert [(s.car_w, s.battery_w, s.grid[0]) for s in result.plan.steps] == [
        (5520, 2000, 4000),
        (11040, 0, 3840),
    ]
    assert balanced(enabled=True, vehicle=False).status == "independent"
    assert balanced(enabled=True, charger=False).status == "independent"


def test_recovery_requires_verified_profile_and_keeps_all_other_limits():
    from ems.sources.charger import Reading

    measured = Reading(
        State.CONNECTED, effective_ma=0, phase_count=1, requested_ma=16000, household_limited=True
    )

    def meter(r=measured, setting=True, verified_ma=16000):
        return Connection.from_meter(
            r,
            T,
            authorized=True,
            verified=True,
            active_phases=1,
            conservative_voltage=230,
            verified_phase_ma=verified_ma,
            balancer_limits_w=(4000,) * 3,
            settings={"house.charger_load_balancing": setting},
        )

    for setting in (False, None, "true", 1):
        assert meter(setting=setting) is None
    for changes in (
        dict(warnings=(1,)),
        dict(errors=(1,)),
        dict(household_limited=False),
        dict(requested_ma=None),
        dict(requested_ma=0),
    ):
        assert meter(replace(measured, **changes)) is None
    assert meter(verified_ma=None) is None
    assert meter(verified_ma=0) is None
    plug = meter()
    assert plug.max_w == 0
    assert plan(plug=replace(plug, observed_at=T - 6 * Q)).status == "independent"
    car = replace(CAR, levels=((3680, 0, 0),), min_w=3680, target_wh=920, deadline=T + 2 * Q)
    later = replace(SLOT, start=T + Q)

    def run(second=later, p=plug, d=car):
        return plan([SLOT, second], plug=p, car=d)

    assert [s.car_w for s in run().plan.steps] == [0, 3680]
    assert run(p=meter(verified_ma=15000)).status == "conflict"
    assert run(p=meter(replace(measured, requested_ma=15000))).status == "conflict"
    assert run(d=replace(car, price_cap=100000)).status == "conflict"
    assert run(replace(later, car_limit_w=0)).status == "conflict"
    assert run(replace(later, phase_limits=(3600, 8000, 8000))).status == "conflict"
    assert run(replace(later, house=(5000, 0, 0))).status == "conflict"
    # Fits the fuse at 8 kW but exceeds the balancer limit by 80 W.
    assert run(replace(later, house=(400, 0, 0))).status == "conflict"
    assert run(d=replace(car, deadline=T + Q)).status == "conflict"


def test_existing_limit_wins_over_cheaper_hypothetical_recovery():
    from ems.peblar_sim import Sample, Scenario, Simulator

    sim = Simulator()
    sim.advance(Sample(Scenario.CHARGING, 900, available_a=8))
    plug = Connection.from_meter(
        sim.read(),
        T,
        authorized=True,
        verified=True,
        active_phases=3,
        conservative_voltage=230,
        verified_phase_ma=16000,
        balancer_limits_w=(6000,) * 3,
        settings={"house.charger_load_balancing": True},
    )
    assert plug.max_w == 5520 and plug.recovery_phase_w == 3680
    car = replace(
        CAR, levels=((1840,) * 3, (3680,) * 3), target_wh=2760, max_w=11040, deadline=T + 2 * Q
    )
    result = plan(
        [SLOT, replace(SLOT, start=T + Q, buy=0, phase_limits=(8000,) * 3)], car=car, plug=plug
    )
    assert result.status == "feasible"
    assert [s.car_w for s in result.plan.steps] == [5520, 5520]
    assert result.latest_start == T


@pytest.mark.parametrize("enabled", [False, True])
def test_battery_start_cannot_claim_the_same_headroom_as_the_car(enabled):
    from ems.peblar_sim import Sample, Scenario, Simulator

    sim = Simulator()
    sim.advance(Sample(Scenario.CHARGING, 900, available_a=8))

    def meter(limits, reading=None):
        return Connection.from_meter(
            reading or sim.read(),
            T,
            authorized=True,
            verified=True,
            active_phases=3,
            conservative_voltage=230,
            verified_phase_ma=16000,
            balancer_limits_w=limits,
            settings={"house.charger_load_balancing": enabled},
        )

    car = replace(CAR, levels=((1840,) * 3,), target_wh=1380)
    # Before starting the home battery, L1 has exactly 1840 W left at the
    # balancer. The installation itself would allow another 4 kW there.
    slot = replace(SLOT, house=(2160, 0, 0))
    unknown = meter(None)
    assert unknown.recovery_phase_w is None
    ordinary = meter(None, replace(sim.read(), household_limited=False))
    assert ordinary.recovery_phase_w is None
    assert (plan([slot], car=car, plug=ordinary).status == "conflict") is enabled
    assert meter(None, replace(sim.read(), requested_ma=7000)) is None
    for plug in (unknown, meter((4000,) * 3)):
        result = plan([slot], car=car, plug=plug)
        assert result.status == "conflict"
        assert result.car_first.steps[0].battery_w == 0
        assert result.battery_first.steps[0].car_w == 0
    # The battery can charge simultaneously on a phase with sufficient room.
    elsewhere = replace(HOME, levels=((0, 2000, 0),), min_w=2000, target_wh=500)
    assert plan([slot], car=car, home=elsewhere, plug=meter((4000,) * 3)).status == "feasible"
