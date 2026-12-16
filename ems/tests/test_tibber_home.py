"""Tibber home details: parser, cache/backoff and the read-only route."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from fastapi import FastAPI
from fastapi.testclient import TestClient

from ems.sources.tibber_home import (
    HOME_QUERY,
    TibberHomeReader,
    fuse_suggestions,
    parse_home,
)
from ems.web.routes.tibber import build_router

PAYLOAD = {"viewer": {"homes": [{
    "id": "home-1",
    "timeZone": "Europe/Amsterdam",
    "mainFuseSize": 25,
    "address": {"city": "Utrecht", "postalCode": "3511AA",
                "latitude": "52.0907374", "longitude": "5.1214201"},
    "meteringPointData": {"gridCompany": "Stedin", "estimatedAnnualConsumption": 3100},
    "currentSubscription": {
        "status": "running", "validFrom": "2024-01-01T00:00:00+01:00", "validTo": None,
        "priceInfo": {"today": [
            {"total": 0.30, "energy": 0.10, "tax": 0.20, "startsAt": "2026-12-15T00:00:00+01:00"},
            {"total": 0.20, "energy": 0.04, "tax": 0.16, "startsAt": "2026-12-15T00:15:00+01:00"},
        ]},
    },
}]}}


def test_query_asks_for_the_fields_we_parse():
    for name in ("mainFuseSize", "latitude", "gridCompany", "energy", "tax", "validTo"):
        assert name in HOME_QUERY


def test_parse_home_reads_every_field():
    home = parse_home(PAYLOAD)
    assert home is not None
    assert home.time_zone == "Europe/Amsterdam"
    assert home.main_fuse_a == 25 and home.fuse_suggestions == ["1x25", "3x25"]
    assert home.latitude == 52.09074 and home.longitude == 5.12142
    assert home.grid_company == "Stedin" and home.estimated_annual_kwh == 3100.0
    assert home.subscription_status == "running" and home.subscription_valid_to is None
    split = home.price_split_today
    assert split is not None and split.slots == 2
    assert (split.total, split.energy, split.tax) == (0.25, 0.07, 0.18)


def test_parse_home_is_tolerant_of_missing_and_odd_values():
    data = {"viewer": {"homes": [{"mainFuseSize": None, "address": {"latitude": "x",
                                                                    "longitude": 0},
                                  "meteringPointData": None, "currentSubscription": None}]}}
    home = parse_home(data)
    assert home is not None
    assert home.main_fuse_a is None and home.fuse_suggestions == []
    assert home.latitude is None and home.longitude is None
    assert home.price_split_today is None and home.grid_company is None
    assert parse_home({"viewer": {"homes": []}}) is None
    assert parse_home({}) is None
    assert parse_home(PAYLOAD, home_index=3) is None


def test_fuse_suggestions_only_offer_known_presets():
    assert fuse_suggestions(35) == ["1x35", "3x35"]
    assert fuse_suggestions(40) == []
    assert fuse_suggestions(None) == []


def test_reader_caches_and_backs_off():
    now = [datetime(2026, 12, 15, 12, tzinfo=UTC)]
    calls: list[str] = []
    fail = [False]

    def post(url, token, body):
        calls.append(token)
        if fail[0]:
            raise RuntimeError("429")
        return PAYLOAD

    reader = TibberHomeReader(http_post=post, clock=lambda: now[0])
    assert reader.read("") == (None, "no_token")
    home, err = reader.read("tok")
    assert err is None and home is not None and home.main_fuse_a == 25
    reader.read("tok")
    assert len(calls) == 1  # cached
    now[0] += timedelta(hours=7)
    fail[0] = True
    assert reader.read("tok") == (None, "unavailable")
    reader.read("tok")
    assert len(calls) == 2  # backing off
    fail[0] = False
    reader.read("other")  # a new token is read at once
    assert len(calls) == 3


def test_reader_reports_an_account_without_homes():
    reader = TibberHomeReader(http_post=lambda u, t, b: {"viewer": {"homes": []}})
    assert reader.read("tok") == (None, "no_home")


def _client(token: str, post) -> TestClient:
    app = FastAPI()
    ctx = SimpleNamespace(settings_cache={"prices.tibber_token": token},
                          site_tz=ZoneInfo("Europe/Amsterdam"), cache_store=None)
    app.include_router(build_router(ctx, TibberHomeReader(http_post=post)))
    return TestClient(app)


def test_route_returns_suggestions():
    out = _client("tok", lambda u, t, b: PAYLOAD).get("/api/tibber/home").json()
    assert out["available"] is True and out["error"] is None
    assert out["home"]["fuse_suggestions"] == ["1x25", "3x25"]
    assert out["home"]["price_split_today"]["slots"] == 2


def test_route_without_token_makes_no_call():
    def post(u, t, b):
        raise AssertionError("must not call Tibber without a token")

    out = _client("", post).get("/api/tibber/home").json()
    assert out == {"available": False, "error": "no_token", "home": None}
