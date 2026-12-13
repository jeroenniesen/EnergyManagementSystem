"""B-48 / #87: plan + forward-projection memoization.

A dashboard poll fans out to many endpoints (battery-plan, energy-story, decision, diagnostics…).
Without memoization each call rebuilt `plan_with_recovery` / `_forward_projection` (~6–16× per
poll). These tests pin the fix: one build per quantized coalesce window, shared across endpoints
and concurrent clients. Mocks only — no real Indevolt / HomeWizard / Tibber.
"""
from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
from fastapi.testclient import TestClient

from ems.clock import FrozenClock
from ems.consumers.start_advice import (
    accepted_load_bump_w,
    accepted_windows_revision,
    forget_accepted_window,
    remember_accepted_window,
)
from ems.control import service as control_svc
from ems.sources.forecast import MockSolarForecastSource
from ems.sources.mock import MockSource
from ems.sources.prices import MockPriceSource
from ems.storage.cache import CacheStore
from ems.storage.history import HistoryStore
from ems.storage.settings import SettingsStore
from ems.web.api import create_app

AMS = ZoneInfo("Europe/Amsterdam")

# Endpoints that used to each rebuild the plan / projection on a typical poll.
_HOT_PLAN_PATHS = (
    "/api/energy-story",
    "/api/battery-plan",
    "/api/decision",
    "/api/energy-forecast",
    "/api/plan-detail",
    "/api/diagnostics",
    "/api/alerts",
)


def _app(tmp_path, *, live_read_seconds: float = 60.0, clock: FrozenClock | None = None):
    db = str(tmp_path / "ems.sqlite")
    # Price and solar mocks default to the wall clock. A pinned test must feed that same
    # clock into the curves, or the planner's `now` and the slots disagree.
    if clock is None:
        price_source = MockPriceSource(AMS)
        solar_forecast = MockSolarForecastSource(AMS)
    else:
        price_source = MockPriceSource(AMS, clock=clock.now_utc)
        solar_forecast = MockSolarForecastSource(AMS, clock=clock.now_utc)
    app = create_app(
        MockSource(),
        dry_run=True,
        dev_mode="mock",
        tz=AMS,
        store=HistoryStore(db),
        price_source=price_source,
        solar_forecast=solar_forecast,
        settings_store=SettingsStore(db),
        clock=clock,
    )
    # Force a known coalesce window so quantized keys are stable in tests.
    app.state.control_service._settings["control.live_read_seconds"] = live_read_seconds
    return app


def test_hot_endpoints_share_one_plan_build_per_cycle(tmp_path):
    """One dashboard-like poll → exactly 1 plan_with_recovery compute (cache miss)."""
    app = _app(tmp_path)
    # The coalesce key is the wall clock floored to 60 s: a poll that straddles a minute
    # boundary rightly builds a second plan. Start the poll well inside one window.
    into_window = time.time() % 60.0
    if into_window > 45.0:
        time.sleep(60.0 - into_window + 0.5)
    builds_before = app.state.control_service.plan_builds

    with TestClient(app) as client:
        for path in _HOT_PLAN_PATHS:
            assert client.get(path).status_code == 200

    builds = app.state.control_service.plan_builds - builds_before
    assert builds == 1, f"expected exactly 1 plan build per cycle, got {builds}"


def test_hot_endpoints_share_one_forward_projection_per_cycle(tmp_path):
    """energy-story + battery-plan + forecast + decision share one forward bundle."""
    app = _app(tmp_path)
    before = app.state.control_service.forward_builds

    with TestClient(app) as client:
        for path in (
            "/api/energy-story",
            "/api/battery-plan",
            "/api/energy-forecast",
            "/api/decision",
        ):
            assert client.get(path).status_code == 200

    builds = app.state.control_service.forward_builds - before
    assert builds == 1, f"expected exactly 1 forward projection per cycle, got {builds}"


def test_plan_build_counter_increments_only_on_cache_miss(tmp_path):
    app = _app(tmp_path, live_read_seconds=60.0)
    svc = app.state.control_service

    with TestClient(app) as client:
        assert client.get("/api/plan-detail").status_code == 200
        after_first = svc.plan_builds
        assert after_first == 1

        # Same quantized window → no extra build.
        assert client.get("/api/plan-detail").status_code == 200
        assert client.get("/api/alerts").status_code == 200
        assert svc.plan_builds == after_first


def test_plan_rebuilds_after_bucket_boundary(tmp_path):
    """Crossing the coalesce window must miss and rebuild (not stay sticky forever)."""
    app = _app(tmp_path, live_read_seconds=30.0)
    svc = app.state.control_service
    # Anchor near wall-clock so MockPriceSource / horizon validation still succeed,
    # then floor to the start of a 30 s bucket so +20s stays inside and +35s crosses.
    wall = svc._clock.now_utc()
    t0 = svc.quantize_now(wall)

    assert svc.plan_with_recovery(now=t0) is not None
    assert svc.plan_builds == 1

    # Still inside the same 30 s bucket.
    assert svc.plan_with_recovery(now=t0 + timedelta(seconds=20)) is not None
    assert svc.plan_builds == 1

    # Past the bucket boundary → second build.
    assert svc.plan_with_recovery(now=t0 + timedelta(seconds=35)) is not None
    assert svc.plan_builds == 2


def test_decision_reason_reuses_plan_with_recovery_path(tmp_path, monkeypatch):
    """Explain/DecisionReason must go through plan_with_recovery (not a parallel rebuild)."""
    calls = {"n": 0}
    orig = control_svc.ControlService.plan_with_recovery

    def _counting(self, now=None):
        calls["n"] += 1
        return orig(self, now)

    monkeypatch.setattr(control_svc.ControlService, "plan_with_recovery", _counting)

    # Pinned clock: on the wall clock the request could straddle a coalesce-bucket boundary
    # and legitimately rebuild, which made this test flaky in CI (Dependabot PR #552).
    app = _app(tmp_path, clock=FrozenClock(datetime(2026, 12, 8, 10, 15, tzinfo=AMS)))
    before = app.state.control_service.plan_builds
    with TestClient(app) as client:
        body = client.get("/api/battery-plan").json()

    assert calls["n"] >= 1, "battery-plan must use plan_with_recovery"
    assert "reason" in body
    builds = app.state.control_service.plan_builds - before
    assert builds == 1, f"reason must reuse memoized plan; got {builds} builds"


def test_settings_change_invalidates_plan_and_forward_cache(tmp_path):
    app = _app(tmp_path)
    svc = app.state.control_service

    # Lifespan opens the settings SQLite schema (same as test_settings_api).
    with TestClient(app) as client:
        assert client.get("/api/battery-plan").status_code == 200
        mid_plan = svc.plan_builds
        mid_fwd = svc.forward_builds
        assert mid_plan == 1
        assert mid_fwd == 1

        resp = client.post(
            "/api/settings",
            json={"planner.risk_margin_eur_per_kwh": 0.03},
        )
        assert resp.status_code == 200, resp.text

        assert client.get("/api/battery-plan").status_code == 200
        assert svc.plan_builds == mid_plan + 1
        assert svc.forward_builds == mid_fwd + 1


def test_none_plan_is_not_sticky_cached(tmp_path, monkeypatch):
    """A failed/`None` plan must miss again — do not pin AUTO for the rest of the bucket."""
    app = _app(tmp_path)
    svc = app.state.control_service
    calls = {"n": 0}
    # First call fails (e.g. SoC unknown / prices missing); later calls succeed.
    real = svc._plan_with_recovery_uncached

    def _flaky(now):
        calls["n"] += 1
        if calls["n"] == 1:
            return None
        return real(now)

    monkeypatch.setattr(svc, "_plan_with_recovery_uncached", _flaky)

    assert svc.plan_with_recovery() is None
    assert svc.plan_builds == 1
    # Same bucket: must retry, not treat None as a hit.
    second = svc.plan_with_recovery()
    assert second is not None
    assert svc.plan_builds == 2
    # Third call: successful cache hit.
    third = svc.plan_with_recovery()
    assert third is second
    assert svc.plan_builds == 2


def test_none_forward_bundle_is_not_sticky_cached(tmp_path, monkeypatch):
    """A None forward bundle must miss again once SoC/plan is available."""
    app = _app(tmp_path)
    svc = app.state.control_service
    cctx = svc._ctx
    gate = {"fail": True}

    async def go():
        async with app.router.lifespan_context(app):
            # Patch _current_plan via the control path used inside forward compute.
            real_pwr = svc.plan_with_recovery

            def _gated(now=None):
                if gate["fail"]:
                    return None
                return real_pwr(now)

            monkeypatch.setattr(svc, "plan_with_recovery", _gated)

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
                before = svc.forward_builds
                r1 = await c.get("/api/energy-forecast")
                assert r1.status_code == 200
                assert svc.forward_builds == before + 1
                # None must not occupy the slot.
                assert cctx.forward_cache["key"] is None

                gate["fail"] = False
                r2 = await c.get("/api/energy-forecast")
                assert r2.status_code == 200
                assert svc.forward_builds == before + 2
                assert cctx.forward_cache["key"] is not None

                # Hit: no third build.
                r3 = await c.get("/api/energy-forecast")
                assert r3.status_code == 200
                assert svc.forward_builds == before + 2

    asyncio.run(go())


def test_invalidate_discards_in_flight_forward_publish(tmp_path, monkeypatch):
    """Settings clear mid-flight must not republish a pre-change forward bundle."""
    app = _app(tmp_path)
    svc = app.state.control_service
    cctx = svc._ctx
    started = asyncio.Event()
    release = asyncio.Event()

    async def go():
        async with app.router.lifespan_context(app):
            # Block inside the single-flight after generation is captured, before publish —
            # refresh_ev_daily runs after the generation snapshot in _forward_projection.
            real_refresh = svc.refresh_ev_daily

            async def _blocked(now=None):
                started.set()
                await release.wait()
                return await real_refresh(now)

            monkeypatch.setattr(svc, "refresh_ev_daily", _blocked)

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
                before = svc.forward_builds
                task = asyncio.create_task(c.get("/api/energy-forecast"))
                await asyncio.wait_for(started.wait(), timeout=5.0)

                # Simulate POST /api/settings clearing caches while projection is in-flight.
                svc.invalidate_cycle_caches()
                gen_after = int(cctx.forward_cache.get("generation") or 0)
                assert gen_after >= 1

                release.set()
                r1 = await task
                assert r1.status_code == 200
                # In-flight build counted but discarded — slot still empty.
                assert svc.forward_builds == before + 1
                assert cctx.forward_cache["key"] is None

                # Next call must rebuild with post-invalidate state.
                r2 = await c.get("/api/energy-forecast")
                assert r2.status_code == 200
                assert svc.forward_builds == before + 2
                assert cctx.forward_cache["key"] is not None

    asyncio.run(go())


def test_quantize_now_floors_to_coalesce_window(tmp_path):
    app = _app(tmp_path, live_read_seconds=30.0)
    svc = app.state.control_service
    t0 = datetime(2026, 6, 15, 12, 0, 7, tzinfo=UTC)
    t1 = t0 + timedelta(seconds=20)
    t2 = t0 + timedelta(seconds=35)
    assert svc.quantize_now(t0) == svc.quantize_now(t1)
    assert svc.quantize_now(t0) != svc.quantize_now(t2)


def test_degradation_hot_apply_raises_max_buy_and_replans(tmp_path):
    """AC6 / F-02(3): planner thresholds hot-apply via POST /api/settings (#315).

    The mock curve's evening peak (€0.45) is the marginal buy in the 17:00 local hour.
    Dropping wear from €0.05 to €0.03 then makes the cheaper morning peak marginal, so
    the published ceiling falls (0.342 → 0.243) even though wear went down. Pin the
    clock outside that hour so this asserts hot-apply, not the time of day.
    """
    app = _app(tmp_path, clock=FrozenClock(datetime(2026, 12, 8, 10, 15, tzinfo=AMS)))
    svc = app.state.control_service
    with TestClient(app) as client:
        client.post("/api/settings", json={"strategy.mode": "winter"})
        client.get("/api/battery-plan")
        builds_before = svc.plan_builds
        plan1 = client.get("/api/plan").json()
        # Same prices, same coalesce window: reading the plan must not rebuild.
        assert svc.plan_builds == builds_before
        assert plan1.get("buy_pool") is not None
        mb1 = plan1["buy_pool"]["max_buy_eur_per_kwh"]
        r = client.post("/api/settings", json={"planner.degradation_eur_per_kwh": 0.03})
        assert r.status_code == 200
        plan2 = client.get("/api/plan").json()
        mb2 = plan2["buy_pool"]["max_buy_eur_per_kwh"]
        assert mb2 > mb1
        assert svc.plan_builds == builds_before + 1


def test_concurrent_poll_single_flight_plan_build(tmp_path):
    """Many concurrent clients in one coalesce window → exactly one plan compute."""
    app = _app(tmp_path)
    svc = app.state.control_service

    async def go():
        # Lifespan so store schema exists for forward_projection history reads.
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
                before = svc.plan_builds
                results = await asyncio.gather(
                    *[c.get("/api/battery-plan") for _ in range(12)],
                    *[c.get("/api/energy-story") for _ in range(8)],
                )
                return before, results

    before, results = asyncio.run(go())
    assert all(r.status_code == 200 for r in results)
    builds = svc.plan_builds - before
    assert builds == 1, f"single-flight failed: {builds} plan builds under concurrent load"


def test_accepted_window_changes_plan_cache_key_and_load(tmp_path):
    """#334: accepting a window misses the plan cache and adds exact watts; cancel clears both."""
    app = _app(tmp_path)
    svc = app.state.control_service

    async def go():
        async with app.router.lifespan_context(app):
            cache = CacheStore(str(tmp_path / "advice.sqlite"))
            cache.init()
            svc._cache_store = cache
            assert svc.plan_with_recovery() is not None
            builds = svc.plan_builds
            key_before = svc._ctx.plan_cache["key"]
            assert key_before[1] == ""

            now = svc._clock.now_utc()
            start = (now + timedelta(hours=2)).replace(minute=0, second=0, microsecond=0)
            if start <= now:
                start = start + timedelta(hours=1)
            end = start + timedelta(hours=1)
            inside = [start + timedelta(minutes=15 * i) for i in range(4)]
            outside = start - timedelta(minutes=15)
            before = svc.load_by(inside + [outside])
            remember_accepted_window(cache, "mock-washer-1", start, end, 4, 1.0, now)
            after = svc.load_by(inside + [outside])
            for slot in inside:
                assert after[slot] - before[slot] == 1000.0
            assert after[outside] - before[outside] == 0.0
            assert accepted_load_bump_w(cache, inside, svc._clock)[inside[0]] == 1000.0

            assert svc.plan_with_recovery() is not None
            assert svc.plan_builds == builds + 1
            key_mid = svc._ctx.plan_cache["key"]
            assert key_mid != key_before
            assert key_mid[1] != ""

            assert forget_accepted_window(cache, "mock-washer-1", now) is True
            cleared = svc.load_by(inside + [outside])
            assert cleared == before
            assert svc.plan_with_recovery() is not None
            assert svc.plan_builds == builds + 2
            assert svc._ctx.plan_cache["key"][1] == ""

            remember_accepted_window(cache, "mock-washer-1", start, end, 4, 1.0, now)
            svc._clock = FrozenClock(end)
            assert accepted_windows_revision(cache, svc._clock) == ""
            assert svc.plan_with_recovery() is not None
            assert svc.plan_builds == builds + 3
            assert svc._ctx.plan_cache["key"][1] == ""
            expired = svc.load_by(inside)
            assert expired == {slot: before[slot] for slot in inside}

    asyncio.run(go())
