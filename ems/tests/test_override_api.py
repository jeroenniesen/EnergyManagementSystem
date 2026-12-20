import asyncio
import logging
from dataclasses import replace
from datetime import UTC, datetime, time, timedelta
from unittest.mock import Mock
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from ems.control.mode_controller import ModeController
from ems.control.override_must_charge import (
    AUDIT_CANCEL,
    AUDIT_END,
    AUDIT_START,
    WATCH_ONLY_TEXT,
)
from ems.domain import BatteryIntent
from ems.freshness import FreshnessTracker
from ems.lifecycle import Lifecycle
from ems.sense import SIGNALS
from ems.sources.battery import MockBatteryDriver
from ems.sources.forecast import MockSolarForecastSource
from ems.sources.indevolt import K_CAPACITY, K_METER_CONN, K_MODE, IndevoltReadClient
from ems.sources.indevolt_driver import IndevoltBatteryDriver
from ems.sources.mock import MockSource
from ems.sources.prices import MockPriceSource
from ems.storage.audit import AuditStore
from ems.storage.history import HistoryStore
from ems.storage.settings import SettingsStore
from ems.web.api import _spawn_tracked, create_app


def _fresh_tracker():
    # All signals fresh → data quality not unsafe, so a risky override is honoured (not gated).
    fr = FreshnessTracker()
    fr.register(*SIGNALS)
    now = datetime.now(UTC)
    for s in SIGNALS:
        fr.mark(s, now)
    return fr


def _app(tmp_path, **kw):
    db = str(tmp_path / "ems.sqlite")
    return create_app(
        MockSource(), dry_run=True, dev_mode="mock",
        # Known-zero grid-charge counter. A missing store is an unknown counter and blocks
        # grid charging (#317); these tests are about the override, not that fail-closed path.
        store=HistoryStore(db),
        override_store=SettingsStore(db, table="runtime_state"),
        **kw,
    )


def test_get_override_defaults_to_none(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        b = c.get("/api/override").json()
    assert b["intent"] is None
    assert b["active"] is False
    assert "grid_charge_to_target" in b["options"]


def test_set_and_clear_override(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        r = c.post("/api/override", json={"intent": "grid_charge_to_target", "minutes": 30})
        assert r.status_code == 200
        b = r.json()
        assert b["intent"] == "grid_charge_to_target"
        assert b["active"] is True
        assert 0 < b["seconds_remaining"] <= 30 * 60
        # Clearing returns to following the plan.
        cleared = c.post("/api/override", json={"intent": None}).json()
        assert cleared["intent"] is None
        assert cleared["active"] is False


def test_override_persists_across_restart(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        c.post("/api/override", json={"intent": "hold_reserve", "minutes": 120})
    with TestClient(_app(tmp_path)) as c2:
        b = c2.get("/api/override").json()
    assert b["intent"] == "hold_reserve"
    assert b["active"] is True


def test_invalid_override_rejected(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        bad_intent = c.post("/api/override", json={"intent": "nope", "minutes": 30})
        assert bad_intent.status_code == 422
        assert "intent" in bad_intent.json()["errors"]
        bad_minutes = c.post("/api/override", json={"intent": "hold_reserve", "minutes": 99999})
        assert bad_minutes.status_code == 422
        assert "minutes" in bad_minutes.json()["errors"]
        # #135: 24 h at max power is no longer admissible — duration is server-clamped to 8 h.
        day_long = c.post(
            "/api/override",
            json={"intent": "grid_charge_to_target", "minutes": 24 * 60},
        )
        assert day_long.status_code == 422
        assert "minutes" in day_long.json()["errors"]
        # A rejected payload must leave no override set.
        assert c.get("/api/override").json()["active"] is False


def test_override_without_store_returns_503():
    app = create_app(MockSource(), dry_run=True, dev_mode="mock")  # no override_store
    assert TestClient(app).post("/api/override", json={"intent": "hold_reserve"}).status_code == 503


def test_active_override_drives_the_decision(tmp_path):
    # The decision must reflect the forced intent, beating whatever the planner would pick.
    controller = ModeController(MockBatteryDriver(), Lifecycle(dry_run=True), dry_run=True)
    app = _app(
        tmp_path, controller=controller, freshness=_fresh_tracker(),
        price_source=MockPriceSource(ZoneInfo("Europe/Amsterdam")),
    )
    with TestClient(app) as c:
        c.post("/api/override", json={"intent": "grid_charge_to_target", "minutes": 60})
        d = c.get("/api/decision").json()
    assert d["intent"] == "grid_charge_to_target"
    assert d["override_active"] is True
    assert "manual override" in d["plan_reason"]


def test_override_works_without_price_source(tmp_path):
    # An override is a control action, not a forecast — it must apply even with no prices/plan.
    controller = ModeController(MockBatteryDriver(), Lifecycle(dry_run=True), dry_run=True)
    app = _app(tmp_path, controller=controller, freshness=_fresh_tracker())  # no price_source
    with TestClient(app) as c:
        c.post("/api/override", json={"intent": "hold_reserve", "minutes": 60})
        d = c.get("/api/decision").json()
        alerts = c.get("/api/alerts").json()
    assert d["intent"] == "hold_reserve"
    assert d["override_active"] is True
    assert any(a["key"] == "manual_override_active" for a in alerts["alerts"])


def test_spawn_tracked_holds_ref_logs_crash_and_drops_ref(caplog):
    # The override endpoint fires the immediate control cycle via _spawn_tracked so the task (a) is
    # strongly referenced and can't be GC'd mid-run (the "charge now" silent no-op), (b) drops that
    # ref on completion, and (c) surfaces a crash loudly instead of the exception vanishing.
    async def _boom():
        raise RuntimeError("cycle blew up")

    async def _ok():
        return None

    async def _run_crash(task_set):
        t = _spawn_tracked(_boom(), "Override control cycle", task_set)
        assert t in task_set          # strong ref held while the task is in flight
        try:
            await t
        except RuntimeError:
            pass
        await asyncio.sleep(0)        # let the done-callbacks (discard + crash-logger) run
        return t

    async def _run_ok(task_set):
        t = _spawn_tracked(_ok(), "Override control cycle", task_set)
        await t
        await asyncio.sleep(0)
        return t

    crash_tasks: set = set()
    with caplog.at_level(logging.ERROR):
        asyncio.run(_run_crash(crash_tasks))
    assert crash_tasks == set()                       # ref dropped on completion (set empties)
    assert "exited unexpectedly" in caplog.text       # the crash is logged loudly

    ok_tasks: set = set()
    asyncio.run(_run_ok(ok_tasks))
    assert ok_tasks == set()                           # a normal run also removes its ref


_AMS = ZoneInfo("Europe/Amsterdam")
_WHEN = datetime(2026, 1, 15, 22, 0, tzinfo=UTC)
_CHEAP_SLOTS = (
    "2026-01-16T05:15:00+01:00",
    "2026-01-16T05:30:00+01:00",
    "2026-01-16T05:45:00+01:00",
)


class _StepClock:
    """Injectable clock. Tests move ``instant``; nothing reads the wall clock."""

    def __init__(self, instant: datetime) -> None:
        self.instant = instant

    def now_utc(self) -> datetime:
        return self.instant


def _must_app(
    tmp_path, *, clock=None, price_source=None, controller=None, with_prices=True, freshness=None,
    source=None, operational=False,
):
    db = str(tmp_path / "ems.sqlite")
    clock = clock or _StepClock(_WHEN)
    if with_prices and price_source is None:
        price_source = MockPriceSource(_AMS, clock=clock.now_utc)
    if controller is None and with_prices:
        controller = ModeController(MockBatteryDriver(), Lifecycle(dry_run=True), dry_run=True)
    return create_app(
        source or MockSource(), dry_run=not operational, dev_mode="mock", tz=_AMS, clock=clock,
        freshness=freshness,
        store=HistoryStore(db),
        override_store=SettingsStore(db, table="runtime_state"),
        settings_store=SettingsStore(db),
        audit_store=AuditStore(db),
        price_source=price_source,
        solar_forecast=MockSolarForecastSource(_AMS, clock=clock.now_utc) if with_prices else None,
        controller=controller,
    )


def _widen_caps(client: TestClient) -> None:
    saved = client.post("/api/settings", json={
        "planner.max_daily_grid_charge_kwh": 40,
        "planner.max_cycles_per_day": 5,
        "planner.daily_min_savings_eur": 0,
    })
    assert saved.status_code == 200


def _indevolt_goal_app(tmp_path, *, operational=False):
    """Real two-tower driver with simulated reads. Winter prices do not warrant trading."""
    clock = _StepClock(datetime(2026, 12, 16, 12, 36, 53, tzinfo=UTC))
    reader = Mock(spec=IndevoltReadClient)
    reader.read_keys.return_value = {str(K_CAPACITY): 5.4, str(K_MODE): 1, str(K_METER_CONN): 1000}
    driver = IndevoltBatteryDriver("192.0.2.1", extra_ips=["192.0.2.2"], reader=reader)
    controller = ModeController(driver, Lifecycle(dry_run=True), dry_run=True)
    source = Mock(spec=MockSource)
    source.read.return_value = replace(MockSource().read(), soc_pct=5.0, battery_power_w=0.0)
    fresh = FreshnessTracker()
    fresh.register(*SIGNALS)

    class WinterPrices(MockPriceSource):
        def slots(self):
            def price(start):
                return 0.31 if time(13, 45) <= start.time() < time(15, 15) else 0.35

            return [replace(p, eur_per_kwh=price(p.start)) for p in super().slots()]

    settings = SettingsStore(str(tmp_path / "ems.sqlite"))
    asyncio.run(settings.init())
    asyncio.run(settings.set_many({
        "strategy.mode": "winter", "battery.max_charge_w": 4000, "battery.usable_kwh": 10.8,
    }))
    app = _must_app(
        tmp_path, clock=clock, controller=controller, source=source, freshness=fresh,
        price_source=WinterPrices(_AMS, clock=clock.now_utc), operational=operational,
    )
    return app, clock, reader, fresh


def test_indevolt_goal_overrides_winter_no_trade_and_reaches_control(tmp_path):
    app, clock, reader, fresh = _indevolt_goal_app(tmp_path)
    with TestClient(app) as c:
        svc = app.state.control_service
        for signal in SIGNALS:
            fresh.mark(signal, clock.instant)
        baseline = svc.current_plan(clock.instant)[2]
        assert baseline.strategy == "winter"
        assert "no-trade" in baseline.intent_at(clock.instant).reason
        goal = {"target_soc": 50, "deadline": "16:00", "keep_until_deadline": True}
        response = c.post("/api/override/must-charge", json=goal)
        assert response.status_code == 200 and response.json()["active"]
        deadline = datetime(2026, 12, 16, 15, tzinfo=UTC)
        assert response.json()["deadline"] == deadline.isoformat()
        plan = svc.current_plan(clock.instant)[2]
        buys = [s for s in plan.slots if s.intent == BatteryIntent.GRID_CHARGE_TO_TARGET]
        assert [s.start.astimezone(_AMS).strftime("%H:%M") for s in buys] == [
            "13:45", "14:00", "14:15", "14:30", "14:45", "15:00",
        ]
        assert all(s.target_soc == 50 and s.deadline == deadline for s in buys)
        clock.instant = datetime(2026, 12, 16, 12, 46, 41, tzinfo=UTC)
        for signal in SIGNALS:
            fresh.mark(signal, clock.instant)
        intent, _, _, target, watts, _, _ = svc.effective_intent(clock.instant)
        assert (intent, target, watts) == (BatteryIntent.GRID_CHARGE_TO_TARGET, 50, 4000)
        assert reader.read_keys.call_count == 1  # only the startup probe


def test_indevolt_saved_goal_uses_startup_retry_without_resubmission(tmp_path):
    app, _, _, _ = _indevolt_goal_app(tmp_path)
    with TestClient(app) as c:
        goal = {"target_soc": 50, "deadline": "16:00", "keep_until_deadline": True}
        assert c.post("/api/override/must-charge", json=goal).status_code == 200

    # Restart into the charge window. The settings probe fails, the startup retry succeeds.
    app, clock, reader, fresh = _indevolt_goal_app(tmp_path)
    reader.read_keys.side_effect = [{}, reader.read_keys.return_value]
    clock.instant = datetime(2026, 12, 16, 13, 5, tzinfo=UTC)
    for signal in SIGNALS:
        fresh.mark(signal, clock.instant)
    with TestClient(app) as c:
        assert c.get("/api/override/must-charge").json()["active"]
        svc = app.state.control_service
        intent, _, _, target, watts, _, _ = svc.effective_intent(clock.instant)
        assert (intent, target, watts) == (BatteryIntent.GRID_CHARGE_TO_TARGET, 50, 4000)
        assert reader.read_keys.call_count == 2


def test_indevolt_goal_follows_failed_and_recovered_settings_probe(tmp_path):
    app, clock, reader, _ = _indevolt_goal_app(tmp_path)
    path = "/api/override/must-charge"
    goal = {"target_soc": 50, "deadline": "16:00", "keep_until_deadline": True}
    with TestClient(app) as c:
        svc = app.state.control_service

        def charge_slots():
            plan = svc.current_plan(clock.instant)[2]
            return [s for s in plan.slots if s.intent == BatteryIntent.GRID_CHARGE_TO_TARGET]

        assert c.post(path, json=goal).status_code == 200
        assert {s.power_w for s in charge_slots()} == {4000}
        # A failed refresh must not keep the previous capability or the cached charge plan.
        good = reader.read_keys.return_value
        reader.read_keys.return_value = {}
        assert c.post("/api/settings", json={"battery.max_charge_w": 3200}).status_code == 200
        assert not svc.adaptive_cfg().must_charge_capability_ready
        assert svc.adaptive_cfg().must_charge_device_min_target_soc is None
        assert not charge_slots()
        assert c.get(path).json()["warning"] == "geen sturing"
        assert c.post(path, json=goal).status_code == 422

        reader.read_keys.return_value = good
        assert c.post("/api/settings", json={"battery.max_charge_w": 3500}).status_code == 200
        assert svc.adaptive_cfg().must_charge_device_min_target_soc == 5
        assert {s.power_w for s in charge_slots()} == {3500}
        assert c.get(path).json()["warning"] is None
        assert reader.read_keys.call_count == 3


def test_must_charge_post_plans_cheapest_slots_before_deadline(tmp_path):
    clock = _StepClock(_WHEN)
    app = _must_app(tmp_path, clock=clock)
    with TestClient(app) as c:
        _widen_caps(c)
        svc = app.state.control_service
        assert c.get("/api/plan-detail").status_code == 200
        builds = svc.plan_builds
        key_before = svc._ctx.plan_cache["key"]
        created = c.post("/api/override/must-charge", json={"target_soc": 80, "deadline": "07:00"})
        assert created.status_code == 200
        body = created.json()
        assert body["active"] is True
        assert body["target_soc"] == 80.0
        assert body["deadline"] == "2026-01-16T06:00:00+00:00"
        assert body["created"] == "2026-01-15T22:00:00+00:00"
        assert body["expires"] == "2026-01-16T06:00:00+00:00"
        assert body["deadline_hhmm"] == "07:00"
        assert body["seconds_remaining"] == 8 * 3600
        assert body["execution"] == WATCH_ONLY_TEXT
        assert body["watch_only"] is True
        assert "HH:MM" in body["deadline_format"]
        assert svc.plan_builds == builds + 1
        assert svc._ctx.plan_cache["key"] != key_before
        assert svc._ctx.plan_cache["key"][2] == (
            "active", 80.0, "2026-01-16T06:00:00+00:00", "2026-01-15T22:00:00+00:00",
        )
        detail = c.get("/api/plan-detail").json()
        assert svc.plan_builds == builds + 1  # same override token: cache hit
        resident = [s for s in detail["slots"] if "vul tot 80%" in (s.get("reason") or "")]
        assert [s["start"] for s in resident] == list(_CHEAP_SLOTS)
        assert [s["eur_per_kwh"] for s in resident] == [0.08, 0.08, 0.08]
        assert {s["intent"] for s in resident} == {"grid_charge_to_target"}
        # ISO-8601 with offset is the same instant as HH:MM 07:00.
        iso = c.post("/api/override/must-charge", json={
            "target_soc": 80, "deadline": "2026-01-16T07:00:00+01:00",
        })
        assert iso.status_code == 200
        assert iso.json()["deadline"] == "2026-01-16T06:00:00+00:00"


def test_must_charge_validation_and_no_prices(tmp_path):
    clock = _StepClock(_WHEN)
    with TestClient(_must_app(tmp_path, clock=clock)) as c:
        low = c.post("/api/override/must-charge", json={"target_soc": 14, "deadline": "07:00"})
        assert low.status_code == 422
        assert low.json()["errors"]["target_soc"] == "must be between 15 and 100"
        high = c.post("/api/override/must-charge", json={"target_soc": 101, "deadline": "07:00"})
        assert high.status_code == 422
        assert "target_soc" in high.json()["errors"]
        flag = c.post("/api/override/must-charge", json={"target_soc": True, "deadline": "07:00"})
        assert flag.status_code == 422
        assert flag.json()["errors"]["target_soc"] == "must be a number"
        past = c.post("/api/override/must-charge", json={
            "target_soc": 80, "deadline": "2026-01-15T21:00:00+00:00",
        })
        assert past.status_code == 422
        assert past.json()["errors"]["deadline"] == (
            "must be in the future and at most 24 hours ahead"
        )
        far = c.post("/api/override/must-charge", json={
            "target_soc": 80, "deadline": "2026-01-16T22:30:00+00:00",
        })
        assert far.status_code == 422
        assert far.json()["errors"]["deadline"] == (
            "must be in the future and at most 24 hours ahead"
        )
        naive = c.post("/api/override/must-charge", json={
            "target_soc": 80, "deadline": "2026-01-16T07:00:00",
        })
        assert naive.status_code == 422
        assert "HH:MM" in naive.json()["errors"]["deadline"]
        assert c.get("/api/override/must-charge").json()["active"] is False
    bare = create_app(
        MockSource(), dry_run=True, dev_mode="mock", tz=_AMS, clock=clock,
        override_store=SettingsStore(str(tmp_path / "bare.sqlite"), table="runtime_state"),
    )
    with TestClient(bare) as c:
        refused = c.post("/api/override/must-charge", json={"target_soc": 80, "deadline": "07:00"})
        assert refused.status_code == 422
        assert refused.json()["detail"] == "geen sturing"
        assert c.get("/api/override/must-charge").json()["active"] is False


def test_must_charge_expires_on_deadline_and_when_target_reached(tmp_path):
    clock = _StepClock(_WHEN)
    app = _must_app(tmp_path, clock=clock)
    with TestClient(app) as c:
        _widen_caps(c)
        assert c.post(
            "/api/override/must-charge", json={"target_soc": 80, "deadline": "07:00"},
        ).status_code == 200
        clock.instant = datetime(2026, 1, 16, 6, 0, tzinfo=UTC)
        ended = c.get("/api/override/must-charge").json()
        assert ended["active"] is False
        detail = c.get("/api/plan-detail").json()
        assert [s for s in detail["slots"] if "vul tot" in (s.get("reason") or "")] == []
        rows = c.get("/api/audit", params={"category": AUDIT_END}).json()["entries"]
        assert [row["category"] for row in rows] == [AUDIT_END]
        assert rows[0]["detail"]["cause"] == "deadline"
        assert rows[0]["detail"]["action"] == "end"

    clock = _StepClock(_WHEN)
    (tmp_path / "reached").mkdir()
    app = _must_app(tmp_path / "reached", clock=clock)
    with TestClient(app) as c:
        _widen_caps(c)
        assert c.post(
            "/api/override/must-charge", json={"target_soc": 80, "deadline": "07:00"},
        ).status_code == 200
        svc = app.state.control_service
        now = clock.now_utc()
        svc.current_sample(now)
        cached = svc._ctx.sample_cache["sample"]
        svc._ctx.sample_cache["sample"] = replace(cached, soc_pct=80.0)
        svc._ctx.sample_cache["soc_at"] = now
        ended = c.get("/api/override/must-charge").json()
        assert ended["active"] is False
        detail = c.get("/api/plan-detail").json()
        assert [s for s in detail["slots"] if "vul tot" in (s.get("reason") or "")] == []
        rows = c.get("/api/audit", params={"category": AUDIT_END}).json()["entries"]
        assert rows[0]["category"] == AUDIT_END
        assert rows[0]["detail"]["cause"] == "target"


def test_must_charge_cancel_audits_and_clears_the_plan_cache(tmp_path):
    clock = _StepClock(_WHEN)
    app = _must_app(tmp_path, clock=clock)
    with TestClient(app) as c:
        _widen_caps(c)
        assert c.post(
            "/api/override/must-charge", json={"target_soc": 80, "deadline": "07:00"},
        ).status_code == 200
        svc = app.state.control_service
        builds = svc.plan_builds
        cancelled = c.delete("/api/override/must-charge")
        assert cancelled.status_code == 200
        assert cancelled.json()["active"] is False
        detail = c.get("/api/plan-detail").json()
        assert [s for s in detail["slots"] if "vul tot" in (s.get("reason") or "")] == []
        assert svc.plan_builds == builds + 1
        assert svc._ctx.plan_cache["key"][2] == (None,)
        cats = [row["category"] for row in c.get("/api/audit").json()["entries"]]
        assert AUDIT_START in cats
        assert AUDIT_CANCEL in cats
        assert cats.count(AUDIT_CANCEL) == 1


def test_must_charge_dry_run_does_not_write_the_battery(tmp_path):
    clock = _StepClock(_WHEN)
    driver = MockBatteryDriver()
    writes = {"n": 0}
    original = driver.apply

    def _count(mode, *, target_soc=None, power_w=None):
        writes["n"] += 1
        return original(mode, target_soc=target_soc, power_w=power_w)

    driver.apply = _count
    controller = ModeController(driver, Lifecycle(dry_run=True), dry_run=True)
    app = _must_app(tmp_path, clock=clock, controller=controller)
    with TestClient(app) as c:
        _widen_caps(c)
        created = c.post("/api/override/must-charge", json={"target_soc": 80, "deadline": "07:00"})
        assert created.status_code == 200
        assert created.json()["execution"] == "alleen kijken — niet uitgevoerd"
        app.state.control_service.control_tick(clock.now_utc())
    assert writes["n"] == 0


def test_must_charge_api_reports_the_daily_ceiling(tmp_path):
    """A target far above one slot still plans at most the daily AC ceiling, and says why."""
    clock = _StepClock(_WHEN)
    app = _must_app(tmp_path, clock=clock)
    with TestClient(app) as c:
        saved = c.post("/api/settings", json={
            "planner.max_daily_grid_charge_kwh": 1,
            "planner.max_cycles_per_day": 5,
            "planner.daily_min_savings_eur": 0,
            "planner.must_charge_max_price_eur_per_kwh": 0.30,
        })
        assert saved.status_code == 200
        created = c.post("/api/override/must-charge", json={"target_soc": 100, "deadline": "07:00"})
        assert created.status_code == 200
        body = created.json()
        assert body["active"] is True
        assert body["unreachable_reason"] == "Dagplafond 1 kWh bereikt"
        assert body["warning"] == "Dagplafond 1 kWh bereikt"
        detail = c.get("/api/plan-detail").json()
        by_day: dict[str, float] = {}
        for slot in detail["slots"]:
            if slot["intent"] != "grid_charge_to_target":
                continue
            day = slot["start"][:10]
            by_day[day] = by_day.get(day, 0.0) + 1.0
        # 55% → 100% fits in the €0.08 band (04:30–05:45 local). The 1 kWh ceiling
        # keeps one slot on 16 Jan; 15 Jan's €0.12 shoulder is not in that pack.
        assert by_day == {"2026-01-16": 1.0}


def test_reader_cannot_create_or_cancel_must_charge(tmp_path):
    from ems.authn import hash_password
    from ems.storage.auth import AuthStore

    db = str(tmp_path / "auth.sqlite")
    store = AuthStore(db)

    async def seed():
        await store.init()
        await store.create_user("rdr", hash_password("pw12345678"), "reader")
        await store.close()

    asyncio.run(seed())
    app = create_app(
        MockSource(), dry_run=True, dev_mode="mock", tz=_AMS, clock=_StepClock(_WHEN),
        auth_store=AuthStore(db),
        override_store=SettingsStore(db, table="runtime_state"),
    )
    with TestClient(app) as c:
        login = c.post("/api/auth/login", json={"username": "rdr", "password": "pw12345678"})
        assert login.status_code == 200
        headers = {"Authorization": f"Bearer {login.json()['token']}"}
        assert c.get("/api/override/must-charge", headers=headers).status_code == 200
        created = c.post(
            "/api/override/must-charge",
            json={"target_soc": 80, "deadline": "07:00"},
            headers=headers,
        )
        assert created.status_code == 403
        assert c.delete("/api/override/must-charge", headers=headers).status_code == 403


def test_overnight_target_stays_scheduled_until_0430_and_replans_after_a_dip(tmp_path):
    clock = _StepClock(_WHEN)
    app = _must_app(tmp_path, clock=clock)
    with TestClient(app) as c:
        svc = app.state.control_service

        def measure(minutes, soc):
            clock.instant = now = _WHEN + timedelta(minutes=minutes)
            svc.current_sample(now)
            cache = svc._ctx.sample_cache
            cache["sample"] = replace(cache["sample"], soc_pct=soc)
            cache["soc_at"] = now

        path = "/api/override/must-charge"
        measure(0, 50)
        request = {"target_soc": 50, "deadline": "2026-01-16T03:30:00Z"}
        assert c.post(path, json={**request, "keep_until_deadline": "false"}).status_code == 422
        assert c.post(path, json={**request, "keep_until_deadline": True}).status_code == 200
        state = c.get(path).json()
        assert state["scheduled"] and not state["active"] and state["target_met"]
        assert state["deadline_hhmm"] == "04:30" and state["target_soc"] == 50
        measure(270, 40)
        assert c.get(path).json()["active"]
        plan = svc.current_plan(clock.instant)[2]
        buys = [s for s in plan.slots if "vul tot 50%" in s.reason]
        assert buys and all(s.target_soc == 50 and s.start < s.deadline for s in buys)
        measure(315, 50)
        assert c.get(path).json()["target_met"]
        current = svc.current_plan(clock.instant)[2].intent_at(clock.instant)
        assert current.intent.value == "hold_reserve"
        measure(330, 49)
        assert not c.get(path).json()["scheduled"]
        assert svc._ctx.must_charge_box["rec"] is None


def test_timed_charge_restart_and_cancellation(tmp_path):
    path = "/api/override/must-charge"
    with TestClient(_must_app(tmp_path)) as c:
        body = {"target_soc": 50, "deadline": "04:30", "keep_until_deadline": True}
        assert c.post(path, json=body).status_code == 200
    with TestClient(_must_app(tmp_path)) as c:
        graph = c.get("/api/battery-plan").json()["graph"]
        assert graph["charge_goal"]["target_soc_pct"] == 50
        assert graph["charge_goal"]["state"] == "watch_only"
        state = c.get(path).json()
        assert state["keep_until_deadline"] and state["scheduled"]
        assert state["target_soc"] == 50 and state["deadline_hhmm"] == "04:30"
        assert not c.delete(path).json()["scheduled"]
        assert "charge_goal" not in c.get("/api/battery-plan").json()["graph"]
    with TestClient(_must_app(tmp_path)) as c:
        assert not c.get(path).json()["scheduled"]


def test_overnight_0430_goal_with_house_load_does_not_stop_at_49_percent(tmp_path):
    """Simulate each minute of a winter night using real planning and decision logic."""
    clock = _StepClock(_WHEN)
    fresh = FreshnessTracker()
    fresh.register(*SIGNALS)
    app = _must_app(tmp_path, clock=clock, freshness=fresh)
    with TestClient(app) as c:
        svc = app.state.control_service
        soc = 40.0
        path = "/api/override/must-charge"
        saw_last_percent = False
        for minute in range(331):
            clock.instant = now = _WHEN + timedelta(minutes=minute)
            for signal in SIGNALS:
                fresh.mark(signal, now)
            svc.current_sample(now)
            cache = svc._ctx.sample_cache
            cache["sample"] = replace(cache["sample"], soc_pct=soc)
            cache["soc_at"] = now
            if minute == 0:
                request = {"target_soc": 50, "deadline": "04:30", "keep_until_deadline": True}
                assert c.post(path, json=request).status_code == 200
            if minute == 330:
                assert soc == 50 and saw_last_percent
                assert not c.get(path).json()["scheduled"]
                break
            intent, _, _, target, watts, _, _ = svc.effective_intent(now)
            # Fixed 10.8 kWh mock battery, 90% round-trip efficiency and 300 W house load.
            if intent == "grid_charge_to_target":
                assert target == 50
                saw_last_percent |= 49 <= soc < 50
                soc = min(target, soc + watts * 0.9**0.5 / 600 / 10.8)
            elif intent == "allow_self_consumption":
                soc -= 300 / 600 / 10.8


def test_goal_preview_and_receipt_real_probe_without_hardware(tmp_path):
    app, clock, reader, fresh = _indevolt_goal_app(tmp_path, operational=True)
    path = "/api/override/must-charge"
    with TestClient(app) as c:
        svc = app.state.control_service
        svc._settings["control.operational"] = True
        for signal in SIGNALS:
            fresh.mark(signal, clock.instant)
        goal = {"target_soc": 50, "deadline": "16:00"}
        preview = c.get(path, params=goal).json()["preview"]
        assert preview["state"] == "on_track", preview
        assert reader.read_keys.call_count == 1  # only startup, no probe for preview
        assert preview["ready_at"] < preview["deadline"]
        assert not c.get(path).json()["scheduled"]
        assert svc._ctx.must_charge_box["rec"] is None
        assert c.post(path, json={**goal, "notify_success": 1}).status_code == 422
        assert c.post(path, json={
            **goal, "keep_until_deadline": True, "notify_success": True,
        }).status_code == 200
        first = c.get("/api/battery-plan").json()["graph"]["goal_progress"]
        assert first["original"] == preview["forecast"]
        assert first["actual"][0]["soc_pct"] == 5
        impossible = c.get(path, params={**goal, "deadline": "14:00"}).json()["preview"]
        assert impossible["state"] == "risk", impossible
        assert 5 < impossible["suggested_pct"] < 50
        assert impossible["suggested_hhmm"] in {"15:00", "16:00", "18:00"}
        assert c.get(path).json()["deadline_hhmm"] == "16:00"
        clock.instant = datetime(2026, 12, 16, 15, tzinfo=UTC)
        for signal in SIGNALS:
            fresh.mark(signal, clock.instant)
        assert not c.get(path).json()["scheduled"]
        result = c.get("/api/battery-plan").json()["graph"]["goal_progress"]
        assert result["state"] == "missed"
        assert result["original"] == first["original"]
        assert result["soc_pct"] == 5
        assert "rate_w" not in result


def test_live_monitor_replans_then_deduplicates_and_clears(tmp_path, monkeypatch):
    from ems.notify import Notifier

    sent = []

    async def capture(self, key, title, body, **kwargs):
        sent.append((key, kwargs["dedupe_key"]))

    monkeypatch.setattr(Notifier, "send", capture)
    app, clock, _, fresh = _indevolt_goal_app(tmp_path, operational=True)
    path = "/api/override/must-charge"
    with TestClient(app) as c:
        svc = app.state.control_service
        svc._settings["control.operational"] = True
        clock.instant = datetime(2026, 12, 16, 12, 46, tzinfo=UTC)
        for signal in SIGNALS:
            fresh.mark(signal, clock.instant)
        body = {"target_soc": 50, "deadline": "16:00", "keep_until_deadline": True}
        assert c.post(path, json=body).status_code == 200
        prev = svc._ctx.must_charge_box["progress"]
        assert prev["watts"] == 0
        for minute in range(7):
            if minute < 5:
                assert not sent  # first device write cycle may still be pending
            clock.instant += timedelta(minutes=1)
            for signal in SIGNALS:
                fresh.mark(signal, clock.instant)
            c.portal.call(svc.settle_resident_override, clock.instant)
        saved = svc._ctx.must_charge_box["progress"]
        assert saved["state"] == "risk"
        assert saved["reason"] == "stalled"
        entries = c.get("/api/audit").json()["entries"]
        assert any(row["category"] == "charge_goal_change" for row in entries)
        assert saved["original"] == prev["original"]
        assert svc.adaptive_cfg().resident_rate_w < 4000
        assert [x[0] for x in sent] == ["charge_goal_risk"]
        assert c.delete(path).status_code == 200
        assert svc._ctx.must_charge_box["progress"] is None
        assert svc.adaptive_cfg().resident_rate_w is None


def test_goal_success_push_is_optional_and_only_at_deadline(tmp_path, monkeypatch):
    from ems.notify import Notifier

    sent = []

    async def capture(self, key, title, body, **kwargs):
        sent.append(key)

    monkeypatch.setattr(Notifier, "send", capture)
    app, clock, _, fresh = _indevolt_goal_app(tmp_path, operational=True)
    path = "/api/override/must-charge"
    with TestClient(app) as c:
        svc = app.state.control_service
        svc._settings["control.operational"] = True
        for signal in SIGNALS:
            fresh.mark(signal, clock.instant)
        for enabled in (False, True):
            due = clock.instant + timedelta(minutes=5)
            response = c.post(path, json={
                "target_soc": 50, "deadline": due.isoformat(), "keep_until_deadline": True,
                "notify_success": enabled, "notify_risk": False,
            })
            assert response.json()["notify_success"] is enabled
            clock.instant = due
            for signal in SIGNALS:
                fresh.mark(signal, due)
            svc.current_sample(due)
            cache = svc._ctx.sample_cache
            cache["sample"] = replace(cache["sample"], soc_pct=50)
            assert not c.get(path).json()["scheduled"]
            assert not c.get(path).json()["scheduled"]
            assert sent == (["charge_goal_reached"] if enabled else [])
            assert svc._ctx.must_charge_box["progress"]["state"] == "reached"


def test_timed_goal_waits_for_evidence_without_extending_control(tmp_path):
    clock = _StepClock(_WHEN)
    app = _must_app(tmp_path, clock=clock)
    path = "/api/override/must-charge"
    with TestClient(app) as c:
        svc = app.state.control_service
        due = clock.instant + timedelta(hours=1)
        assert c.post(path, json={
            "target_soc": 50, "deadline": due.isoformat(), "keep_until_deadline": True,
        }).status_code == 200
        svc.current_sample(due - timedelta(milliseconds=10))
        clock.instant = due
        cache = svc._ctx.sample_cache
        cache["at"] = due
        assert not c.get(path).json()["scheduled"]
        rec = svc._ctx.must_charge_box["rec"]
        assert not rec.engages(due, 5) and not rec.protects(due, 50)
        clock.instant += timedelta(seconds=60)
        svc.current_sample(clock.instant)
        cache["sample"] = replace(cache["sample"], soc_pct=48)
        assert not c.get(path).json()["scheduled"]
        assert svc._ctx.must_charge_box["rec"] is None
        assert svc._ctx.must_charge_box["progress"]["state"] == "missed"


def test_goal_options_are_read_only_bounded_and_scoped(tmp_path):
    app, clock, reader, fresh = _indevolt_goal_app(tmp_path, operational=True)
    path = "/api/override/must-charge"
    with TestClient(app) as client:
        svc = app.state.control_service
        svc._settings["control.operational"] = True
        key = "planner.must_charge_max_price_eur_per_kwh"
        svc._settings[key] = 0.30
        for signal in SIGNALS:
            fresh.mark(signal, clock.instant)
        preview = client.get(path, params={"target_soc": 50, "deadline": "16:00"}).json()["preview"]
        options = {o["kind"]: o for o in preview["options"]}
        assert options["base"]["ready_at"] is None
        trial = options["higher"]
        assert trial["limit"] == .35 and trial["ready_at"]
        assert trial["forecast"][-1]["soc_pct"] >= 50
        assert trial["cost_eur"] > 0 and any(m["battery_w"] < 0 for m in trial["moments"])
        assert not client.get(path).json()["scheduled"]
        assert reader.read_keys.call_count == 1
        body = {"target_soc": 50, "deadline": trial["deadline"], "keep_until_deadline": True,
                "choice": "higher", "revision": preview["revision"], "price_limit": .35}
        for change in ({"price_limit": .36}, {"keep_until_deadline": False}, {"price_limit": True}):
            assert client.post(path, json={**body, **change}).status_code == 422
        assert client.post(path, json=body).status_code == 200
        assert client.post(path, json=body).status_code == 409
        assert svc.adaptive_cfg().resident_price_limit == .35
        assert svc.adaptive_cfg().must_charge_max_price_eur_per_kwh == .30
        assert svc._settings[key] == .30
        progress = client.get("/api/battery-plan").json()["graph"]["goal_progress"]
        assert progress["state"] == "on_track"
        assert progress["estimated_cost_eur"] == trial["cost_eur"]
        assert client.get(path, params={"target_soc": 50, "deadline": "16:00"}).json()[
            "preview"]["state"] == "risk"
        assert client.delete(path).status_code == 200
        assert svc.adaptive_cfg().resident_price_limit is None


def test_price_example_keeps_original_limit_and_live_plan(tmp_path):
    app, clock, reader, fresh = _indevolt_goal_app(tmp_path, operational=True)
    with TestClient(app) as client:
        svc = app.state.control_service
        svc._settings["control.operational"] = True
        key = "planner.must_charge_max_price_eur_per_kwh"
        svc._settings[key] = 0.30
        for signal in SIGNALS:
            fresh.mark(signal, clock.instant)
        assert client.post("/api/override/must-charge", json={
            "target_soc": 50, "deadline": "16:00", "keep_until_deadline": True,
        }).status_code == 200
        # Only the startup probe. The comparison itself does not query the driver.
        assert reader.read_keys.call_count == 1
        goal = client.get("/api/battery-plan").json()["graph"]["goal_progress"]
        assert goal["state"] == "risk" and goal["reason"] == "price", goal
        example = goal["price_example"]
        assert example["current_limit"] == 0.30 and example["example_limit"] == 0.35
        assert example["moment"]["grid_w"] > 0
        assert example["moment"]["battery_w"] < 0
        assert example["ready_at"] < goal["deadline"]
        assert example["forecast"][-1]["soc_pct"] >= 50
        assert example["import_delta_kwh"] > 0 and example["cost_delta_eur"] > 0
        assert svc._settings[key] == 0.30
        deadline = datetime.fromisoformat(goal["deadline"])
        assert not any(s.intent == BatteryIntent.GRID_CHARGE_TO_TARGET
                       for s in svc.current_plan(clock.instant)[2].slots if s.start < deadline)
        assert client.get("/api/battery-plan").json()["graph"]["goal_progress"] == goal
        assert client.delete("/api/override/must-charge").status_code == 200
        assert not client.get("/api/battery-plan").json()["graph"].get("goal_progress")


def test_nightly_full_persists_without_creating_or_replacing_a_once_only_goal(tmp_path):
    key = "strategy.nightly_full"
    path = "/api/override/must-charge"
    with TestClient(_must_app(tmp_path)) as client:
        body = client.get("/api/settings").json()
        assert body["values"][key] is False
        assert any(f["key"] == key and f["group"] == "strategy" for f in body["schema"])
        assert client.post("/api/settings", json={key: True}).status_code == 200
        assert client.get("/api/strategy").json()["nightly_full"] is True
        assert not client.get(path).json()["scheduled"]
    app = _must_app(tmp_path)
    with TestClient(app) as client:
        svc = app.state.control_service
        assert svc.current_plan(_WHEN)[2].nightly_full
        assert client.post(path, json={
            "target_soc": 80, "deadline": "07:00", "keep_until_deadline": True,
        }).status_code == 200
        assert not svc.current_plan(_WHEN)[2].nightly_full
        assert client.get(path).json()["target_soc"] == 80
        assert client.delete(path).status_code == 200
        assert svc.current_plan(_WHEN)[2].nightly_full
        assert client.post("/api/settings", json={key: False}).status_code == 200
        assert not svc.current_plan(_WHEN)[2].nightly_full
        assert client.get("/api/strategy").json()["mode"] == "auto"


def test_nightly_full_keeps_the_started_block_across_five_minute_updates(tmp_path):
    clock = _StepClock(_WHEN)
    fresh = FreshnessTracker()
    fresh.register(*SIGNALS)
    app = _must_app(tmp_path, clock=clock, freshness=fresh)
    with TestClient(app) as client:
        svc = app.state.control_service
        assert client.post("/api/settings", json={"strategy.nightly_full": True}).is_success
        soc = 5.0
        phases = []
        watts = 0.0
        for minute in range(4, 480, 5):
            clock.instant = now = _WHEN + timedelta(minutes=minute)
            for signal in SIGNALS:
                fresh.mark(signal, now)
            svc.current_sample(now)
            cache = svc._ctx.sample_cache
            cache["sample"] = replace(
                cache["sample"], soc_pct=soc, battery_power_w=-watts,
                grid_power_w=300 + watts, solar_power_w=0, ev_power_w=0,
            )
            cache["soc_at"] = now
            intent, reason, _, target, power, _, _ = svc.effective_intent(now)
            if not phases or phases[-1] != intent:
                phases.append(intent)
            watts = 0
            if intent == BatteryIntent.GRID_CHARGE_TO_TARGET:
                assert target == 100
                svc._persist_charge_commitment(now, target, power, reason)
                soc = min(target, soc + power * 0.9**0.5 * min(5, 480 - minute) / 600 / 10.8)
                watts = power if soc < target else 0
        assert soc == 100
        assert phases == [BatteryIntent.HOLD_RESERVE, BatteryIntent.GRID_CHARGE_TO_TARGET,
                          BatteryIntent.HOLD_RESERVE]


def _nightly_app(tmp_path, *, horizon_slots=None, now=_WHEN - timedelta(minutes=75)):
    clock = _StepClock(now)
    fresh = FreshnessTracker()
    fresh.register(*SIGNALS)
    for signal in SIGNALS:
        fresh.mark(signal, now)
    source = Mock(spec=MockSource)
    source.read.return_value = replace(
        MockSource().read(), soc_pct=60., battery_power_w=0, ev_power_w=0, solar_power_w=0,
        grid_power_w=300,
    )
    prices = MockPriceSource(_AMS, clock=clock.now_utc, horizon_slots=horizon_slots)
    return _must_app(tmp_path, clock=clock, freshness=fresh, price_source=prices, source=source)


def test_nightly_preview_before_2300_leaves_live_plan_and_override_alone(tmp_path):
    app = _nightly_app(tmp_path)
    now = _WHEN - timedelta(minutes=75)
    with TestClient(app) as c:
        assert c.post("/api/settings", json={
            "strategy.nightly_full": True, "strategy.mode": "winter",
        }).is_success
        svc = app.state.control_service
        before = svc.current_plan(now)[2]
        assert not before.nightly_full
        plan = c.get("/api/battery-plan").json()
        story = c.get("/api/energy-story?window=next").json()
        forecast = c.get("/api/energy-forecast").json()
        due = (_WHEN + timedelta(hours=8)).isoformat()
        for result in (plan, story, forecast):
            assert result["target_soc_pct"] == 100
            assert result["target_deadline"] == due
        graph = plan["graph"]
        night = graph["nightly"]
        assert night["state"] == "planned" and night["projected_pct"] == 100
        assert night["watch_only"] and night["deadline"] == due
        assert all(p["soc_pct"] == 100 for p in graph["target_line"])
        assert "charge_goal" not in graph
        assert not c.get("/api/override/must-charge").json()["active"]
        assert svc.current_plan(now)[2] == before
        block, = night["windows"]
        start, end = (datetime.fromisoformat(block[k]) for k in ("start", "end"))
        assert _WHEN <= start < end <= datetime.fromisoformat(due)
        buys = [s for s in story["slots"] if start <= datetime.fromisoformat(s["start"]) < end]
        assert buys and all(s["action"] == "grid_charge" for s in buys)
        assert all(s["eur_per_kwh"] == .08 for s in buys)
        assert buys[-1]["soc_pct"] == 100
        assert c.post("/api/settings", json={"strategy.nightly_full": False}).is_success
        assert "nightly" not in c.get("/api/battery-plan").json()["graph"]


def test_nightly_preview_does_not_invent_missing_prices(tmp_path):
    with TestClient(_nightly_app(tmp_path, horizon_slots=96)) as c:
        assert c.post("/api/settings", json={"strategy.nightly_full": True}).is_success
        night = c.get("/api/battery-plan").json()["graph"]["nightly"]
        assert night["state"] == "pending" and not night.get("windows")
        story = c.get("/api/energy-story?window=next").json()
        assert story["on_track"]["status"] == "unknown"
        assert all(datetime.fromisoformat(s["start"]) < _WHEN for s in story["slots"])


def test_nightly_preview_respects_ceiling_and_one_time_goal(tmp_path):
    with TestClient(_nightly_app(tmp_path)) as c:
        assert c.post("/api/settings", json={
            "strategy.nightly_full": True, "planner.must_charge_max_price_eur_per_kwh": .01,
        }).is_success
        plan = c.get("/api/battery-plan").json()
        night = plan["graph"]["nightly"]
        assert night["state"] == "limited" and not night["windows"]
        assert night["projected_pct"] < 100 and plan["status"] == "behind_target"
        assert c.post("/api/override/must-charge", json={
            "target_soc": 80, "deadline": "07:00",
        }).is_success
        graph = c.get("/api/battery-plan").json()["graph"]
        assert "nightly" not in graph
        assert graph["charge_goal"]["target_soc_pct"] == 80


def test_nightly_preview_only_counts_minutes_remaining(tmp_path):
    now = _WHEN + timedelta(hours=7, minutes=55)
    with TestClient(_nightly_app(tmp_path, now=now)) as c:
        assert c.post("/api/settings", json={"strategy.nightly_full": True}).is_success
        night = c.get("/api/battery-plan").json()["graph"]["nightly"]
        assert night["state"] == "limited" and 60 < night["projected_pct"] < 64
        assert night["windows"] == [{"start": now.isoformat(), "end": night["deadline"]}]


def test_nightly_preview_across_both_clock_changes(tmp_path):
    for date, hours in (("2026-03-28", 7), ("2026-10-24", 9)):
        day = tmp_path / date
        day.mkdir()
        start = datetime.fromisoformat(date + "T23:00:00").replace(tzinfo=_AMS).astimezone(UTC)
        with TestClient(_nightly_app(day, now=start - timedelta(hours=1))) as c:
            assert c.post("/api/settings", json={"strategy.nightly_full": True}).is_success
            night = c.get("/api/battery-plan").json()["graph"]["nightly"]
            assert night["deadline"] == (start + timedelta(hours=hours)).isoformat()
            assert night["state"] == "planned"
            assert c.post("/api/override", json={
                "intent": "hold_reserve", "minutes": 30,
            }).is_success
            assert "nightly" not in c.get("/api/battery-plan").json()["graph"]


def test_battery_options_preview_uses_real_plan_and_keeps_override(tmp_path):
    with TestClient(_nightly_app(tmp_path)) as c:
        path = "/api/battery-options"
        full = c.get(path + "?mode=full").json()
        assert full["saved"]["mode"] == "auto"
        plan = full["preview"]
        assert plan["state"] == "planned" and plan["pct"] == 100
        assert plan["kwh"] > 0 and plan["cost"] > 0
        assert any(p["buy"] for p in plan["points"])
        assert plan["points"][-1]["time"] == "07:00"
        assert not c.get("/api/strategy").json()["nightly_full"]
        safe = c.get(path + "?mode=safe&value=75").json()
        assert safe["preview"]["pct"] == 75
        assert safe["trial"]
        cheap = c.get(path + "?mode=cheap&value=11").json()["preview"]
        assert cheap["pct"] == 100
        assert {p["price"] for p in cheap["points"] if p["buy"]} == {0.08}
        room = c.get(path + "?mode=room").json()["preview"]
        assert room["kwh"] == 0 and not any(p["buy"] for p in room["points"])
        assert c.post("/api/override/must-charge", json={
            "target_soc": 80, "deadline": "07:00",
        }).is_success
        with_goal = c.get(path + "?mode=full").json()
        assert with_goal["goal"]["pct"] == 80
        assert with_goal["preview"] == with_goal["current"]


def test_program_trial_logged_once_without_dispatch_or_preview_side_effects(tmp_path, caplog):
    import logging

    app = _nightly_app(tmp_path, now=_WHEN)
    with TestClient(app) as c:
        svc = app.state.control_service
        before = svc.build_plan_now(_WHEN)[2]
        path = "/api/battery-options"
        current = c.get(path).json()
        trial = dict(current["saved"], mode="safe", value=85, revision=current["revision"])
        assert c.post(path, json=trial).is_success
        with caplog.at_level(logging.INFO, logger="ems.recorder"):
            assert c.get(path).json()["preview"]["pct"] == 85
            assert "Battery trial" not in caplog.text
            for _ in range(2):
                live = svc.build_plan_now(_WHEN)[2]
                assert live.slots == before.slots and not live.nightly_full
            assert caplog.text.count("Battery trial (no writes)") == 1
            assert "target=85" in caplog.text


def test_battery_comparison_keeps_running_window_only_on_current_plan(tmp_path, monkeypatch):
    app = _nightly_app(tmp_path, now=_WHEN)
    with TestClient(app) as c:
        assert c.post("/api/settings", json={"strategy.nightly_full": True}).is_success
        svc = app.state.control_service
        due = _WHEN + timedelta(hours=8)
        cfg = replace(svc.adaptive_cfg(), nightly_commitment_deadline=due)
        monkeypatch.setattr(svc, "adaptive_cfg", lambda: cfg)
        build = Mock(wraps=svc.build_plan_now)
        monkeypatch.setattr(svc, "build_plan_now", build)
        response = c.get("/api/battery-options?mode=safe&value=80")
        assert response.is_success
        current, draft = [call.kwargs["preview_config"] for call in build.call_args_list]
        assert current.nightly_commitment_deadline == due
        assert draft.nightly_commitment_deadline is None


def test_expired_goal_does_not_hide_the_overnight_program(tmp_path):
    from ems.control.override_must_charge import MustChargeOverride

    app = _nightly_app(tmp_path, now=_WHEN)
    with TestClient(app) as c:
        assert c.post("/api/settings", json={"strategy.nightly_full": True}).is_success
        svc = app.state.control_service
        svc._ctx.must_charge_box["rec"] = MustChargeOverride(
            80, _WHEN, _WHEN - timedelta(hours=1), _WHEN, keep_until_deadline=True,
        )
        result = c.get("/api/battery-options").json()
        assert result["goal"] is None
        assert result["current"]["target"] == 100
        assert c.get("/api/battery-plan").json()["graph"]["nightly"]["state"] == "planned"
