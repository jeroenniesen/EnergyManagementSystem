"""Vacation mode (homeowner review gap 3): validation, load forecast, car advice, dashboard."""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from ems import vacation
from ems.settings import validate_settings
from ems.tests.test_battery_plan_api import _app

AMS = ZoneInfo("Europe/Amsterdam")


def _s(start="2026-12-24", end="2026-12-28", pause=True):
    return {"away.start": start, "away.end": end, "away.pause_car_advice": pause}


def test_window_validation():
    assert vacation.window_error("", "") is None
    assert vacation.window_error("2026-12-24", "") is not None
    assert vacation.window_error("2026-12-28", "2026-12-24") is not None
    assert vacation.window_error("2026-01-01", "2026-03-15") is not None  # > 60 days
    assert vacation.window_error("2026-12-24", "2026-12-24") is None
    clean, errors = validate_settings({"away.start": "24-12-2026", "away.end": "2026-12-28"})
    assert "away.start" in errors
    clean, errors = validate_settings({"away.start": "2026-12-28", "away.end": "2026-12-24"})
    assert "away.end" in errors and "away.start" not in clean
    clean, errors = validate_settings({"away.start": "2026-12-24", "away.end": "2026-12-28"})
    assert errors == {} and clean["away.end"] == "2026-12-28"
    assert validate_settings({"away.start": "", "away.end": ""}) == (
        {"away.start": "", "away.end": ""}, {})


def test_away_days_are_local_and_inclusive():
    s = _s()
    # 23 Dec 23:30 UTC is already 24 Dec in Amsterdam.
    assert vacation.is_away(s, datetime(2026, 12, 23, 23, 30, tzinfo=UTC), AMS)
    assert vacation.is_away(s, datetime(2026, 12, 28, 22, 59, tzinfo=UTC), AMS)
    assert not vacation.is_away(s, datetime(2026, 12, 28, 23, 0, tzinfo=UTC), AMS)
    assert not vacation.is_away({}, datetime(2026, 12, 25, tzinfo=UTC), AMS)


def test_load_forecast_drops_to_base_load_only_while_away():
    profile = SimpleNamespace(by_hour={3: 180.0, 19: 900.0, 12: 400.0})
    home = datetime(2026, 12, 23, 18, 0, tzinfo=UTC)
    away = datetime(2026, 12, 25, 18, 0, tzinfo=UTC)
    low = datetime(2026, 12, 25, 3, 0, tzinfo=UTC)
    out = vacation.apply(_s(), AMS, {home: 900.0, away: 900.0, low: 120.0}, profile)
    assert out == {home: 900.0, away: 180.0, low: 120.0}  # never raised
    assert vacation.apply({}, AMS, {home: 900.0}, profile) == {home: 900.0}
    assert vacation.base_load_w(None) == vacation.DEFAULT_BASE_W


def test_status_shows_up_two_weeks_ahead_and_ends_after_the_last_day():
    s = _s()
    assert vacation.status(s, datetime(2026, 12, 1, tzinfo=UTC), AMS) is None
    st = vacation.status(s, datetime(2026, 12, 13, 12, tzinfo=UTC), AMS)
    assert st == {"start": "2026-12-24", "end": "2026-12-28", "active": False,
                  "days_until": 11, "pause_car_advice": True}
    assert vacation.status(s, datetime(2026, 12, 26, tzinfo=UTC), AMS)["active"] is True
    assert vacation.status(s, datetime(2026, 12, 29, tzinfo=UTC), AMS) is None
    assert list(vacation.days(s))[0] == date(2026, 12, 24)


def test_api_car_advice_pauses_and_dashboard_shows_it(tmp_path):
    today = datetime.now(AMS).date()
    with TestClient(_app(tmp_path)) as c:
        c.post("/api/settings", json={"ev.advice_enabled": True})
        r = c.post("/api/settings", json={"away.start": today.isoformat(),
                                          "away.end": (today + timedelta(days=3)).isoformat()})
        assert r.status_code == 200, r.text
        plan = c.get("/api/car/plan").json()
        assert plan["paused_for_away"] is True and plan["plan"] is None
        away = c.get("/api/dashboard").json()["away"]
        assert away["active"] is True and away["pause_car_advice"] is True
        c.post("/api/settings", json={"away.pause_car_advice": False})
        assert "paused_for_away" not in c.get("/api/car/plan").json()
        c.post("/api/settings", json={"away.start": "", "away.end": ""})
        assert c.get("/api/dashboard").json().get("away") is None


def test_api_refuses_a_single_date_that_breaks_the_stored_pair(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        assert c.post("/api/settings", json={"away.start": "2027-02-01",
                                             "away.end": "2027-02-05"}).status_code == 200
        r = c.post("/api/settings", json={"away.end": "2027-01-20"})
        assert r.status_code == 422 and "away.end" in r.json()["errors"]
        assert c.post("/api/settings", json={"away.start": "2026-10-01"}).status_code == 422
        assert c.post("/api/settings", json={"away.end": "2027-02-07"}).status_code == 200
        assert c.get("/api/settings").json()["values"]["away.end"] == "2027-02-07"


def test_season_choice_and_ev_day_ignore_or_respect_the_vacation(monkeypatch):
    from ems.control.service import _car_away

    now = datetime(2026, 12, 25, 12, tzinfo=UTC)
    assert _car_away(_s(), now, AMS) is True
    assert _car_away(_s(pause=False), now, AMS) is False
    assert _car_away({}, now, AMS) is False
