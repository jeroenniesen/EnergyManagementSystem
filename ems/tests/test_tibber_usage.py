"""Tibber billed usage: parser, chunked cached fetch, totals and the bill route."""
from __future__ import annotations

import base64
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from fastapi import FastAPI
from fastapi.testclient import TestClient

from ems.sources.tibber_usage import (
    TibberUsageReader,
    _chunks,
    cursor_for,
    parse_usage,
    summarize,
)
from ems.web.routes.tibber import build_router

AMS = ZoneInfo("Europe/Amsterdam")


def _payload(first: date, n: int) -> dict:
    cons, prod = [], []
    for i in range(n):
        d = first + timedelta(days=i)
        ts = f"{d.isoformat()}T00:00:00.000+01:00"
        cons.append({"from": ts, "consumption": 10.0, "cost": 2.5})
        prod.append({"from": ts, "production": 4.0, "profit": 0.5})
    return {"viewer": {"homes": [{"consumption": {"nodes": cons},
                                  "production": {"nodes": prod}}]}}


class FakeTibber:
    """Answers like Tibber: `first` daily nodes after the cursor, nothing for today or later."""

    def __init__(self, today: date, *, inclusive: bool = False) -> None:
        self.today = today
        self.inclusive = inclusive  # if Tibber's `after` counted its own day
        self.calls: list[dict] = []

    def __call__(self, url, token, body):
        self.calls.append(body["variables"])
        ts = base64.b64decode(body["variables"]["after"]).decode()
        start = datetime.fromisoformat(ts).date() + timedelta(days=0 if self.inclusive else 1)
        n = min(body["variables"]["n"], max(0, (self.today - start).days))
        return _payload(start, n)


def test_cursor_is_base64_of_the_previous_local_midnight():
    raw = base64.b64decode(cursor_for(date(2026, 12, 1), AMS)).decode()
    assert raw == "2026-11-30T00:00:00+01:00"


def test_parse_usage_merges_consumption_and_production():
    got = parse_usage(_payload(date(2026, 12, 1), 2))
    assert set(got) == {"2026-12-01", "2026-12-02"}
    d = got["2026-12-01"]
    assert (d.import_kwh, d.cost_eur, d.export_kwh, d.profit_eur) == (10.0, 2.5, 4.0, 0.5)


def test_parse_usage_skips_empty_nodes_and_bad_data():
    data = {"viewer": {"homes": [{
        "consumption": {"nodes": [{"from": "2026-12-01T00:00:00+01:00", "consumption": None,
                                   "cost": None}, "junk"]},
        "production": None}]}}
    assert parse_usage(data) == {}
    assert parse_usage({}) == {}


def test_chunks_split_runs_and_cap_at_30_days():
    days = [date(2026, 1, 1) + timedelta(days=i) for i in range(40)] + [date(2026, 3, 1)]
    runs = _chunks(days)
    assert [len(r) for r in runs] == [30, 10, 1]


def test_reader_fetches_once_then_serves_from_cache():
    today = date(2026, 12, 15)
    fake = FakeTibber(today)
    reader = TibberUsageReader(tz=AMS, http_post=fake)
    got = reader.days("tok", date(2026, 12, 1), date(2026, 12, 31), today)
    assert [d.day for d in got][0] == "2026-12-01" and got[-1].day == "2026-12-14"
    # One node more than the 14 missing days; Tibber has nothing for today, so none is used.
    assert len(fake.calls) == 1 and fake.calls[0]["n"] == 15
    reader.days("tok", date(2026, 12, 1), date(2026, 12, 31), today)
    assert len(fake.calls) == 1


def test_reader_chunks_a_year():
    today = date(2027, 1, 1)
    fake = FakeTibber(today)
    got = TibberUsageReader(tz=AMS, http_post=fake).days(
        "tok", date(2026, 1, 1), date(2026, 12, 31), today)
    assert len(got) == 365 and len(fake.calls) == 13
    assert all(c["n"] <= 31 for c in fake.calls)


def test_reader_is_complete_when_the_cursor_counts_its_own_day():
    today = date(2027, 1, 1)
    fake = FakeTibber(today, inclusive=True)
    got = TibberUsageReader(tz=AMS, http_post=fake).days(
        "tok", date(2026, 1, 1), date(2026, 12, 31), today)
    assert len(got) == 365  # no run loses its last day


def test_cache_is_per_tibber_account():
    today = date(2026, 12, 15)
    fake = FakeTibber(today)
    reader = TibberUsageReader(tz=AMS, http_post=fake)
    reader.days("old-token", date(2026, 12, 1), date(2026, 12, 10), today)
    reader.days("new-token", date(2026, 12, 1), date(2026, 12, 10), today)
    assert len(fake.calls) == 2  # the new account is asked, not served the old one's days
    assert not any("old-token" in k or "new-token" in k for k in reader._memory)


def test_reader_never_asks_further_back_than_the_history_cap():
    today = date(2026, 12, 15)
    fake = FakeTibber(today)
    reader = TibberUsageReader(tz=AMS, http_post=fake)
    assert reader.days("tok", date(2001, 1, 1), date(2001, 12, 31), today) == []
    assert fake.calls == []


def test_reader_cools_down_after_a_failed_fetch():
    today = date(2026, 12, 15)
    calls: list[int] = []
    clock = [1000.0]

    def boom(u, t, b):
        calls.append(1)
        raise RuntimeError("429")

    reader = TibberUsageReader(tz=AMS, http_post=boom)
    reader._monotonic = lambda: clock[0]
    for _ in range(3):
        try:
            reader.days("tok", date(2026, 12, 1), date(2026, 12, 10), today)
        except RuntimeError:
            pass
    assert len(calls) == 1
    clock[0] += 301
    try:
        reader.days("tok", date(2026, 12, 1), date(2026, 12, 10), today)
    except RuntimeError:
        pass
    assert len(calls) == 2


def test_reader_without_token_or_future_window_asks_nothing():
    fake = FakeTibber(date(2026, 12, 15))
    reader = TibberUsageReader(tz=AMS, http_post=fake)
    assert reader.days("", date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 15)) == []
    assert reader.days("tok", date(2026, 12, 15), date(2026, 12, 15), date(2026, 12, 15)) == []
    assert fake.calls == []


def test_summarize_totals_and_net():
    days = list(parse_usage(_payload(date(2026, 12, 1), 3)).values())
    s = summarize(days, 31)
    assert s["days_with_data"] == 3 and s["days_in_window"] == 31
    assert s["through"] == "2026-12-03"
    assert s["import_kwh"] == 30.0 and s["cost_eur"] == 7.5
    assert s["export_kwh"] == 12.0 and s["profit_eur"] == 1.5 and s["net_eur"] == 6.0
    empty = summarize([], 7)
    assert empty["cost_eur"] is None and empty["net_eur"] is None and empty["through"] is None


def _client(token: str, post, now: datetime) -> TestClient:
    app = FastAPI()
    ctx = SimpleNamespace(settings_cache={"prices.tibber_token": token}, site_tz=AMS,
                          cache_store=None)
    app.include_router(build_router(
        ctx, usage_reader=TibberUsageReader(tz=AMS, http_post=post), clock=lambda: now))
    return TestClient(app)


def test_bill_route_month():
    now = datetime(2026, 12, 15, 12, tzinfo=AMS)
    out = _client("tok", FakeTibber(now.date()), now).get(
        "/api/tibber/bill", params={"period": "month"}).json()
    assert out["available"] is True and out["partial"] is True
    assert out["days_in_window"] == 31 and out["days_with_data"] == 14
    assert out["cost_eur"] == 35.0 and out["through"] == "2026-12-14"


def test_bill_route_errors():
    now = datetime(2026, 12, 15, 12, tzinfo=AMS)
    assert _client("", FakeTibber(now.date()), now).get(
        "/api/tibber/bill").json()["error"] == "no_token"

    def boom(u, t, b):
        raise RuntimeError("429")

    out = _client("tok", boom, now).get("/api/tibber/bill", params={"period": "week"}).json()
    assert out["available"] is False and out["error"] == "unavailable"
    bad = _client("tok", boom, now).get("/api/tibber/bill", params={"date": "x"})
    assert bad.status_code == 422
