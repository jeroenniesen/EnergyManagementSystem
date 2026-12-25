import asyncio

import pytest
from fastapi.testclient import TestClient

from ems.domain import RawSample
from ems.load_model import reconstruct
from ems.sources.mock import MockSource
from ems.storage.history import HistoryStore
from ems.web.api import create_app


def _client():
    return TestClient(create_app(MockSource(), dry_run=True, dev_mode="mock"))


def test_health_live():
    r = _client().get("/health/live")
    assert r.status_code == 200
    assert r.json()["status"] == "alive"


def test_health_ready_is_minimal_public_probe():
    # #237: unauthenticated /health/ready is status-only (no armed-vs-watching leak).
    r = _client().get("/health/ready")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] in ("ready", "starting")
    assert set(body) == {"status"}


def test_status_reconstructs_house_load():
    r = _client().get("/api/status")
    assert r.status_code == 200
    body = r.json()
    assert body["house_load_w"] == 1000  # 200 + 0 + 800 (MockSource)
    assert body["non_ev_load_w"] == 1000
    assert body["soc_pct"] == 55
    assert body["dry_run"] is True
    # #314: mock is not live writing. Existing dry_run fields stay.
    assert body["dry_run_cause"] == "mock"
    assert body["live_writing"] is False
    assert body["live_writing_state"] == "no"


def test_dashboard_snapshot_has_coherent_core_sections():
    r = _client().get("/api/dashboard")
    assert r.status_code == 200
    body = r.json()
    assert body["api_version"] == 1
    assert body["generated_at"].endswith("+00:00")
    assert body["degraded_sections"] == []
    assert body["status"]["soc_pct"] == 55
    assert "freshness" in body
    assert "slots" in body["prices"]
    assert isinstance(body["alerts"]["alerts"], list)


def test_dashboard_snapshot_rejects_unknown_version():
    r = _client().get("/api/dashboard?api_version=2")
    assert r.status_code == 406


def test_series_empty_without_store():
    r = _client().get("/api/series")
    assert r.status_code == 200
    assert r.json() == {"raw": [], "derived": []}


def test_series_returns_recorded_samples(tmp_path):
    store = HistoryStore(str(tmp_path / "ems.sqlite"))
    raw = RawSample(
        grid_power_w=200, solar_power_w=0, battery_power_w=800, ev_power_w=0, soc_pct=55
    )

    async def seed():
        await store.init()
        await store.record("2026-06-27T10:00:00+02:00", raw, reconstruct(raw))

    asyncio.run(seed())
    client = TestClient(create_app(MockSource(), dry_run=True, dev_mode="mock", store=store))
    body = client.get("/api/series").json()
    assert body["raw"][0]["grid_power_w"] == 200
    assert body["derived"][0]["house_load_w"] == 1000


def test_lifespan_auto_inits_store(tmp_path):
    # A fresh store (init NEVER called manually); the FastAPI lifespan must create the schema,
    # so /api/series works without erroring. Using TestClient as a context manager runs lifespan.
    store = HistoryStore(str(tmp_path / "ems.sqlite"))
    app = create_app(MockSource(), dry_run=True, dev_mode="mock", store=store)
    with TestClient(app) as client:
        r = client.get("/api/series")
        assert r.status_code == 200
        assert r.json() == {"raw": [], "derived": []}


def test_series_rejects_out_of_range_limit():
    r = _client().get("/api/series?limit=0")
    assert r.status_code == 422  # ge=1
    r2 = _client().get("/api/series?limit=999999")
    assert r2.status_code == 422  # le=2000


def test_serves_spa_index_when_static_dir_present(tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html><title>EMS</title><div id=root></div>")
    app = create_app(MockSource(), dry_run=True, dev_mode="mock", static_dir=str(dist))
    client = TestClient(app)
    assert client.get("/api/status").status_code == 200  # API still matched first
    r = client.get("/")
    assert r.status_code == 200
    assert "EMS" in r.text  # SPA index served at "/"


# MockPriceSource horizon = local midnight today → local midnight +2 days (DST-aware wall time).
# 96 slots per 24 h local day; autumn DST end adds 4 slots (25 h); spring start drops 4 (23 h).
_PRICE_SLOT_CASES = [
    pytest.param("2026-06-14T23:59", 96 + 96, id="normal_day_2359"),  # 14 Jun + 15 Jun
    pytest.param("2026-06-15T00:00", 96 + 96, id="normal_day_0000"),
    pytest.param("2026-06-15T00:15", 96 + 96, id="normal_day_0015"),
    pytest.param("2026-10-24T12:00", 96 + 100, id="autumn_dst_day_before"),  # 24+25 Oct
    pytest.param("2026-10-25T12:00", 100 + 96, id="autumn_dst_day"),
    pytest.param("2026-03-28T12:00", 96 + 92, id="spring_dst_day_before"),
    pytest.param("2026-03-29T12:00", 92 + 96, id="spring_dst_day"),
]


def _parse_amsterdam_local(iso_local: str):
    from datetime import datetime as dt
    from zoneinfo import ZoneInfo

    naive = dt.fromisoformat(iso_local)
    return naive.replace(tzinfo=ZoneInfo("Europe/Amsterdam"))


@pytest.mark.parametrize("local_iso,expected_slots", _PRICE_SLOT_CASES)
def test_prices_endpoint_returns_slots_and_current(local_iso, expected_slots, monkeypatch):
    from zoneinfo import ZoneInfo

    from ems.sources import prices as prices_mod
    from ems.sources.prices import MockPriceSource
    from ems.tests.conftest import freeze_wall_clock_utc

    local = _parse_amsterdam_local(local_iso)
    from datetime import UTC

    freeze_wall_clock_utc(monkeypatch, local.astimezone(UTC))

    tz = ZoneInfo("Europe/Amsterdam")
    app = create_app(
        MockSource(),
        dry_run=True,
        dev_mode="mock",
        price_source=MockPriceSource(tz, clock=prices_mod._utcnow),
        tz=tz,
    )
    b = TestClient(app).get("/api/prices").json()
    assert b["resolution"] == "quarter_hourly"
    assert b["currency"] == "EUR"
    assert len(b["slots"]) == expected_slots
    assert b["current_eur_per_kwh"] is not None
    # Dashboard alignment: additive tier fields, consistent with the price now.
    personal = b["personal_day"]
    assert personal["zone"] == str(tz)
    assert personal["tomorrow"]["day"] > personal["day"]
    assert not personal["away"]
    assert b["tier_basis"] == "day_quartiles"
    assert all(s["tier"] in ("cheap", "normal", "expensive") for s in b["slots"])
    assert b["now"]["eur_per_kwh"] == b["current_eur_per_kwh"]
    assert b["now"]["tier"] in ("cheap", "normal", "expensive")
    assert b["bands"] and {band["tier"] for band in b["bands"]} >= {"cheap", "expensive"}


def test_personal_windows_respect_vacation_and_keep_original_prices(monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from ems import personal_day
    from ems.sources.prices import MockPriceSource

    tz = ZoneInfo("Europe/Amsterdam")
    app = create_app(MockSource(), dry_run=True, dev_mode="mock",
                     price_source=MockPriceSource(tz), tz=tz)
    client = TestClient(app)
    day = datetime.now(tz).date().isoformat()
    app.state.application_context.settings.update({"away.start": day, "away.end": day})
    body = client.get("/api/prices").json()
    assert body["personal_day"]["away"] is True
    assert body["personal_day"]["windows"] == {}
    assert body["personal_day"]["usage"] is None
    assert body["personal_day"]["tomorrow"]["away"] is False
    monkeypatch.setattr(personal_day, "personal_day", lambda **kw: 1 / 0)
    degraded = client.get("/api/prices").json()
    assert degraded["personal_day"] is None
    assert degraded["slots"] == body["slots"]


def test_legacy_price_guest_does_not_get_household_briefing():
    from zoneinfo import ZoneInfo

    from ems.sources.prices import MockPriceSource

    tz = ZoneInfo("Europe/Amsterdam")
    app = create_app(MockSource(), dry_run=True, dev_mode="mock", web_auth_token="owner",
                     price_source=MockPriceSource(tz), tz=tz)
    client = TestClient(app)
    guest = client.get("/api/prices").json()
    assert guest["slots"] and guest["personal_day"] is None
    snapshot = client.get("/api/dashboard").json()
    assert snapshot["prices"]["slots"] and not snapshot["prices"].get("personal_day")
    owner = client.get("/api/prices", headers={"Authorization": "Bearer owner"}).json()
    assert owner["personal_day"]["zone"] == str(tz)


def test_prices_endpoint_without_source():
    b = _client().get("/api/prices").json()
    assert b["slots"] == []
    assert b["current_eur_per_kwh"] is None
    assert b.get("serving_fixed_backup") is False
    assert "now" not in b  # old contract unchanged when there is no price source


# MockSolarForecastSource uses a fixed 2×96-slot horizon from local midnight (not calendar DST).
_FORECAST_SLOT_CASES = [
    pytest.param("2026-06-14T23:59", 96 + 96, id="normal_day_2359"),
    pytest.param("2026-06-15T00:00", 96 + 96, id="normal_day_0000"),
    pytest.param("2026-06-15T00:15", 96 + 96, id="normal_day_0015"),
    pytest.param("2026-10-24T12:00", 96 + 96, id="autumn_dst_day_before"),
    pytest.param("2026-10-25T12:00", 96 + 96, id="autumn_dst_day"),
    pytest.param("2026-03-28T12:00", 96 + 96, id="spring_dst_day_before"),
    pytest.param("2026-03-29T12:00", 96 + 96, id="spring_dst_day"),
]


@pytest.mark.parametrize("local_iso,expected_slots", _FORECAST_SLOT_CASES)
def test_forecast_endpoint_returns_slots_and_today_kwh(local_iso, expected_slots, monkeypatch):
    from datetime import UTC
    from zoneinfo import ZoneInfo

    from ems.sources import forecast as forecast_mod
    from ems.sources.forecast import MockSolarForecastSource
    from ems.tests.conftest import freeze_wall_clock_utc

    local = _parse_amsterdam_local(local_iso)
    freeze_wall_clock_utc(monkeypatch, local.astimezone(UTC))

    app = create_app(
        MockSource(),
        dry_run=True,
        dev_mode="mock",
        solar_forecast=MockSolarForecastSource(
            ZoneInfo("Europe/Amsterdam"), clock=forecast_mod._utcnow
        ),
    )
    b = TestClient(app).get("/api/forecast").json()
    assert len(b["slots"]) == expected_slots
    assert b["today_kwh_p50"] is not None
    assert b["slots"][0]["p10_w"] <= b["slots"][0]["p50_w"] <= b["slots"][0]["p90_w"]


def test_forecast_endpoint_without_source():
    b = _client().get("/api/forecast").json()
    assert b["slots"] == []
    assert b["today_kwh_p50"] is None


def test_plan_endpoint_returns_slots_and_current_intent():
    from zoneinfo import ZoneInfo

    from ems.sources.prices import MockPriceSource

    tz = ZoneInfo("Europe/Amsterdam")
    app = create_app(
        MockSource(),
        dry_run=True,
        dev_mode="mock",
        price_source=MockPriceSource(tz),
        tz=tz,
    )
    b = TestClient(app).get("/api/plan").json()
    assert len(b["slots"]) > 0
    assert b["current_intent"] in {
        "allow_self_consumption", "grid_charge_to_target", "hold_reserve", "discharge_for_load",
    }
    assert b["slots"][0]["reason"]
    assert b["tariff_policy"]["import_fee_eur_per_kwh"] == 0.0


def test_plan_endpoint_without_source():
    b = _client().get("/api/plan").json()
    assert b["slots"] == []
    assert b["current_intent"] is None


def test_plan_verification_without_plan_is_explicit():
    b = _client().get("/api/plan-verification").json()
    assert b == {"status": "no_plan", "planned": None, "actual": None}


def test_battery_endpoint_returns_mode_and_capabilities():
    from ems.sources.battery import MockBatteryDriver

    app = create_app(MockSource(), dry_run=True, dev_mode="mock", battery=MockBatteryDriver())
    b = TestClient(app).get("/api/battery").json()
    assert b["current_mode"] == "auto"
    assert "charge" in b["capabilities"]["services"]
    assert b["capabilities"]["p1_paired"] is True
    assert b["capabilities"]["max_charge_w"] == 4000.0
    # #112 slice b — vendor-neutral capability fields on the public battery payload.
    assert b["capabilities"]["supports_discharge_control"] is True
    assert b["capabilities"]["supports_grid_charge"] is True
    assert b["capabilities"]["supports_standby"] is True
    assert b["capabilities"]["min_power_w"] == 50.0
    assert b["capabilities"]["min_target_soc"] == 5.0
    assert b["effective_floor_soc"] >= 5.0
    assert b["reserve_setting_soc"] >= 5.0
    assert b["device_min_target_soc"] == 5.0
    assert b["topology"]["tower_count"] == 0
    assert b["topology"]["configured"] is False


def test_battery_endpoint_without_driver():
    b = _client().get("/api/battery").json()
    assert b["current_mode"] is None
    assert b["capabilities"] is None
    assert b["effective_floor_soc"] >= 5.0
    assert b["reserve_setting_soc"] >= 5.0
    assert b["device_min_target_soc"] == 5.0


def test_decision_endpoint_dry_run():
    from zoneinfo import ZoneInfo

    from ems.control.mode_controller import ModeController
    from ems.lifecycle import Lifecycle
    from ems.sources.battery import MockBatteryDriver
    from ems.sources.prices import MockPriceSource

    battery = MockBatteryDriver()
    controller = ModeController(battery, Lifecycle(dry_run=True), dry_run=True)
    app = create_app(
        MockSource(),
        dry_run=True,
        dev_mode="mock",
        price_source=MockPriceSource(ZoneInfo("Europe/Amsterdam")),
        controller=controller,
    )
    b = TestClient(app).get("/api/decision").json()
    assert b["outcome"] == "dry_run"  # never writes in dry-run
    assert b["applied"] is False
    assert battery.current_mode() == "auto"  # untouched


def test_decision_endpoint_unconfigured():
    b = _client().get("/api/decision").json()
    assert b["outcome"] == "unconfigured"


def test_alerts_endpoint_reports_dry_run_and_data_quality():
    from zoneinfo import ZoneInfo

    from ems.freshness import FreshnessTracker
    from ems.sense import SIGNALS
    from ems.sources.forecast import MockSolarForecastSource
    from ems.sources.prices import MockPriceSource

    fr = FreshnessTracker()
    fr.register(*SIGNALS)
    from datetime import UTC, datetime

    now = datetime.now(UTC)
    for sig in SIGNALS:
        fr.mark(sig, now)
    app = create_app(
        MockSource(),
        dry_run=True,
        dev_mode="mock",
        freshness=fr,
        price_source=MockPriceSource(ZoneInfo("Europe/Amsterdam")),
        solar_forecast=MockSolarForecastSource(ZoneInfo("Europe/Amsterdam")),
    )
    b = TestClient(app).get("/api/alerts").json()
    assert b["data_quality"] == "complete"
    assert any(a["key"] == "dry_run_active" for a in b["alerts"])


def test_device_health_endpoint_and_prices_forecast_alerts():
    """#79: device-health payload + honest prices/forecast alert copy (no jargon / no self-use)."""
    from datetime import UTC, datetime, timedelta
    from zoneinfo import ZoneInfo

    from ems.freshness import FreshnessTracker
    from ems.sense import SIGNALS
    from ems.sources.forecast import MockSolarForecastSource
    from ems.sources.prices import MockPriceSource

    fr = FreshnessTracker()
    fr.register(*SIGNALS, "prices", "forecast")
    now = datetime.now(UTC)
    for sig in SIGNALS:
        fr.mark(sig, now)
    fr.mark("prices", now - timedelta(hours=7))
    fr.mark("forecast", now - timedelta(days=2))
    app = create_app(
        MockSource(),
        dry_run=True,
        dev_mode="mock",
        freshness=fr,
        price_source=MockPriceSource(ZoneInfo("Europe/Amsterdam")),
        solar_forecast=MockSolarForecastSource(ZoneInfo("Europe/Amsterdam")),
    )
    client = TestClient(app)
    dh = client.get("/api/device-health").json()
    assert "sources" in dh and "summary" in dh
    assert {s["key"] for s in dh["sources"]} >= {"battery", "grid", "prices", "forecast"}
    alerts = client.get("/api/alerts").json()
    keys = {a["key"] for a in alerts["alerts"]}
    assert "prices_stale" in keys
    assert "forecast_stale" in keys
    for a in alerts["alerts"]:
        if a["key"] in ("prices_stale", "forecast_stale"):
            assert "signal delayed" not in a["message"].lower()
            assert "falls back" not in a["safe"].lower()
            assert "aims for" not in a["ems_doing"].lower()
            assert a["ems_doing"] and a["action"]
    dash = client.get("/api/dashboard").json()
    assert dash.get("device_health") is not None


def test_alerts_endpoint_unsafe_without_freshness():
    # No freshness tracker wired -> critical signals missing -> unsafe (cold start).
    b = _client().get("/api/alerts").json()
    assert b["data_quality"] == "unsafe"


def test_savings_endpoint():
    from zoneinfo import ZoneInfo

    from ems.sources.prices import MockPriceSource

    tz = ZoneInfo("Europe/Amsterdam")
    app = create_app(
        MockSource(), dry_run=True, dev_mode="mock",
        price_source=MockPriceSource(tz), tz=tz,
    )
    assert TestClient(app).get("/api/savings").json()["today_eur"] >= 0
    assert _client().get("/api/savings").json()["today_eur"] is None  # no source


def test_unknown_api_path_returns_json_404(tmp_path):
    # An unknown /api/* path must be JSON 404, not the SPA index served as 200.
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html><div id=root></div>")
    app = create_app(MockSource(), dry_run=True, dev_mode="mock", static_dir=str(dist))
    r = TestClient(app).get("/api/nonexistent")
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("application/json")


def test_appliance_tip_ahead_horizon_answers_on_demo_prices(monkeypatch):
    """Dashboard alignment: ?horizon=24h is the one wash advice for web + app; the bare endpoint
    keeps its original (push-aligned, today-only, off in mock mode) contract."""
    from datetime import UTC
    from zoneinfo import ZoneInfo

    from ems.clock import FrozenClock
    from ems.sources import prices as prices_mod
    from ems.sources.prices import MockPriceSource
    from ems.tests.conftest import freeze_wall_clock_utc

    frozen = _parse_amsterdam_local("2026-12-11T21:57").astimezone(UTC)
    freeze_wall_clock_utc(monkeypatch, frozen)
    tz = ZoneInfo("Europe/Amsterdam")
    app = create_app(
        MockSource(), dry_run=True, dev_mode="mock",
        price_source=MockPriceSource(tz, clock=prices_mod._utcnow), tz=tz,
        clock=FrozenClock(frozen),  # the route's "now" too, not just the price curve
    )
    client = TestClient(app)
    ahead = client.get("/api/appliance-tip?horizon=24h").json()
    assert ahead["horizon_hours"] == 24
    assert ahead["advice"]["kind"] in ("now", "shift", "flat")
    assert ahead["advice"]["assumed_kwh"] == 2.2
    assert client.get("/api/appliance-tip").json() == {"advice": None}


def test_goal_source_time_tracks_real_sample_not_dashboard_refresh():
    client = _client()
    first = client.get("/api/status").json()
    assert first["soc_observed_at"] < first["soc_valid_until"]
    dashboard = client.get("/api/dashboard").json()
    assert dashboard["status"]["soc_observed_at"] == first["soc_observed_at"]

    class Partial(MockSource):
        def read_sample(self):
            return self.read(), {"battery"}

    app = create_app(Partial(), dry_run=True, dev_mode="mock")
    status = TestClient(app).get("/api/status").json()
    assert status["soc_pct"] == 55
    assert not status.get("soc_observed_at") and not status.get("soc_valid_until")
