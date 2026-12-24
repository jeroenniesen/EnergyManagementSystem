"""GET /api/car/plan + POST /api/car/soc — the API layer gluing the committed EV modules
(ems/ev_schedule, ems/ev_session, ems/ev_planner, ems/cars) to settings, the SoC anchor, and the
SAME price/forecast access as /api/advisor/ev-charge. Advisory only — never commands anything.
POST /api/car/soc is auth-gated + audited exactly like POST /api/override (its first write)."""
from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from ems.cars import by_id
from ems.domain import RawSample
from ems.ev_schedule import default_schedule
from ems.load_model import reconstruct
from ems.sources.forecast import MockSolarForecastSource
from ems.sources.mock import MockSource
from ems.sources.prices import MockPriceSource
from ems.storage.audit import AuditStore
from ems.storage.history import HistoryStore
from ems.storage.settings import SettingsStore
from ems.web.api import create_app

AMS = ZoneInfo("Europe/Amsterdam")


def _app(tmp_path, *, token=None):
    db = str(tmp_path / "ems.sqlite")
    return create_app(
        MockSource(), dry_run=True, dev_mode="mock", tz=AMS,
        store=HistoryStore(db),
        price_source=MockPriceSource(AMS), solar_forecast=MockSolarForecastSource(AMS),
        settings_store=SettingsStore(db),
        override_store=SettingsStore(db, table="runtime_state"),
        audit_store=AuditStore(db),
        web_auth_token=token,
    )


def _all_days_enabled(min_pct: int = 80, ready_by: str = "07:30") -> dict:
    sched = default_schedule()
    for day in sched:
        sched[day] = {"enabled": True, "min_pct": min_pct, "ready_by": ready_by}
    return sched


# ---- GET /api/car/plan ----

def test_plan_disabled_returns_enabled_false(tmp_path):
    with TestClient(_app(tmp_path)) as c:  # ev.advice_enabled defaults False
        body = c.get("/api/car/plan").json()
    assert body["installation_check"]["target"] == "charger"
    assert body["enabled"] is False
    assert body["time_zone"] == "Europe/Amsterdam"
    assert body["plan"] is None
    assert body["soc"] is None
    assert body["skip_today"]["active"] is False


def test_enabled_without_anchor_needs_anchor(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        c.post("/api/settings", json={"ev.advice_enabled": True})
        body = c.get("/api/car/plan").json()
    assert body["enabled"] is True
    assert body["plan"] is None
    assert body["soc"] is None
    assert body["needs_anchor"] is True
    assert body["time_zone"] == "Europe/Amsterdam"
    assert body["car_meter_configured"] is False


def test_anchor_but_empty_schedule_needs_schedule(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        c.post("/api/settings", json={"ev.advice_enabled": True})
        c.post("/api/car/soc", json={"pct": 55})  # schedule stays default (all disabled)
        body = c.get("/api/car/plan").json()
    assert body["enabled"] is True
    assert body["plan"] is None
    assert body["needs_schedule"] is True
    assert body["soc"]["anchor_pct"] == 55


def test_full_plan_happy_path_and_effective_kw(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        c.post("/api/settings", json={
            "ev.advice_enabled": True,
            "ev.car_id": "tesla-model-y-long-range",  # 75 kWh usable, 11 kW onboard AC
            "ev.charger_kw": 22.0,                     # wallbox is bigger than the car accepts
            "ev.battery_kwh": 57.5,
            "ev.schedule": json.dumps(_all_days_enabled(min_pct=80)),
        })
        c.post("/api/car/soc", json={"pct": 20})
        body = c.get("/api/car/plan").json()

    assert body["enabled"] is True
    # Effective power = min(charger 22 kW, car AC 11 kW) → 11 kW.
    assert body["journey"]["advisory_only"] is True
    assert body["journey"]["recommended"]["target_pct"] == 80
    assert body["journey"]["immediate"]["ready_by"] == body["journey"]["recommended"]["ready_by"]
    assert body["effective_kw"] == 11.0
    assert body["car"]["id"] == "tesla-model-y-long-range"
    assert body["car"]["max_ac_kw"] == by_id("tesla-model-y-long-range").max_ac_kw == 11.0
    assert body["schedule"]["mon"]["enabled"] is True
    assert body["soc"]["soc_pct"] == 20.0
    assert body["car_meter_configured"] is False

    plan = body["plan"]
    assert plan is not None
    for key in ("soc", "deadlines", "slots", "windows", "advice",
                "total_est_cost_eur", "total_planned_kwh"):
        assert key in plan
    assert plan["soc"] == 20.0
    assert plan["deadlines"]  # at least one materialized deadline
    d0 = plan["deadlines"][0]
    for key in ("ready_by", "min_pct", "required_kwh", "planned_kwh",
                "pending_kwh", "shortfall_kwh", "already_met", "feasible"):
        assert key in d0
    assert d0["min_pct"] == 80
    assert d0["required_kwh"] > 0  # 20% → 80% on a 57.5 kWh pack needs energy
    assert isinstance(plan["slots"], list)
    assert isinstance(plan["windows"], list)
    assert isinstance(plan["advice"], str)


def test_car_meter_configured_is_exposed_when_ev_meter_ip_is_set(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        c.post("/api/settings", json={
            "ev.advice_enabled": True,
            "meters.car_ip": "192.0.2.44",
            "ev.schedule": json.dumps(_all_days_enabled()),
        })
        c.post("/api/car/soc", json={"pct": 40})
        body = c.get("/api/car/plan").json()
    assert body["car_meter_configured"] is True


def test_no_car_picked_uses_charger_kw_as_effective(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        c.post("/api/settings", json={
            "ev.advice_enabled": True, "ev.charger_kw": 7.4,  # no ev.car_id set
            "ev.schedule": json.dumps(_all_days_enabled()),
        })
        c.post("/api/car/soc", json={"pct": 40})
        body = c.get("/api/car/plan").json()
    assert body["effective_kw"] == 7.4
    assert body["car"] is None


# ---- POST /api/car/soc ----

def test_post_soc_validation_errors(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        below = c.post("/api/car/soc", json={"pct": -1})
        above = c.post("/api/car/soc", json={"pct": 101})
        missing = c.post("/api/car/soc", json={})
        assert below.status_code == above.status_code == missing.status_code == 422
        assert "pct" in below.json()["errors"]
        assert "pct" in missing.json()["errors"]
        # A rejected payload leaves no anchor behind.
        c.post("/api/settings", json={"ev.advice_enabled": True})
        assert c.get("/api/car/plan").json().get("needs_anchor") is True


def test_post_soc_requires_token_when_configured(tmp_path):
    with TestClient(_app(tmp_path, token="s3cret")) as c:
        # Write gated exactly like POST /api/override.
        assert c.post("/api/car/soc", json={"pct": 50}).status_code == 401
        assert c.post("/api/car/soc", json={"pct": 50},
                      headers={"Authorization": "Bearer wrong"}).status_code == 401
        ok = c.post("/api/car/soc", json={"pct": 50},
                    headers={"Authorization": "Bearer s3cret"})
        assert ok.status_code == 200
        # The plan read stays open (degrade to read-only), like every other /api/* read.
        assert c.get("/api/car/plan").status_code == 200


def test_post_soc_writes_audit_entry_and_persists(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        c.post("/api/settings", json={"ev.advice_enabled": True})
        r = c.post("/api/car/soc", json={"pct": 62})
        assert r.status_code == 200
        assert r.json()["soc"]["anchor_pct"] == 62
        entries = c.get("/api/audit", params={"category": "car_soc_anchor"}).json()["entries"]
        assert len(entries) == 1
        assert "62" in entries[0]["summary"]
        # GET reflects the persisted anchor (no charging since → soc == the anchored value).
        soc = c.get("/api/car/plan").json()["soc"]
    assert soc["anchor_pct"] == 62
    assert soc["soc_pct"] == 62.0


def test_post_soc_without_store_returns_503():
    app = create_app(MockSource(), dry_run=True, dev_mode="mock")  # no history store
    assert TestClient(app).post("/api/car/soc", json={"pct": 50}).status_code == 503


# ---- POST /api/ev/skip-today (#320) ----

def test_skip_today_sets_expected_ev_zero_in_plan(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        c.post("/api/settings", json={
            "strategy.mode": "winter",
            "ev.advice_enabled": True,
            "ev.day_hint": True,
            "ev.charge_kwh": 25.0,
        })
        c.post("/api/car/soc", json={"pct": 50})
        c.post("/api/settings", json={"ev.schedule": json.dumps(_all_days_enabled())})
        svc = c.app.state.control_service
        before = svc.plan_builds
        r = c.post("/api/ev/skip-today", json={"skip": True})
        assert r.status_code == 200
        assert r.json()["skip_today"]["active"] is True
        now = datetime.now(UTC)
        est = svc.expected_ev_exogenous(now)
        assert est.expected_kwh == 0.0
        assert est.source == "skipped_today"
        _, _, plan, _, _ = svc.plan_with_recovery(now)
        assert plan.input_snapshot is not None
        # Snapshot stores a falsy EV estimate as None (see build_input_snapshot).
        assert plan.input_snapshot.expected_ev_kwh is None
        assert svc.plan_builds == before + 1
        entries = c.get("/api/audit", params={"category": "config_change"}).json()["entries"]
        assert any("ev.skip_date" in e.get("detail", {}).get("keys", []) for e in entries)


def _skip_today_auth_app(tmp_path, username: str, role: str):
    from ems.storage.auth import AuthStore
    from ems.tests.test_auth_api import _seed_user

    password = "pw12345678"
    db = str(tmp_path / "ems.sqlite")
    _seed_user(db, username, password, role)
    app = create_app(
        MockSource(), dry_run=True, dev_mode="mock", tz=AMS,
        store=HistoryStore(db),
        price_source=MockPriceSource(AMS), solar_forecast=MockSolarForecastSource(AMS),
        settings_store=SettingsStore(db),
        auth_store=AuthStore(db),
    )
    return app, username, password


def test_skip_today_reader_gets_403(tmp_path):
    app, username, password = _skip_today_auth_app(tmp_path, "rdr", "reader")
    with TestClient(app) as c:
        login = c.post("/api/auth/login", json={"username": username, "password": password})
        h = {"Authorization": f"Bearer {login.json()['token']}"}
        assert "installation_check" not in c.get("/api/car/plan", headers=h).json()
        assert c.post("/api/ev/skip-today", json={"skip": True}, headers=h).status_code == 403


def test_skip_today_operate_gets_200(tmp_path):
    app, username, password = _skip_today_auth_app(tmp_path, "op", "user")
    with TestClient(app) as c:
        login = c.post("/api/auth/login", json={"username": username, "password": password})
        h = {"Authorization": f"Bearer {login.json()['token']}"}
        r = c.post("/api/ev/skip-today", json={"skip": True}, headers=h)
        assert r.status_code == 200
        assert r.json()["skip_today"]["active"] is True


# ---- GET /api/car/sessions (Car tab history table) ----

def _seeded_app_with_session(tmp_path):
    """An app whose store carries one clear ~1 h charging session (ev_power_w above the 1500 W
    detection threshold) plus surrounding idle rows, so detect_sessions finds exactly one."""
    store = HistoryStore(str(tmp_path / "ems.sqlite"))

    async def seed():
        await store.init()
        base = datetime.now(UTC) - timedelta(days=1)
        # 3 idle rows, then 13 rows at 3.2 kW spanning ~1 h (>= min_duration), then idle again.
        for i in range(3):
            raw = RawSample(grid_power_w=200, solar_power_w=0, battery_power_w=0,
                            ev_power_w=0, soc_pct=55)
            await store.record((base + timedelta(minutes=5 * i)).isoformat(), raw, reconstruct(raw))
        for i in range(13):
            raw = RawSample(grid_power_w=3400, solar_power_w=0, battery_power_w=0,
                            ev_power_w=3200, soc_pct=55)
            ts = base + timedelta(minutes=5 * (3 + i))
            await store.record(ts.isoformat(), raw, reconstruct(raw))
        for i in range(3):
            raw = RawSample(grid_power_w=200, solar_power_w=0, battery_power_w=0,
                            ev_power_w=0, soc_pct=55)
            ts = base + timedelta(minutes=5 * (16 + i))
            await store.record(ts.isoformat(), raw, reconstruct(raw))

    asyncio.run(seed())
    return create_app(MockSource(), dry_run=True, dev_mode="mock", tz=AMS, store=store,
                      settings_store=SettingsStore(str(tmp_path / "ems.sqlite")))


def test_sessions_detected_from_history_newest_first(tmp_path):
    with TestClient(_seeded_app_with_session(tmp_path)) as c:
        body = c.get("/api/car/sessions").json()
    assert body["days"] == 14
    assert len(body["sessions"]) == 1
    s = body["sessions"][0]
    assert set(s) == {"start", "end", "kwh", "avg_kw", "peak_kw"}  # exact shape, no `samples`
    assert s["avg_kw"] == 3.2
    assert s["peak_kw"] == 3.2
    assert s["kwh"] > 0


def test_sessions_honours_days_query(tmp_path):
    with TestClient(_seeded_app_with_session(tmp_path)) as c:
        body = c.get("/api/car/sessions", params={"days": 30}).json()
    assert body["days"] == 30
    assert len(body["sessions"]) == 1  # the ~1-day-old session is inside a 30-day window


def test_sessions_empty_when_no_charging_in_history(tmp_path):
    with TestClient(_app(tmp_path)) as c:  # store initialised but no charging rows recorded
        body = c.get("/api/car/sessions").json()
    assert body == {"sessions": [], "days": 14}


def test_sessions_without_store_returns_empty():
    app = create_app(MockSource(), dry_run=True, dev_mode="mock")  # no history store
    body = TestClient(app).get("/api/car/sessions").json()
    assert body == {"sessions": [], "days": 14}

def test_one_time_trip_preview_save_and_remove_preserves_weekly_schedule(tmp_path):
    ready = datetime.now(UTC) + timedelta(hours=12)
    trip = {"ready_by": ready.isoformat(), "min_pct": 45}
    schedule = _all_days_enabled(min_pct=40)
    with TestClient(_app(tmp_path, token="secret")) as c:
        headers = {"Authorization": "Bearer secret"}
        assert c.put("/api/car/next-trip", json=trip).status_code == 401
        assert c.post("/api/settings", headers=headers, json={
            "ev.advice_enabled": True, "ev.schedule": json.dumps(schedule),
        }).status_code == 200
        assert c.post("/api/car/soc", headers=headers, json={"pct": 80}).status_code == 200
        before = c.get("/api/car/plan", headers=headers).json()
        preview = c.get("/api/car/next-trip", headers=headers, params=trip)
        assert preview.status_code == 200
        plan = preview.json()
        deadlines = plan["plan"]["deadlines"]
        assert sum(d["min_pct"] == 45 for d in deadlines) == 1
        assert plan["schedule"] == schedule
        assert c.get("/api/car/plan", headers=headers).json()["next_trip"] is None

        assert c.put("/api/car/next-trip", headers=headers, json=trip).status_code == 200
        stored = c.get("/api/car/plan", headers=headers).json()
        assert datetime.fromisoformat(stored["next_trip"]["ready_by"]) == ready
        assert stored["next_trip"]["min_pct"] == 45
        assert c.delete("/api/car/next-trip", headers=headers).status_code == 200
        after = c.get("/api/car/plan", headers=headers).json()
        assert after["next_trip"] is None
        assert after["schedule"] == before["schedule"]


def test_one_time_trip_rejects_bad_dates_and_an_unreachable_save(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        c.post("/api/settings", json={"ev.advice_enabled": True})
        c.post("/api/car/soc", json={"pct": 5})
        local = datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=1)
        assert c.get("/api/car/next-trip", params={
            "ready_by": local.isoformat(), "min_pct": 80,
        }).status_code == 422
        draft = {"ready_by": (datetime.now(UTC) + timedelta(minutes=5)).isoformat(), "min_pct": 95}
        preview = c.get("/api/car/next-trip", params=draft)
        assert preview.status_code == 200
        assert not preview.json()["plan"]["deadlines"][0]["feasible"]
        assert c.put("/api/car/next-trip", json=draft).status_code == 409
        assert c.get("/api/car/plan").json()["needs_schedule"] is True


def test_car_advice_survives_absent_or_offline_charger(tmp_path):
    from ems.charger_monitor import Monitor
    from ems.sources.charger import Reading, State

    app = _app(tmp_path)
    with TestClient(app) as c:
        c.post("/api/settings", json={
            "ev.advice_enabled": True, "ev.schedule": json.dumps(_all_days_enabled()),
            "ev.battery_kwh": 60.0, "ev.charger_kw": 7.0,
        })
        c.post("/api/car/soc", json={"pct": 30})
        before = c.get("/api/car/plan").json()
        assert "charger" not in before
        monitor = Monitor(None, None, None, driver="example", label="Example")
        monitor.latest = Reading(State.OFFLINE)
        app.state.charger = monitor
        after = c.get("/api/car/plan").json()
        assert after["charger"]["state"] == "offline"
        assert "power_w" not in after["charger"]
        for result in (before, after):
            assert result["effective_kw"] == 7.0
            assert result["plan"]["soc"] == 30
            assert result["plan"]["deadlines"][0]["required_kwh"] == 30


def test_home_load_balancing_is_persisted_without_changing_live_limits(tmp_path):
    from ems.charger_monitor import Monitor
    from ems.peblar_sim import Sample, Scenario, Simulator

    key = "house.charger_load_balancing"
    sim = Simulator()
    sim.advance(Sample(Scenario.CHARGING, 900, available_a=8))
    monitor = Monitor(None, None, None)
    app = _app(tmp_path)
    with TestClient(app) as c:
        monitor.latest = sim.read()
        monitor.at = datetime.now(UTC)
        app.state.charger = monitor
        assert c.get("/api/settings").json()["values"][key] is False
        assert c.get("/api/car/plan").json()["charger"]["home_limit"] == "detected"
        assert c.post("/api/settings", json={key: True}).status_code == 200
        current = c.get("/api/car/plan").json()["charger"]
        assert current["home_limit"] == "confirmed"
        assert current["capacity_w"] == 5520 and current["limit_ma"] == 8000
        monitor.at -= timedelta(seconds=90)
        assert "home_limit" not in c.get("/api/car/plan").json()["charger"]
    with TestClient(_app(tmp_path)) as c:
        assert c.get("/api/settings").json()["values"][key] is True
        assert "charger" not in c.get("/api/car/plan").json()


def test_optional_installation_diagnostic_does_not_break_plan(tmp_path, monkeypatch):
    def broken(*args, **kwargs):
        raise KeyError("missing observation")

    monkeypatch.setattr("ems.installation_check.installation_check", broken)
    with TestClient(_app(tmp_path)) as client:
        body = client.get("/api/car/plan").json()
        assert "installation_check" not in body
        assert body["enabled"] is False
        assert body["plan"] is None


def test_solar_preview_is_a_read_only_alternative(tmp_path):
    with TestClient(_app(tmp_path)) as client:
        route = "/api/car/plan"
        assert client.get(route+"?sun_pct=50").status_code == 409
        assert client.get(route+"?sun_pct=-1").status_code == 422
        assert client.get(route+"?earlier=90").status_code == 422
        assert client.get(route+"?earlier=60").status_code == 409
        assert client.get(route+"?sun_pct=50&away=bad").status_code == 422
        client.post("/api/settings", json={
            "ev.advice_enabled": True, "ev.schedule": json.dumps(_all_days_enabled()),
            "ev.car_id": "tesla-model-y-long-range", "ev.battery_kwh": 75.0,
        })
        client.post("/api/car/soc", json={"pct": 35})
        saved = client.get("/api/settings").json()["values"]
        before = client.get(route).json()["journey"]
        assert before["simulation"]
        example = client.get(route+"?sun_pct=0&away=2026-06-18").json()
        assert set(example) == {"version", "option"}
        assert example["option"]["solar_kwh"] == 0
        assert example["version"] == before["version"]
        ready = datetime.fromisoformat(before["recommended"]["ready_by"])
        for shift in (60, 120):
            shifted = ready - timedelta(minutes=shift)
            response = client.get(route + f"?sun_pct=50&earlier={shift}")
            if shifted <= datetime.now(UTC):
                assert response.status_code == 409
            else:
                assert response.json()["version"] == before["version"]
                assert datetime.fromisoformat(response.json()["option"]["ready_by"]) == shifted
        assert client.get(route + "?away=2026-06-18").status_code == 200
        assert client.get("/api/settings").json()["values"] == saved
        assert client.get(route).json()["journey"]["version"] == before["version"]
