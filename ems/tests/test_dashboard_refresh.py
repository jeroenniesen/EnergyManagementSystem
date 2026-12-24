"""One request for the whole dashboard (review point 11)."""
from __future__ import annotations

import asyncio
import time
from datetime import date
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from ems.sources.mock import MockSource
from ems.sources.prices import MockPriceSource
from ems.storage.history import HistoryStore
from ems.storage.settings import SettingsStore
from ems.tests.conftest import NO_HISTORY_PURGE
from ems.web.api import create_app
from ems.web.routes.dashboard_refresh import _PARTS

URL = f"/api/dashboard/refresh?day={date.today().isoformat()}"
TZ = ZoneInfo("Europe/Amsterdam")


@pytest.fixture
def client(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    app = create_app(MockSource(), dry_run=True, dev_mode="mock", tz=TZ, store=HistoryStore(db),
                     settings_store=SettingsStore(db), price_source=MockPriceSource(TZ),
                     **NO_HISTORY_PURGE)
    with TestClient(app) as c:
        yield c


def test_every_part_equals_its_endpoint(client):
    parts = client.get(URL).json()["parts"]
    assert set(parts) == set(_PARTS)
    for key in ("strategy", "battery", "reserve"):
        assert parts[key]["data"] == client.get(_PARTS[key][0]).json()
    for key, part in parts.items():
        path, query = _PARTS[key]
        direct = client.get(f"{path}?{query.format(day=date.today().isoformat())}")
        if direct.status_code == 200:
            assert set(part["data"]) == set(direct.json()), key
        else:
            assert part == {"status": direct.status_code}


def test_unchanged_parts_come_without_data(client):
    first = client.get(URL).json()["parts"]
    have = ",".join(f"{k}:{p['hash']}" for k, p in first.items() if "hash" in p)
    second = client.get(URL, params={"day": date.today().isoformat(), "have": have}).json()["parts"]
    assert second["strategy"] == {"hash": first["strategy"]["hash"]}
    assert "data" in second["dashboard"]  # carries its own time, so it always changes


def test_one_broken_part_leaves_the_rest(client, monkeypatch):
    from ems.web.routes import dashboard_refresh

    ask = dashboard_refresh._ask

    async def broken(request, path, query):
        if path == "/api/battery-plan":
            raise RuntimeError("planner bug")
        return await ask(request, path, query)

    monkeypatch.setattr(dashboard_refresh, "_ask", broken)
    parts = client.get(URL).json()["parts"]
    assert parts["plan"] == {"status": 500} and "data" in parts["dashboard"]


def test_a_slow_part_does_not_hold_back_the_rest(client, monkeypatch):
    from ems.web.routes import dashboard_refresh

    ask, asked = dashboard_refresh._ask, []

    async def slow(request, path, query):
        asked.append(path)
        if path == "/api/battery":
            await asyncio.sleep(3)
        return await ask(request, path, query)

    monkeypatch.setattr(dashboard_refresh, "_ask", slow)
    monkeypatch.setattr(dashboard_refresh, "PART_TIMEOUT_S", 0.8)
    began = time.monotonic()
    parts = client.get(URL).json()["parts"]
    assert time.monotonic() - began < 2.5
    assert parts["battery"] == {"pending": True} and "data" in parts["dashboard"]
    # The browser is already asking for it, so the server does not start it again.
    asked.clear()
    params = {"day": date.today().isoformat(), "have": "battery:wait"}
    parts = client.get(URL, params=params).json()["parts"]
    assert parts["battery"] == {"pending": True} and "/api/battery" not in asked


def test_a_bad_day_is_refused(client):
    assert client.get("/api/dashboard/refresh?day=2026-12-24%26period=year").status_code == 422
    assert client.get("/api/dashboard/refresh").status_code == 422


def test_it_needs_the_same_access_as_the_endpoints(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    app = create_app(MockSource(), dry_run=True, dev_mode="mock", tz=TZ, store=HistoryStore(db),
                     settings_store=SettingsStore(db), web_auth_token="s3cret",
                     **NO_HISTORY_PURGE)
    with TestClient(app) as c:
        assert c.get("/api/dashboard").status_code == c.get(URL).status_code
        ok = c.get(URL, headers={"Authorization": "Bearer s3cret"})
        assert "data" in ok.json()["parts"]["dashboard"]
