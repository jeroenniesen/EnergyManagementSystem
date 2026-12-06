"""GET /api/advisor/optimizer + /api/advisor/battery-economics — advice only (review V1/V3/V4).

The hard guarantee: neither endpoint writes settings nor calls ModeController.decide.
"""
from __future__ import annotations

from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from ems.control.mode_controller import ModeController
from ems.lifecycle import Lifecycle
from ems.sources.battery import MockBatteryDriver
from ems.sources.forecast import MockSolarForecastSource
from ems.sources.mock import MockSource
from ems.sources.prices import MockPriceSource
from ems.storage.settings import SettingsStore
from ems.web.api import create_app

AMS = ZoneInfo("Europe/Amsterdam")


def _app(tmp_path, controller=None):
    return create_app(
        MockSource(),
        dry_run=True,
        dev_mode="mock",
        tz=AMS,
        price_source=MockPriceSource(AMS),
        solar_forecast=MockSolarForecastSource(AMS),
        settings_store=SettingsStore(str(tmp_path / "ems.sqlite")),
        controller=controller,
    )


def test_advisor_endpoints_are_read_only(tmp_path, monkeypatch):
    controller = ModeController(MockBatteryDriver(), Lifecycle(dry_run=True), dry_run=True)
    calls: list[object] = []
    monkeypatch.setattr(controller, "decide", lambda *a, **k: calls.append((a, k)))
    with TestClient(_app(tmp_path, controller)) as c:
        before = c.get("/api/settings").json()["values"]
        calls.clear()
        r1 = c.get("/api/advisor/optimizer")
        r2 = c.get("/api/advisor/battery-economics",
                   params={"purchase_eur": 6000, "warranty_cycles": 6000})
        after = c.get("/api/settings").json()["values"]
    assert r1.status_code == 200 and r2.status_code == 200
    assert calls == []
    assert before == after
    body = r1.json()
    assert body["automatic"] is False and body["applied"] is False
    assert isinstance(body["available"], bool)
    if body["available"]:
        cmp = body["comparison"]
        assert {"rule_based", "optimizer", "optimizer_saves_eur"} <= set(cmp)
        assert body["optimizer_plan"] and body["rule_based_plan"]
    econ = r2.json()
    assert econ["automatic"] is False
    assert econ["round_trip_efficiency"]["configured"] == pytest.approx(0.90)
    assert econ["degradation_eur_per_kwh"]["suggested"]["eur_per_kwh"] > 0


def test_battery_economics_without_purchase_data_gives_hint(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        body = c.get("/api/advisor/battery-economics").json()
    assert body["degradation_eur_per_kwh"]["suggested"] is None
    assert "purchase_eur" in body["degradation_eur_per_kwh"]["hint"]


def test_battery_economics_rejects_bad_query(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        r = c.get("/api/advisor/battery-economics", params={"purchase_eur": -5})
    assert r.status_code == 422
