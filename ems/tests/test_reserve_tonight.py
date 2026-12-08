"""#130: adopt tonight's night-reserve advice with one tap — tonight only, undoable, audited,
never below battery.min_reserve_soc."""
import asyncio
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from ems.reserve_tonight import (
    adopt,
    clamp_soc,
    effective_night_target,
    revert,
    tonight_override,
)
from ems.storage.cache import CacheStore
from ems.web.authz import Tier, required_tier

NOW = datetime(2026, 6, 20, 19, 0, tzinfo=UTC)
SUNRISE = datetime(2026, 6, 21, 3, 20, tzinfo=UTC)


def _cache(tmp_path, t):
    cache = CacheStore(str(tmp_path / "c.sqlite"), clock=lambda: t["now"].timestamp())
    cache.init()
    return cache


def test_adopted_value_holds_until_sunrise_then_own_setting_applies(tmp_path):
    t = {"now": NOW}
    cache = _cache(tmp_path, t)
    adopt(cache, soc_pct=72.0, min_reserve_soc=10.0, now=NOW, until=SUNRISE)
    assert tonight_override(cache, NOW)["soc_pct"] == 72.0
    t["now"] = SUNRISE - timedelta(minutes=1)
    assert tonight_override(cache, t["now"])["soc_pct"] == 72.0
    t["now"] = SUNRISE + timedelta(seconds=1)  # next morning: back to the configured reserve
    assert tonight_override(cache, t["now"]) is None
    assert effective_night_target(55.0, tonight_override(cache, t["now"]), 10.0) == 55.0


def test_revert_restores_the_own_setting_immediately(tmp_path):
    t = {"now": NOW}
    cache = _cache(tmp_path, t)
    adopt(cache, soc_pct=72.0, min_reserve_soc=10.0, now=NOW, until=SUNRISE)
    revert(cache)
    assert tonight_override(cache, NOW) is None


def test_never_below_the_minimum_reserve():
    assert clamp_soc(3.0, 10.0) == 10.0
    assert clamp_soc(140.0, 10.0) == 100.0
    assert effective_night_target(55.0, {"soc_pct": 4.0}, 10.0) == 10.0


def test_bad_input_and_corrupt_cache_are_safe(tmp_path):
    t = {"now": NOW}
    cache = _cache(tmp_path, t)
    for bad in (float("nan"), float("inf")):
        try:
            adopt(cache, soc_pct=bad, min_reserve_soc=10.0, now=NOW, until=SUNRISE)
            raise AssertionError("must refuse")
        except ValueError:
            pass
    cache.set("reserve:tonight", "{not json", 3600)
    assert tonight_override(cache, NOW) is None
    assert tonight_override(None, NOW) is None


def test_summer_planner_reads_the_adopted_target(tmp_path):
    from zoneinfo import ZoneInfo

    from ems.clock import FrozenClock
    from ems.control.service import ControlContext, ControlService
    from ems.planner.validator import PlanValidation
    from ems.settings import effective_settings

    t = {"now": NOW}
    cache = _cache(tmp_path, t)
    svc = ControlService(
        ctx=ControlContext(), settings=effective_settings({}), controller=None, store=None,
        audit_store=None, price_source=None, solar_forecast=None,
        site_tz=ZoneInfo("Europe/Amsterdam"), dry_run=True, cache_store=cache,
        clock=FrozenClock(NOW),
        data_quality=lambda now: "fresh",
        validate_plan_obj=lambda p, now: PlanValidation(status="valid"),
    )
    base = svc.summer_cfg(40.0).target_soc_pct
    wanted = max(base - 20.0, 15.0)  # below 100 so the clamp doesn't hide the override
    assert round(wanted, 1) != round(base, 1)
    adopt(cache, soc_pct=wanted, min_reserve_soc=10.0, now=NOW, until=SUNRISE)
    assert svc.summer_cfg(40.0).target_soc_pct == round(wanted, 1)
    # The charge-need card / FAQ read the same source, so they show the adopted target too.
    need = svc.tonight_charge_need(40.0)
    assert need.target_soc_pct == round(wanted, 1)
    assert "tonight only" in need.reason
    revert(cache)
    assert svc.summer_cfg(40.0).target_soc_pct == base
    assert svc.tonight_charge_need(40.0).target_soc_pct == base


def test_route_is_an_operator_write():
    assert required_tier("/api/advisor/reserve/tonight", "POST") is Tier.OPERATE
    assert required_tier("/api/advisor/reserve/tonight", "DELETE") is Tier.OPERATE


def test_api_adopt_and_revert_are_audited(tmp_path, monkeypatch):
    from zoneinfo import ZoneInfo

    from ems.sources.mock import MockSource
    from ems.sources.prices import MockPriceSource
    from ems.storage.audit import AuditStore
    from ems.storage.settings import SettingsStore
    from ems.web.api import create_app

    db = str(tmp_path / "ems.sqlite")
    audit = AuditStore(db)
    asyncio.run(audit.init())
    app = create_app(MockSource(), dry_run=True, dev_mode="mock", tz=ZoneInfo("Europe/Amsterdam"),
                     price_source=MockPriceSource(ZoneInfo("Europe/Amsterdam")),
                     settings_store=SettingsStore(db), audit_store=audit,
                     cache_store=CacheStore(db))
    with TestClient(app) as c:
        floor = c.get("/api/settings").json()["values"]["battery.min_reserve_soc"]
        r = c.post("/api/advisor/reserve/tonight", json={"soc_pct": 1.0})
        assert r.status_code == 200
        assert r.json()["tonight"]["soc_pct"] == floor  # clamped to the minimum reserve
        assert c.get("/api/advisor/reserve").json()["tonight"]["soc_pct"] == floor
        assert c.post("/api/advisor/reserve/tonight", json={}).status_code == 422
        assert c.delete("/api/advisor/reserve/tonight").json() == {"tonight": None}
        assert c.get("/api/advisor/reserve").json()["tonight"] is None
    rows = asyncio.run(audit.recent(50))
    events = [r["detail"].get("event") for r in rows if r["category"] == "reserve_tonight"]
    assert sorted(events) == ["adopted", "reverted"]
