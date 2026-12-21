import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from ems.charger_monitor import Monitor, SessionLog
from ems.chargers import configured_monitor
from ems.peblar_sim import Sample, Scenario, Simulator
from ems.sources.charger import Reading, State
from ems.sources.mock import MockSource
from ems.storage.settings import SettingsStore
from ems.web.api import create_app


def test_opt_in_and_mock_isolation(monkeypatch):
    monkeypatch.delenv("EMS_PEBLAR_IP", raising=False)
    monkeypatch.delenv("EMS_PEBLAR_TOKEN", raising=False)
    assert configured_monitor("live", None, None) is None
    monkeypatch.setenv("EMS_PEBLAR_IP", "192.168.10.12")
    assert configured_monitor("live", None, None).reader is None
    monkeypatch.setenv("EMS_PEBLAR_TOKEN", "x" * 64)
    for mode in ("mock", "replay"):
        assert configured_monitor(mode, None, None) is None


def test_no_double_count_after_restart(tmp_path):
    async def run():
        sim = Simulator()
        path = str(tmp_path / "local.db")
        storage = SettingsStore(path, table="runtime_state")
        await storage.init()
        m = Monitor(sim, storage, None)
        try:
            await m.poll()
            sim.advance(Sample(Scenario.CHARGING, 900))
            await m.poll()
            sim.advance(Sample(Scenario.CHARGING, 900, online=False))
            await m.poll()
            assert "power_w" not in m.snapshot(datetime.now(UTC))
            sim.advance(Sample(Scenario.PAUSED))
            recovered = Monitor(sim, storage, None)
            await recovered.restore()
            await recovered.poll()
            assert recovered.snapshot(datetime.now(UTC))["session_wh"] == 5520
            sim.advance(Sample(Scenario.UNPLUGGED))
            await recovered.poll()
            await recovered.poll()
            assert len(recovered.log.recent) == 1
            assert recovered.log.recent[0]["charger_wh"] == 5520
            for event in (Scenario.AWAITING_AUTH, Scenario.CONNECTED, Scenario.FULL):
                sim.advance(Sample(event))
                await recovered.poll()
                assert recovered.snapshot(datetime.now(UTC))["session_wh"] is None
            sim.advance(Sample(Scenario.CHARGING, 900))
            await recovered.poll()
            assert recovered.snapshot(datetime.now(UTC))["session_wh"] == 2760
        finally:
            await storage.close()

    asyncio.run(run())


def test_separate_meter_comparison_and_delay():
    sim = Simulator()
    log = SessionLog()
    start = datetime(2026, 1, 1, tzinfo=UTC)
    for offset in range(4):
        t = start + timedelta(hours=offset)
        log.observe(sim.read(), t)
        sim.advance(Sample(Scenario.CHARGING, 900))
        log.observe(sim.read(), t + timedelta(seconds=30))
        sim.advance(Sample(Scenario.UNPLUGGED))
        log.observe(sim.read(), t + timedelta(minutes=15))
    assert len(log.recent) == 3
    history = AsyncMock()
    history.meter_counters_between.return_value = []
    asyncio.run(log.compare(history, t + timedelta(minutes=16)))
    assert log.recent[0]["homewizard_wh"] is None
    history.meter_counters_between.return_value = [
        {"meter": "car", "ts": t.isoformat(), "import_kwh": 10},
        {"meter": "car", "ts": (t + timedelta(minutes=15)).isoformat(), "import_kwh": 12.74},
    ]
    asyncio.run(log.compare(history, t + timedelta(minutes=20)))
    assert log.recent[0]["homewizard_wh"] == 2740
    assert log.recent[0]["charger_wh"] == 2760
    assert log.recent[1]["homewizard_wh"] is None


def test_freshness_fault_and_single_phase():
    sim = Simulator()
    sim.advance(Sample(Scenario.CHARGING, 900))
    m = Monitor(sim, None, None)
    asyncio.run(m.poll())
    assert m.snapshot(m.at)["capacity_w"] == 11040
    m.latest = replace(m.latest, forced_single=True)
    assert m.snapshot(m.at)["capacity_w"] == 3680
    for seconds in (-1, 90):
        assert "power_w" not in m.snapshot(m.at + timedelta(seconds=seconds))
    m.latest = Reading(State.FAULT)
    assert m.snapshot(m.at)["state"] == "fault"
    assert "session_wh" not in m.snapshot(m.at)


def test_api_is_cache_only_and_does_not_change_car_advice():
    app = create_app(MockSource(), dry_run=True, dev_mode="mock")
    sim = Simulator()
    sim.advance(Sample(Scenario.CHARGING, 900))
    monitor = Monitor(sim, None, None)
    asyncio.run(monitor.poll())
    with TestClient(app) as client:
        before = client.get("/api/car/plan").json()
        assert "charger" not in before
        app.state.charger = monitor
        sim.advance(Sample(Scenario.UNPLUGGED))
        after = client.get("/api/car/plan").json()
        reading = after.pop("charger")
        assert before.pop("installation_check")["connection"] == "unknown"
        check = after.pop("installation_check")
        assert check["connection"] == "charging"
        assert check["metrics"][1]["value"]["en"] == "11.0 kW"
        assert after == before
        assert reading["power_w"] == 11040 and reading["session_wh"] == 2760
        assert reading["state"] == "charging"
        assert not {"token", "ip", "firmware", "soc", "raw", "access_mode"}.intersection(reading)


def test_read_failure_cannot_leave_live_power():
    class Broken:
        def read(self):
            stop.set()
            raise ValueError

    stop = asyncio.Event()
    m = Monitor(Broken(), None, None)
    asyncio.run(m.run(stop))
    assert m.snapshot(datetime.now(UTC)) == {
        "state": "unknown",
        "observed_at": None,
        "age_s": None,
        "driver": "charger",
        "label": "Charger",
        "recent": [],
    }


def test_independent_rounding_preserves_comparison_start():
    log = SessionLog()
    start = datetime.now(UTC)
    log.observe(Reading(State.CONNECTED, total_wh=100, session_wh=40), start)
    for seconds, total in [(30, 151), (60, 200)]:
        reading = Reading(State.CHARGING, total_wh=total, session_wh=seconds * 5 // 3)
        log.observe(reading, start + timedelta(seconds=seconds))
    log.observe(
        Reading(State.UNPLUGGED, total_wh=250, session_wh=150), start + timedelta(minutes=2)
    )
    assert log.recent[0]["start"] == start.isoformat()
    assert log.recent[0]["charger_wh"] == 150


def test_storage_failures_do_not_hide_current_power_or_skip_save_retry():
    async def run():
        sim = Simulator()
        storage = AsyncMock()
        history = AsyncMock()
        history.meter_counters_between.side_effect = OSError
        m = Monitor(sim, storage, history)
        await m.poll()
        storage.set_many.side_effect = OSError
        sim.advance(Sample(Scenario.CHARGING, 900))
        await m.poll()
        assert m.snapshot(m.at)["power_w"] == 11040
        storage.set_many.side_effect = None
        sim.advance(Sample(Scenario.UNPLUGGED))
        await m.poll()
        history.meter_counters_between.assert_awaited_once()
        saved = storage.set_many.call_args.args[0]["charger.observation.v1"]
        assert saved["recent"][0]["homewizard_wh"] is None
        assert saved["recent"][0]["charger_wh"] == 2760

    asyncio.run(run())


def test_bad_history_does_not_reach_plan():
    async def run():
        storage = AsyncMock()
        storage.all.return_value = {"charger.observation.v1": {"recent": [{"unexpected": "field"}]}}
        stop = asyncio.Event()

        class Once:
            def read(self):
                stop.set()
                return Simulator().read()

        m = Monitor(Once(), storage, None)
        await m.run(stop)
        assert m.snapshot(m.at)["recent"] == []
        assert m.latest.state == State.UNPLUGGED

    asyncio.run(run())


def test_missed_unplug_and_zeroed_counter_keep_partial_readings():
    sim = Simulator()
    log = SessionLog()
    start = datetime.now(UTC)
    for n in (1, 2):
        sim.advance(Sample(Scenario.CHARGING, 900 * n))
        log.observe(sim.read(), start + timedelta(hours=n))
        sim.advance(Sample(Scenario.UNPLUGGED))
    assert [r["charger_wh"] for r in log.recent] == [2760]
    assert log.base_wh is not None
    zeroed = replace(sim.read(), session_wh=0)
    log.observe(zeroed, start + timedelta(hours=3))
    log.observe(zeroed, start + timedelta(hours=4))
    assert [r["charger_wh"] for r in log.recent] == [5520, 2760]
    assert all(r["partial"] and r["homewizard_wh"] is None for r in log.recent)


def test_restored_comparison_survives_second_restart(tmp_path):
    async def run():
        storage = SettingsStore(str(tmp_path / "restart.db"), table="runtime_state")
        await storage.init()
        try:
            t = datetime.now(UTC) - timedelta(minutes=16)
            sim = Simulator()
            first = Monitor(sim, storage, None)
            first.log.observe(sim.read(), t)
            sim.advance(Sample(Scenario.CHARGING, 900))
            first.log.observe(sim.read(), t + timedelta(seconds=30))
            sim.advance(Sample(Scenario.BLOCKED_C))
            paused = sim.read()
            assert paused.state == State.CONNECTED and paused.effective_ma == 0
            first.log.observe(paused, t + timedelta(minutes=5))
            sim.advance(Sample(Scenario.CHARGING, 450))
            first.log.observe(sim.read(), t + timedelta(minutes=10))
            sim.advance(Sample(Scenario.CHARGING, 120, online=False))
            await first.poll()
            sim.advance(Sample(Scenario.UNPLUGGED))
            first.log.observe(sim.read(), t + timedelta(minutes=15))
            await first.poll()
            history = AsyncMock()
            history.meter_counters_between.return_value = [
                {"meter": "car", "ts": t.isoformat(), "import_kwh": 10},
                {"meter": "car", "ts": (t + timedelta(minutes=15)).isoformat(), "import_kwh": 14.5},
            ]
            second = Monitor(sim, storage, history)
            await second.restore()
            await second.poll()
            third = Monitor(sim, storage, None)
            await third.restore()
            assert len(third.log.recent) == 1
            record = third.log.recent[0]
            assert record["start"] == t.isoformat() and not record["partial"]
            assert record["charger_wh"] == 4508 and record["homewizard_wh"] == 4500
            await third.poll()
            assert third.snapshot(third.at + timedelta(seconds=45))["age_s"] == 45
        finally:
            await storage.close()

    asyncio.run(run())


def test_replug_waiting_for_authorization_starts_new_comparison():
    t = datetime.now(UTC)
    log = SessionLog()
    log.observe(Reading(State.CHARGING, total_wh=9000, session_wh=2500), t)
    # No unplug was observed. The next poll sees the new car waiting with a reset counter.
    waiting = t + timedelta(seconds=30)
    log.observe(Reading(State.CONNECTED, total_wh=9100, session_wh=0), waiting)
    assert log.base_wh is None and log.recent[0]["partial"]
    assert log.recent[0]["charger_wh"] == 2500
    log.observe(Reading(State.CHARGING, total_wh=9200, session_wh=100), t + timedelta(minutes=1))
    end = t + timedelta(minutes=31)
    log.observe(Reading(State.UNPLUGGED, total_wh=11100, session_wh=2000), end)
    history = AsyncMock()
    history.meter_counters_between.return_value = [
        {"meter": "car", "ts": waiting.isoformat(), "import_kwh": 12},
        {"meter": "car", "ts": end.isoformat(), "import_kwh": 14.02},
    ]
    asyncio.run(log.compare(history, end))
    assert len(log.recent) == 2
    assert log.recent[0]["start"] == waiting.isoformat()
    assert log.recent[0]["charger_wh"] == 2000 and log.recent[0]["homewizard_wh"] == 2020
    assert log.recent[1]["homewizard_wh"] is None


def test_archive_reloads_valid_rows_without_observation_and_completes_old_meter_window():
    async def run():
        storage = AsyncMock()
        t = datetime.now(UTC) - timedelta(minutes=15)
        start = t.isoformat()
        end = (t + timedelta(minutes=10)).isoformat()
        row = dict(start=start, end=end, charger_wh=1500, homewizard_wh=None)
        storage.all.return_value = {"charger.history.v1": [None, {"end": "invalid"}, row]}
        history = AsyncMock()
        history.meter_counters_between.return_value = [
            {"meter": "car", "ts": start, "import_kwh": 10},
            {"meter": "car", "ts": end, "import_kwh": 11.5},
        ]
        monitor = Monitor(Simulator(), storage, history)
        await monitor.restore()
        await monitor.poll()
        assert len(monitor.archive) == 1
        assert monitor.archive[0]["homewizard_wh"] == 1500
        assert storage.set_many.await_args.args[0]["charger.history.v1"] == monitor.archive
    asyncio.run(run())
