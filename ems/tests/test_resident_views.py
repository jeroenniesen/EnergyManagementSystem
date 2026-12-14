import json
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from ems.activity import describe, upcoming
from ems.application.services.report import savings_outlook
from ems.departure import after_departure, local_departure
from ems.tests.test_car_plan_api import AMS, _all_days_enabled, _app
from ems.web.authz import Tier, required_tier

PATH = "/api/car/departure"


def configure(c):
    schedule = _all_days_enabled()
    assert c.post("/api/settings", json={
        "ev.advice_enabled": True, "ev.schedule": json.dumps(schedule),
    }).is_success
    assert c.post("/api/car/soc", json={"pct": 50}).is_success
    return c.get("/api/car/plan").json()["departures"][-1]


def test_preview_is_read_only_confirm_once_and_restore(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        option = configure(c)
        request = {"day": option["day"], "ready_by": "09:15", "revision": 0}
        preview = c.post(PATH, json=request).json()
        assert preview["goal"]["ready_by"].startswith(option["day"] + "T09:15")
        assert "expected_pct" in preview["goal"]
        assert c.get("/api/car/plan").json()["departures"] == [option]
        request["confirm"] = preview["preview"]
        assert c.post(PATH, json={**request, "ready_by": "04:15"}).status_code == 409
        assert c.post(PATH, json=request).is_success
        assert c.post(PATH, json=request).status_code == 409
        data = c.get("/api/car/plan").json()
        assert data["schedule"] == _all_days_enabled()
        assert data["departures"][0]["override"] == "09:15"
        log = c.get("/api/audit?timeline=true").json()
        assert any(e["category"] == "car_departure" and e["state"] == "manual"
                   for e in log["entries"])
        assert log["time_zone"] == str(AMS)
        reset = {"day": option["day"], "ready_by": None, "revision": 1}
        preview = c.post(PATH, json=reset).json()
        assert "T07:30" in preview["goal"]["ready_by"]
        assert c.post(PATH, json={**reset, "confirm": preview["preview"]}).is_success
        assert c.get("/api/car/plan").json()["departures"][0]["override"] is None


def test_reject_invalid_or_unauthorized_departure(tmp_path):
    assert required_tier(PATH, "POST") == Tier.OPERATE
    with TestClient(_app(tmp_path)) as c:
        day = configure(c)["day"]
        for invalid in ("24:01", "7:00", "09:68", False, {}):
            assert c.post(PATH, json={"day": day, "ready_by": invalid,
                                      "revision": 0}).status_code == 422
        assert c.post(PATH, json={"day": "1990-01-01", "ready_by": "06:00",
                                  "revision": 0}).status_code == 422


def test_exception_expires_without_repeating_the_regular_time():
    today = datetime(2026, 12, 14, 5, tzinfo=UTC)
    goals = after_departure(_all_days_enabled(), today, AMS)
    assert goals[0]["ready_by"].day == 15
    assert goals[-1]["ready_by"].day == 21
    assert goals[-1]["ready_by"].strftime("%H:%M") == "07:30"
    for day in [date(2026, 3, 29), date(2026, 10, 25)]:
        with pytest.raises(ValueError):
            local_departure(day, "02:30", AMS)


def test_outlook_only_uses_complete_days_in_current_period():
    start = datetime(2026, 12, 1, tzinfo=AMS)
    end = datetime(2027, 1, 1, tzinfo=AMS)
    days = [dict(day=f"2026-12-0{i}", has_data=True, saved_eur=i,
                 sample_coverage=1, price_coverage=1) for i in range(1, 8)]
    days[3]["provisional"] = True
    days[4]["sample_coverage"] = 0.1
    days[5]["price_coverage"] = 0.3
    days.append(dict(has_data=True, saved_eur=99, sample_coverage=1, price_coverage=1))
    days.append(dict(days[0], day="2027-01-01"))
    now = start + timedelta(days=6)
    result = savings_outlook(days, start, end, now, "month")
    assert result == {"days_used": 3, "days_total": 31, "projection_eur": 62}
    past = savings_outlook(days, start, end, end + timedelta(days=1), "month")
    assert past["projection_eur"] is None
    assert past["days_used"] == 4
    assert savings_outlook(days, start, end, now, "year")["projection_eur"] is None


def test_plans_never_become_completed_events():
    now = datetime(2026, 12, 14, tzinfo=UTC)
    block = {"start": "2026-12-14T01:00Z", "end": "2026-12-14T02:00Z", "action": "grid_charge"}
    battery = {"graph": {"planned_actions": [block]}}
    assert upcoming(battery, {}, now) == [block]
    assert upcoming({**battery, "status": "data_stale"}, {}, now) == []
    entry = {"category": "battery_decision", "detail": {"outcome": "deferred"}}
    assert describe(entry)["state"] == "not_applied"
    assert describe({**entry, "detail": {}})["state"] == "recorded"
    entry["detail"] = {"outcome": "failed_unrecovered"}
    assert describe(entry)["state"] == "attention"
    entry["detail"] = {"outcome": "applied", "decided_only": True}
    assert describe(entry)["state"] == "not_applied"


def test_reader_cannot_change_or_preview_departures(tmp_path):
    from ems.tests.test_car_plan_api import _skip_today_auth_app

    app, name, password = _skip_today_auth_app(tmp_path, "readonly", "reader")
    with TestClient(app) as c:
        login = c.post("/api/auth/login", json={"username": name, "password": password})
        headers = {"Authorization": f"Bearer {login.json()['token']}"}
        assert c.post(PATH, json={}, headers=headers).status_code == 403
        assert c.get("/api/audit?timeline=true&category=auth", headers=headers).status_code == 403


def test_departure_conflicting_confirmations_and_persistence(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        option = configure(c)
        first = {"day": option["day"], "ready_by": "09:15", "revision": 0}
        second = {**first, "ready_by": "09:45"}
        for request in [first, second]:
            request["confirm"] = c.post(PATH, json=request).json()["preview"]
        assert c.post(PATH, json=second).is_success
        assert c.post(PATH, json=first).status_code == 409
    with TestClient(_app(tmp_path)) as c:
        assert c.get("/api/car/plan").json()["departures"][-1]["override"] == "09:45"


def test_departure_cost_and_energy_use_unrounded_allocations():
    from ems.ev_planner import plan_car_charging

    now = datetime(2026, 12, 14, tzinfo=UTC)
    slots = [(now + timedelta(minutes=15 * i), 0.235) for i in range(24)]
    deadline = {"ready_by": now + timedelta(hours=6), "min_pct": 80, "day": "mon"}
    plan = plan_car_charging(now, [deadline], slots, {}, soc_pct=50,
                             battery_net_kwh=60, charge_efficiency=0.93, power_kw=7.4)
    goal = plan["deadlines"][0]
    assert goal["expected_pct"] == 80
    assert goal["cost_eur"] == plan["total_est_cost_eur"]
    missing = plan_car_charging(now, [deadline], [], {}, soc_pct=50,
                                battery_net_kwh=60, charge_efficiency=0.93, power_kw=7.4)
    assert missing["deadlines"][0]["cost_eur"] is None


def test_web_and_native_departures_share_the_same_revision(tmp_path):
    native = "/api/car/next-trip"
    with TestClient(_app(tmp_path)) as c:
        option = configure(c)
        day = option["day"]
        web = {"day": day, "ready_by": "09:15", "revision": 0}
        web["confirm"] = c.post(PATH, json=web).json()["preview"]
        when = local_departure(date.fromisoformat(day), "08:00", AMS)
        trip = {"ready_by": when.isoformat(), "min_pct": 45, "revision": 0}
        assert c.put(native, json=trip).is_success
        assert c.post(PATH, json=web).status_code == 409
        web["revision"] = 1
        del web["confirm"]
        proposal = c.post(PATH, json=web).json()
        assert proposal["goal"]["min_pct"] == 45
        assert c.post(PATH, json={**web, "confirm": proposal["preview"]}).is_success
        plan = c.get("/api/car/plan").json()
        assert plan["trip_revision"] == 2
        assert datetime.fromisoformat(plan["next_trip"]["ready_by"]).astimezone(AMS).hour == 9
        assert c.delete(native, params={"revision": 1}).status_code == 409
        assert c.put(native, json=trip).status_code == 409
        assert c.delete(native, params={"revision": 2}).is_success
        assert c.get("/api/car/plan").json()["departures"][-1]["override"] is None
