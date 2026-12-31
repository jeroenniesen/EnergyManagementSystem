import asyncio
import io
import zipfile
from copy import deepcopy
from datetime import UTC, timedelta

from ems.charging_review import evaluate
from ems.planner.parallel import compare
from ems.planner.personal_trial import Calibration, prediction, verify
from ems.storage.history import HistoryStore
from ems.tests.test_charging_review import departure, trial
from ems.tests.test_household_learning import obs
from ems.tests.test_parallel_planning import CFG, NOW, STEP, projection, reading
from ems.tests.test_rolling_trial import scenario, trace
from ems.tibber_trial import compare_rolling, freeze_candidate
from ems.trial_export import build_trial_zip
from ems.web.household import replay_summary


def test_same_weekday_robust_and_bounded():
    _, inputs, run = scenario()
    t = inputs["now"]
    days = [obs(t - timedelta(weeks=i), 1200 if i < 4 else 28000) for i in range(1, 5)]
    days += [
        obs(t, 9000),
        obs(t - timedelta(days=1), 7000),
        obs(t - timedelta(weeks=5), 5000, flags=["bad"]),
    ]
    model = Calibration(days, UTC, t, {2: 0.75}, 0.8)
    assert model.estimate(t, 500, 1000) == (850, 750, True, True)
    assert model.estimate(t + STEP, 500, 0)[2] is False
    assert model.estimate(t + timedelta(days=1), 500, 0)[2] is False
    original = deepcopy(inputs)
    assert model.adjust(inputs)["quarters"][0]["house_w"] == 850
    assert model.adjust(inputs)["quarters"][2]["solar_w"] == 3375
    assert inputs == original
    assert freeze_candidate(run, inputs, CFG, UTC, model)
    assert not freeze_candidate(run, inputs | {"phases": None}, CFG, UTC, model)


def test_same_quarters_only_and_no_hindsight(tmp_path):
    t = NOW + 2 * STEP
    days = [obs(t - timedelta(weeks=i), 1200) for i in range(1, 5)]
    model = Calibration(days, UTC, NOW, {}, None)
    fp = projection()
    original = deepcopy(fp)
    report = compare(NOW, UTC, fp, CFG, reading(), model=model)
    assert fp == original
    point = prediction(NOW, fp, model)
    assert point["trial_load"] == 800
    assert prediction(NOW, fp | {"solar_slots": set()}, model) is None

    async def insert():
        db = HistoryStore(str(tmp_path / "local.sqlite"))
        await db.init()
        await db.record_replay(report | {"point": point})
        await db.record_replay(
            dict(as_of=(NOW + timedelta(minutes=5)).isoformat(), point=point | {"trial_load": 500})
        )
        points = await db.replay_points(NOW.isoformat(), t.isoformat())
        await db.close()
        return points

    points = asyncio.run(insert())
    readings = [obs(t, 500)]
    assert verify(points, readings, t) == ({}, [])
    assert verify(points, readings * 2, t + STEP) == ({}, [])
    assert verify([(t.isoformat(), point)], readings, t + STEP) == ({}, [])
    result, pairs = verify(points, readings, t + STEP)
    assert result == {"load": {"count": 1, "errors": [100, 300]}}
    assert "100 → 300 W" in str(replay_summary(report | {"accuracy": result}, "nl", UTC))
    bundle = build_trial_zip(dict(departures=[], sessions=[], forecast_points=pairs))
    with zipfile.ZipFile(io.BytesIO(bundle)) as z:
        assert b"trial_load" in z.read("prognoses.csv")


def test_costs_use_paired_departures_only():
    rows = trial(
        departure(
            0,
            measured_eur=3.0,
            planned_eur=2.90,
            candidate=dict(reason=None, cost_eur=3.60, solar_kwh=0.1),
        ),
        departure(1, measured_eur=9.0),
        departure(2, candidate=dict(reason="limit", cost_eur=0)),
        departure(3, reason="energy"),
    )
    c = evaluate(rows)["candidate"]
    assert c == dict(
        count=1,
        measured=300,
        initial=290,
        trial=360,
        cheaper=0,
        dearer=1,
        solar_wh=100,
        measured_solar_wh=None,
        excluded={"missing": 1, "limit": 1},
    )
    _, _, run = scenario()
    run["candidate"] = run["windows"][:1]
    result = compare_rolling(run, trace(), 2000)
    assert result["candidate"]["reason"] == "energy"
    assert result["candidate"]["cost_eur"] is None
    assert result["planned_eur"] == 0.41


def test_three_way_totals_never_include_earlier_or_excluded_costs():
    paired = dict(reason=None, cost_eur=3.0, solar_kwh=0.3)
    records = [
        departure(0, measured_eur=2.90, planned_eur=2.40, candidate=paired),
        departure(1, measured_eur=30, planned_eur=60),
        departure(2, measured_eur=3.20, planned_eur=4.10, candidate=paired),
    ]
    for order in (records, list(reversed(records))):
        comparison = evaluate(trial(*order))["candidate"]
        assert comparison["count"] == 2
        assert comparison["initial"] == 650
        assert comparison["trial"] == 600
        assert comparison["measured"] == 610
        assert comparison["cheaper"] == comparison["dearer"] == 1


def test_retroactive_purchase_cannot_exceed_first_slot_headroom():
    fp = projection(18)
    fp["price_by"][NOW] = 0.01
    fp["price_by"][NOW + STEP] = 0.49
    fp["current_soc"] = fp["floor_pct"]
    for meter in (None, reading(lines=(25, 16, 8)), reading(lines=(24, 9, 6))):
        result = compare(NOW, UTC, fp, CFG, meter)
        buys = dict(result["trial"]["purchases"])
        # Phase headroom at the time of the first offer caps its total, even for two peaks.
        limit = 0.058 if meter and meter[0].phase_current_a[0] == 24 else 0
        assert buys.get(NOW.isoformat(), 0) <= limit
        assert result["trial"]["over_slots"] == 0
        if limit:
            assert buys[NOW.isoformat()] > 0
