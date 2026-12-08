"""#82 part 3: overnight-load self-calibration (suggest + one tap; nothing applied here)."""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from ems.overnight_load import (
    MIN_NIGHTS,
    night_windows,
    nightly_average_w,
    suggest_overnight_load,
)

AMS = ZoneInfo("Europe/Amsterdam")


def _night(start: datetime, hours: float, watts: float, step_s: int = 60, gap=None):
    rows = []
    t = start
    end = start + timedelta(hours=hours)
    while t <= end:
        if gap is None or not (gap[0] <= t < gap[1]):
            rows.append({"ts": t.isoformat(), "non_ev_load_w": watts})
        t += timedelta(seconds=step_s)
    return rows, (start, end)


def test_average_power_per_night_and_outage_nights_skipped():
    s1 = datetime(2026, 12, 1, 17, 0, tzinfo=AMS)
    r1, w1 = _night(s1, 15, 1000.0)
    s2 = s1 + timedelta(days=1)
    r2, w2 = _night(s2, 15, 800.0, gap=(s2 + timedelta(hours=2), s2 + timedelta(hours=5)))
    nights = nightly_average_w(r1 + r2, [w1, w2])
    assert [n["avg_w"] for n in nights] == [1000.0]  # the 3 h outage night is not a quiet night


def test_negative_or_garbage_samples_do_not_break_it():
    s = datetime(2026, 12, 1, 17, 0, tzinfo=AMS)
    rows, w = _night(s, 15, 500.0)
    rows += [{"ts": "nope", "non_ev_load_w": 1}, {"ts": s.isoformat(), "non_ev_load_w": "x"}]
    rows[5]["non_ev_load_w"] = -300.0  # clamped to 0, never negative energy
    assert len(nightly_average_w(rows, [w])) == 1


def test_proposal_normalises_to_12_hours_and_names_the_season():
    nights = [{"start": "x", "hours": 16.0, "avg_w": w} for w in (1036, 1077, 1126, 1090, 1050)]
    out = suggest_overnight_load(nights, 6.0)
    assert out["proposed_kwh"] == 13.0  # ~1.08 kW × 12 h, rounded to the 0.5 step
    assert out["season"] == "winter" and out["suggest"] is True
    summer = [{"start": "x", "hours": 8.5, "avg_w": 480} for _ in range(6)]
    out = suggest_overnight_load(summer, 6.0)
    assert out["season"] == "summer" and out["proposed_kwh"] == 6.0 and out["suggest"] is False


def test_too_few_nights_or_small_difference_does_not_nag():
    few = [{"start": "x", "hours": 12.0, "avg_w": 2000}] * (MIN_NIGHTS - 1)
    assert suggest_overnight_load(few, 6.0)["suggest"] is False
    close = [{"start": "x", "hours": 12.0, "avg_w": 540}] * MIN_NIGHTS  # 6.5 vs 6.0 → < 15 %
    assert suggest_overnight_load(close, 6.0)["suggest"] is False


def test_proposal_stays_within_the_setting_bounds():
    huge = [{"start": "x", "hours": 12.0, "avg_w": 9000}] * MIN_NIGHTS
    assert suggest_overnight_load(huge, 6.0)["proposed_kwh"] == 50.0


def test_night_windows_are_complete_nights_before_today():
    w = night_windows(52.13, 5.29, date(2026, 12, 8), AMS, 3)
    assert len(w) == 3
    assert all(e > s for s, e in w)
    assert w[-1][1].date() == date(2026, 12, 8)  # last window ends this morning


def test_api_is_advice_only_and_never_writes_settings(tmp_path):
    from fastapi.testclient import TestClient

    from ems.sources.mock import MockSource
    from ems.sources.prices import MockPriceSource
    from ems.storage.settings import SettingsStore
    from ems.web.api import create_app

    app = create_app(MockSource(), dry_run=True, dev_mode="mock", tz=AMS,
                     price_source=MockPriceSource(AMS),
                     settings_store=SettingsStore(str(tmp_path / "ems.sqlite")))
    with TestClient(app) as c:
        before = c.get("/api/settings").json()["values"]
        body = c.get("/api/advisor/overnight-load").json()
        assert body["automatic"] is False
        sug = body["suggestion"]
        assert sug["configured_kwh"] == before["battery.overnight_load_kwh"]
        assert sug["suggest"] is False and sug["nights"] < MIN_NIGHTS  # fresh store: no history
        assert c.get("/api/settings").json()["values"] == before


def test_route_queries_history_in_utc():
    """Review #82: the query start must be UTC, or the first local hours of a night are dropped."""
    import asyncio
    from types import SimpleNamespace

    from ems.web.routes.overnight_load import build_router

    calls = []

    async def derived_between(start_iso, end_iso, limit=6000):
        calls.append(start_iso)
        return []

    ctx = SimpleNamespace(
        settings_cache={"battery.overnight_load_kwh": 6.0, "site.lat": 52.13, "site.lon": 5.29},
        store=SimpleNamespace(derived_between=derived_between),
        site_tz=AMS, sample_cadence_seconds=lambda: 60.0,
    )
    router = build_router(ctx)
    endpoint = next(r.endpoint for r in router.routes if r.path == "/api/advisor/overnight-load")
    body = asyncio.run(endpoint())
    assert body["automatic"] is False
    assert len(calls) == 1 and calls[0].endswith("+00:00")
