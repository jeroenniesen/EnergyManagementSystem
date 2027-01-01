"""Supplier presets + day-ahead prices (homeowner review gap 7)."""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from ems import suppliers
from ems.connection import live_control_capable
from ems.settings import validate_settings
from ems.sources.dayahead import DayAheadPriceSource, parse_day
from ems.sources.price_factory import build_price_source, live_price_provider
from ems.sources.prices import MockPriceSource
from ems.sources.tibber import TibberPriceSource
from ems.tests.test_battery_plan_api import _app

AMS = ZoneInfo("Europe/Amsterdam")


def _day(start: str, values: list[float], minutes: int = 15) -> dict:
    t0 = datetime.fromisoformat(start)
    from datetime import timedelta

    return {"base": [{"start": (t0 + timedelta(minutes=minutes * i)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                      "end": (t0 + timedelta(minutes=minutes * (i + 1))).strftime(
                          "%Y-%m-%dT%H:%M:%SZ"),
                      "price": {"value": v}} for i, v in enumerate(values)]}


def test_bundled_presets_are_valid_and_dated():
    doc = suppliers.bundled()
    assert doc["last_checked"] >= "2026-11-01"
    ids = {s["id"] for s in doc["suppliers"]}
    assert {"tibber", "other"} <= ids
    for s in doc["suppliers"]:
        assert 0.0 <= s["export_fee_eur_per_kwh"] <= 0.02  # dynamic contracts: €0–0,02


def test_validate_drops_bad_entries_and_bad_documents():
    good = suppliers.bundled()
    doc = {**good, "suppliers": good["suppliers"] + [{"id": "Bad Id", "name": "x"}]}
    assert len(suppliers.validate(doc)["suppliers"]) == len(good["suppliers"])
    assert suppliers.validate({"suppliers": []}) is None
    assert suppliers.validate([1, 2]) is None


def test_settings_for_a_preset():
    frank = suppliers.find(suppliers.bundled(), "frank_energie")
    out = suppliers.settings_for(frank)
    assert out["prices.supplier"] == "frank_energie"
    assert out["prices.supplier_markup_eur_per_kwh"] == 0.0182
    # export = all-in − tax − fee = spot × VAT − the supplier's own export deduction
    assert out["grid_fees.export_fee_eur_per_kwh"] == 0.0364
    assert out["grid_fees.price_includes_all_fees"] is True
    assert out["connection.use_live_prices"] is True
    assert "prices.battery_tax_refund" not in out  # unknown → left as it is
    other = suppliers.settings_for(suppliers.find(suppliers.bundled(), "other"), markup=0.031)
    assert other["prices.supplier_markup_eur_per_kwh"] == 0.031
    assert other["grid_fees.export_fee_eur_per_kwh"] == 0.031
    tib = suppliers.settings_for(suppliers.find(suppliers.bundled(), "tibber"))
    assert "connection.use_live_prices" not in tib  # Tibber still needs its token
    assert suppliers.settings_for({**frank, "battery_tax_refund": True})[
        "prices.battery_tax_refund"] is True


def test_parse_day_adds_vat_markup_and_tax_and_expands_hours():
    slots = parse_day(_day("2026-12-13T23:00:00", [0.10, -0.02]), markup=0.02, energy_tax=0.1065)
    assert [round(s.eur_per_kwh, 4) for s in slots] == [0.2475, 0.1023]
    hourly = parse_day(_day("2026-12-13T23:00:00", [0.10], minutes=60), markup=0.0,
                       energy_tax=0.0)
    assert len(hourly) == 4 and hourly[1].start.minute == 15
    assert parse_day({"base": [{"start": "x"}]}, markup=0, energy_tax=0) == []
    assert parse_day(None, markup=0, energy_tax=0) == []


def test_dayahead_source_today_required_tomorrow_optional():
    calls: list[dict] = []

    def get(url, params):
        calls.append(params)
        if params["date"] == "15-12-2026":
            raise RuntimeError("not published yet")
        return _day("2026-12-13T23:00:00", [0.1] * 96)

    src = DayAheadPriceSource(tz=AMS, markup_eur_per_kwh=0.02, energy_tax_eur_per_kwh=0.1,
                              http_get=get,
                              clock=lambda: datetime(2026, 12, 14, 9, 0, tzinfo=UTC))
    slots = src.slots()
    assert len(slots) == 96 and slots[0].start.tzinfo is not None
    assert [c["date"] for c in calls] == ["14-12-2026", "15-12-2026"]
    assert calls[0]["interval"] == "INTERVAL_QUARTER"
    assert isinstance(src, TibberPriceSource)  # same cache / outage / fallback behaviour


def test_factory_picks_dayahead_without_a_token_and_keeps_tibber_as_default():
    base = {"connection.use_live_prices": True}
    assert live_price_provider(base) is None  # Tibber default, no token
    assert live_price_provider({**base, "prices.tibber_token": "t"}) == "tibber"
    assert live_price_provider({**base, "prices.supplier": "tibber",
                                "prices.tibber_token": "t"}) == "tibber"
    assert live_price_provider({**base, "prices.supplier": "zonneplan"}) == "dayahead"
    assert live_price_provider({**base, "prices.supplier": "new_relay_only"}) == "dayahead"
    assert live_price_provider({"prices.supplier": "zonneplan"}) is None  # live prices off
    src = build_price_source({**base, "prices.supplier": "zonneplan",
                              "prices.supplier_markup_eur_per_kwh": 0.02}, AMS,
                             http_get=lambda u, p: {"base": []})
    assert isinstance(src, DayAheadPriceSource)
    assert isinstance(build_price_source({"prices.supplier": "zonneplan"}, AMS), MockPriceSource)



def test_dayahead_source_delivers_the_market_price_and_can_trade():
    # The source rebuilds each slot; the bare market price must survive, or trading stays blocked.
    from ems.planner.trading import _build_path_t, trading_config_from_settings
    from ems.settings import effective_settings

    now = datetime(2027, 1, 14, 23, tzinfo=UTC)
    spots = [0.03] * 68 + [0.45] * 16 + [0.11] * 12
    src = DayAheadPriceSource(
        tz=AMS, markup_eur_per_kwh=0.02, energy_tax_eur_per_kwh=0.1065, clock=lambda: now,
        http_get=lambda u, p: _day(now.isoformat(), spots) if p["date"] == "15-01-2027"
        else {"base": []})
    slots = src.slots()
    assert [s.market_eur_per_kwh for s in slots] == spots
    cfg = trading_config_from_settings(effective_settings({
        "prices.supplier": "zonneplan", "prices.supplier_markup_eur_per_kwh": 0.02,
        "grid_fees.export_fee_eur_per_kwh": 0.02, "planner.trading_enabled": True}))
    plan, gain, _, _ = _build_path_t(slots, now, cfg, soc_pct=10)
    assert plan is not None and gain > 0.5


def test_arming_accepts_a_dayahead_supplier():
    eff = {"connection.use_live_devices": True, "meters.p1_ip": "1.2.3.4",
           "battery.indevolt_ip": "1.2.3.5", "connection.use_live_prices": True}
    assert live_control_capable(eff) is False
    assert live_control_capable({**eff, "prices.supplier": "anwb"}) is True


def test_supplier_setting_validation():
    assert "prices.supplier" in validate_settings({"prices.supplier": "Frank Energie"})[1]
    clean, errors = validate_settings({"prices.supplier": "frank_energie",
                                       "prices.supplier_markup_eur_per_kwh": 0.0182})
    assert errors == {} and clean["prices.supplier"] == "frank_energie"


def test_preset_cache_prefers_a_valid_relay_copy():
    good = suppliers.bundled()
    newer = {**good, "last_checked": "2027-01-15"}
    state = {"doc": newer, "calls": 0}

    async def get(url):
        state["calls"] += 1
        assert url.endswith("/v1/supplier-presets")
        return state["doc"]

    now = [0.0]
    cache = suppliers.PresetCache("relay.example", http_get=get, clock=lambda: now[0])
    got = asyncio.run(cache.get())
    assert got["origin"] == "relay" and got["last_checked"] == "2027-01-15"
    asyncio.run(cache.get())
    assert state["calls"] == 1  # cached for a day
    offline = suppliers.PresetCache(None)
    assert asyncio.run(offline.get())["origin"] == "bundled"
    state["doc"] = {"junk": True}
    broken = suppliers.PresetCache("relay.example", http_get=get, clock=lambda: now[0])
    assert asyncio.run(broken.get())["origin"] == "bundled"


def test_route_lists_presets_and_the_current_choice(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        out = c.get("/api/suppliers").json()
        assert out["origin"] == "bundled" and out["current"]["price_source"] == "tibber"
        c.post("/api/settings", json={"prices.supplier": "zonneplan",
                                      "prices.supplier_markup_eur_per_kwh": 0.02})
        cur = c.get("/api/suppliers").json()["current"]
    assert cur["supplier"] == "zonneplan" and cur["price_source"] == "dayahead"
