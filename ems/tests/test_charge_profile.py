"""Regression cases for the bounded, observation-only EV profile."""

import asyncio
from datetime import UTC, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from ems.car_advice import advice
from ems.charge_profile import MAX_RECORDS, active_median, installation, profile
from ems.tests.test_tibber_trial import T, example, rows
from ems.tibber_trial import KEY, ParallelTrial, freeze, score

SITE = "a" * 64


def record(i, **values):
    return (
        dict(
            installation=SITE,
            departure=(T - timedelta(days=i)).isoformat(),
            start=(T - timedelta(days=i, hours=3)).isoformat(),
            level_at=(T - timedelta(days=i, minutes=5)).isoformat(),
            target=80,
            start_pct=50,
            level_pct=80,
            measured_eur=3,
            planned_eur=4,
            active_w=9000,
            charger_kwh=25,
            efficiency_pct=90,
        )
        | values
    )


def test_learning_and_review_are_distinct_and_exclusions_do_not_disappear():
    events = [record(i) for i in range(4)] + [
        record(4, reason="gap"),
        record(5, efficiency_pct=None),
        record(6, level_pct=75),
        record(7, installation="b" * 64),
        record(8, installation=None),
        record(28),
        record(-1),
    ]
    p = profile(events, T, SITE)
    assert (p["departures"], p["comparable"], p["samples"]) == (7, 5, 4)
    assert not p["learned"] and not p["review"]
    events.append(record(10, efficiency_pct=80, charger_kwh=50, active_w=5500))
    p = profile(events, T, SITE)
    assert p["learned"] and not p["review"]
    assert (p["wall_kwh"], p["pack_kwh"]) == (150, 130)
    assert p["efficiency_pct"] == 86.7 and p["active_w"] == 9000
    assert (p["low_w"], p["high_w"]) == (5500, 9000)
    events.extend(record(i) for i in range(11, 15))
    assert profile(events, T, SITE)["review"]
    assert not profile(events, T, None)["learned"]


def test_sessions_and_departures_are_not_added_together():
    s = dict(end=T.isoformat(), charger_wh=12500, homewizard_wh=12450)
    p = profile([], T, SITE, [s, s | {"partial": True}, s | {"end": record(29)["departure"]}])
    assert (p["sessions"], p["session_kwh"], p["samples"]) == (1, 12.5, 0)
    damaged = [None, {}, s | {"end": "yesterday"}, s | {"charger_wh": None}, s]
    assert profile([], T, SITE, damaged) == p


def test_idle_periods_and_short_outliers_do_not_change_median():
    assert active_median([(0, 1000), (10000, 50), (4000, 300), (4000, 300)]) == 4000
    assert active_median([(0, 300), (4500, 50)] * 4) is None
    trial, inputs = example()
    run = freeze(trial, inputs, T, 0, "0" * 64)
    assert score(run, rows(), 1000)["active_w"] == 4000


def test_scope_survives_trip_edits_but_not_meter_vehicle_or_wiring_changes():
    ctx = SimpleNamespace(
        settings_cache={"ev.soc_source": "tibber", "ev.car_id": "model", "meters.car_ip": "local"},
        vehicle=SimpleNamespace(reader=SimpleNamespace(trial_identity="A")),
    )
    monitor = SimpleNamespace(trial_identity="charger")
    base = installation(ctx, monitor)
    assert base
    ctx.settings_cache["ev.schedule"] = "new time"
    assert installation(ctx, monitor) == base
    ctx.settings_cache["ev.circuit_a"] = 10
    assert installation(ctx, monitor) != base
    del ctx.settings_cache["ev.circuit_a"]
    ctx.vehicle.reader.trial_identity = "B"
    assert installation(ctx, monitor) != base
    ctx.vehicle.reader.trial_identity = None
    assert installation(ctx, monitor) is None


def test_restore_bound_dedup_and_privacy():
    trial = ParallelTrial([record(i) for i in range(MAX_RECORDS + 10)])
    db = AsyncMock()
    asyncio.run(trial.finish(db, record(0)))
    saved = db.set_many.call_args.args[0][KEY]
    assert len(saved) == MAX_RECORDS
    trial = ParallelTrial([saved[0], *saved])
    assert len(trial.recent) == MAX_RECORDS - 1
    public = trial.summary(now=T, scope=SITE)["sessions"]
    assert public[0]["matched"] and public[1]["age_days"] == 1
    assert all("installation" not in row for row in public)
    for scope in (None, "b" * 64):
        archive = trial.summary(now=T, scope=scope)["sessions"]
        assert len(archive) == MAX_RECORDS - 1
        assert not any(row["matched"] for row in archive)
        assert "measured_windows" not in archive[4]
    assert len(trial.summary(now=T, scope=SITE, archive=False)["sessions"]) == 4


def test_efficiency_requires_consistent_reading_and_meaningful_gain():
    trial, inputs = example()
    run = freeze(trial, inputs, T, 0, "0" * 64)
    run.update(soc=50, level_pct=60, capacity_kwh=9, level_at=T + timedelta(minutes=10))
    assert score(run, rows(), 1000)["efficiency_pct"] is None
    run["level_at"] = T + timedelta(minutes=15)
    assert score(run, rows(), 1000)["efficiency_pct"] == 90
    p = profile([record(1, efficiency_pct=45), record(2, start_pct=74)], T, SITE)
    assert p["comparable"] == 2 and not p["samples"]
    assert active_median([(150.3, 300)] * 4) is None


def test_installed_profile_and_plan_inputs_survive_restart():
    from ems.trial_evidence import Checkpoint, checkpoint

    trial, inputs = example()
    run = freeze(trial, inputs, T, 0, "0" * 64)
    basis = dict(personal=True, efficiency=0.9, assumed_w=4000)
    run.update(soc=60, installation=SITE, assumptions=basis, latest=0, scenarios=[])
    restored = Checkpoint.model_validate(checkpoint(run)).resume()
    scored = score(restored, rows(), 1000)
    assert scored["assumptions"] == basis and scored["installation"] == SITE


@pytest.mark.parametrize("connected", [True, False])
def test_shadow_uses_limits_and_never_mutates_settings(connected):
    settings = {"ev.battery_kwh": 75, "ev.charge_efficiency": 0.95, "control.grid_fuse": "3x25"}
    home = [
        SimpleNamespace(
            start=T + timedelta(minutes=i * 15), load_w=1000, battery_w=1500 if i == 0 else -1000
        )
        for i in range(16)
    ]
    params = dict(
        now=T,
        deadline=dict(ready_by=T + timedelta(hours=4), min_pct=80),
        settings=settings,
        soc=dict(soc_pct=60),
        limits=SimpleNamespace(kw=11, phases=3),
        prices=[],
        solar={p.start: 4000 for p in home},
        projection={"projected": home},
        load_by=lambda ts: {},
        reading=dict(state="connected" if connected else "unplugged", age_s=5, capacity_w=6000),
        profile=profile([record(i) for i in range(5)], T, SITE),
    )
    inputs = {}
    a = advice(**params, trial_inputs=inputs)
    assert a["personal"] is connected
    assert a["assumed_w"] == (6000 if connected else 11000)
    assert a["efficiency"] == (0.9 if connected else 0.95)
    assert bool(inputs["quarters"][0].get("blocked")) == connected
    assert settings["ev.charge_efficiency"] == 0.95
    preview = advice(**params, preview=(50, set(), UTC, 60))
    assert preview["version"] == a["version"]
    assert preview["option"]["ready_by"] == (T + timedelta(hours=3)).isoformat()
    assert advice(**params) == a
    assert advice(**params, preview=(100, set(), UTC, 240)) is None
    params.update(projection=None, load_by=lambda ts: dict.fromkeys(ts, 1000))
    inputs = {}
    advice(**params, trial_inputs=inputs)
    assert not any(q.get("blocked") for q in inputs["quarters"])
    if connected:
        params["profile"]["active_w"] = 3500
        assert advice(**params)["assumed_w"] == 3500


def test_fifth_verified_departure_activates_profile_after_storage_reload():
    async def simulate():
        store, history = AsyncMock(), AsyncMock()
        history.car_trip_state.return_value = (None, 1)
        history.raw_between.return_value = rows()
        vehicle = SimpleNamespace(
            reader=SimpleNamespace(trial_identity="vehicle"),
            snapshot=lambda t, _: (
                dict(source="tibber", anchor_ts=t.isoformat(), soc_pct=70 if t == T else 80),
                None,
            ),
        )
        ctx = SimpleNamespace(
            vehicle=vehicle,
            store=history,
            settings_cache={
                "ev.advice_enabled": True,
                "ev.tibber_smart_charging": True,
                "ev.car_id": "test-car",
                "ev.soc_source": "tibber",
                "ev.battery_kwh": 9,
                "meters.car_ip": "test-meter",
            },
        )
        monitor = SimpleNamespace(
            trial_identity="charger",
            connection_epoch=1,
            latest=SimpleNamespace(total_wh=0),
            snapshot=lambda *_: dict(
                state="connected", age_s=5, session_wh=monitor.latest.total_wh
            ),
        )
        scope = installation(ctx, monitor)
        comparison = ParallelTrial([record(i, installation=scope) for i in range(1, 5)])
        assert not comparison.learning(ctx, monitor, T)["learned"]
        trial, inputs = example()
        inputs.update(soc_pct=70, max_w=4000, efficiency=0.9)
        evidence = dict(source="tibber", inputs=inputs, personal=False)
        await comparison.tick(ctx, monitor, store, T, trial, evidence)
        for minutes in range(5, 31, 5):
            monitor.latest.total_wh = min(1000, round(minutes * 1000 / 15))
            await comparison.tick(ctx, monitor, store, T + timedelta(minutes=minutes), None, {})
        restored = ParallelTrial(store.set_many.call_args.args[0][KEY])
        learned = restored.learning(ctx, monitor, T + timedelta(minutes=31))
        assert learned["learned"] and learned["samples"] == 5
        assert learned["efficiency_pct"] == 90
        assert restored.recent[0]["assumptions"]["personal"] is False
        vehicle.reader.trial_identity = "another-car"
        assert not restored.learning(ctx, monitor, T + timedelta(minutes=31))["learned"]

    asyncio.run(simulate())


def test_profile_error_falls_back_to_configured_values():
    from unittest.mock import Mock

    from ems.web.routes.car import _optional_profile

    read = Mock(side_effect=ValueError("incomplete archive"))
    ctx = SimpleNamespace(settings_cache={}, charge_profile=read)
    assert _optional_profile(ctx, T) is None
    read.assert_not_called()
    ctx.settings_cache["ev.tibber_smart_charging"] = True
    assert _optional_profile(ctx, T) is None
    read.assert_called_once_with(T)


def test_departure_evidence_is_consistent_across_profile_summary_and_review():
    from ems.charging_review import audit, evaluate

    end = T - timedelta(days=1)
    events = [
        record(0, level_at=(T - timedelta(minutes=15)).isoformat()),
        record(1, level_at=(end - timedelta(minutes=15, seconds=1)).isoformat()),
        record(2, level_at=None),
        record(3, level_at=(T - timedelta(days=3) + timedelta(seconds=1)).isoformat()),
        record(4, level_pct=79, reached=(T - timedelta(days=4, hours=1)).isoformat()),
        record(5, reason="changed"),
        record(6, planned_eur=None),
        record(7, start=None),
        record(8, start=(T - timedelta(days=8, minutes=1)).isoformat()),
        record(9, active_w=None, measured_eur=-1, planned_eur=-1),
        record(10, installation="b" * 64),
        record(28),
    ]
    trial = ParallelTrial(events)
    p = profile(trial.recent, T, SITE)
    data = dict(declared=True, profile=p, **trial.summary(now=T, scope=SITE, review=True))
    result = evaluate(data)
    assert p["departures"] == 10
    assert (p["samples"], p["comparable"], result["compared"]) == (1, 2, 2)
    assert (result["confirmed"], result["below"], result["unknown"]) == (4, 1, 5)
    assert result["excluded"] == {"changed": 1, "goal": 6, "price": 1}
    assert data["sessions"][4]["departure_status"] == "below"
    assert data["sessions"][1]["reason"] == "goal"
    assert trial.recent[1]["reason"] is None  # Reading does not rewrite the archive.
    p["evaluation"] = result
    report = audit(dict(can_operate=True, parallel=data))["profile"]
    assert report["consistent"] and not report["enough_for_review"]
    assert report["equal"] == 1 and report["difference_cents"] == -100
    assert (report["comparisons_needed"], report["samples_needed"]) == (8, 4)


def test_same_instant_across_offsets_cannot_count_twice():
    same = record(0, departure=T.astimezone(timezone(timedelta(hours=1))).isoformat())
    with pytest.raises(ValueError, match="Duplicate"):
        profile([record(0), same], T, SITE)
    assert len(ParallelTrial([record(0), same]).recent) == 1
