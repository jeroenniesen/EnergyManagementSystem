"""Fixed times, in-memory monitors. No remote or device writes."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from ems.tests.test_car_plan_api import _app
from ems.tibber_trial import ACTIVE_KEY, KEY, ParallelTrial, freeze, score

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


def test_efficiency_requires_meaningful_gain_and_uses_watt_hours():
    from ems.tibber_trial import estimated_efficiency

    assert estimated_efficiency(40, 70, 75, 25000) == 90
    assert estimated_efficiency(40, 49, 75, 8000) is None
    assert estimated_efficiency(40, 70, 75, 10000) is None
    assert estimated_efficiency(None, 70, 75, 25000) is None
    assert estimated_efficiency(40, 70, None, 25000) is None


def test_replay_measured_tibber_vs_frozen_ems():
    trial, inputs = example()
    run = freeze(trial, inputs, T, 0, ())
    inputs["quarters"][0]["buy"] = 100
    trial["plans"][0]["events"].clear()
    r = score(run, rows(), 1000)
    assert r["measured_kwh"] == r["planned_kwh"] == 1
    assert (r["measured_eur"], r["planned_eur"]) == (0.48, 0.25)
    first, second = r["quarters"]
    assert first["measured_kwh"] == pytest.approx(1)
    assert first["planned_kwh"] == 0
    assert first["buy"] == 0.4
    assert first["measured_eur"] == pytest.approx(0.5)
    assert second["measured_eur"] == pytest.approx(-0.025)
    assert second["planned_eur"] == pytest.approx(0.15)
    archive = ParallelTrial([dict(r, installation="a" * 64)])
    for mode, read, scope, visible in [
        (False, True, "a", False), (True, False, "a", False),
        (True, True, "b", False), (True, True, "a", True),
    ]:
        view = archive.summary(now=at(35), scope=scope * 64, archive=read, review=mode)
        row = view["sessions"][0]
        assert ("quarters" in row) is visible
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
        if interrupt == "departure":
            history.car_trip_state.return_value = (None, 2)
        if interrupt == "cable":
            monitor.connection_epoch += 1
        if interrupt == "settings":
            ctx.settings_cache["ev.charger_kw"] = 5
        monitor.latest.total_wh += 1000
        for i in range(5, 30, 5):
            await tick(at(i))
        # The first poll after departure cannot replace the last timely reading.
        await tick(at(31))
        assert sum(KEY in call.args[0] for call in storage.set_many.await_args_list) == 1
        assert storage.set_many.call_args.kwargs["remove"] == (ACTIVE_KEY,)
        saved = storage.set_many.call_args.args[0][KEY]
        assert saved[0]["reason"] == ("changed" if interrupt else None)
        if not interrupt:
            assert saved[0]["level_at"] == at(25).isoformat()
            history.raw_between.assert_awaited_once_with(
                at(-7).isoformat(), at(30).isoformat(), limit=130000
            )
        assert ParallelTrial(saved).summary() == shadow.summary()

    asyncio.run(simulate(False))
    asyncio.run(simulate("cable"))
    asyncio.run(simulate("settings"))
    asyncio.run(simulate("departure"))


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
    assert r["quarters"][1]["planned_kwh"] == pytest.approx(1.04)
    assert r["quarters"][1]["planned_priced_kwh"] == pytest.approx(1.0)
    assert r["quarters"][1]["home_net_kwh"] == pytest.approx(-0.25)
    assert sum(q["planned_eur"] for q in r["quarters"]) == pytest.approx(0.25)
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


@pytest.mark.parametrize(
    "event", ["normal", "gap", "reset", "car", "replug", "goal", "trip", "cancel", "stale"]
)
def test_restart_in_sqlite_without_another_forecast(tmp_path, event):
    from ems.storage.settings import SettingsStore

    async def simulate():
        store = SettingsStore(str(tmp_path / "data.sqlite"), table="runtime_state")
        await store.init()
        history = AsyncMock()
        history.car_trip_state.return_value = (None, 2)
        history.raw_between.return_value = rows()
        vehicle = SimpleNamespace(
            reader=SimpleNamespace(trial_identity="private-vehicle-id"),
            snapshot=lambda t, _: (
                dict(source="tibber", anchor_ts=t.isoformat(), soc_pct=78 if t == T else 80),
                None,
            ),
        )
        ctx = SimpleNamespace(
            store=history,
            vehicle=vehicle,
            settings_cache={
                "ev.advice_enabled": True,
                "meters.car_ip": "local-meter",
                "ev.soc_source": "tibber",
                "ev.tibber_smart_charging": True,
            },
        )
        monitor = SimpleNamespace(
            connection_epoch=8,
            latest=SimpleNamespace(total_wh=6000),
            log=SimpleNamespace(start=T.isoformat()),
            snapshot=lambda *_: dict(
                state="connected", age_s=5, session_wh=monitor.latest.total_wh - 6000
            ),
        )
        trial, inputs = example()
        comparison = ParallelTrial()
        evidence = dict(inputs=inputs, source="tibber", revision=1)
        await comparison.tick(ctx, monitor, store, T, trial, evidence)
        assert not comparison.active
        evidence["revision"] = 2
        await comparison.tick(ctx, monitor, store, T, trial, evidence)
        monitor.latest.total_wh = 7000
        await comparison.tick(ctx, monitor, store, at(5), None, {})
        saved = (await store.all())[ACTIVE_KEY]
        assert "private-vehicle-id" not in str(saved) and "local-meter" not in str(saved)
        assert not ParallelTrial(active=saved | {"rates": []}).active
        assert not ParallelTrial(active=saved | {"latest": 2}).active
        await store.close()
        store = SettingsStore(str(tmp_path / "data.sqlite"), table="runtime_state")
        restored = ParallelTrial(active=(await store.all())[ACTIVE_KEY])
        assert restored.active and not restored.summary()["tracking"]
        monitor.connection_epoch = 1
        monitor.trial_recorded = False
        monitor.at = None
        await restored.tick(ctx, monitor, store, at(6), None, {})
        assert restored.restoring
        monitor.at = at(7)
        vehicle.reader.trial_identity = None
        await restored.tick(ctx, monitor, store, at(7), None, {})
        assert restored.restoring
        vehicle.reader.trial_identity = "private-vehicle-id"
        if event == "replug":
            monitor.connection_epoch = 2
        if event == "car":
            vehicle.reader.trial_identity = "other"
        if event == "trip":
            history.car_trip_state.return_value = (None, 3)
        if event == "goal":
            vehicle.snapshot = lambda *_: (None, "expired")
        if event == "stale":
            vehicle.error = "offline"
        if event == "reset":
            monitor.latest.total_wh = 6500
        if event == "cancel":
            await restored.cancel(store)
            assert not restored.active and not await store.all()
            await store.close()
            return
        for i in range(15 if event == "gap" else 10, 32, 5):
            await restored.tick(ctx, monitor, store, at(i), None, {})
            if event == "normal" and i == 10:
                assert restored.summary()["active"]["restored"]
                assert monitor.trial_recorded
        state = await store.all()
        await store.close()
        assert ACTIVE_KEY not in state
        (record,) = state[KEY]
        assert record["reason"] == {
            "normal": None,
            "gap": "gap",
            "reset": "gap",
            "goal": "goal",
            "stale": "goal",
        }.get(event, "changed")
        if event != "normal":
            assert record["planned_eur"] is None
            return
        assert record["measured_eur"] == 0.48 and record["planned_eur"] == 0.25
        assert record["reached"] == at(5).isoformat()
        assert len(record["measured_windows"]) == len(record["planned_windows"]) == 1
        row = dict(
            start=T.isoformat(),
            end=at(33).isoformat(),
            charger_wh=1000,
            joulo_wh=999,
            fee=12,
            cost=35,
            state="matched",
            transactions=2,
        )
        report = dict(status="online", months=[dict(sessions=[row])])

        def result():
            return restored.summary(report)["sessions"][0]

        assert result()["receipt"]["transactions"] == 2
        report["months"].append({})
        assert result()["receipt"]["transactions"] == 2
        row["end"] = None
        assert result()["receipt"] is None
        row["end"] = at(33).isoformat()
        assert "receipt" not in restored.summary()["sessions"][0]
        assert "plug_start" not in result()
        for key, value in (
            ("start", at(2).isoformat()),
            ("end", at(21).isoformat()),
            ("charger_wh", 2000),
        ):
            original = row[key]
            row[key] = value
            assert result()["receipt"] is None
            row[key] = original
        report["status"] = "offline"
        assert result()["receipt"] is None

    asyncio.run(simulate())


def test_what_if_preserves_home_reservations_and_original_advice():
    from copy import deepcopy

    from ems.household_trial import reserved
    from ems.tests.test_household_trial import fixture
    from ems.trial_evidence import scenarios

    projection, _, inputs, _ = fixture()
    snapshot = deepcopy(inputs)
    by_sun = {s["sun_pct"]: s for s in scenarios(reserved(inputs, projection))}
    assert by_sun.keys() == {0, 50, 100, 125}
    assert by_sun[0]["solar_kwh"] == 0 and by_sun[100]["solar_kwh"] == 1
    assert by_sun[0]["cost_eur"] > by_sun[100]["cost_eur"]
    assert by_sun[100]["windows"][0]["solar"]
    for p in projection["projected"]:
        p.battery_w = 200
    assert all(
        not s["complete"] and s["cost_eur"] is None for s in scenarios(reserved(inputs, projection))
    )
    assert inputs == snapshot


def test_frozen_plan_between_quarters_restores_identical_windows():
    from ems.household_trial import forecast, reserved
    from ems.tests.test_household_trial import NOW, SITE, fixture
    from ems.trial_evidence import Checkpoint, checkpoint, scenarios

    projection, car, inputs, charger = fixture(power=-1000)
    now = NOW + timedelta(minutes=3, seconds=12)
    inputs["now"] = now
    trial = forecast(now, SITE, projection, car, inputs, charger)
    run = freeze(trial, inputs, now, 0, "0" * 64)
    run.update(
        latest=0, soc=50, scenarios=scenarios(reserved(inputs, projection), trial["plans"][0])
    )
    restored = Checkpoint.model_validate(checkpoint(run)).resume()
    original = restored["scenarios"][0]
    assert original["sun_pct"] == 100 and original["battery_kwh"] == 0.25
    assert [
        (datetime.fromisoformat(w["start"]), datetime.fromisoformat(w["end"]))
        for w in original["windows"]
    ] == [(a, b) for a, b, _ in restored["windows"]]
    assert restored["windows"] == run["windows"]


@pytest.mark.parametrize("role,visible", [("reader", False), ("user", True)])
def test_receipt_requires_operate_permission(tmp_path, role, visible, monkeypatch):
    from ems.charger_monitor import Monitor
    from ems.storage.settings import SettingsStore
    from ems.tests.test_car_plan_api import _skip_today_auth_app

    app, username, password = _skip_today_auth_app(tmp_path, "trial", role)
    monkeypatch.setattr("ems.web.routes.car.installation", lambda *_: "b" * 64)
    monkeypatch.setattr("ems.tibber_trial.installation", lambda *_: "b" * 64)
    evidence = score(freeze(*example(), T, 0, ()), rows(), 1000)["quarters"]

    async def seed():
        settings = SettingsStore(str(tmp_path / "ems.sqlite"))
        await settings.init()
        await settings.set_many({"ev.tibber_smart_charging": True})
        await settings.close()

    asyncio.run(seed())
    with TestClient(app) as client:
        app.state.charger = Monitor(None, None, None)
        app.state.ev_comparison = ParallelTrial(
            [
                dict(
                    departure=at(30).isoformat(),
                    target=80,
                    plug_start=T.isoformat(),
                    installation="b" * 64,
                    quarters=evidence,
                    charger_kwh=1.0,
                )
            ]
        )
        charge = dict(
            start=T.isoformat(),
            end=at(35).isoformat(),
            state="matched",
            charger_wh=1000,
            transactions=2,
            fee=44,
            cost=63,
            joulo_wh=1000,
        )
        app.state.charge_report = SimpleNamespace(
            snapshot=lambda _: dict(status="online", months=[{"sessions": [charge]}])
        )
        login = client.post("/api/auth/login", json={"username": username, "password": password})
        response = client.get(
            "/api/car/plan", headers={"Authorization": f"Bearer {login.json()['token']}"}
        )
        assert response.is_success
        payload = response.json()
        (row,) = payload["parallel"]["sessions"]
        assert ("profile" in payload["parallel"]) == visible
        assert ("capture" in payload["parallel"]) == visible
        assert bool(payload["parallel"].get("export_available")) == visible
        download = client.get(
            "/api/car/trial-export", headers={"Authorization": f"Bearer {login.json()['token']}"}
        )
        assert download.status_code == (200 if visible else 403)
        if visible:
            assert "evaluation" in payload["parallel"]["profile"]
        assert ("receipt" in row) == visible
        assert ("charging_costs" in payload) == visible
        assert "plug_start" not in row
        assert "quarters" not in row
        review = client.get(
            "/api/car/plan?review=true",
            headers={"Authorization": f"Bearer {login.json()['token']}"},
        )
        (detail,) = review.json()["parallel"]["sessions"]
        assert ("quarters" in detail) == visible
        assert "installation" not in detail
        if visible:
            assert row["receipt"]["fee"] == 44


def test_daily_departures_keep_all_seven_breakdowns_only_in_review():
    record = score(freeze(*example(), T, 0, ()), rows(), 1000)
    trial = ParallelTrial()
    storage = AsyncMock()
    for i in range(7):
        end = at(30) + timedelta(days=i)
        row = dict(record, departure=end.isoformat(), installation="b" * 64)
        asyncio.run(trial.finish(storage, row))
    restored = ParallelTrial(trial.recent)
    view = restored.summary(now=at(7 * 1440), scope="b" * 64, review=True)
    assert len(view["sessions"]) == 7
    assert all(len(s["quarters"]) == 2 for s in view["sessions"])
    assert all("quarters" not in s for s in restored.summary()["sessions"])


def test_capture_between_recorder_ticks_uses_only_observed_intervals():
    run = freeze(*example(), T, 0, ())
    # The plan starts at 12:00. Samples are five minutes apart, not eight.
    prior = dict(rows()[0], ts=at(-2).isoformat(), ev_power_w=0, grid_power_w=1000)
    data = [dict(r, ts=at(3 + 5 * i).isoformat()) for i, r in enumerate(rows())]
    scored = score(run, [prior, *data], 1000)
    assert scored["reason"] is None
    assert scored["measured_start"] == at(3).isoformat()
    assert scored["measured_kwh"] == pytest.approx(1)
    assert scored["quarters"][0]["measured_kwh"] == pytest.approx(0.8)
    assert scored["quarters"][0]["home_net_kwh"] == pytest.approx(0.25)
    assert score(run, data, 1000)["reason"] == "gap"
    for standby in [3, 150]:
        idle = dict(prior, ev_power_w=standby, grid_power_w=1000 + standby)
        actual = score(run, [idle, *data], 1000)
        assert actual["measured_kwh"] == pytest.approx(1)
        assert actual["quarters"][0]["home_net_kwh"] == pytest.approx(0.25 + standby * 3 / 60000)
    # Seven minutes between readings is still valid. One extra second is not.
    boundary = at(-4)
    assert score(run, [dict(prior, ts=boundary.isoformat()), *data], 1000) == scored
    too_old = boundary - timedelta(seconds=1)
    for bad in (dict(prior, ev_power_w=151), dict(prior, ts=too_old.isoformat())):
        assert score(run, [bad, *data], 1000)["reason"] == "gap"
    # If a sample exists exactly at plan start, earlier consumption is irrelevant.
    assert score(run, [prior, *rows()], 1000) == score(run, rows(), 1000)


def test_operator_snapshot_agrees_with_audit_profile_and_installation(tmp_path, monkeypatch):
    from ems.charging_review import audit

    site = "a" * 64
    monkeypatch.setattr("ems.web.routes.car.installation", lambda *_: site)
    monkeypatch.setattr("ems.tibber_trial.installation", lambda *_: site)
    app = _app(tmp_path)
    with TestClient(app) as client:
        assert client.post("/api/settings", json={"ev.tibber_smart_charging": True}).is_success
        end = datetime.now(UTC) - timedelta(hours=1)
        record = dict(
            installation=site, target=80, level_pct=80, start_pct=60,
            measured_eur=3.12, planned_eur=2.80, active_w=7100, charger_kwh=15,
            efficiency_pct=90, start=(end - timedelta(hours=3)).isoformat(),
            departure=end.isoformat(), level_at=(end - timedelta(minutes=5)).isoformat(),
        )
        other = dict(record, departure=(end - timedelta(hours=1)).isoformat(), level_at=None)
        app.state.ev_comparison = ParallelTrial([record, other])
        payload = client.get("/api/car/plan").json()
        result = audit(payload)
        assert result["profile"]["consistent"]
        assert result["profile"]["difference_cents"] == 32
        assert result["profile"]["samples"] == result["profile"]["comparable"] == 1
        assert result["profile"]["evaluation"]["unknown"] == 1
        assert result["profile"]["evaluation"]["excluded"] == {"goal": 1}
        assert payload["parallel"]["sessions"][1]["reason"] == "goal"
        checks = payload["installation_check"]["items"]
        facts = next(c["facts"] for c in checks if c["id"] == "trial")
        assert [f["value"]["en"] for f in facts][:3] == ["1 / 10", "1 / 5", "1"]
