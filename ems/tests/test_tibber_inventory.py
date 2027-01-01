"""Only synthetic vehicle metadata and locally simulated observations."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

from ems.sources.tibber_inventory import describe, inventory
from ems.sources.vehicle import VehicleLevel
from ems.sources.vehicle_tibber import TibberVehicle
from ems.vehicles import VehicleMonitor


def test_metadata_is_bounded_and_never_contains_values_or_unrecognized_identifiers():
    now = datetime.now(UTC)
    data = {
        "id": "PRIVATE",
        "externalId": "PRIVATE",
        "status": {"lastSeen": now.isoformat(), "isOnline": False},
        "attributes": [
            {"id": "vinNumber", "value": "PRIVATE"},
            {"id": "PRIVATE", "$type": "dateTime", "value": now.isoformat()},
            {"id": "charging.schedule", "value": None},
            {"id": "connector.status", "value": "PRIVATE", "unit": "PRIVATE"},
            {"id": "charging.status", "value": " "},
            {"id": "departureTime"},
            {"id": "range.remaining", "value": 0, "unit": "km"},
        ],
        "capabilities": [{"id": "storage.stateOfCharge", "value": 41.5, "unit": "%"}] * 100,
        "supportedHistory": {
            "resolutions": ["day", "quarterHour", "PRIVATE"],
            "maxRetentionDays": "30",
        },
    }
    fields = inventory(data)
    result = describe(fields, now + timedelta(minutes=5))
    assert result["contact"] == "current"
    assert describe(fields, now - timedelta(seconds=1))["contact"] == "unknown"
    assert describe(fields, now + timedelta(minutes=16))["contact"] == "older"
    assert result["other"] == 2 and result["other_dates"] == 1
    assert result["resolutions"] == ["quarterHour", "day"]
    assert result["retention_days"] == 30
    assert len(result["fields"]) == 7
    assert {f["field"]: f["shape"] for f in result["fields"]} == {
        "isOnline": "boolean",
        "storage.stateOfCharge": "duplicate",
        "connector.status": "string",
        "charging.schedule": "null",
        "charging.status": "empty",
        "departureTime": "missing",
        "range.remaining": "number",
    }
    for private in ("PRIVATE", "vinNumber", "41.5", now.isoformat()):
        assert private not in json.dumps(result)
    assert describe(inventory({"supportedHistory": {"resolutions": []}}), now)["resolutions"] == []


def test_recovery_signals_same_fresh_reading_once_and_invalidates_inventory(tmp_path):
    async def simulate():
        settings = {"ev.advice_enabled": True, "ev.soc_source": "tibber"}
        monitor = VehicleMonitor(settings, {"EMS_EV_TIBBER_GRANT": str(tmp_path / "fake")})
        reader = monitor.reader
        assert isinstance(reader, TibberVehicle)
        now = datetime.now(UTC)
        level = VehicleLevel(0, now)
        monitor.on_level = Mock()

        async def success():
            reader.inventory = inventory({"status": {"lastSeen": now.isoformat()}})
            return level

        async def failure():
            raise TimeoutError

        reader.read = success
        await monitor.poll()
        assert monitor.tibber_diagnostics(datetime.now(UTC))["contact"] == "recent"
        assert monitor.tibber_diagnostics(now + timedelta(minutes=16)) is None
        reader.read = failure
        await monitor.poll()
        assert monitor.tibber_diagnostics(datetime.now(UTC)) is None
        reader.read = success
        await monitor.poll()
        await monitor.poll()
        assert monitor.on_level.call_count == 2
        assert monitor.latest.reported_at == now
        settings["ev.soc_source"] = "manual"
        monitor.configure()
        assert monitor.tibber_diagnostics(datetime.now(UTC)) is None

    asyncio.run(simulate())


def test_invalid_reading_explains_missing_soc_without_selecting_a_target(tmp_path):
    import httpx

    async def simulate():
        path = tmp_path / "fake"
        monitor = VehicleMonitor(
            {"ev.advice_enabled": True, "ev.soc_source": "tibber"},
            {"EMS_EV_TIBBER_GRANT": str(path)},
        )
        reader = monitor.reader
        reader.save(
            dict(
                home_id="home",
                device_id="car",
                client_id="fake",
                access_token="test",
                refresh_token="test",
                pkce=True,
            )
        )
        data = {
            "id": "car",
            "status": {"lastSeen": datetime.now(UTC).isoformat()},
            "capabilities": [{"id": "storage.targetStateOfCharge", "value": 90}],
        }
        transport = httpx.MockTransport(lambda req: httpx.Response(200, json=data))
        async with httpx.AsyncClient(transport=transport) as client:
            reader.read = lambda: reader.fetch(client)
            await monitor.poll()
            assert monitor.error == "invalid" and monitor.latest is None
            report = monitor.tibber_diagnostics(datetime.now(UTC))
            assert [f["field"] for f in report["fields"]] == ["storage.targetStateOfCharge"]
            data["id"] = "different"
            await monitor.poll()
            assert monitor.tibber_diagnostics(datetime.now(UTC)) is None

    asyncio.run(simulate())
