"""The Mini configuration, no actual credentials or controls."""

import asyncio
import json
import sqlite3
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from ems.domain import BatteryIntent
from ems.learning_audit import audit, reserve_summary
from ems.planner.parallel import compare
from ems.settings import effective_settings
from ems.storage.settings import SettingsStore
from ems.tests.test_car_plan_api import _app
from ems.tests.test_house_layout import house
from ems.tests.test_parallel_planning import CFG, NOW, STEP, ZONE, projection, reading, vehicle
from ems.tests.test_tibber_trial import T, example
from ems.tibber_trial import ACTIVE_KEY, ParallelTrial, freeze_candidate
from ems.trial_learning import HISTORY_KEY, CaptureHistory, installation_issue
from ems.web.household import replay_summary

MINI = {
    "ev.advice_enabled": True,
    "ev.tibber_smart_charging": True,
    "ev.soc_source": "tibber",
    "ev.car_id": "tesla-model-y-long-range",
    "control.grid_limit_w": 17250,
    "strategy.nightly_full": True,
    "house.charger_load_balancing": True,
}


def test_mini_needs_confirmed_wiring():
    settings = effective_settings(MINI)
    assert settings["control.grid_fuse"] == "3x25"
    assert settings["ev.charger_kw"] == 11
    layout = house()
    assert installation_issue(settings, None) == "phases"
    layout.nodes[2].phase = "L123"
    assert installation_issue(settings, layout) == "circuit"
    assert installation_issue(settings | {"ev.circuit_a": 16}, layout) is None


@pytest.mark.parametrize("state", ["planned", "limited", "pending", "unavailable"])
def test_nightly_locks_morning_without_mutating_live_plan(state):
    view = projection()
    due = datetime(2027, 4, 15, 7, tzinfo=ZONE).astimezone(UTC)
    view["nightly"] = dict(deadline=due.isoformat(), state=state)
    for n, p in enumerate(view["projected"]):
        if due - timedelta(hours=3) <= p.start < due:
            view["projected"][n] = replace(
                p, battery_w=-3000, intent=BatteryIntent.GRID_CHARGE_TO_TARGET
            )
    original = list(view["projected"])
    report = compare(NOW, ZONE, view, CFG | MINI, reading())
    assert view["projected"] == original
    assert report["night"] == state
    if state in ("pending", "unavailable"):
        assert report["status"] == "incomplete"
        assert "trial" not in report
    else:
        assert report["trial"]["morning_pct"] == report["baseline"]["morning_pct"] == 100
        assert report["trial"]["purchases"] == report["baseline"]["purchases"]
        assert report["trial"]["end_pct"] < report["baseline"]["end_pct"]
        if state == "limited":
            assert "model_cost_eur" not in report
    assert (
        compare(NOW, ZONE, view | {"protected": True}, CFG | MINI, reading())["status"]
        == "protected"
    )


def test_both_plans_require_equal_energy_and_known_phases():
    inputs = vehicle([0.1, 0.3])
    run = dict(start=NOW, windows=[(NOW, NOW + STEP, 11000)], limit=17250)
    assert freeze_candidate(run, inputs, CFG | MINI, ZONE, None)
    assert not freeze_candidate(run, inputs | {"phases": None}, CFG | MINI, ZONE, None)
    assert not freeze_candidate(run | {"windows": []}, inputs, CFG | MINI, ZONE, None)


@pytest.mark.parametrize("during_write", [True, False])
def test_start_while_computing_is_not_a_saved_plan(monkeypatch, during_write):
    async def simulate():
        monitor = SimpleNamespace(
            connection_epoch=0,
            awaiting_charge=True,
            trial_recorded=False,
            latest=SimpleNamespace(total_wh=500),
            snapshot=lambda *_: dict(state="connected", age_s=5),
        )
        storage = AsyncMock()
        history = AsyncMock()
        history.car_trip_state.return_value = (None, 1)
        level = dict(source="tibber", anchor_ts=T.isoformat(), soc_pct=78)
        ctx = SimpleNamespace(
            settings_cache=MINI | {"meters.car_ip": "configured"},
            store=history,
            vehicle=SimpleNamespace(snapshot=lambda *_: (level, None)),
        )

        def start(*args):
            monitor.awaiting_charge = False
            trial.observe_start(monitor, T, False)
            return []

        if during_write:
            storage.set_many.side_effect = start
        else:
            monkeypatch.setattr("ems.tibber_trial.scenarios", start)
        plan, inputs = example()
        trial = ParallelTrial()
        await trial.tick(ctx, monitor, storage, T, plan, dict(inputs=inputs, source="tibber"))
        if during_write:
            storage.delete.assert_awaited_once_with(ACTIVE_KEY)
            # If cleanup never commits, a reboot must still reject the staged plan.
            staged = storage.set_many.call_args.args[0][ACTIVE_KEY]
            assert ParallelTrial(active=staged).active is None
        else:
            storage.set_many.assert_not_awaited()
        assert trial.active is None
        assert trial.history.recent(T) == ["started"]

    asyncio.run(simulate())


def test_reboot_pause_and_two_distinct_misses(tmp_path):
    async def run():
        storage = SettingsStore(str(tmp_path / "data.sqlite"), table="runtime_state")
        await storage.init()
        trial = ParallelTrial()
        monitor = SimpleNamespace(connection_epoch=1, trial_recorded=False, awaiting_charge=True)
        trial.skip("prices", monitor, T)
        trial.observe_start(monitor, T, False)
        await trial.history.flush(storage)
        saved = await storage.all()
        assert ACTIVE_KEY not in saved
        reboot = ParallelTrial(history=saved[HISTORY_KEY])
        reboot.observe_start(monitor, T, True)
        reboot.history.unplug()
        reboot.observe_start(monitor, T + STEP, False)
        await reboot.history.flush(storage)
        restored = CaptureHistory((await storage.all())[HISTORY_KEY])
        await storage.close()
        assert restored.summary(T + STEP)["reasons"] == {"prices": 1, "started": 1}
        assert restored.summary(T + timedelta(days=29))["missed"] == 0

    asyncio.run(run())


def test_operator_card_and_private_audit(tmp_path):
    app = _app(tmp_path)
    now = datetime.now(UTC)
    with TestClient(app) as client:
        assert client.post("/api/settings", json={"ev.tibber_smart_charging": True}).is_success
        app.state.ev_comparison.history.start(now, "soc")
        data = client.get("/api/car/plan?review=true").json()
        learning = data["parallel"]["learning"]
        assert learning["setup"]["code"] == "phases"
        assert learning["last"]["code"] == "soc"
        assert learning["missed"] == 1
    db = tmp_path / "ems.sqlite"
    with sqlite3.connect(db) as con:
        con.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", ("ev.car_id", '"PRIVATE"'))
        con.execute(
            "INSERT INTO raw_samples (ts,grid_power_w,solar_power_w,"
            "battery_power_w,ev_power_w,soc_pct) VALUES (?,?,?,?,?,?)",
            ((now - STEP).isoformat(), 1, 1, 1, 1, 4.5),
        )
    before = db.read_bytes()
    result = audit(db, now)
    assert result["reserve_14d"]["below"] == 1
    assert "PRIVATE" not in json.dumps(result) and now.date().isoformat() not in json.dumps(result)
    assert db.read_bytes() == before


def test_reserve_dips_are_counted_separately_from_samples():
    rows = [
        dict(ts=(T + timedelta(minutes=m)).isoformat(), soc_pct=s, battery_power_w=w)
        for m, s, w in [(0, 5.1, 200), (5, 4.5, 50), (10, 4.8, 0), (35, 4.8, -100), (40, 5, 0)]
    ]
    stats = reserve_summary(rows, 5)
    assert stats == dict(
        samples=5,
        below=3,
        episodes=2,
        gaps=1,
        minimum_pct=4.5,
        reference_pct=5,
        discharging_below=1,
        discharge_before_entry=1,
    )
    report = compare(NOW, ZONE, projection(), CFG, reading()) | {"reserve": stats}
    assert "3 metingen" in str(replay_summary(report, "nl", ZONE))


@pytest.mark.parametrize("start_at_confirmation", [False, True])
def test_mini_with_parallel_charging_keeps_both_plans_over_restart(tmp_path, start_at_confirmation):
    from ems.car_advice import advice
    from ems.cars import by_id
    from ems.ev_limits import charging_limits
    from ems.household_trial import forecast, reserved

    async def simulate():
        settings = effective_settings(
            MINI
            | {
                "ev.circuit_a": 16,
                "ev.battery_kwh": 75,
                "ev.charge_efficiency": 0.9,
                "meters.car_ip": "configured",
                "control.dry_run": False,
                "control.hold_battery_when_car_charging": True,
            }
        )
        layout = house()
        layout.nodes[2].phase = "L123"
        limits = charging_limits(settings, by_id(MINI["ev.car_id"]), layout)
        assert limits.phases == 3 and limits.kw == 11
        start = datetime(2026, 12, 31, 23, 0, tzinfo=ZONE).astimezone(UTC)
        times = [start + i * STEP for i in range(32)]
        fp = projection(32)
        fp.update(
            now=start,
            price_by=dict.fromkeys(times, 0.25),
            deadline=start + 32 * STEP,
            projected=[
                replace(
                    p,
                    start=t,
                    battery_w=-4000 if i < 4 else 0,
                    intent=BatteryIntent.GRID_CHARGE_TO_TARGET
                    if i < 4
                    else BatteryIntent.HOLD_RESERVE,
                )
                for i, (p, t) in enumerate(zip(fp["projected"], times, strict=True))
            ],
        )
        reader = dict(state="connected", age_s=5, capacity_w=11000)
        inputs = {}
        level = dict(source="tibber", anchor_ts=start.isoformat(), soc_pct=45)
        journey = advice(
            now=start,
            deadline=dict(ready_by=fp["deadline"], min_pct=80),
            settings=settings,
            soc=level,
            limits=limits,
            reading=reader,
            prices=list(fp["price_by"].items()),
            solar=dict.fromkeys(times, 0),
            projection=fp,
            load_by=lambda ts: dict.fromkeys(ts, 400),
            trial_inputs=inputs,
        )
        trial = forecast(start, ZONE, fp, dict(enabled=True, journey=journey), inputs, reader)
        monitor = SimpleNamespace(
            connection_epoch=1,
            latest=SimpleNamespace(total_wh=500),
            trial_identity="fixture",
            awaiting_charge=True,
            trial_recorded=False,
            snapshot=lambda *_: reader,
        )
        history = AsyncMock()
        history.car_trip_state.return_value = (None, 1)
        vehicle = SimpleNamespace(
            snapshot=lambda *_: (level, None), reader=SimpleNamespace(trial_identity="fixture")
        )
        ctx = SimpleNamespace(
            settings_cache=settings,
            store=history,
            vehicle=vehicle,
            house_layout=layout,
            site_tz=ZONE,
        )
        storage = SettingsStore(str(tmp_path / "checkpoint.sqlite"), table="runtime_state")
        await storage.init()
        try:
            comparison = ParallelTrial()
            if start_at_confirmation:
                persist = storage.set_many

                async def start_on_confirmation(values):
                    if "pending" not in values[ACTIVE_KEY]:
                        assert (await storage.all())[ACTIVE_KEY]["pending"] == values[ACTIVE_KEY]
                        monitor.awaiting_charge = False
                        comparison.observe_start(monitor, start, False)
                    await persist(values)

                storage.set_many = start_on_confirmation
            await comparison.tick(
                ctx,
                monitor,
                storage,
                start,
                trial,
                dict(inputs=inputs, reserved=reserved(inputs, fp), source="tibber"),
            )
            stored = (await storage.all())[ACTIVE_KEY]
            assert stored["candidate"] and stored["windows"]
            assert (
                comparison.active["candidate"] == ParallelTrial(active=stored).active["candidate"]
            )
            if start_at_confirmation:
                assert comparison.history.open and not monitor.awaiting_charge
            else:
                comparison.observe_start(monitor, start + STEP, False)
            assert comparison.history.recent(start + STEP) == []
            assert settings["ev.tibber_smart_charging"] and settings["strategy.nightly_full"]
        finally:
            await storage.close()

    asyncio.run(simulate())


def test_miss_flush_retries_and_prunes():
    async def simulate():
        history = CaptureHistory()
        store = AsyncMock()
        history.start(T, "soc")
        history.start(T, "started")
        store.set_many.side_effect = OSError()
        with pytest.raises(OSError):
            await history.flush(store, T)
        assert history.dirty and history.recent(T) == ["soc"]
        store.set_many.side_effect = None
        await history.flush(store, T)
        assert not history.dirty
        await history.flush(store, T + timedelta(days=29))
        assert not store.set_many.await_args.args[0][HISTORY_KEY]["events"]

    asyncio.run(simulate())


@pytest.mark.parametrize("deadline", [None, "invalid", "2027-01-01T07:00:00", T.isoformat()])
def test_missing_or_expired_night_never_uses_seasonal_costs(deadline):
    fp = projection() | {"nightly": dict(state="planned", deadline=deadline)}
    report = compare(NOW, ZONE, fp, CFG | MINI, reading())
    assert report["night"] == "pending" and "model_cost_eur" not in report


def test_single_plan_does_not_invent_installation_problem():
    trial = ParallelTrial()
    trial.active = {"candidate": None}
    trial.observe_start(SimpleNamespace(), T, False)
    assert trial.history.recent(T) == ["single"]


def test_nightly_grid_charge_counts_against_same_day_budget():
    fp = projection(150)
    due = datetime(2027, 4, 15, 7, tzinfo=ZONE).astimezone(UTC)
    fp["nightly"] = dict(deadline=due.isoformat(), state="planned", target_pct=15)
    fp["current_soc"] = 10
    for i, p in enumerate(fp["projected"]):
        if p.start == due - STEP:
            fp["projected"][i] = replace(
                p, battery_w=-2000, intent=BatteryIntent.GRID_CHARGE_TO_TARGET
            )
    result = compare(
        NOW, ZONE, fp, CFG | MINI | {"planner.max_daily_grid_charge_kwh": 0.5}, reading()
    )
    assert result["trial"]["morning_pct"] == 15
    assert result["trial"]["purchases"] == [[(due - STEP).isoformat(), 0.5]]
    assert datetime.fromisoformat(result["until"]).astimezone(ZONE).hour == 23


def test_reserve_sql_includes_latest_and_reordered_measurements(tmp_path):
    from ems.storage.history import HistoryStore

    db = tmp_path / "reserve.sqlite"

    async def simulate():
        storage = HistoryStore(str(db))
        await storage.init()
        with sqlite3.connect(db) as con:
            con.executemany(
                "INSERT INTO raw_samples (ts,soc_pct,battery_power_w,ev_power_w,"
                "grid_power_w,solar_power_w) VALUES(?,?,0,0,0,0)",
                [
                    ((T + STEP).isoformat(), 4.5),
                    (T.isoformat(), 7),
                    (T.isoformat(), 6),
                    ((T - STEP).isoformat(), 1),
                ],
            )
        try:
            result = await storage.reserve_summary(T.isoformat(), (T + 2 * STEP).isoformat(), 5)
            assert result == dict(samples=2, below=1, minimum_pct=4.5, reference_pct=5)
        finally:
            await storage.close()

    asyncio.run(simulate())


def test_background_replay_receives_night_view(tmp_path, monkeypatch):
    from threading import Event

    from ems.storage.history import HistoryStore
    from ems.tests.test_battery_plan_api import _app as battery_app
    from ems.web import api

    db = str(tmp_path / "ems.sqlite")

    async def seed():
        settings = SettingsStore(db)
        await settings.init()
        await settings.set_many({"strategy.nightly_full": True})
        await settings.close()

    asyncio.run(seed())
    store = HistoryStore(db)
    saved = Event()
    reports = []

    async def record(report):
        reports.append(report)
        saved.set()

    monkeypatch.setattr(store, "record_replay", record)
    monkeypatch.setattr(api, "_HOUSEHOLD_INTERVAL", 1)
    with TestClient(battery_app(tmp_path, store=store)) as client:
        assert saved.wait(timeout=6)
        assert reports[0]["status"] != "protected"
        assert reports[0]["night"] in ("limited", "unavailable", "pending", "planned")
        day = client.get("/api/battery-day?language=nl").json()
        assert "nacht" in str(day["household"]["replay"]).lower()


def test_audit_distinguishes_derived_fuse_from_explicit_unknown(tmp_path):
    from ems.house_layout import KEY

    layout = house()
    layout.nodes[2].phase = "L123"
    with TestClient(_app(tmp_path)):
        pass
    db = tmp_path / "ems.sqlite"
    with sqlite3.connect(db) as con:
        con.executemany(
            "INSERT OR REPLACE INTO settings VALUES (?,?)",
            [
                (key, json.dumps(value))
                for key, value in (MINI | {KEY: {"active": layout.model_dump(mode="json")}}).items()
            ],
        )
    report = audit(db, T)
    assert report["wiring_issue"] == "circuit"
    cfg = report["configuration"]
    assert not cfg["circuit_key_present"]
    assert not cfg["fuse_key_present"] and cfg["effective_fuse"] == "3x25"
    assert cfg["active_charger_count"] == 1 and cfg["advice_phases"] == 3
    with TestClient(_app(tmp_path)) as client:
        saved = client.post("/api/settings", json={"ev.circuit_a": 16})
        assert saved.is_success and saved.json()["values"]["ev.circuit_a"] == 16
        assert client.get("/api/settings").json()["values"]["ev.circuit_a"] == 16
    report = audit(db, T)
    assert report["wiring_issue"] is None and report["configuration"]["ac_limit_kw"] == 11
    assert report["configuration"]["circuit_key_present"]
    assert report["nightly"] and report["tibber_declared"]
    with sqlite3.connect(db) as con:
        con.execute(
            "INSERT OR REPLACE INTO settings VALUES (?,?)", ("control.grid_fuse", '"unset"')
        )
    cfg = audit(db, T)["configuration"]
    assert cfg["fuse_key_present"] and cfg["effective_fuse"] == "unset"
