"""Substitute a second meter without changing the observation loop or car advice."""

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from ems.chargers import ADAPTERS, Adapter, configured_monitor
from ems.sources.charger import Reading, State
from ems.sources.mock import MockSource
from ems.web.api import create_app


def test_second_adapter_is_isolated_and_closes(monkeypatch):
    stop = asyncio.Event()

    class Other:
        closed = False

        def read(self):
            stop.set()
            return Reading(State.CHARGING, power_w=4000, total_wh=8300, session_wh=2100)

        def close(self):
            self.closed = True

    other = Other()
    monkeypatch.setitem(ADAPTERS, "other", Adapter("Other meter", lambda env: other))
    storage = AsyncMock()
    storage.all.return_value = {"peblar.observation.v1": {"base_wh": 999}}
    env = {"EMS_CHARGER_DRIVER": "other", "EMS_PEBLAR_IP": "invalid"}
    monitor = configured_monitor("live", storage, None, env=env)
    asyncio.run(monitor.run(stop))
    assert other.closed
    assert storage.set_many.call_args.args[0]["other.observation.v1"]["base_wh"] == 6200
    data = monitor.snapshot(datetime.now(UTC))
    assert data["label"] == "Other meter" and data["session_wh"] == 2100
    assert "peblar" not in repr(data).lower()
    for driver in ("off", "missing"):
        env["EMS_CHARGER_DRIVER"] = driver
        assert configured_monitor("live", storage, None, env=env) is None


def test_old_peblar_history_is_readable_in_both_clients():
    storage = AsyncMock()
    old = {
        "start": None,
        "end": datetime.now(UTC).isoformat(),
        "homewizard_wh": None,
        "peblar_wh": 5200,
    }
    storage.all.return_value = {"peblar.observation.v1": {"recent": [old]}}
    monitor = configured_monitor("live", storage, None, env={"EMS_PEBLAR_IP": "invalid"})
    asyncio.run(monitor.restore())
    row = monitor.snapshot(datetime.now(UTC))["recent"][0]
    assert row["peblar_wh"] == row["charger_wh"] == 5200
    assert "charger_wh" not in old


def test_no_charger_returns_original_advice_even_for_legacy_configuration(monkeypatch):
    for name in ("EMS_CHARGER_DRIVER", "EMS_PEBLAR_IP", "EMS_PEBLAR_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    assert configured_monitor("live", None, None) is None
    with TestClient(create_app(MockSource(), dry_run=True, dev_mode="mock")) as client:
        response = client.get("/api/car/plan")
        assert response.status_code == 200 and "charger" not in response.json()
        assert response.json()["enabled"] is False


def test_optional_adapter_failure_is_isolated(monkeypatch, caplog):
    def broken(env):
        raise RuntimeError("sensitive-placeholder")

    monkeypatch.setitem(ADAPTERS, "broken", Adapter("Other meter", broken))
    m = configured_monitor("live", None, None, env={"EMS_CHARGER_DRIVER": "broken"})
    assert m.reader is None
    assert m.snapshot(datetime.now(UTC))["state"] == "unknown"
    assert "sensitive-placeholder" not in caplog.text
