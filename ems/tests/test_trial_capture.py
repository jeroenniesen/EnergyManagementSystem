"""Only simulated charger and vehicle observations. No device or control operations."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from ems.charger_monitor import Monitor
from ems.sources.charger import Reading, State
from ems.tests.test_tibber_trial import example
from ems.tibber_trial import ACTIVE_KEY, ParallelTrial
from ems.trial_capture import describe, reason

SETTINGS = {"ev.advice_enabled": True, "ev.tibber_smart_charging": True, "meters.car_ip": "set"}


def test_start_signal_is_immediate_coalesced_and_never_resumes_a_pause():
    async def simulate():
        monitor = Monitor(Mock(), None, None)
        trial = ParallelTrial()
        monitor.on_connected = lambda: trial.request_capture(SETTINGS, monitor)

        async def sample(state, wh, **values):
            monitor.reader.read.return_value = Reading(state, total_wh=wh, **values)
            await monitor.poll()
            signalled = trial.wake.is_set()
            trial.wake.clear()
            return signalled

        assert not await sample(State.UNPLUGGED, 100)
        assert not await sample(State.CONNECTED, 100, warnings=(1,))
        assert await sample(State.CONNECTED, 100)
        assert not await sample(State.CONNECTED, 100)
        trial.request_capture({}, monitor)
        assert not trial.wake.is_set()
        # A new vehicle level can make an already plugged car eligible.
        trial.request_capture(SETTINGS, monitor)
        assert trial.wake.is_set()
        trial.wake.clear()
        assert not await sample(State.CHARGING, 100)
        assert not await sample(State.OFFLINE, None)
        assert not await sample(State.CONNECTED, 150)
        assert not monitor.awaiting_charge
        assert not await sample(State.UNPLUGGED, 150)
        assert await sample(State.CONNECTED, 150)
        assert not await sample(State.CONNECTED, 175)
        assert not monitor.awaiting_charge

    asyncio.run(simulate())


@pytest.mark.parametrize("charged", [True, False])
def test_checkpoint_only_before_first_charge(charged):
    async def simulate():
        reader = Mock()
        monitor = Monitor(reader, None, None)
        trial = ParallelTrial()
        monitor.on_connected = lambda: trial.request_capture(SETTINGS, monitor)
        reader.read.return_value = Reading(State.UNPLUGGED, total_wh=500)
        await monitor.poll()
        reader.read.return_value = Reading(State.CONNECTED, power_w=5, total_wh=500)
        await monitor.poll()
        await asyncio.wait_for(trial.wake.wait(), timeout=0.1)
        if charged:
            reader.read.return_value = Reading(State.CHARGING, total_wh=500)
            await monitor.poll()
            reader.read.return_value = Reading(State.CONNECTED, total_wh=500)
            await monitor.poll()
        plan, inputs = example()
        now = datetime.fromisoformat(plan["as_of"])
        monitor.at = now
        history, storage = AsyncMock(), AsyncMock()
        history.car_trip_state.return_value = (None, 1)
        level = dict(source="tibber", anchor_ts=now.isoformat(), soc_pct=78)
        vehicle = SimpleNamespace(snapshot=lambda *_: (level, None))
        ctx = SimpleNamespace(settings_cache=SETTINGS, store=history, vehicle=vehicle)
        if not charged:
            partial = list(inputs["quarters"])
            partial[-1] = partial[-1] | {"buy": None}
            await trial.tick(ctx, monitor, storage, now, plan | {"provisional": True},
                             dict(inputs=inputs | {"quarters": partial}, source="tibber"))
            assert trial.last_skip(monitor, now) == "horizon"
            storage.set_many.assert_not_awaited()
        await trial.tick(ctx, monitor, storage, now, plan, dict(inputs=inputs, source="tibber"))
        if charged:
            storage.set_many.assert_not_awaited()
        else:
            assert ACTIVE_KEY in storage.set_many.await_args.args[0]
            assert trial.active and trial.active["meter"] == 500
            trial.wake.clear()
            trial.request_capture(SETTINGS, monitor)
            assert not trial.wake.is_set()

    asyncio.run(simulate())


@pytest.mark.parametrize(
    ("expected", "update"),
    [
        ("disabled", {"enabled": False}),
        ("paused", {"paused_for_away": True}),
        ("departure", {"needs_schedule": True}),
        ("soc", {"soc": None}),
        ("link", {"tibber_vehicle": {"status": "authorization"}}),
        ("met", {"journey": {"recommended": {"status": "met"}}}),
        ("provisional", {"journey": {"solar_complete": False}}),
        ("prices", {"provisional_prices": True}),
        ("horizon", {"journey": {"price_horizon_short": True, "prices_complete": False}}),
        ("battery", {"journey": {"battery_may_supply_car": True}}),
        ("started", {"charger": {"state": "charging", "age_s": 0}}),
        ("plug", {"charger": {"state": "unplugged", "age_s": 0}}),
        ("charger", {"charger": {"state": "connected", "age_s": 90}}),
        ("quality", {}),
    ],
)
def test_explain_current_observations_and_expire_skip(expected, update):
    now = datetime.now(UTC)
    monitor = SimpleNamespace(
        connection_epoch=1, latest=Reading(State.CONNECTED, total_wh=12), awaiting_charge=True
    )
    data = dict(
        enabled=True,
        parallel=dict(reader=True, source="tibber", meter=True, fuse="3x25"),
        soc=dict(source="tibber", soc_pct=60),
        tibber_vehicle=dict(status="current"),
        charger=dict(state="connected", age_s=5),
    )
    trial = ParallelTrial()
    trial.skip("quality", monitor, now)
    code = reason(data | update, monitor, trial, now)
    assert code == expected
    assert describe(code)["guide"]["nl"] and describe(code)["summary"]["en"]
    assert trial.last_skip(monitor, now + timedelta(minutes=8)) is None
    monitor.connection_epoch += 1
    assert reason(data, monitor, trial, now) == "waiting"


def test_plug_wakes_background_worker_without_opening_car_page(tmp_path, monkeypatch):
    from threading import Event

    from fastapi.testclient import TestClient

    from ems.household_trial import HouseholdTrial
    from ems.storage.settings import SettingsStore
    from ems.tests.test_car_plan_api import _app

    async def seed():
        store = SettingsStore(str(tmp_path / "ems.sqlite"))
        await store.init()
        await store.set_many(SETTINGS)
        await store.close()

    asyncio.run(seed())
    reader = Mock()
    reader.read.return_value = Reading(State.UNPLUGGED, total_wh=1000)
    monitor = Monitor(reader, None, None)
    asyncio.run(monitor.poll())
    reader.reset_mock()
    reader.read.return_value = Reading(State.CONNECTED, total_wh=1000)
    reached = Event()

    async def observe(self, ctx, now, projection, *, evidence=None):
        if evidence is not None:
            reached.set()
        return None

    monkeypatch.setattr("ems.chargers.configured_monitor", lambda *_a, **_kw: monitor)
    monkeypatch.setattr("ems.charging_costs.configured_report", lambda *_: None)
    monkeypatch.setattr(HouseholdTrial, "refresh", observe)
    with TestClient(_app(tmp_path)):
        assert reached.wait(5)
        reader.read.assert_called_once()


def test_replacing_reader_or_restarting_while_paused_is_not_a_new_plug():
    async def simulate():
        trial = ParallelTrial()
        for _ in range(2):
            reader = Mock()
            reader.read.return_value = Reading(State.CONNECTED, total_wh=750, session_wh=0)
            monitor = Monitor(reader, None, None)
            monitor.on_connected = lambda m=monitor: trial.request_capture(SETTINGS, m)
            await monitor.poll()
            assert monitor.charge_seen is None
            assert not monitor.awaiting_charge and not trial.wake.is_set()

    asyncio.run(simulate())


def test_capture_endpoint_distinguishes_missed_and_completed(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from ems.tests.test_car_plan_api import _app

    async def car(*args, **kwargs):
        return dict(enabled=True, soc=dict(source="tibber", soc_pct=60), plan=None)

    app = _app(tmp_path)
    with TestClient(app) as client:
        assert client.post("/api/settings", json={"ev.tibber_smart_charging": True}).is_success
        monkeypatch.setattr("ems.web.routes.car.gather_car_plan", car)
        monitor = Monitor(Mock(), None, None)
        monitor.reader.needs_read_only = False
        app.state.charger = monitor
        trial = app.state.ev_comparison
        monitor.on_start = trial.observe_start

        def poll(state):
            monitor.reader.read.return_value = Reading(state, total_wh=200)
            asyncio.run(monitor.poll())

        def status():
            return client.get("/api/car/plan").json()["parallel"]["capture"]

        poll(State.CONNECTED)
        assert status()["code"] == "unseen"
        poll(State.UNPLUGGED)
        poll(State.CONNECTED)
        trial.skip("quality", monitor, datetime.now(UTC))
        poll(State.CHARGING)
        assert status()["code"] == "started"
        assert status()["missed_code"] == "quality"
        assert "Incomplete readings" in status()["guide"]["en"]
        assert trial.missed_reason(monitor, datetime.now(UTC) + timedelta(days=1)) is None
        monitor.trial_recorded = True
        assert status()["code"] == "ended"
        assert not trial.active and not trial.recent


@pytest.mark.parametrize("rates,expected", [
    ([0, -.05, None, None], True), ([None, None], False), ([.3, None, .3, None], False),
    ([.3, .4], False), ([], False)
])
def test_short_price_horizon_requires_a_known_prefix(rates, expected):
    from ems.trial_capture import price_horizon_short

    assert price_horizon_short([dict(buy=rate) for rate in rates]) is expected


def test_only_committed_edits_wake_trial_worker(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from ems.tests.test_car_plan_api import _app

    with TestClient(_app(tmp_path)) as c:
        assert c.post("/api/settings", json={"ev.advice_enabled": True}).is_success
        assert c.post("/api/car/soc", json={"pct": 80}).is_success
        wake = Mock()
        monkeypatch.setattr(c.app.state.ev_comparison, "request_capture", wake)
        trip = dict(ready_by=(datetime.now(UTC) + timedelta(hours=12)).isoformat(), min_pct=45)
        assert c.get("/api/car/next-trip", params=trip).is_success
        wake.assert_not_called()
        assert c.put("/api/car/next-trip", json=trip).is_success
        assert wake.call_count == 1
        assert c.delete("/api/car/next-trip").is_success
        assert wake.call_count == 2
        assert c.post("/api/settings", json={"ev.circuit_a": 16}).is_success
        assert wake.call_count == 3
        wake.side_effect = RuntimeError
        saved = c.post("/api/settings", json={"ev.circuit_a": 10})
        assert saved.is_success and saved.json()["values"]["ev.circuit_a"] == 10
        assert c.put("/api/car/next-trip", json=trip).is_success
        assert c.delete("/api/car/next-trip").is_success
