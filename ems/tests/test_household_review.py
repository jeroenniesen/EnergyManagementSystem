"""Only genuine forecasts can appear in the household review."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from ems.domain import BatteryIntent
from ems.household_review import archive, replay, review, trip_snapshot, yesterday
from ems.storage.history import HistoryStore
from ems.tests.test_battery_plan_api import _app
from ems.web.day_review import present_review

ZONE = ZoneInfo("Europe/Amsterdam")
START = datetime(2026, 12, 16, 0, tzinfo=ZONE).astimezone(UTC)
STEP = timedelta(minutes=15)
END = START + timedelta(days=1)


def slots(count=96):
    return [START + i * STEP for i in range(count)]


def observation(t):
    return dict(
        slot_start=t.isoformat(),
        mean_solar_w=150,
        mean_non_ev_load_w=400,
        samples=3,
        coverage=1,
        flags=[],
    )


def forecast(t):
    return dict(
        target_start=t.isoformat(),
        issued_at=(t - STEP).isoformat(),
        load_w=600,
        personal_w=420,
        solar_w=250,
        battery_w=-400 if t == START else 0,
        intent="hold",
    )


def pair():
    a, b, c = slots(3)
    evidence = dict(
        existing={
            "status": "planned",
            "windows": [dict(start=a.isoformat(), end=b.isoformat(), power_w=4000)],
        },
        inputs=dict(
            deadline=c,
            grid_limit_w=6000,
            quarters=[dict(start=t, battery_w=0, buy=0.3, sell=0.1) for t in (a, b)],
        ),
    )
    trial = dict(
        provisional=False,
        notice=None,
        plans=[
            dict(
                mode="economic",
                status="planned",
                events=[dict(at=b.isoformat(), until=c.isoformat(), car_w=4000)],
            )
        ],
    )
    return trial, evidence


def test_storage_first_write_and_retention(tmp_path):
    async def run():
        db = str(tmp_path / "local.sqlite")
        store = HistoryStore(db)
        await store.init()
        trial, evidence = pair()
        p = SimpleNamespace(
            start=START,
            load_w=600,
            solar_w=250,
            battery_w=0,
            intent=BatteryIntent.ALLOW_SELF_CONSUMPTION,
        )
        for t, watts in ((START - STEP, 600), (START - STEP / 2, 777)):
            p.load_w = watts
            await archive(store, ZONE, {"projected": [p]}, trial, evidence, t, {START})
        # A fresh process and a late, revised forecast cannot change the comparison.
        store = HistoryStore(db)
        await store.init()
        await archive(store, ZONE, {"projected": [p]}, trial, evidence, START, {START})
        lower, upper = START.isoformat(), END.isoformat()
        plans, trips = await store.household_between(lower, upper)
        assert len(plans) == len(trips) == 1
        assert plans[0]["load_w"] == 600 and plans[0]["personal_w"] is None
        assert trips[0]["issued_at"] == (START - STEP).isoformat()
        assert replay(trips[0], {START: (400, 0), START + STEP: (400, 4400)}) == dict(
            difference_eur=0.2, extra_solar_kwh=1, charge_kwh=1
        )
        assert replay(trips[0], {START: (400, 0)}) is None
        assert replay(trips[0], {START: (3500, 0), START + STEP: (400, 4400)}) is None
        await store.purge_observations_older_than(upper)
        assert await store.household_between(lower, upper) == ([], [])

    asyncio.run(run())


def test_real_advice_and_trial_compare_the_same_charge_even_if_ui_order_changes():
    from ems.household_trial import forecast as plan_trial
    from ems.tests.test_household_trial import NOW, SITE, fixture

    args = fixture()
    trial = plan_trial(NOW, SITE, *args)
    trial["plans"].reverse()
    evidence = dict(existing=args[1]["journey"]["recommended"], inputs=args[2])
    trip = trip_snapshot(trial, evidence, NOW)
    trip["trace"] = json.dumps(trip["trace"])
    assert replay(trip, {NOW + STEP: (1000, 5000)}) == dict(
        difference_eur=0, extra_solar_kwh=0, charge_kwh=1
    )


def test_uncomparable_trips_are_never_saved():
    trial, evidence = pair()
    assert trip_snapshot(trial, evidence, START) is None
    for reason in ("plug", "unverified", "soc"):
        assert trip_snapshot(trial | {"notice": reason}, evidence, START - STEP) is None
    assert trip_snapshot(trial | {"provisional": True}, evidence, START - STEP) is None
    evidence["existing"]["windows"][0]["power_w"] = 3500
    assert trip_snapshot(trial, evidence, START - STEP) is None


@pytest.mark.parametrize(
    "missing", ["price", "battery", "soc", "observation", "low_coverage", None]
)
def test_review_does_not_confuse_auto_and_trial(missing):
    def compare(day, meta, raw, rates):
        assert missing is None and len(rates) == 96
        return dict(saved_vs_auto_eur=-0.38)

    actual = [observation(s) for s in slots()]
    if missing == "low_coverage":
        actual[0]["coverage"] = 0.3
    if missing == "observation":
        actual.pop()
    prices = [
        SimpleNamespace(start=s, eur_per_kwh=0.35) for s in slots(95 if missing == "price" else 96)
    ]
    raw = [
        dict(
            ts=s.isoformat(),
            battery_power_w=-600 if s == START + STEP else 0,
            grid_power_w=250,
            solar_power_w=150,
            soc_pct=50,
        )
        for s in slots(95 if missing == "battery" else 96)
    ]
    if missing == "soc":
        raw[0]["soc_pct"] = None
    quality = review(
        [forecast(t) for t in slots()], [], actual, raw, prices, START, END, ZONE, compare
    )
    assert quality["trip"] is None
    if missing == "price":
        assert quality["actual_charge"].startswith("00:15")
        assert quality["planned_charge"].startswith("00:00")
    day = present_review(quality, "nl")
    assert "persoonlijke profiel" in day["details"][-1]["title"]
    assert quality["load_mae_w"] == 200 and quality["personal_mae_w"] == 20
    if missing is None:
        assert "duurder" in day["summary"]
        assert quality["actual_charge"].startswith("00:15")
        assert quality["planned_charge"].startswith("00:00")
        assert "more" in present_review(quality, "en")["summary"]
    else:
        assert quality["saved_vs_auto_eur"] is None
        assert "€" not in day["summary"]
    json.dumps(day, allow_nan=False)


@pytest.mark.parametrize("charged", [True, False])
def test_show_missed_or_unexpected_charge_when_day_is_complete(charged):
    readings = [dict(ts=t.isoformat(), battery_power_w=-500 if charged else 0) for t in slots()]
    plans = [forecast(t) | dict(battery_w=0 if charged else -500) for t in slots()]
    report = review(
        plans, [], [observation(t) for t in slots()], readings, [], START, END, ZONE, None
    )
    row = next(r for r in present_review(report, "nl")["details"] if r["kind"] == "battery")
    assert ("laadde vanaf" if charged else "geen kwartier") in row["text"]


def test_upgrade_only_uses_matching_day_ahead_issues(tmp_path, monkeypatch):
    async def run():
        store = HistoryStore(str(tmp_path / "old.sqlite"))
        await store.init()

        async def observations(*args):
            return [observation(t) for t in slots()]

        monkeypatch.setattr(store, "observations_between", observations)
        raw = [dict(ts=t.isoformat(), battery_power_w=-500) for t in slots()]

        async def read():
            return await yesterday(store, START, END, ZONE, raw, [], None)

        def entry(t, kind, issued, quality=None):
            return (
                issued.isoformat(),
                kind,
                t.isoformat(),
                0,
                500,
                900,
                "baseline",
                None,
                quality,
                1,
            )

        await store.ledger_append(
            [entry(t, kind, START - STEP) for t in slots()[1:] for kind in ("load", "solar")]
            + [
                entry(START, "load", START - STEP),
                entry(START, "solar", START - STEP * 2),
                entry(START, "load", START - STEP * 2, "flagged"),
            ]
        )
        assert (await read())["matched"] == 95
        await store.ledger_append([entry(START, "solar", START - STEP)])
        report = await read()
        assert report["matched"] == 96
        assert report["personal_matched"] == 0
        assert report["planned_charge"] is report["actual_charge"] is None
        await store.record_household([forecast(START)], None)
        assert (await read())["matched"] == 1

    asyncio.run(run())


def test_api_is_optional_localized_and_read_only(tmp_path, monkeypatch):
    async def forbidden(*args, **kwargs):
        pytest.fail("A dashboard read may not record trial evidence")

    monkeypatch.setattr(HistoryStore, "record_household", forbidden)
    with TestClient(_app(tmp_path)) as client:
        for language, phrase in [("en", "Your profile"), ("nl", "profiel")]:
            day = client.get(f"/api/battery-day?day=yesterday&language={language}").json()
            assert phrase in day["review"]["details"][-1]["title"]
            assert day["review"]["metrics"]["matched"] == 0
        assert "review" not in client.get("/api/battery-day").json()

        async def broken(*args):
            raise ValueError("unavailable")

        monkeypatch.setattr(HistoryStore, "household_between", broken)
        data = client.get("/api/battery-day?day=yesterday").json()
        assert data["points"] and "review" not in data
