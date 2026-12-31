"""Production bridge to the read-only trial, using the existing departure inputs."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from ems.car_advice import advice
from ems.ev_limits import ChargingLimits
from ems.household_trial import HouseholdTrial, forecast
from ems.web.household import present

NOW = datetime(2026, 12, 18, 12, tzinfo=UTC)
SITE = ZoneInfo("Europe/Amsterdam")
STEP = timedelta(minutes=15)
PLUG = dict(state="connected", age_s=5, capacity_w=4000)


def fixture(*, now=NOW, power=0, charger=PLUG, provisional=False, need=55):
    starts = [now + i * STEP for i in range(8)]
    solar = {s: 5000 if s == starts[1] else 0 for s in starts}
    fp = dict(
        current_soc=40,
        plan_target_soc=45,
        deadline=starts[5],
        projected=[
            SimpleNamespace(
                start=s, load_w=1000, battery_w=power if i == 1 else 0, soc_pct=40, solar_w=solar[s]
            )
            for i, s in enumerate(starts)
        ],
        price_by=dict.fromkeys(starts, 0.3),
    )
    opts = {}
    adv = advice(
        now=now,
        deadline=dict(ready_by=starts[-1] + STEP, min_pct=need),
        settings={
            "ev.battery_kwh": 20,
            "ev.charge_efficiency": 1,
            "control.grid_fuse": "custom",
            "control.grid_limit_w": 5000,
            "meters.car_ip": "test",
        },
        prices=list(fp["price_by"].items()),
        solar=solar,
        projection=fp,
        load_by=lambda ts: dict.fromkeys(ts, 1000),
        limits=ChargingLimits(4, 1, 1.38),
        reading=charger,
        provisional=provisional,
        soc={"soc_pct": 50},
        trial_inputs=opts,
    )
    return fp, dict(enabled=True, journey=adv), opts, charger


def test_three_plans_share_a_goal_and_use_the_opportunity_cost():
    args = fixture()
    result = forecast(NOW, SITE, *args)
    assert result == forecast(NOW, SITE, *args)
    smart, solar, immediate = result["plans"]
    assert smart["events"][1]["action"] == "car_solar"
    assert smart["cost"] == solar["cost"] < immediate["cost"]
    assert smart["low_cost"] > smart["cost"]
    assert immediate["events"][0]["car_w"] == 4000
    assert smart["events"][1]["car_end"] == 55
    assert smart["events"][1]["battery_w"] == 0
    assert result["target"] == 55 and result["home_target"] == 45
    assert present(result, "nl")["plans"][0]["events"][1]["title"] == "Auto op zon"
    assert present(result, "en")["plans"][0]["events"][1]["title"] == "Car on solar"
    json.dumps(result, allow_nan=False)


def test_discharging_is_reserved_and_does_not_change_live_car_advice():
    fp, car, inputs, charger = fixture(power=800)
    before = json.dumps(car)
    # Force home supply in the first interval with no sun.
    fp["projected"][0].battery_w = 800
    out = forecast(NOW, SITE, fp, car, inputs, charger)
    assert all(not p["events"][0]["car_w"] for p in out["plans"])
    assert all(not q.get("blocked") for q in inputs["quarters"])
    assert json.dumps(car) == before


@pytest.mark.parametrize(
    "reason", ["paused_for_away", "needs_anchor", "needs_schedule", "disabled", "stale"]
)
def test_home_stays_independent(reason):
    fp, car, inputs, charger = fixture()
    if reason == "disabled":
        car = {"enabled": False}
    elif reason == "stale":
        charger = {"state": "connected", "age_s": 90}
    else:
        car[reason] = True
    out = forecast(NOW, SITE, fp, car, inputs, charger)
    assert out["target"] is None
    assert [p["mode"] for p in out["plans"]] == ["home"]
    assert all(e["car_pct"] is None for e in out["plans"][0]["events"])


def test_unknown_cost_or_absent_cable_no_false_assurance():
    out = forecast(NOW, SITE, *fixture(provisional=True, charger=dict(state="unplugged", age_s=5)))
    assert out["notice"] == "plug" and out["provisional"]
    assert all(p["cost"] is None and p["low_cost"] is None for p in out["plans"])
    assert "Sluit" in present(out, "nl")["plans"][0]["message"]
    missing = out | {"notice": "soc"}
    assert "Tibber" in present(missing, "nl", tibber_status="older")["plans"][0]["message"]
    assert "Check" in present(missing, "en", tibber_status="unlinked")["plans"][0]["message"]
    assert "Werk" in present(missing, "nl")["plans"][0]["message"]
    limited = forecast(NOW, SITE, *fixture(charger=PLUG | {"capacity_w": 1000}))
    assert limited["notice"] == "limited"
    assert limited["plans"][0]["status"] == "shortfall"
    assert limited["plans"][0]["cost"] is None


def test_site_days_and_partial_charge_boundaries_are_not_lost():
    now = datetime(2026, 10, 24, 21, 45, tzinfo=UTC)
    out = forecast(now, SITE, *fixture(now=now, need=51))
    first, second, third = out["plans"][0]["events"][:3]
    assert first["date"] == "2026-10-24"
    assert second["date"] == "2026-10-25"
    assert second["car_end"] == 51 and second["until"] == third["at"]
    assert datetime.fromisoformat(second["until"]) - datetime.fromisoformat(
        second["at"]
    ) == timedelta(minutes=3)


def test_background_failure_never_publishes_last_advice(monkeypatch):
    fp, car, inputs, charger = fixture()
    ctx = SimpleNamespace(settings_cache={}, site_tz=SITE, charger_snapshot=lambda *_: charger)
    trial = HouseholdTrial()

    async def read(ctx, now, *, trial_inputs):
        assert trial_inputs["projection"] is fp
        trial_inputs["charger"] = charger
        trial_inputs.update(inputs)
        return car

    async def broken(*args, **kwargs):
        raise ValueError("unavailable")

    monkeypatch.setattr("ems.web.routes.car.gather_car_plan", read)
    assert asyncio.run(trial.refresh(ctx, NOW, fp)) == trial.latest is not None
    monkeypatch.setattr("ems.web.routes.car.gather_car_plan", broken)
    assert asyncio.run(trial.refresh(ctx, NOW, fp)) is trial.latest is None


@pytest.mark.parametrize("sell", [0.12, -0.07, None])
def test_trial_prices_spare_solar_without_changing_live_grid_cost(sell):
    fp, car, inputs, charger = fixture()
    inputs["quarters"][1]["sell"] = sell
    plan = forecast(NOW, SITE, fp, car, inputs, charger)["plans"][1]
    assert plan["solar_kwh"] == 1
    assert plan["cost"] == sell
    assert car["journey"]["recommended"]["cost_eur"] == 0


def test_p10_shortfall_and_uncovered_quarters_cannot_promise_departure():
    fp, car, inputs, charger = fixture(need=90)
    inputs["quarters"][1]["p10_w"] = 100
    plan = forecast(NOW, SITE, fp, car, inputs, charger)["plans"][0]
    assert plan["finish"] and plan["low_risk"] and plan["low_cost"] is None
    fp["projected"] = fp["projected"][:1]
    car["journey"]["home_complete"] = False
    trial = present(forecast(NOW, SITE, fp, car, inputs, charger), "nl")
    for opt in trial["plans"]:
        assert opt["status"] == "incomplete"
        assert not opt["finish"] and not opt["low_risk"]
        assert all(not e["car_w"] for e in opt["events"] if e["battery_w"] is None)


def test_weaker_sun_does_not_block_an_existing_grid_interval():
    fp, car, inputs, charger = fixture(need=90)
    inputs["quarters"][0].update(solar_w=400, p10_w=100)
    fp["projected"][0].solar_w = 400
    plan = forecast(NOW, SITE, fp, car, inputs, charger)["plans"][0]
    assert plan["finish"] and not plan["low_risk"]


def test_timeout_does_not_spawn_duplicate_calculations(monkeypatch):
    fp, car, inputs, charger = fixture()
    ctx = SimpleNamespace(settings_cache={}, site_tz=SITE)
    calls = []

    async def read(ctx, now, *, trial_inputs):
        trial_inputs.update(inputs, charger=charger)
        return car

    async def run():
        trial = HouseholdTrial()
        started, release = asyncio.Event(), asyncio.Event()

        async def hold(func, *args):
            calls.append(func)
            started.set()
            await release.wait()
            return func(*args)

        monkeypatch.setattr("ems.web.routes.car.gather_car_plan", read)
        monkeypatch.setattr(asyncio, "to_thread", hold)
        task = asyncio.create_task(trial.refresh(ctx, NOW, fp))
        await asyncio.wait_for(started.wait(), 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert await trial.refresh(ctx, NOW, fp) is None
        assert calls == [forecast]
        release.set()
        await trial._running
        assert trial.latest is None
        assert await trial.refresh(ctx, NOW, fp)

    asyncio.run(run())


def test_change_only_compares_same_trip_and_does_not_repeat_forever():
    trial = HouseholdTrial()

    def update(minutes, delay, target=55):
        result = forecast(NOW, SITE, *fixture(need=target))
        result["as_of"] = (NOW + timedelta(minutes=minutes)).isoformat()
        plan = result["plans"][0]
        plan["finish"] = (NOW + timedelta(minutes=delay)).isoformat()
        trial.remember(result)
        return plan

    old = update(0, 60)
    assert update(5, 75)["previous_finish"] == old["finish"]
    for t in range(10, 35, 5):
        assert update(t, 75)["previous_finish"] == old["finish"]
    assert "previous_finish" not in update(35, 75)
    assert "previous_finish" not in update(40, 100, target=60)


def test_repeated_hour_labels_and_interval_averages():
    now = datetime(2026, 10, 25, 0, tzinfo=UTC)
    fp, *_ = fixture(now=now)
    for i, p in enumerate(fp["projected"]):
        p.solar_w = 0
        p.load_w = 500 if i % 2 else 1000
    trial = forecast(now, SITE, fp, {"enabled": False}, {}, None)
    first, second = present(trial, "nl")["plans"][0]["events"]
    assert first["time"] == "02:00 CEST" and second["time"] == "02:00 CET"
    assert first["house_w"] == second["house_w"] == 750


def test_day_api_keeps_trial_out_of_history_stale_data_and_manual_override(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from ems.freshness import FreshnessTracker
    from ems.sense import SIGNALS
    from ems.storage.settings import SettingsStore
    from ems.tests import test_battery_plan_api as hosts
    from ems.tests.test_car_plan_api import _all_days_enabled
    from ems.web.api import create_app

    stale = FreshnessTracker()
    stale.register(*SIGNALS)
    with TestClient(hosts._app(tmp_path, freshness=stale)) as client:
        assert "household" not in client.get("/api/battery-day").json()

    store = SettingsStore(str(tmp_path / "ems.sqlite"), table="runtime_state")
    monkeypatch.setattr(
        hosts, "create_app", lambda *a, **kw: create_app(*a, override_store=store, **kw)
    )
    with TestClient(hosts._app(tmp_path)) as client:
        day = client.get("/api/battery-day?language=en").json()
        assert day["household"]["plans"][0]["mode"] == "home"
        assert client.post(
            "/api/settings",
            json={
                "ev.advice_enabled": True,
                "ev.schedule": json.dumps(_all_days_enabled(min_pct=80)),
            },
        ).is_success
        assert client.post("/api/car/soc", json={"pct": 60}).is_success
        trial = client.get("/api/battery-day?language=en").json()["household"]
        assert trial["target"] == 80 and trial["notice"] == "unverified"
        assert [p["mode"] for p in trial["plans"]] == ["economic", "solar_first", "immediate"]
        assert all(p["cost"] is None for p in trial["plans"])
        assert "battery" in trial["caution"]
        assert "household" not in client.get("/api/battery-day?day=yesterday").json()
        assert client.post(
            "/api/override", json={"intent": "hold_reserve", "minutes": 60}
        ).is_success
        assert "household" not in client.get("/api/battery-day").json()


def test_charge_breakdown_is_valued_before_merging_and_stays_out_of_uncertain_plans():
    fp, car, inputs, charger = fixture(need=60)
    for i, q in enumerate(inputs["quarters"]):
        q.update(solar_w=1000, buy=0.1 if i == 0 else 0.3, sell=0.05)
        fp["projected"][i].solar_w = 1000
    trial = forecast(NOW, SITE, fp, car, inputs, charger)
    first = present(trial, "nl")["plans"][0]["events"][0]
    assert first["charge"]["grid_kwh"] == 2
    assert first["charge"]["grid_eur"] == pytest.approx(0.4)
    assert first["charge"]["solar_kwh"] == 0
    car["journey"]["battery_may_supply_car"] = True
    trial = forecast(NOW, SITE, fp, car, inputs, charger)
    assert all("charge" not in e for plan in trial["plans"] for e in plan["events"])


def test_foregone_export_value_uses_only_remaining_solar():
    args = fixture()
    result = forecast(NOW, SITE, *args)
    smart = result["plans"][0]
    solar = smart["events"][1]["charge"]
    assert solar["solar_kwh"] == 1
    assert solar["grid_kwh"] == solar["grid_eur"] == 0
    assert solar["export_eur"] == args[2]["quarters"][1]["sell"]
    assert round(solar["export_eur"], 3) == smart["cost"]
