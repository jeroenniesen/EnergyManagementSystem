"""Fixed times, in-memory monitors. No remote or device writes."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from ems.tests.test_car_plan_api import _app
from ems.tibber_trial import KEY, ParallelTrial, freeze, score

T = datetime(2026, 12, 21, 12, tzinfo=UTC)


def at(minutes):
    return T + timedelta(minutes=minutes)


def example():
    plan = dict(
        mode="economic",
        status="planned",
        events=[dict(at=at(15).isoformat(), until=at(30).isoformat(), car_w=4000)],
    )
    trial = dict(
        provisional=False,
        notice=None,
        plans=[plan],
        as_of=T.isoformat(),
        departure=at(30).isoformat(),
    )
    inputs = dict(
        soc_pct=78,
        target_pct=80,
        deadline=at(30),
        grid_limit_w=9000,
        quarters=[dict(start=at(i), buy=p, sell=0.1) for i, p in [(0, 0.4), (15, 0.2)]],
    )
    return trial, inputs


def rows():
    return [
        dict(
            ts=at(i).isoformat(),
            grid_power_w=5000 if i < 15 else -1000,
            ev_power_w=4000 if i < 15 else 0,
            battery_power_w=0,
            solar_power_w=0 if i < 15 else 2000,
        )
        for i in range(0, 30, 5)
    ]


def test_replay_measured_tibber_vs_frozen_ems():
    trial, inputs = example()
    run = freeze(trial, inputs, T, 0, ())
    inputs["quarters"][0]["buy"] = 100
    trial["plans"][0]["events"].clear()
    r = score(run, rows(), 1000)
    assert r["measured_kwh"] == r["planned_kwh"] == 1
    assert (r["measured_eur"], r["planned_eur"]) == (0.48, 0.25)
    assert r["planned_solar"] == 0.25 and r["measured_solar"] == 0
    run["rates"][T] = (0.01, 0.01)
    r = score(run, rows(), 1000)
    assert r["planned_eur"] > r["measured_eur"]


@pytest.mark.parametrize("reason", ["gap", "energy", "limit", "price", "battery"])
def test_no_saving_for_invalid_evidence(reason):
    run = freeze(*example(), T, 0, ())
    data = rows()
    if reason == "gap":
        data.pop(2)
    if reason == "limit":
        run["limit"] = 2500
    if reason == "energy":
        run["windows"] = [(at(15), at(30), 4500)]
    if reason == "price":
        run["rates"].pop(T)
    if reason == "battery":
        data[4]["battery_power_w"] = 800
    r = score(run, data, 1000)
    assert r["reason"] == reason
    assert r["measured_eur"] is r["planned_eur"] is None


def test_cannot_invent_history_or_ignore_counter():
    trial, inputs = example()
    assert freeze(trial, inputs, at(16), 0, ()) is None
    run = freeze(trial, inputs, T, 0, ())
    assert score(run, rows(), 200)["reason"] == "gap"
    trial["provisional"] = True
    assert freeze(trial, inputs, T, 0, ()) is None


def test_requires_declaration_and_unchanged_plug():
    async def simulate(interrupt):
        storage = AsyncMock()
        trial, inputs = example()
        history = AsyncMock()
        history.car_trip_state.return_value = (None, 1)
        history.raw_between.return_value = rows()
        vehicle = SimpleNamespace(
            snapshot=lambda t, _: (
                dict(source="tibber", anchor_ts=t.isoformat(), soc_pct=78 if t == T else 80),
                None,
            )
        )
        ctx = SimpleNamespace(
            settings_cache={"ev.advice_enabled": True, "meters.car_ip": "configured"},
            store=history,
            vehicle=vehicle,
        )
        monitor = SimpleNamespace(
            connection_epoch=0,
            latest=SimpleNamespace(total_wh=500),
            snapshot=lambda *_: dict(state="connected", age_s=5),
        )
        shadow = ParallelTrial()

        async def tick(t):
            await shadow.tick(ctx, monitor, storage, t, trial, dict(inputs=inputs, source="tibber"))

        await tick(T)
        assert not shadow.active
        ctx.settings_cache["ev.tibber_smart_charging"] = True
        await tick(T)
        assert shadow.active
        if interrupt == "cable":
            monitor.connection_epoch += 1
        if interrupt == "settings":
            ctx.settings_cache["ev.charger_kw"] = 5
        monitor.latest.total_wh += 1000
        for i in range(5, 31, 5):
            await tick(at(i))
        storage.set_many.assert_awaited_once()
        saved = storage.set_many.call_args.args[0][KEY]
        assert saved[0]["reason"] == ("changed" if interrupt else None)
        assert ParallelTrial(saved).summary() == shadow.summary()

    asyncio.run(simulate(False))
    asyncio.run(simulate("cable"))
    asyncio.run(simulate("settings"))


def test_api_confirmation_is_not_implied_by_tibber_source(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        assert "parallel" not in c.get("/api/car/plan").json()
        assert c.post("/api/settings", json={"ev.soc_source": "tibber"}).is_success
        assert not c.get("/api/car/plan").json()["parallel"]["declared"]
        assert c.post("/api/settings", json={"ev.tibber_smart_charging": True}).is_success
        trial = c.get("/api/car/plan").json()["parallel"]
        assert trial["declared"] and not trial["tracking"] and not trial["sessions"]


def test_reprices_common_volume_and_rejects_negative_ev_meter():
    run = freeze(*example(), T, 0, ())
    run["windows"] = [(at(15), at(30), 4160)]
    r = score(run, rows(), 1000)
    assert r["reason"] is None
    assert r["planned_kwh"] == pytest.approx(1.04)
    assert r["planned_eur"] == 0.25
    data = rows()
    data[-1]["ev_power_w"] = -1
    assert score(run, data, 1000)["reason"] == "gap"


def test_real_monitor_detects_connection_break():
    from unittest.mock import Mock

    from ems.charger_monitor import Monitor
    from ems.sources.charger import Reading, State

    async def simulate():
        reader = Mock()
        reader.read.return_value = Reading(State.CONNECTED, total_wh=12345)
        monitor = Monitor(reader, None, None)
        await monitor.poll()
        first = monitor.connection_epoch
        await monitor.poll()
        assert monitor.connection_epoch == first
        reader.read.return_value = Reading(State.UNPLUGGED, total_wh=12345)
        await monitor.poll()
        assert monitor.connection_epoch != first

    asyncio.run(simulate())
