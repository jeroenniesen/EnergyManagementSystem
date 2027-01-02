import sqlite3

import httpx
import pytest
from fastapi.testclient import TestClient

from ems.sources.charger import State
from ems.sources.peblar_rest import PeblarRestReader
from ems.tests.test_car_plan_api import _app
from ems.tests.test_peblar_rest import payloads as payloads
from ems.tests.test_settings_admin_only import _app as identity_app
from ems.tests.test_settings_admin_only import _setup
from ems.web.routes.peblar import TOKEN

HOUSE = "/api/settings/house"
PATH = HOUSE + "/peblar"
AUTH = {"Authorization": "Bearer local-test"}
BODY = dict(action="connect", revision=0, ip="192.168.10.77", token="t" * 64)


@pytest.fixture()
def live(tmp_path, monkeypatch, payloads):
    from ems import chargers

    for key in ("EMS_CHARGER_DRIVER", "EMS_PEBLAR_IP", "EMS_PEBLAR_TOKEN"):
        monkeypatch.delenv(key, raising=False)

    payloads["health"]["AccessMode"] = "ReadWrite"
    payloads["system"]["ProductSn"] = "test-station"

    def simulate(request):
        assert request.method == "GET"
        part = request.url.path.split("/")[-1]
        if request.url.host == "192.168.10.99":
            raise httpx.ConnectError("offline")
        if part == "health":
            assert "Authorization" not in request.headers
        elif request.headers.get("Authorization") != BODY["token"]:
            return httpx.Response(401)
        return httpx.Response(200, json=payloads[part])

    original = chargers.configured_monitor
    init = PeblarRestReader.__init__

    def fake_transport(self, *args, **kwargs):
        init(self, *args, transport=httpx.MockTransport(simulate), **kwargs)

    monkeypatch.setattr(PeblarRestReader, "__init__", fake_transport)
    monkeypatch.setattr(
        chargers, "configured_monitor", lambda _, *a, **kw: original("live", *a, **kw)
    )
    return lambda: _app(tmp_path, token="local-test")


def test_pair_replace_restore_disconnect(live, tmp_path, caplog, payloads):
    app = live()
    with TestClient(app, headers=AUTH) as c:
        app.state.peblar_live = True
        assert c.get(HOUSE).json()["peblar"]["revision"] == 0
        assert c.post(PATH, json=BODY).status_code == 412
        assert app.state.charger is None
        assert c.post(PATH, json=dict(BODY, observe=True)).is_success
        assert app.state.charger.reader is not None
        key = app.state.charger._key
        assert c.get(HOUSE).json()["peblar"]["ip"] == BODY["ip"]
        assert BODY["token"] not in c.get(HOUSE).text + c.get("/api/settings").text + caplog.text
        assert c.post(PATH, json=BODY).status_code == 409
        with sqlite3.connect(tmp_path / "ems.sqlite") as db:
            row = db.execute("SELECT value FROM settings WHERE key=?", (TOKEN,)).fetchone()
            assert row and BODY["token"] not in row[0]
    app = live()
    with TestClient(app, headers=AUTH) as c:
        app.state.peblar_live = True
        assert app.state.charger._key == key
        assert app.state.charger.reader.read().state == State.CHARGING
        updated = dict(BODY, revision=1, observe=True, ip="192.168.10.78")
        assert c.post(PATH, json=dict(updated, token="x" * 64)).status_code == 502
        assert app.state.charger._key == key
        assert c.post(PATH, json=updated).is_success
        assert app.state.charger._key == key
        assert c.post(PATH, json=dict(action="disconnect", revision=2)).is_success
        with sqlite3.connect(tmp_path / "ems.sqlite") as db:
            assert not db.execute("SELECT value FROM settings WHERE key=?", (TOKEN,)).fetchall()
        assert c.post(PATH, json=dict(updated, revision=3)).is_success
        assert app.state.charger._key == key
        payloads["system"]["ProductSn"] = "different-station"
        assert app.state.charger.reader.read().state == State.UNKNOWN
        assert c.post(PATH, json=dict(updated, revision=4)).is_success
        assert app.state.charger._key != key
        assert c.post(PATH, json=dict(action="disconnect", revision=5)).is_success
        assert app.state.charger is app.state.charge_report is None
        assert c.get(HOUSE).json()["peblar"]["ip"] is None
    with TestClient(live()) as c:
        assert c.app.state.charger is None


def test_setup_permissions_and_invalid_input(live, monkeypatch):
    app = live()
    with TestClient(app) as c:
        assert c.post(PATH, json=BODY).status_code == 401
        assert c.post(PATH, headers=AUTH, json=BODY).status_code == 403
        app.state.peblar_live = True
        assert "peblar" not in c.get(HOUSE).json()
        for bad in (
            dict(ip="8.8.8.8"),
            dict(ip="127.0.0.1"),
            dict(token=""),
            dict(token=[]),
            dict(ip=None),
            dict(ip="169.254.1.1"),
        ):
            result = c.post(PATH, headers=AUTH, json=dict(BODY, **bad))
            assert result.status_code == 422
            assert BODY["token"] not in result.text
        monkeypatch.setenv("EMS_CHARGER_DRIVER", "off")
        assert c.get(HOUSE, headers=AUTH).json()["peblar"]["source"] == "environment"
        assert c.post(PATH, headers=AUTH, json=BODY).status_code == 403


def test_only_local_admin_can_pair(tmp_path):
    db, admin, user = _setup(tmp_path)
    with TestClient(identity_app(db)) as c:
        c.app.state.peblar_live = True
        assert c.post(PATH, headers=user, json=BODY).status_code == 403
        for action in ("meter_preview", "meter_pair", "battery_preview"):
            assert c.post(HOUSE, headers=user, json={"action": action}).status_code == 403
        assert c.post(PATH, headers=admin, json={}).status_code == 422


def test_offline_fault_and_activation_failure_preserve_previous(live, payloads):
    app = live()
    with TestClient(app, headers=AUTH) as c:
        app.state.peblar_live = True
        payloads["health"]["AccessMode"] = "ReadOnly"
        assert c.post(PATH, json=dict(BODY, ip="192.168.10.99")).status_code == 504
        payloads["system"]["ActiveErrorCodes"] = [42]
        assert c.post(PATH, json=BODY).status_code == 424
        payloads["system"]["ActiveErrorCodes"] = []
        assert c.post(PATH, json=BODY).is_success
        original = app.state.replace_charger

        async def fail_once(values, initial=None):
            if initial:
                raise RuntimeError
            await original(values)

        app.state.replace_charger = fail_once
        assert c.post(PATH, json=dict(BODY, revision=1, ip="192.168.10.80")).status_code == 503
        assert c.get(HOUSE).json()["peblar"]["ip"] == BODY["ip"]
        assert app.state.charger.reader.read().state == State.CHARGING


def test_house_preview_needs_confirmation_and_fresh_identity(live, payloads):
    app = live()
    with TestClient(app, headers=AUTH) as c:
        app.state.peblar_live = True
        home = c.get(HOUSE).json()
        inspect = dict(BODY, observe=True, action="inspect", house_revision=home["revision"])
        response = c.post(PATH, json=inspect)
        assert response.is_success and BODY["token"] not in response.text
        data = response.json()
        assert (data["phases"], data["limit_ma"], data["power_w"]) == (3, 8000, 5520)
        assert not data["conflict"]
        assert app.state.charger is None and not c.get(HOUSE).json()["draft"]
        pair = dict(inspect, action="pair", proof=data["proof"], same_meter=True)
        payloads["system"]["ProductSn"] = "replacement"
        assert c.post(PATH, json=pair).status_code == 409
        payloads["system"]["ProductSn"] = "test-station"
        payloads["evinterface"]["ChargeCurrentLimitActual"] = 7000
        assert c.post(PATH, json=pair).is_success
        result = c.get(HOUSE).json()
        assert result["draft"] and result["active"] == home["active"]
        assert not result["draft_auto"]  # paired on the layout page, so the resident confirms it
        (car,) = [n for n in result["layout"]["nodes"] if n["kind"] == "charger"]
        assert car["phase"] == "L123" and not car["limits"]
        assert car["source"] == data["primary"]
        another = dict(inspect, revision=1, house_revision=result["revision"])
        proof = c.post(PATH, json=another).json()["proof"]
        assert c.post(
            PATH, json=dict(another, action="pair", proof=proof, same_meter=True)
        ).is_success
        assert c.get(HOUSE).json()["revision"] == result["revision"]
        assert c.post(PATH, json=pair).status_code == 409


def test_ev_crosscheck_and_phase_conflict():
    from fastapi import HTTPException

    from ems.sources.charger import Reading
    from ems.web.routes.house_import import review

    read = Reading(State.UNPLUGGED, power_w=0, effective_ma=16000, phase_count=3)
    inspect = dict(BODY, action="inspect", house_revision=0)
    settings = {"meters.car_ip": "192.168.10.70"}

    def check(body):
        return review(body, {}, settings, {"charger": None, "power": {}}, read, "station")

    response = check(inspect)
    assert response["ev"] and response["power_w"] == 0
    pair = dict(inspect, action="pair", proof=response["proof"])
    with pytest.raises(HTTPException):
        check(pair)
    draft = check(dict(pair, same_meter=True))
    (car,) = [n for n in draft["draft"]["nodes"] if n["kind"] == "charger"]
    assert car["source"] == "ev" and car["witness"] == "charger"
    settings["control.grid_fuse"] = "1x35"
    assert check(inspect)["conflict"] == "phase"
    with pytest.raises(HTTPException):
        check(dict(pair, same_meter=True))


def test_house_meter_fresh_pair_and_discard(live, monkeypatch):
    from ems.sources import submeter

    source = "device:homewizard:demo"
    monkeypatch.setattr(submeter, "inspect", lambda ip: (source, "HWE-KWH3", 0))
    app = live()
    with TestClient(app, headers=AUTH) as c:
        preview = dict(action="meter_preview", ip="192.168.10.22", revision=0)
        assert c.post(HOUSE, json=preview).status_code == 403
        assert c.post(HOUSE, json={"action": "battery_preview"}).status_code == 403
        app.state.installation_live = True
        assert c.post(HOUSE, json=preview).json()["watts"] == 0
        pair = dict(preview, action="meter_pair", source=source)
        assert c.post(HOUSE, json=dict(pair, source="other")).status_code == 409
        assert c.post(HOUSE, json=dict(pair, auto=True)).is_success
        result = c.get(HOUSE).json()
        assert result["draft"] and result["layout"]["nodes"][-1]["source"] == source
        assert result["draft_auto"]  # EMS made it, so EMS may finish it
        assert c.post(HOUSE, json=dict(pair, revision=result["revision"])).status_code == 409
        discarded = c.post(
            HOUSE, json=dict(action="discard", revision=result["revision"], layout=result["layout"])
        )
        assert discarded.is_success and source not in c.get(HOUSE).text
        # A meter added to a layout the resident is working on does not make it EMS's own.
        mine = c.get(HOUSE).json()
        drafted = c.post(HOUSE, json=dict(
            action="draft", revision=mine["revision"], layout=mine["layout"])).json()
        assert c.post(HOUSE, json=dict(pair, auto=True, revision=drafted["revision"])).is_success
        result = c.get(HOUSE).json()
        assert result["draft"] and not result["draft_auto"]


def test_house_tower_preview_validates_address_and_preserves_settings(live, monkeypatch):
    from ems.sources.indevolt import IndevoltReadClient

    calls = []

    def fake(self, keys):
        calls.append(self.ip)
        return {"606": "1002", "142": "5.4", "6002": "51", "6105": "9"}

    monkeypatch.setattr(IndevoltReadClient, "read_keys", fake)
    app = live()
    with TestClient(app, headers=AUTH) as c:
        app.state.installation_live = True
        before = c.get("/api/settings").json()["values"]
        for invalid in ([], ["1.1.1.1"], ["127.0.0.1"], ["192.168.10.8"] * 2, ["localhost"]):
            assert (
                c.post(HOUSE, json={"action": "battery_preview", "addresses": invalid}).status_code
                == 422
            )
        assert not calls
        result = c.post(
            HOUSE, json={"action": "battery_preview", "addresses": ["192.168.10.8"]}
        ).json()
        assert calls == ["192.168.10.8"]
        assert result["total_kwh"] == 5.4 and result["towers"][0]["backup_soc"] == 9
        assert c.get("/api/settings").json()["values"] == before


def test_setup_checks_all_tower_roles_before_write(live, monkeypatch):
    from ems.sources.indevolt import IndevoltReadClient

    data = {"192.168.10.8": "1000", "192.168.10.9": "1000"}

    def fake(self, keys):
        return {"606": data[self.ip], "142": 5.4, "6002": 51}

    monkeypatch.setattr(IndevoltReadClient, "read_keys", fake)
    app = live()
    with TestClient(app, headers=AUTH) as c:
        config = {
            "battery.indevolt_ip": "192.168.10.8",
            "battery.indevolt_ips_extra": "192.168.10.9",
        }
        before = c.get("/api/settings").json()["values"]
        assert c.post("/api/setup/settings", json=config).status_code == 422
        assert c.get("/api/settings").json()["values"] == before
        data["192.168.10.9"] = "1001"
        assert c.post("/api/setup/settings", json=config).is_success


def test_car_meter_cannot_return_as_submeter_under_another_address(live, monkeypatch):
    from ems.sources import submeter

    source = "device:homewizard:already-measured"
    monkeypatch.setattr(submeter, "inspect", lambda ip: (source, "HWE-KWH3", 1400))
    monkeypatch.setattr(submeter, "configured_key", lambda ip: source)
    app = live()
    with TestClient(app, headers=AUTH) as c:
        assert c.post("/api/settings", json={"meters.car_ip": "192.168.10.17"}).is_success
        app.state.installation_live = True
        for action in ("meter_preview", "meter_pair"):
            result = c.post(
                HOUSE, json=dict(action=action, ip="192.168.10.22", revision=0, source=source)
            )
            assert result.status_code == 409 and result.json()["detail"] == "already_used"
        assert not c.get(HOUSE).json()["draft"]


def test_device_check_reads_without_saving(live, monkeypatch):
    from ems.sources import submeter

    def read(ip, *, kind="kwh"):
        if ip == "192.168.10.99":
            raise httpx.ConnectError("offline")
        return f"device:homewizard:{kind}", "Meter", -120

    monkeypatch.setattr(submeter, "inspect", read)
    app = live()
    check = dict(action="device_check", kind="p1", ip="192.168.10.22")
    with TestClient(app, headers=AUTH) as c:
        assert c.post(HOUSE, json=check).status_code == 403  # simulated installation
        app.state.installation_live = True
        before = c.get("/api/settings").json()["values"]
        assert c.post(HOUSE, json=check).json() == {
            "source": "device:homewizard:p1", "model": "Meter", "watts": -120, "used": ""}
        assert c.post(HOUSE, json=dict(check, kind="plug")).status_code == 422
        assert c.post(HOUSE, json=dict(check, ip="192.168.10.99")).status_code == 422
        meter = dict(check, kind="kwh")
        pair = dict(action="meter_pair", ip=meter["ip"], revision=0, source="device:homewizard:kwh")
        assert c.post(HOUSE, json=pair).is_success
        assert c.post(HOUSE, json=meter).json()["used"] == "house"
        assert c.get("/api/settings").json()["values"] == before


def test_discovery_marks_devices_that_are_added():
    from ems.settings import PEBLAR_CONNECTION
    from ems.web.routes.house_import import KEY, linked_addresses

    settings = {"connection.use_live_devices": True, "meters.p1_ip": "192.168.1.2",
                "battery.indevolt_ip": "192.168.1.3", "battery.indevolt_ips_extra": "192.168.1.4"}
    saved = {KEY: {"meters": {"x": {"ip": "192.168.1.5"}}},
             PEBLAR_CONNECTION: {"ip": "192.168.1.6"}}
    assert linked_addresses(saved, settings) == {f"192.168.1.{n}" for n in range(2, 7)}
    # Addresses that are not in use yet can still be added.
    assert linked_addresses({}, dict(settings, **{"connection.use_live_devices": False})) == set()
