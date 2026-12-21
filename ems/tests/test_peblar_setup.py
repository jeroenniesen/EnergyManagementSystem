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
