import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from ems.peblar_monitor import Monitor, SessionLog, configured_monitor
from ems.peblar_sim import Sample, Scenario, Simulator
from ems.sources.mock import MockSource
from ems.sources.peblar import Reading, State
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
            assert recovered.log.recent[0]["peblar_wh"] == 5520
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
    assert log.recent[0]["peblar_wh"] == 2760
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
    assert m.snapshot(datetime.now(UTC)) == {"state": "unknown", "observed_at": None, "recent": []}
