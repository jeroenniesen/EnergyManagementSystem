"""Saved since install + payback range (homeowner review gap 5)."""
from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta

from fastapi.testclient import TestClient

from ems import payback
from ems.settings import validate_settings
from ems.storage.history import HistoryStore
from ems.tests.test_battery_plan_api import _app

TODAY = date(2026, 12, 13)


def _rows(n: int, per_day: float, start: date = date(2026, 9, 1)) -> list[dict]:
    return [{"day": (start + timedelta(days=i)).isoformat(), "data": {"saved_eur": per_day}}
            for i in range(n)]


def test_without_a_price_only_the_total():
    out = payback.summarise(_rows(10, 1.5) + [{"day": "x", "data": {}},
                                              {"day": "2026-09-20", "data": {"saved_eur": None}}],
                            today=TODAY, install=None, purchase_eur=None)
    assert out["saved_eur"] == 15.0 and out["days_counted"] == 10 and out["payback"] is None
    assert out["since"] == "2026-09-01"


def test_install_date_cuts_earlier_days_and_flags_the_gap():
    out = payback.summarise(_rows(10, 1.0), today=TODAY, install=date(2026, 9, 5),
                            purchase_eur=None)
    assert out["days_counted"] == 6 and out["since_install"] is True
    out = payback.summarise(_rows(10, 1.0), today=TODAY, install=date(2026, 1, 1),
                            purchase_eur=None)
    assert out["since_install"] is False  # EMS started long after the battery


def test_payback_is_a_range_and_needs_a_month():
    assert payback.summarise(_rows(10, 2.0), today=TODAY, install=None,
                             purchase_eur=6000.0)["payback"] == {"status": "too_early",
                                                                 "days_needed": 20}
    p = payback.summarise(_rows(100, 2.0), today=TODAY, install=None,
                          purchase_eur=6000.0)["payback"]
    assert p["status"] == "estimate" and p["per_year_eur"] == 730
    assert p["earliest"] < p["latest"] and p["remaining_eur"] == 5800.0
    assert p["earliest_year"] <= p["latest_year"]
    assert payback.summarise(_rows(100, 70.0), today=TODAY, install=None,
                             purchase_eur=6000.0)["payback"]["status"] == "paid_back"
    assert payback.summarise(_rows(100, -0.1), today=TODAY, install=None,
                             purchase_eur=6000.0)["payback"]["status"] == "not_saving"


def test_settings_validation():
    assert "battery.install_date" in validate_settings({"battery.install_date": "13-12-2026"})[1]
    clean, errors = validate_settings({"battery.install_date": "2025-06-01",
                                       "battery.purchase_eur": 6500})
    assert errors == {} and clean["battery.purchase_eur"] == 6500


def test_route_sums_persisted_days_and_suggests_a_wear_cost(tmp_path):
    store = HistoryStore(str(tmp_path / "ems.sqlite"))

    async def seed():
        await store.init()
        for row in _rows(40, 1.25, start=date.today() - timedelta(days=45)):
            await store.upsert_daily_finance(row["day"], row["data"])

    asyncio.run(seed())
    with TestClient(_app(tmp_path, store=store)) as c:
        out = c.get("/api/savings/since-install").json()
        assert out["saved_eur"] == 50.0 and out["payback"] is None
        assert out["wear_cost"]["suggested"] is None
        c.post("/api/settings", json={"battery.purchase_eur": 6000})
        out = c.get("/api/savings/since-install").json()
        assert out["payback"]["status"] == "estimate"
        assert out["wear_cost"]["suggested"]["eur_per_kwh"] > 0


def test_tiny_savings_do_not_overflow_and_paid_back_wins_early():
    p = payback.summarise(_rows(30, 0.001), today=TODAY, install=None,
                          purchase_eur=6000.0)["payback"]
    assert p["status"] == "beyond_lifetime"
    p = payback.summarise(_rows(20, 10.0), today=TODAY, install=None,
                          purchase_eur=150.0)["payback"]
    assert p["status"] == "paid_back"


def test_install_date_must_be_plain_and_not_in_the_future():
    for bad in ("20250601", "2025-W23-1", (date.today() + timedelta(days=3)).isoformat()):
        assert "battery.install_date" in validate_settings({"battery.install_date": bad})[1]
    assert validate_settings({"battery.install_date": ""})[0]["battery.install_date"] == ""


def test_remote_phones_get_no_stored_settings_values(tmp_path):
    from types import SimpleNamespace
    from zoneinfo import ZoneInfo

    from ems.web.routes.payback import build_router

    store = HistoryStore(str(tmp_path / "ems.sqlite"))

    async def go():
        await store.init()
        for row in _rows(40, 1.25, start=date.today() - timedelta(days=41)):
            row["data"]["calc_v"] = 6
            await store.upsert_daily_finance(row["day"], row["data"])

        async def ensure(day):
            return {"saved_eur": 0.0, "calc_v": 6}

        ctx = SimpleNamespace(
            store=store, site_tz=ZoneInfo("Europe/Amsterdam"), ensure_day_finance=ensure,
            settings_cache={"battery.purchase_eur": 6000.0, "battery.install_date": "2025-01-01",
                            "battery.usable_kwh": 10.8, "planner.degradation_eur_per_kwh": 0.05})
        route = build_router(ctx).routes[0]
        remote = await route.endpoint(SimpleNamespace(scope={"ems_remote": True}))
        local = await route.endpoint(SimpleNamespace(scope={}))
        return remote, local

    out, local = asyncio.run(go())
    assert out["purchase_eur"] is None and out["install_date"] is None
    assert out["wear_cost"] is None and out["purchase_known"] is True
    assert "remaining_eur" not in out["payback"] and "share_paid" not in out["payback"]
    assert local["purchase_eur"] == 6000.0 and local["payback"]["remaining_eur"] > 0


def test_settled_days_from_2027_are_not_recomputed_on_every_visit(tmp_path):
    """Days after net metering have their own formula version. Treating them as outdated would
    re-read a month of raw samples per visit and never reach the older days that need it."""
    from types import SimpleNamespace
    from zoneinfo import ZoneInfo

    from ems.web.api import finance_version
    from ems.web.routes import payback as route

    store = HistoryStore(str(tmp_path / "ems.sqlite"))
    asked: list[str] = []
    first = date(2026, 12, 1)
    days = [(first + timedelta(days=i)).isoformat() for i in range(80)]

    async def ensure(day):
        asked.append(day.isoformat())
        return {"saved_eur": 1.0, "calc_v": finance_version(day.isoformat())}

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2027, 2, 19, 12, tzinfo=tz)

    async def go():
        await store.init()
        for day in days:
            stale = day == "2026-12-05"
            await store.upsert_daily_finance(day, {
                "has_data": True, "saved_eur": 1.0, "calc_v": 1 if stale else finance_version(day)})
        ctx = SimpleNamespace(
            store=store, site_tz=ZoneInfo("Europe/Amsterdam"), ensure_day_finance=ensure,
            settings_cache={"planner.degradation_eur_per_kwh": 0.05})
        endpoint = next(r for r in route.build_router(ctx).routes
                        if r.path == "/api/savings/since-install").endpoint
        return await endpoint(SimpleNamespace(scope={}))

    original = route.datetime
    route.datetime = Clock
    try:
        asyncio.run(go())
    finally:
        route.datetime = original
    assert asked == ["2026-12-05"]
