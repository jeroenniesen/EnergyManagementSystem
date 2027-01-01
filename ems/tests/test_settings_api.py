from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from ems.control.mode_controller import ModeController
from ems.lifecycle import Lifecycle
from ems.sources.battery import MockBatteryDriver
from ems.sources.forecast import MockSolarForecastSource
from ems.sources.mock import MockSource
from ems.sources.prices import MockPriceSource
from ems.storage.settings import SettingsStore
from ems.web.api import create_app


def _app(tmp_path, **kw):
    return create_app(
        MockSource(), dry_run=True, dev_mode="mock",
        settings_store=SettingsStore(str(tmp_path / "ems.sqlite")), **kw,
    )


def _live_app(tmp_path, **kw):
    return create_app(
        MockSource(), dry_run=True, dev_mode="live",
        settings_store=SettingsStore(str(tmp_path / "ems.sqlite")), **kw,
    )


def test_get_settings_returns_schema_and_defaults(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        b = c.get("/api/settings").json()
    assert any(f["key"] == "ui.theme" for f in b["schema"])
    assert b["values"]["ui.theme"] == "auto"  # default until changed
    assert b["values"]["planner.charge_slots"] == 12


def test_limits_distinguish_configured_from_effective(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        initial = c.get("/api/settings").json()
        assert initial["configured_limits"] == []
        assert initial["installation_admin"] is True
        assert c.post("/api/settings", json={"ev.circuit_a": 16}).status_code == 200
        saved = c.get("/api/settings").json()
        assert saved["configured_limits"] == ["ev.circuit_a"]
        assert saved["values"]["ev.circuit_a"] == 16
        assert saved["values"]["ev.charger_kw"] == initial["values"]["ev.charger_kw"]


def test_stale_circuit_does_not_replace_another_admin_change(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        headers = {"X-EMS-Expected-Limits": '{"ev.circuit_a":null}'}
        result = c.post("/api/settings", json={"ev.circuit_a": 16}, headers=headers)
        assert result.status_code == 200
        other = c.post("/api/settings", json={"ev.circuit_a": 20}, headers=headers)
        assert other.status_code == 409
        assert c.get("/api/settings").json()["values"]["ev.circuit_a"] == 16
        headers = {"X-EMS-Expected-Limits": '{"ev.circuit_a":16,"prices.tibber_token":null}'}
        result = c.post("/api/settings", json={"ev.circuit_a": 13}, headers=headers)
        assert result.status_code == 422


def test_live_get_settings_disables_mock_forecast_provider(tmp_path):
    with TestClient(_live_app(tmp_path)) as c:
        row = next(
            f for f in c.get("/api/settings").json()["schema"]
            if f["key"] == "solar.forecast_provider"
        )
    assert "mock" in row["disabled_options"]


def test_live_post_mock_forecast_provider_returns_422(tmp_path):
    with TestClient(_live_app(tmp_path)) as c:
        r = c.post("/api/settings", json={"solar.forecast_provider": "mock"})
    assert r.status_code == 422
    assert "solar.forecast_provider" in r.json()["errors"]


def test_live_persisted_mock_forecast_degrades_alerts(tmp_path):
    store = SettingsStore(str(tmp_path / "ems.sqlite"))
    import asyncio

    async def _seed():
        await store.init()
        await store.set_many({"solar.forecast_provider": "mock"})

    asyncio.run(_seed())
    with TestClient(
        create_app(
            MockSource(), dry_run=True, dev_mode="live", settings_store=store,
            solar_forecast=MockSolarForecastSource(ZoneInfo("Europe/Amsterdam")),
        ),
    ) as c:
        body = c.get("/api/alerts").json()
    keys = {a["key"] for a in body["alerts"]}
    assert "live_mock_forecast_provider" in keys
    assert body["data_quality"] != "complete"


def test_live_mock_forecast_stays_gated_after_provider_save_until_restart(tmp_path):
    """#242 high: save Forecast.Solar clears the key but not the running Mock source."""
    from datetime import UTC, datetime

    from ems.freshness import FreshnessTracker
    from ems.sense import SIGNALS

    store = SettingsStore(str(tmp_path / "ems.sqlite"))
    import asyncio

    async def _seed():
        await store.init()
        await store.set_many({"solar.forecast_provider": "mock"})

    asyncio.run(_seed())
    now = datetime(2026, 7, 29, 10, 0, tzinfo=UTC)
    fresh = FreshnessTracker()
    for sig in (*SIGNALS, "prices", "forecast"):
        fresh.register(sig)
        fresh.mark(sig, now)
    with TestClient(
        create_app(
            MockSource(),
            dry_run=True,
            dev_mode="live",
            settings_store=store,
            solar_forecast=MockSolarForecastSource(ZoneInfo("Europe/Amsterdam")),
            freshness=fresh,
        ),
    ) as c:
        # Operator follows the alert and picks a real provider (restart_pending).
        r = c.post("/api/settings", json={"solar.forecast_provider": "forecast_solar"})
        assert r.status_code == 200
        assert r.json()["values"]["solar.forecast_provider"] == "forecast_solar"
        body = c.get("/api/alerts").json()
        keys = {a["key"] for a in body["alerts"]}
        assert "live_mock_forecast_provider" in keys
        assert body["data_quality"] != "complete"
        diag = c.get("/api/diagnostics").json()
        forecast_row = next(x for x in diag["checks"] if x["key"] == "forecast")
        assert forecast_row["status"] == "warn"
        assert "demo curve" in forecast_row["detail"].lower()


def test_post_settings_persists_and_is_reflected(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        r = c.post("/api/settings", json={"ui.theme": "dark", "planner.charge_slots": 8})
        assert r.status_code == 200
        assert r.json()["values"]["ui.theme"] == "dark"
        assert c.get("/api/settings").json()["values"]["planner.charge_slots"] == 8


def test_settings_cache_keyset_stable_across_post_no_transient_empty(tmp_path):
    # The effective-config cache is updated IN PLACE with a full-keyset dict (never clear()+update),
    # so a concurrent threadpool GET can never observe a missing key / empty dict — the KeyError/500
    # race. True concurrency isn't cheap to unit-test deterministically (a sequential GET after the
    # POST completes always sees the settled cache); instead we assert the invariant the fix
    # guarantees: the exposed keyset never shrinks across a settings POST.
    with TestClient(_app(tmp_path)) as c:
        before = set(c.get("/api/settings").json()["values"])
        assert before  # a full keyset exists before any write
        r = c.post("/api/settings", json={"ui.theme": "dark"})
        assert r.status_code == 200
        after = set(c.get("/api/settings").json()["values"])
    assert before <= after  # no key ever disappears (superset)
    assert before == after  # in fact the keyset is identical — nothing added or removed


def test_post_settings_survives_restart(tmp_path):
    # A second app on the same DB must load the persisted value (real persistence, not memory).
    with TestClient(_app(tmp_path)) as c:
        c.post("/api/settings", json={"ui.theme": "light"})
    with TestClient(_app(tmp_path)) as c2:
        assert c2.get("/api/settings").json()["values"]["ui.theme"] == "light"


def test_post_invalid_settings_returns_422_and_does_not_persist(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        r = c.post("/api/settings", json={"ui.theme": "neon", "planner.charge_slots": 8})
        assert r.status_code == 422
        assert "ui.theme" in r.json()["errors"]
        # Whole payload rejected — the valid key must NOT have been saved either.
        assert c.get("/api/settings").json()["values"]["planner.charge_slots"] == 12


def test_secret_token_is_masked_in_get_and_post_responses(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        post = c.post("/api/settings", json={"prices.tibber_token": "super-secret-token"})
        assert post.status_code == 200
        # The POST response must NOT echo the stored token back.
        assert post.json()["values"]["prices.tibber_token"] == ""
        assert post.json()["values"]["prices.tibber_token.__set"] is True
        got = c.get("/api/settings").json()["values"]
        assert got["prices.tibber_token"] == ""  # GET also masks
        assert got["prices.tibber_token.__set"] is True
        # A blank token submission keeps the stored one (no clobber).
        c.post("/api/settings", json={"prices.tibber_token": ""})
        assert c.get("/api/settings").json()["values"]["prices.tibber_token.__set"] is True


def test_post_flags_restart_required_for_connection_settings(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        # A connection/operational setting needs a restart to take effect.
        # (safe direction — turning control ON is gated by the go-live checklist, see
        # test_go_live.py)
        r = c.post("/api/settings", json={"control.operational": False})
        assert r.json()["restart_required"] is True
        # A live setting does not.
        r2 = c.post("/api/settings", json={"ui.theme": "dark"})
        assert r2.json()["restart_required"] is False


def test_post_settings_without_store_returns_503():
    app = create_app(MockSource(), dry_run=True, dev_mode="mock")  # no settings_store
    r = TestClient(app).post("/api/settings", json={"ui.theme": "dark"})
    assert r.status_code == 503


def test_control_settings_applied_to_controller_live(tmp_path):
    import asyncio

    db = str(tmp_path / "ems.sqlite")
    store = SettingsStore(db)
    asyncio.run(store.init())
    # Grandfather armed: true→true on POST keeps the combined payload valid under #339 gate.
    asyncio.run(store.set_many({"control.allow_export_discharge": True}))
    controller = ModeController(MockBatteryDriver(), Lifecycle(dry_run=True), dry_run=True)
    app = create_app(
        MockSource(), dry_run=True, dev_mode="mock",
        settings_store=SettingsStore(db),
        controller=controller,
    )
    with TestClient(app) as c:
        c.post("/api/settings", json={"control.max_switches_per_day": 3,
                                      "control.max_commitment_switches_per_day": 8,
                                      "control.allow_export_discharge": True})
        assert controller.max_switches_per_day == 3
        assert controller.max_commitment_switches_per_day == 8
        assert controller.allow_export_discharge is True


def test_commitment_switch_cap_rejects_out_of_bounds_and_leaves_controller(tmp_path):
    controller = ModeController(MockBatteryDriver(), Lifecycle(dry_run=True), dry_run=True)
    app = _app(tmp_path, controller=controller)
    with TestClient(app) as c:
        r = c.post("/api/settings", json={"control.max_commitment_switches_per_day": 1})
        assert r.status_code == 422
        assert "control.max_commitment_switches_per_day" in r.json()["errors"]
        r = c.post("/api/settings", json={"control.max_commitment_switches_per_day": 13})
        assert r.status_code == 422
        assert "control.max_commitment_switches_per_day" in r.json()["errors"]
    assert controller.max_commitment_switches_per_day == 6


def test_battery_power_settings_applied_to_controller_driver_live(tmp_path):
    driver = MockBatteryDriver()
    controller = ModeController(driver, Lifecycle(dry_run=True), dry_run=True)
    app = _app(tmp_path, controller=controller)
    with TestClient(app) as c:
        r = c.post("/api/settings", json={
            "battery.max_charge_w": 4800.0,
            "battery.max_discharge_w": 3600.0,
        })
        assert r.status_code == 200
    cap = driver.probe()
    assert cap.max_charge_w == 4800.0
    assert cap.max_discharge_w == 3600.0


def test_safety_limits_reject_unsafe_values_and_leave_controller_safe(tmp_path):
    # The dwell floor (60s), the switch-cap ceiling (20) and the bool-only export flag must all
    # reject bad values via POST and leave the live controller at its safe defaults.
    controller = ModeController(MockBatteryDriver(), Lifecycle(dry_run=True), dry_run=True)
    app = _app(tmp_path, controller=controller)
    with TestClient(app) as c:
        r = c.post("/api/settings", json={
            "control.min_dwell_seconds": 0,          # below the 60s floor
            "control.max_switches_per_day": 48,       # above the 20 ceiling
            "control.allow_export_discharge": 1,      # not a real bool
        })
        assert r.status_code == 422
        errs = r.json()["errors"]
        assert {"control.min_dwell_seconds", "control.max_switches_per_day",
                "control.allow_export_discharge"} <= set(errs)
    # Rejected payload must not have mutated the controller's safe defaults.
    assert controller.allow_export_discharge is False
    assert controller.max_switches_per_day == 10
    assert controller.min_dwell.total_seconds() == 600.0


def test_planner_settings_change_the_plan(tmp_path):
    # Planner economics drive the WINTER arbitrage plan; pin the strategy so the season doesn't
    # decide. With an impossibly large risk margin, no trade clears break-even -> all self-consume.
    app = _app(tmp_path, price_source=MockPriceSource(ZoneInfo("Europe/Amsterdam")))
    with TestClient(app) as c:
        c.post("/api/settings", json={"strategy.mode": "winter",
                                      "planner.risk_margin_eur_per_kwh": 0.5})
        plan = c.get("/api/plan").json()
    assert all(s["intent"] == "allow_self_consumption" for s in plan["slots"])


def test_charge_need_reflects_battery_settings(tmp_path):
    # MockSource SoC = 55%. Defaults give a deficit; shrinking the overnight load flips on_track.
    with TestClient(_app(tmp_path)) as c:
        base = c.get("/api/charge-need").json()
        assert base["current_soc_pct"] == 55.0
        assert base["on_track"] is False
        c.post("/api/settings", json={"battery.overnight_load_kwh": 0.0,
                                      "battery.night_reserve_kwh": 0.0})
        relaxed = c.get("/api/charge-need").json()
    assert relaxed["on_track"] is True  # now only the reserve floor is needed
    assert relaxed["target_kwh"] < base["target_kwh"]


def test_plan_preview_shows_impact_of_proposed_settings(tmp_path):
    # A huge risk margin makes no trade clear break-even -> the proposed plan has 0 charge slots,
    # while the current (default) plan still trades. The preview returns both for a before/after.
    app = _app(tmp_path, price_source=MockPriceSource(ZoneInfo("Europe/Amsterdam")))
    with TestClient(app) as c:
        r = c.post("/api/plan-preview", json={"planner.risk_margin_eur_per_kwh": 0.5})
        assert r.status_code == 200
        b = r.json()
        assert b["current"]["charge_slots"] >= 0
        assert b["proposed"]["charge_slots"] == 0  # nothing clears break-even with a 0.5 margin
        assert b["proposed"]["discharge_slots"] == 0
        assert "summary" in b["current"] and "savings_eur" in b["proposed"]


def test_site_settings_reshape_the_forecast(tmp_path):
    # Raising kWp lifts the forecast; rotating the array away from south lowers it — live.
    app = _app(tmp_path, solar_forecast=MockSolarForecastSource(ZoneInfo("Europe/Amsterdam")))
    with TestClient(app) as c:
        base = c.get("/api/forecast").json()["today_kwh_p50"]
        c.post("/api/settings", json={"site.kwp": 9.0})
        bigger = c.get("/api/forecast").json()["today_kwh_p50"]
        c.post("/api/settings", json={"site.kwp": 9.0, "site.azimuth": 120.0, "site.tilt": 5.0})
        rotated = c.get("/api/forecast").json()["today_kwh_p50"]
    assert bigger > base
    assert rotated < bigger  # same kWp, worse orientation


def test_grid_fuse_preset_persists_watt_ceiling(tmp_path):
    """#197: choosing 3×25 in Settings persists fuse + 17250 W and clears the diagnostics CHECK."""
    with TestClient(_app(tmp_path)) as c:
        assert c.get("/api/settings").json()["values"]["control.grid_fuse"] == "unset"
        r = c.post("/api/settings", json={"control.grid_fuse": "3x25"})
        assert r.status_code == 200
        vals = r.json()["values"]
        assert vals["control.grid_fuse"] == "3x25"
        assert vals["control.grid_limit_w"] == 17250.0
        # Survives reload from the same DB.
    with TestClient(_app(tmp_path)) as c2:
        vals = c2.get("/api/settings").json()["values"]
        assert vals["control.grid_fuse"] == "3x25"
        assert vals["control.grid_limit_w"] == 17250.0
        checks = c2.get("/api/diagnostics").json()["checks"]
        assert not any(x["key"] == "grid_fuse" for x in checks)


def test_grid_fuse_custom_persists_watts(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        r = c.post(
            "/api/settings",
            json={"control.grid_fuse": "custom", "control.grid_limit_w": 20000},
        )
        assert r.status_code == 200
        vals = r.json()["values"]
        assert vals["control.grid_fuse"] == "custom"
        assert vals["control.grid_limit_w"] == 20000.0


def test_export_price_model_save_sets_confirmed_and_audits(tmp_path):
    """#341 / F-11: banner buttons / Settings export enum persist confirmed + audit keys.
    Pinned before 1 Jan 2027: saldering can't be chosen after that date."""
    from datetime import UTC, datetime

    from ems.clock import FrozenClock
    from ems.storage.audit import AuditStore

    db = str(tmp_path / "ems.sqlite")
    audit = AuditStore(db)
    app = create_app(
        MockSource(), dry_run=True, dev_mode="mock",
        settings_store=SettingsStore(db), audit_store=audit,
        clock=FrozenClock(datetime(2026, 12, 13, 12, tzinfo=UTC)),
    )
    with TestClient(app) as c:
        vals = c.get("/api/settings").json()["values"]
        assert vals["prices.export_model_confirmed"] is False
        assert vals["prices.export_price_model"] == "spot_minus_tax"
        r = c.post("/api/settings", json={"prices.export_price_model": "net_metering"})
        assert r.status_code == 200
        body = r.json()["values"]
        assert body["prices.export_price_model"] == "net_metering"
        assert body["prices.export_model_confirmed"] is True
        entries = c.get("/api/audit").json()["entries"]
    config_rows = [e for e in entries if e["category"] == "config_change"]
    assert config_rows
    keys = config_rows[-1]["detail"]["keys"]
    assert "prices.export_price_model" in keys
    assert "prices.export_model_confirmed" in keys
    with TestClient(app) as c2:
        r2 = c2.post("/api/settings", json={"prices.export_price_model": "spot_minus_tax"})
        assert r2.status_code == 200
        assert r2.json()["values"]["prices.export_price_model"] == "spot_minus_tax"
        assert r2.json()["values"]["prices.export_model_confirmed"] is True
        entries2 = c2.get("/api/audit").json()["entries"]
    keys2 = [e for e in entries2 if e["category"] == "config_change"][-1]["detail"]["keys"]
    assert "prices.export_price_model" in keys2
    assert "prices.export_model_confirmed" in keys2


def test_stored_export_model_stays_unconfirmed_until_save(tmp_path):
    """#341: a persisted export model is not a confirmation until POST /api/settings."""
    import asyncio

    db = str(tmp_path / "ems.sqlite")
    store = SettingsStore(db)

    async def _seed():
        await store.init()
        await store.set_many({
            "prices.export_price_model": "net_metering",
            "prices.export_model_confirmed": False,
        })

    asyncio.run(_seed())
    from datetime import UTC, datetime

    from ems.clock import FrozenClock

    # Pinned before 1 Jan 2027: after it EMS switches a stored net_metering away at boot.
    app = create_app(
        MockSource(), dry_run=True, dev_mode="mock", settings_store=store,
        clock=FrozenClock(datetime(2026, 12, 13, 12, tzinfo=UTC)),
    )
    with TestClient(app) as c:
        vals = c.get("/api/settings").json()["values"]
        assert vals["prices.export_price_model"] == "net_metering"
        assert vals["prices.export_model_confirmed"] is False
        r = c.post("/api/settings", json={
            "prices.export_price_model": "spot_minus_tax",
            "prices.export_model_confirmed": True,
        })
        assert r.status_code == 200
        body = r.json()["values"]
        assert body["prices.export_price_model"] == "spot_minus_tax"
        assert body["prices.export_model_confirmed"] is True


def test_solar_confidence_post_audits_and_invalidates_plan_cache(tmp_path):
    """#337 / F-36: the digest button is POST /api/settings for exactly one key. That path audits
    config_change and drops the memoized plan so the next cycle replans. Arming floors stay put."""
    from ems.storage.audit import AuditStore

    db = str(tmp_path / "ems.sqlite")
    audit = AuditStore(db)
    app = create_app(
        MockSource(), dry_run=True, dev_mode="mock",
        settings_store=SettingsStore(db), audit_store=audit,
    )
    calls: list[str] = []
    service = app.state.control_service
    original = service.invalidate_cycle_caches

    def spy() -> None:
        calls.append("invalidate")
        original()

    service.invalidate_cycle_caches = spy
    with TestClient(app) as c:
        before = c.get("/api/settings").json()["values"]
        r = c.post("/api/settings", json={"planner.solar_confidence": 70})
        assert r.status_code == 200
        vals = r.json()["values"]
        assert vals["planner.solar_confidence"] == 70.0
        assert vals["control.dry_run"] == before["control.dry_run"]
        assert vals["control.operational"] == before["control.operational"]
        assert calls == ["invalidate"]
        entries = c.get("/api/audit").json()["entries"]
    config_rows = [e for e in entries if e["category"] == "config_change"]
    assert config_rows[-1]["detail"]["keys"] == ["planner.solar_confidence"]


def test_whatif_apply_header_rejects_keys_outside_the_allow_list(tmp_path):
    """#337 / F-38: X-EMS-Whatif-Apply narrows POST /api/settings. A key outside
    WHATIF_ALLOWED_KEYS — including the arming floors — is 422 and writes nothing."""
    with TestClient(_app(tmp_path)) as c:
        before = c.get("/api/settings").json()["values"]
        header = {"X-EMS-Whatif-Apply": "1"}
        for payload in (
            {"control.dry_run": False},
            {"control.operational": True},
            {"battery.usable_kwh": 20.0},
            {"planner.solar_confidence": 60, "control.dry_run": False},
            {},
        ):
            r = c.post("/api/settings", json=payload, headers=header)
            assert r.status_code == 422, payload
        after = c.get("/api/settings").json()["values"]
        assert after["planner.solar_confidence"] == before["planner.solar_confidence"]
        assert after["control.dry_run"] == before["control.dry_run"]
        assert after["control.operational"] == before["control.operational"]
        ok = c.post(
            "/api/settings",
            json={"planner.solar_confidence": 60, "battery.min_reserve_soc": 30},
            headers=header,
        )
        assert ok.status_code == 200
        saved = ok.json()["values"]
        assert saved["planner.solar_confidence"] == 60.0
        assert saved["battery.min_reserve_soc"] == 30.0
        assert saved["control.dry_run"] == before["control.dry_run"]
        assert saved["control.operational"] == before["control.operational"]


def test_reader_post_settings_is_403_for_digest_and_whatif_payloads(tmp_path):
    """#337 AC3: a reader can view settings but both one-click applies are POST /api/settings."""
    import asyncio

    from ems.authn import hash_password
    from ems.storage.auth import AuthStore

    db = str(tmp_path / "ems.sqlite")
    auth = AuthStore(db)

    async def seed():
        await auth.init()
        await auth.create_user("rdr", hash_password("pw12345678"), "reader")
        await auth.close()

    asyncio.run(seed())
    app = create_app(
        MockSource(), dry_run=True, dev_mode="mock",
        settings_store=SettingsStore(db), auth_store=AuthStore(db),
    )
    with TestClient(app) as c:
        login = c.post("/api/auth/login", json={"username": "rdr", "password": "pw12345678"})
        assert login.status_code == 200
        headers = {"Authorization": f"Bearer {login.json()['token']}"}
        assert c.get("/api/settings", headers=headers).status_code == 200
        digest = c.post(
            "/api/settings", json={"planner.solar_confidence": 70}, headers=headers,
        )
        assert digest.status_code == 403
        whatif = c.post(
            "/api/settings",
            json={"planner.negative_price_soak": True},
            headers={**headers, "X-EMS-Whatif-Apply": "1"},
        )
        assert whatif.status_code == 403
        vals = c.get("/api/settings", headers=headers).json()["values"]
        assert vals["planner.solar_confidence"] == 80.0
        assert vals["planner.negative_price_soak"] is False


def test_installation_diagnostics_only_reports_known_measurements(tmp_path):
    from datetime import UTC, datetime, timedelta

    from ems.freshness import FreshnessTracker

    tracker = FreshnessTracker()
    tracker.register("solar", "ev")
    now = datetime.now(UTC)
    tracker.mark("grid", now)
    tracker.mark("ev", now - timedelta(hours=1))
    tracker.mark("prices", now)
    with TestClient(_app(tmp_path, freshness=tracker)) as client:
        response = client.get("/api/settings/diagnostics")
        assert response.status_code == 200
        data = response.json()
        assert data["version"] and data["checked_at"]
        signals = data["signals"]
        assert signals["grid"]["state"] == "fresh"
        assert signals["ev"]["state"] == "stale"
        assert signals["ev"]["updated_at"]
        assert signals["solar"]["updated_at"] is None
        assert "prices" not in signals and "values" not in data
