"""Simulated histories, not a real charging session."""

import io
import json
import zipfile
from datetime import UTC, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from ems.departure_outlook import calibrate, guarded
from ems.household_trial import forecast
from ems.rolling_trial import energy, revise
from ems.tests.test_household_learning import obs
from ems.tests.test_household_trial import NOW, SITE, fixture
from ems.tests.test_tibber_trial import T, at
from ems.tibber_trial import ACTIVE_KEY, ParallelTrial, compare_rolling, freeze
from ems.trial_export import build_trial_zip, snapshot
from ems.web.household import present


def scenario():
    # The initial plan buys at 00 and 45, new solar forecast moves only the latter.
    quarters = [
        dict(start=at(i), buy=p, sell=0.05, solar_w=0, house_w=500, battery_w=0)
        for i, p in zip(range(0, 60, 15), [0.15, 0.5, 0.4, 0.2], strict=True)
    ]
    inputs = dict(
        now=T,
        deadline=at(60),
        soc_pct=70,
        target_pct=80,
        capacity_kwh=20,
        efficiency=1.0,
        max_w=4000,
        phases=1,
        grid_limit_w=9000,
        quarters=quarters,
    )
    events = [
        dict(at=at(i).isoformat(), until=at(i + 15).isoformat(), car_w=4000, action="car_grid")
        for i in [0, 45]
    ]
    trial = dict(
        provisional=False,
        notice=None,
        plans=[
            dict(
                mode="economic", status="planned", events=events, cost=0.35, solar_kwh=0, grid_kwh=2
            )
        ],
        as_of=T.isoformat(),
        zone="UTC",
        departure=at(60).isoformat(),
    )
    run = freeze(trial, inputs, T, 0, "e" * 64)
    run.update(
        assumptions=dict(personal=False, assumed_w=4000, efficiency=1.0),
        rolling=dict(windows=run["windows"], changes=[], checked=T, phases=1, failed=None),
    )
    quarters[2]["solar_w"] = 4500
    return trial, inputs, run


def trace():
    return [
        dict(
            ts=at(i).isoformat(),
            ev_power_w=4000 if i < 30 else 0,
            grid_power_w=4500 if i < 30 else -4000 if i < 45 else 500,
            battery_power_w=0,
            solar_power_w=4500 if 30 <= i < 45 else 0,
            soc_pct=45,
        )
        for i in range(0, 60, 5)
    ]


def test_forecast_does_not_move_elapsed_energy_or_leak_real_soc():
    _, inputs, run = scenario()
    for i in [5, 10, 15]:
        run["rolling"] = revise(run, at(i), inputs | dict(soc_pct=99))
    revised = run["rolling"]
    assert revised["windows"] == [(T, at(15), 4000), (at(30), at(45), 4000)]
    assert run["windows"][-1][0] == at(45)
    assert energy(revised["windows"]) == energy(run["windows"])
    assert revised["changes"][0]["effective"] == at(30)
    assert revise(run, at(20), inputs | dict(max_w=0))["windows"] == revised["windows"]
    for i in [25, 30, 35, 40, 45, 50, 55]:
        run["rolling"] = revise(run, at(i), inputs)
    result = compare_rolling(run, trace(), 2000)
    assert result["rolling"]["solar_kwh"] == 1
    assert result["rolling"]["home_pct"] == 45
    assert result["rolling"]["pauses"] == 1
    assert result["planned_eur"] - result["rolling"]["cost_eur"] == pytest.approx(0.15)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"max_w": 0}, "limit"),
        ({"phases": 3}, "changed"),
        ({"target_pct": 95}, "changed"),
        ({"quarters": []}, "gap"),
    ],
)
def test_unproven_conditions_cannot_claim_a_saving(change, reason):
    _, inputs, run = scenario()
    run["rolling"] = revise(run, at(10), inputs)
    run["rolling"] = revise(run, at(15), inputs | change)
    assert run["rolling"]["failed"] == reason
    result = compare_rolling(run, trace(), 2000)
    assert result["rolling"]["cost_eur"] is None
    assert result["planned_eur"] is not None


def test_stale_or_restarted_comparison_and_single_private_zip():
    import asyncio

    async def simulate():
        trial, inputs, _ = scenario()
        store = AsyncMock()
        store.car_trip_state.return_value = (None, 2)
        store.raw_between.return_value = trace()
        vehicle = SimpleNamespace(
            reader=SimpleNamespace(trial_identity="sensitive"),
            snapshot=lambda t, _: (
                dict(source="tibber", anchor_ts=t.isoformat(), soc_pct=70 if t == T else 80),
                None,
            ),
        )
        settings = {
            "ev.advice_enabled": True,
            "ev.tibber_smart_charging": True,
            "ev.soc_source": "tibber",
            "ev.car_id": "private",
            "meters.car_ip": "private",
            "ev.battery_kwh": 20,
        }
        ctx = SimpleNamespace(store=store, vehicle=vehicle, settings_cache=settings, site_tz=UTC)
        monitor = SimpleNamespace(
            connection_epoch=1,
            latest=SimpleNamespace(total_wh=0),
            trial_identity="sensitive",
            log=SimpleNamespace(start=T.isoformat()),
            archive=[],
            snapshot=lambda *_: dict(
                state="connected", age_s=5, session_wh=monitor.latest.total_wh
            ),
        )
        worker = ParallelTrial()
        for i in range(0, 61, 5):
            monitor.latest.total_wh = round(min(i, 30) / 30 * 2000)
            await worker.tick(
                ctx,
                monitor,
                store,
                at(i),
                trial | dict(as_of=at(i).isoformat()),
                dict(
                    inputs=inputs,
                    reserved=inputs,
                    guarded=inputs | {"max_w": 0},
                    revision=2,
                    source="tibber",
                ),
            )
            if i == 20:
                checkpoint = store.set_many.call_args.args[0][ACTIVE_KEY]
                damaged = ParallelTrial(
                    active=checkpoint | {"candidate": checkpoint["candidate"][:1]}
                )
                assert damaged.active["candidate"] is None
                assert damaged.active["windows"]
                worker = ParallelTrial(active=json.loads(json.dumps(checkpoint)))
                assert worker.active["candidate"][1][0] == at(30)
                assert worker.active["rolling"]["changes"][0]["effective"] == at(30)
        assert not worker.active
        preserved = ParallelTrial([worker.recent[0] | {"candidate": {"unexpected": True}}])
        assert preserved.recent[0]["candidate"] is None
        assert preserved.recent[0]["planned_eur"] == 0.41
        scope = worker.recent[0]["installation"]
        assert scope
        data = snapshot(worker, monitor, scope, at(65), "UTC")
        candidate = data["profile"]["evaluation"]["candidate"]
        assert candidate["count"] == 1
        assert candidate["trial"] == 26 and candidate["solar_wh"] == 1000
        assert candidate["initial"] == 41
        report = data["profile"]["evaluation"]["rolling"]
        assert report["count"] == 1
        assert report["initial"] - report["revised"] == 15
        with zipfile.ZipFile(io.BytesIO(build_trial_zip(data))) as archive:
            body = archive.read("validatie.json").decode()
            assert "sensitive" not in body and "private" not in body
            assert json.loads(body)["departures"][0]["revision_count"] == 1
            assert b"revised_eur" in archive.read("vertrekken.csv")

    asyncio.run(simulate())


def test_calibration_only_from_clean_prior_days_never_creates_headroom():
    times = [T - timedelta(days=i) for i in range(1, 10)]
    observed = [obs(t, 1700, 800) for t in times] + [obs(T, 8000, 2000)]
    forecasts = [
        dict(
            target_start=t.isoformat(), issued_at=(t - timedelta(hours=2)).isoformat(), solar_w=1600
        )
        for t in times
    ]
    model = calibrate(observed, forecasts, [], None, UTC, T)
    _, inputs, _ = scenario()
    safer, n, rte = guarded(inputs, UTC, model)
    assert n > 0 and rte is None
    assert safer["quarters"][0]["house_w"] == 1700
    assert safer["quarters"][2]["p10_w"] == 2250
    inputs["quarters"][2]["p10_w"] = 1800
    assert guarded(inputs, UTC, model)[0]["quarters"][2]["p10_w"] == 1800
    assert inputs["quarters"][2]["solar_w"] == 4500
    assert calibrate(observed, forecasts[:4], [], None, UTC, T)[1] == {}


def test_days_use_home_clock_and_incomplete_prices_hide_amounts():
    now = NOW.replace(hour=22, minute=45)
    args = fixture(now=now, need=60)
    data = present(forecast(now, SITE, *args), "nl")
    out = data["plans"][0]["outlook"]
    assert len(out["days"]) == 2 and "Uiterste start" in out["note"]
    assert sum(x["solar"] + x["grid"] for x in out["days"].values()) == 2
    assert "60%" in out["source"]
    args[1]["journey"]["prices_complete"] = False
    assert forecast(now, SITE, *args)["plans"][0]["outlook"] is None


def test_locked_quarter_with_lower_limit_disqualifies_only_revised_plan():
    from ems.charging_review import evaluate

    _, inputs, run = scenario()
    run["rolling"] = revise(run, at(5), inputs | dict(max_w=3000))
    assert run["rolling"]["failed"] == "limit"
    row = compare_rolling(run, trace(), 2000)
    row.update(
        matched=True,
        age_days=0,
        start=T.isoformat(),
        departure=at(60).isoformat(),
        target=80,
        level_at=at(58).isoformat(),
        level_pct=80,
    )
    report = evaluate(dict(declared=True, profile=dict(days=28, departures=1), sessions=[row]))
    assert report["compared"] == 1
    assert report["rolling"] == dict(
        count=0, initial=None, revised=None, measured=None, excluded={"limit": 1}
    )
    run["rolling"]["failed"] = "invalid"
    result = compare_rolling(run, trace(), 2000)
    assert result["rolling"]["reason"] == "gap" and result["planned_eur"] is not None


def test_locked_slot_respects_home_reservations_and_misses_do_not_create_free_capacity():
    _, inputs, run = scenario()
    inputs["quarters"][0]["blocked"] = True
    assert revise(run, at(5), inputs)["failed"] == "battery"
    inputs["quarters"][0].update(blocked=False, house_w=6000)
    assert revise(run, at(5), inputs)["failed"] == "limit"
    assert revise(run, at(12), inputs)["failed"] == "gap"
    inputs["quarters"][0]["house_w"] = 500
    run["rolling"] = revise(run, at(10), inputs)
    del inputs["quarters"][2]
    assert revise(run, at(15), inputs)["failed"] == "gap"


def test_full_week_and_lower_solar_are_separate_from_actual_plan():
    fp, car, inputs, charger = fixture(need=80)
    inputs["deadline"] = NOW + timedelta(days=7)
    inputs["quarters"] = []
    fp["projected"] = []
    for i in range(7 * 96):
        t = NOW + timedelta(minutes=15 * i)
        sun = 5000 if i in (97, 193, 289, 385, 481, 577) else 0
        inputs["quarters"].append(
            dict(start=t, buy=0.3, sell=0.05, solar_w=sun, house_w=1000, battery_w=0, p10_w=0)
        )
        fp["projected"].append(
            SimpleNamespace(start=t, load_w=1000, battery_w=0, soc_pct=40, solar_w=sun)
        )
    data = forecast(NOW, SITE, fp, car, inputs, charger)
    plan = present(data, "nl")["plans"][0]
    assert sum(x["solar"] for x in plan["outlook"]["days"].values()) == 6
    assert "6 kWh uit het net" in plan["outlook"]["title"]
    assert "Uiterste start" in plan["outlook"]["note"]
    assert not forecast(NOW, SITE, fp, car | dict(needs_anchor=True), inputs, charger)["plans"][0][
        "outlook"
    ]
