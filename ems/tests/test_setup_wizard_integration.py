"""Setup wizard save against the real FastAPI app (#415) — no route mocks."""
from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from ems.storage.settings import SettingsStore
from ems.tests.test_setup_settings import _admin_headers, _app, _seed_admin

# Mirrors buildBatteryLinkPayload() in ems/web/frontend/src/setupFlow.ts L17-29:
# battery IP, connection.use_live_devices, optional meters.p1_ip when the wizard asks for P1.
_WIZARD_BATTERY_LINK_PAYLOAD = {
    "battery.indevolt_ip": "192.168.1.61",
    "connection.use_live_devices": True,
    "meters.p1_ip": "192.168.1.10",
}

_ARM_STEP2_BLOCK_DETAIL = "Ontbreekt: stap 2 — bekijk de dry-run"


def test_wizard_battery_link_payload_persists_via_setup_settings(tmp_path):
    app, db = _app(tmp_path)
    store = SettingsStore(db)
    _seed_admin(db)
    with TestClient(app) as c:
        h = _admin_headers(c)
        r = c.post("/api/setup/settings", json=_WIZARD_BATTERY_LINK_PAYLOAD, headers=h)
        assert r.status_code == 200
        body = r.json()
        assert body["restart_required"] is True
        values = body["values"]
        assert values["battery.indevolt_ip"] == "192.168.1.61"
        assert values["connection.use_live_devices"] is True
        assert values["meters.p1_ip"] == "192.168.1.10"
        assert values.get("control.allow_export_discharge") is False

        get_vals = c.get("/api/settings", headers=h).json()["values"]
        assert get_vals["battery.indevolt_ip"] == "192.168.1.61"
        assert get_vals["connection.use_live_devices"] is True
        assert get_vals["meters.p1_ip"] == "192.168.1.10"
        assert get_vals.get("control.allow_export_discharge") is False

    async def stored():
        await store.init()
        return await store.all()

    persisted = asyncio.run(stored())
    assert persisted.get("battery.indevolt_ip") == "192.168.1.61"
    assert persisted.get("connection.use_live_devices") is True
    assert persisted.get("meters.p1_ip") == "192.168.1.10"
    assert persisted.get("control.allow_export_discharge") is not True


def test_setup_route_rejects_allow_export_discharge_arm(tmp_path):
    app, db = _app(tmp_path)
    store = SettingsStore(db)

    async def snapshot():
        await store.init()
        return await store.all()

    before = asyncio.run(snapshot())
    _seed_admin(db)
    with TestClient(app) as c:
        h = _admin_headers(c)
        r = c.post(
            "/api/setup/settings",
            json={
                **_WIZARD_BATTERY_LINK_PAYLOAD,
                "control.allow_export_discharge": True,
            },
            headers=h,
        )
        assert r.status_code == 422
        assert "control.allow_export_discharge" in r.json()["errors"]
        assert (
            c.get("/api/settings", headers=h).json()["values"].get(
                "control.allow_export_discharge"
            )
            is False
        )
    assert asyncio.run(snapshot()) == before


def test_settings_rejects_allow_export_discharge_arm_without_dry_run_step(tmp_path):
    app, db = _app(tmp_path)
    _seed_admin(db)
    with TestClient(app) as c:
        h = _admin_headers(c)
        r = c.post("/api/settings", json={"control.allow_export_discharge": True}, headers=h)
        assert r.status_code == 409
        detail = r.json()["detail"]
        # Default test app is mock+dry_run — trading floors block before stap 2 (#339).
        floor_or_step2 = (
            detail == _ARM_STEP2_BLOCK_DETAIL
            or "dry-run" in detail.lower()
            or "watch only" in detail.lower()
        )
        assert floor_or_step2
        vals = c.get("/api/settings", headers=h).json()["values"]
        assert vals["control.allow_export_discharge"] is False


# --- #296: the whole wizard flow leaves control state byte-identical ---------------------------

def _control_snapshot(db: str) -> tuple:
    """Raw rows (bytes as stored) of every control.* setting + the persisted controller blob."""
    import sqlite3

    con = sqlite3.connect(db)
    try:
        settings_rows = con.execute(
            "SELECT key, value FROM settings WHERE key LIKE 'control.%' ORDER BY key"
        ).fetchall()
        state_rows = con.execute("SELECT * FROM control_state ORDER BY 1").fetchall()
    finally:
        con.close()
    return tuple(settings_rows), tuple(state_rows)



@pytest.mark.parametrize("operational", [False, True])
def test_full_wizard_flow_leaves_control_state_byte_equal(tmp_path, monkeypatch, operational):
    from ems import discovery
    from ems.storage.control_state import ControlStateStore

    async def fake_discover(subnets, **_kw):
        return {"devices": [], "subnets": subnets, "duration_ms": 1}

    monkeypatch.setattr(discovery, "discover", fake_discover)
    monkeypatch.setattr(discovery, "local_ipv4_addresses", lambda: ["192.168.1.5"])

    app, db = _app(tmp_path)
    store = SettingsStore(db)

    async def seed():
        await store.init()
        await store.set_many({"control.operational": operational, "control.dry_run": True})

    asyncio.run(seed())
    cs = ControlStateStore(db)
    cs.init()
    cs.save({"switches_today": 2, "last_requested": "AUTO"})
    _seed_admin(db)
    before = _control_snapshot(db)
    assert before[0] and before[1]

    steps = [
        _WIZARD_BATTERY_LINK_PAYLOAD,
        {"meters.p1_ip": "192.168.1.11"},
        {"prices.tibber_token": "tibber-test-token", "connection.use_live_prices": True},
        {"battery.min_reserve_soc": 15},
        {"site.lat": 52.37, "site.lon": 4.9, "site.kwp": 4.2, "meters.solar_ip": "192.168.1.12"},
        {"meters.car_ip": "192.168.1.13"},
    ]
    with TestClient(app) as c:
        h = _admin_headers(c)
        assert c.post("/api/setup/discover", headers=h).status_code == 200
        for payload in steps:
            r = c.post("/api/setup/settings", json=payload, headers=h)
            assert r.status_code == 200, (payload, r.json())
            assert not any(k.startswith("control.") for k in payload)
        checklist = c.get("/api/setup/checklist", headers=h).json()
        assert next(i for i in checklist["items"] if i["key"] == "forecast")["status"] == "Werkt"

    assert _control_snapshot(db) == before
