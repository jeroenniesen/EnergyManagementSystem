from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from ems.control.override_must_charge import AUDIT_END
from ems.tests.test_energy_story_api import _app
from ems.web.battery_day import build_day

AMS = ZoneInfo("Europe/Amsterdam")
BASE = datetime(2026, 12, 16, tzinfo=AMS).astimezone(UTC)


def _day(local=BASE, **updates):
    args = dict(
        start=local,
        end=(local.astimezone(AMS) + timedelta(days=1)).astimezone(UTC),
        zone=AMS,
        now=local + timedelta(hours=12),
        language="nl",
        actual=[],
        audits=[],
        history=[],
        prices=[],
        plan=None,
        forecasts=[],
    )
    return build_day(**(args | updates))


def test_calendar_days_include_clock_changes_and_missing_quarters():
    for month, day, length in [(3, 29, 92), (10, 25, 100), (12, 16, 96)]:
        result = _day(datetime(2026, month, day, tzinfo=AMS).astimezone(UTC))
        assert len(result["points"]) == length
        assert len({p["time"] for p in result["points"]}) == length
        assert all(p["soc"] is None for p in result["points"])


def test_pattern_requires_comparable_days_without_missing_or_ev_samples():
    rows = [
        dict(slot_start=(BASE - timedelta(days=days) + timedelta(minutes=m)).isoformat(),
             mean_non_ev_load_w=800 if m >= 1020 else 400, coverage=1, flags=[])
        for days in (1, 7, 14) for m in (*range(720, 900, 15), *range(1020, 1200, 15))
    ]
    assert _day(observations=rows)["pattern"] == {
        "days": 2, "higher": 2, "midday_kwh": 1.2, "evening_kwh": 2.4,
    }
    rows[-1]["coverage"] = 0.1
    assert _day(observations=rows)["pattern"] is None


def test_shift_compares_only_contiguous_future_hours_including_negative_prices():
    from types import SimpleNamespace

    slots = [SimpleNamespace(start=BASE + timedelta(hours=12, minutes=15 * n),
                             eur_per_kwh=0.25 if n < 5 else -0.10) for n in range(9)]
    data = _day(now=BASE + timedelta(hours=12, seconds=1), prices=slots)
    assert data["shift"] == {
        "first": "12:15", "later": "13:15", "first_rate": 0.25, "later_rate": -0.10,
    }
    assert _day(prices=slots[:6] + slots[7:])["shift"] is None


def test_late_expiry_and_unrecorded_cause_never_fabricate_an_outcome():
    due = (BASE + timedelta(hours=4, minutes=30)).isoformat()
    end = dict(
        ts=due,
        category=AUDIT_END,
        detail=dict(
            cause="deadline",
            target_soc=50,
            deadline=due,
            soc_pct=44,
            warning="Prijsplafond: under cap",
        ),
    )
    event = _day(audits=[end])["events"][0]
    assert event["title"] == "Doel gemist"
    assert event["measured"] == 44 and "prijsgrens" in event["detail"]
    assert (
        _day(audits=[end | {"ts": (BASE + timedelta(hours=8)).isoformat()}])["events"][0]["title"]
        == "Uitkomst onbekend"
    )
    end["detail"]["warning"] = "internal secret diagnostic"
    assert "secret" not in str(_day(audits=[end]))
    end["detail"]["soc_pct"] = 50
    assert _day(audits=[end], language="en")["events"][0]["title"] == "Target reached"


def test_revisions_require_common_future_quarters_and_same_deadline():
    def stamp(h):
        return (BASE + timedelta(hours=h)).isoformat()

    history = [
        dict(ts=stamp(h), deadline=stamp(due), target_soc=target)
        for h, due, target in [(1, 15, 55), (2, 15, 83), (3, 17, 74)]
    ]
    rows = [
        dict(issued_at=stamp(h), target_start=stamp(13 + i / 4), expected_w=w)
        for h, w in [(5, 2000), (10, 1000)]
        for i in range(4)
    ]
    result = _day(forecasts=rows, history=history)
    assert [e["time"] for e in result["events"]] == ["02:00", "10:00"]
    assert "55%" in result["events"][0]["why"]
    assert "Minder zon" in result["events"][1]["title"]
    assert not _day(forecasts=rows[:-1])["events"]


def test_estimated_crossing_deadline_and_watch_only():
    def stamp(minutes):
        return (BASE + timedelta(minutes=minutes)).isoformat()

    goal = dict(
        deadline=stamp(840),
        ready_at=stamp(815),
        charge_start=stamp(750),
        state="planned",
        target_soc_pct=50,
        points=[dict(ts=stamp(815), soc_pct=50)],
    )
    plan = dict(
        status="on_track",
        current_action="hold",
        current_soc_pct=35,
        graph=dict(charge_goal=goal, forecast_soc=[dict(ts=stamp(720), soc_pct=36)]),
    )
    day = _day(plan=plan)
    assert [e["minute"] for e in day["events"]] == [750, 815, 840]
    assert next(p for p in day["points"] if p["minute"] == 735)["soc"] == 36
    for options in [dict(manual=True), dict(plan=plan | {"status": "data_stale"})]:
        result = _day(**({"plan": plan} | options))
        assert not any(e["kind"] == "planned" for e in result["events"])
        assert not any(p["kind"] == "planned" for p in result["points"])


def test_api_on_demand_only(tmp_path):
    with TestClient(_app(tmp_path, with_recorder=True)) as client:
        for day in ("today", "yesterday"):
            res = client.get("/api/battery-day", params={"day": day, "language": "en"})
            assert res.status_code == 200
            data = res.json()
            if day == "yesterday":
                assert "household" not in data
            assert data["duration"] in (1380, 1440, 1500)
            assert (data["now"] is None) == (day == "yesterday")
            assert len(data["points"]) >= 92
        assert client.get("/api/battery-day?day=tomorrow").status_code == 422


def test_device_confirmation_is_not_a_measurement_and_late_results_keep_their_day():
    at = BASE + timedelta(hours=12)
    logs = [
        dict(
            ts=at.isoformat(),
            category="battery_decision",
            detail={"outcome": "unconfirmed", "reason": "internal device message"},
        )
    ]
    res = _day(audits=logs)
    assert res["events"][0]["kind"] == "decision"
    assert "niet bevestigd" in res["events"][0]["title"]
    assert res["events"][0]["measured"] is None
    assert "internal device" not in str(res)
    end = BASE + timedelta(days=1)
    logs = [
        dict(
            ts=(end + timedelta(seconds=5)).isoformat(),
            category=AUDIT_END,
            detail=dict(
                cause="deadline",
                target_soc=50,
                soc_pct=44,
                deadline=(end - timedelta(minutes=1)).isoformat(),
            ),
        )
    ]
    yesterday = _day(now=end + timedelta(hours=1), audits=logs)
    assert yesterday["events"][0]["time"] == "23:59"
    assert yesterday["points"][-1]["soc"] == 44
    assert not _day(local=end, audits=logs)["events"]


def test_audit_category_filter_before_limit(tmp_path):
    import asyncio

    from ems.storage.audit import AuditStore

    async def verify():
        audit = AuditStore(str(tmp_path / "audit.sqlite"))
        await audit.init()
        try:
            for category in ["auth", "battery_decision", AUDIT_END]:
                await audit.append(BASE.isoformat(), category, "test", {})
            args = (BASE.isoformat(), (BASE + timedelta(days=1)).isoformat())
            assert len(await audit.between(*args)) == 3
            entries = await audit.between(*args, limit=1, categories=(AUDIT_END,))
            assert [e["category"] for e in entries] == [AUDIT_END]
        finally:
            await audit.close()

    asyncio.run(verify())


def test_changed_goal_eta_is_visible_in_the_day_after_replacing_a_goal():
    def at(hour):
        return (BASE + timedelta(hours=hour)).isoformat()

    day = _day(audits=[dict(
        ts=at(8), category="charge_goal_change", detail=dict(
            target_soc=50, deadline=at(12), soc_pct=22, state="adjusted", reason="slow",
            previous_eta=at(9), ready_at=at(11),
        ),
    )])
    event = next(e for e in day["events"] if e["title"] == "Laadplan aangepast")
    assert "11:00" in event["why"] and "09:00" in event["detail"]
    assert event["measured"] == 22
