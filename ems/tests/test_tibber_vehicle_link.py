"""Production paths with a synthetic Tibber account. No network or charger writes."""

import asyncio
import base64
import hashlib
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from ems import vehicles
from ems.sources import vehicle_tibber
from ems.sources.vehicle import VehicleLevel
from ems.tests.test_car_plan_api import _app
from ems.web.routes import vehicle_link as pairing

PATH = "/api/settings/tibber-vehicle"
AUTH = {"Authorization": "Bearer local-test"}


@pytest.fixture
def setup(tmp_path, monkeypatch):
    cfg = {"ev.advice_enabled": True, "ev.soc_source": "tibber", "ev.tibber_smart_charging": True}
    fake = SimpleNamespace(
        stamp=datetime.now(UTC) - timedelta(minutes=2),
        pct=0,
        requests=[],
        authorized=True,
        devices=True,
        redirect=pairing.CALLBACK,
        discovery_error=None,
        rotate=False,
        request_error=None,
    )

    def simulate(request):
        fake.requests.append(request)
        path = request.url.path
        if request.method == "POST":
            assert str(request.url) == vehicle_tibber.TOKEN
            payload = parse_qs(request.content.decode())
            assert "client_secret" not in payload
            if payload["grant_type"] == ["refresh_token"]:
                assert payload["refresh_token"] == ["sensitive-rt"]
                fake.rotate = False
                return httpx.Response(
                    200, json=dict(access_token="second", refresh_token="rotated")
                )
            fake.challenge = (
                base64.urlsafe_b64encode(
                    hashlib.sha256(payload["code_verifier"][0].encode()).digest()
                )
                .decode()
                .rstrip("=")
            )
            assert payload["redirect_uri"] == [fake.redirect]
            return httpx.Response(
                200,
                json=dict(
                    access_token="sensitive-at",
                    refresh_token="sensitive-rt",
                    scope="data-api-vehicles-read" if fake.authorized else "data-api-user-read",
                ),
            )
        assert request.method == "GET" and request.url.host == "data-api.tibber.com"
        if fake.discovery_error:
            return httpx.Response(fake.discovery_error)
        if path == "/v1/homes":
            return httpx.Response(200, json={"homes": [{"id": "h1"}, {"id": "h2"}]})
        if path == "/v1/homes/h1/devices":
            return httpx.Response(
                200,
                json={
                    "devices": [
                        {"id": "private-id", "info": {"name": "Car A"}},
                        {"id": "selected-id", "info": {"name": "Model Y"}},
                    ]
                    if fake.devices
                    else []
                },
            )
        assert path == "/v1/homes/h1/devices/selected-id"
        if fake.request_error:
            return httpx.Response(fake.request_error)
        if fake.rotate:
            return httpx.Response(401)
        return httpx.Response(
            200,
            json={
                "id": "selected-id",
                "status": {"lastSeen": fake.stamp.isoformat()},
                "capabilities": [
                    {"id": "storage.targetStateOfCharge", "unit": "%", "value": 85},
                    {"id": "storage.stateOfCharge", "unit": "%", "value": fake.pct},
                ],
            },
        )

    def client():
        return httpx.AsyncClient(transport=httpx.MockTransport(simulate))

    monkeypatch.setattr(pairing, "read_client", client)
    monkeypatch.setattr(vehicle_tibber, "read_client", client)

    def live(mode, settings):
        monitor = vehicles.VehicleMonitor(settings, {})
        monitor.attach(str(tmp_path / "ems.sqlite"), lambda: None)
        return monitor

    monkeypatch.setattr(vehicles, "configured_vehicle", live)
    fake.make = lambda: _app(tmp_path, token="local-test")
    with TestClient(fake.make(), headers=AUTH) as c:
        fake.c = c
        assert c.post("/api/settings", json=cfg).is_success
        c.app.state.installation_live = True
        yield fake


def post(c, action, **data):
    return c.post(PATH, json={"action": action, **data})


def start(c):
    revision = post(c, "status").json()["revision"]
    session = post(c, "begin", revision=revision, client_id="example").json()
    query = parse_qs(urlsplit(session["url"]).query)
    assert query["code_challenge_method"] == ["S256"]
    assert "data-api-vehicles-read" in query["scope"][0]
    callback = pairing.CALLBACK + "?state=" + query["state"][0] + "&code=secret-code"
    return dict(flow=session["flow"], revision=revision), callback, query["code_challenge"][0]


def pair(fake):
    c = fake.c
    context, callback, challenge = start(c)
    options = post(c, "exchange", callback=callback, **context)
    assert fake.challenge == challenge
    assert "private-id" not in options.text and "selected-id" not in options.text
    choice = options.json()["cars"][1]["key"]
    assert post(c, "select", choice="selected-id", **context).status_code == 422
    return post(c, "select", choice=choice, **context)


def test_pair_and_reboot(setup, tmp_path, caplog):
    c = setup.c
    assert post(c, "status").json()["status"] == "unlinked"
    response = pair(setup)
    assert response.json()["pct"] == 0
    assert response.json()["name"] == "Model Y"
    plan = c.get("/api/car/plan").json()
    assert plan["soc"]["source"] == "tibber" and plan["parallel"]["declared"]
    assert plan["tibber_vehicle"]["status"] == "current"
    assert "revision" not in plan["tibber_vehicle"]
    stored = tmp_path / "secrets" / "tibber-vehicle.json"
    assert stored.stat().st_mode & 0o077 == 0
    for secret in ("sensitive-at", "sensitive-rt", "secret-code", "selected-id"):
        assert secret not in (
            stored.read_text() + response.text + caplog.text + c.get("/api/settings").text
        )
    restored = vehicles.VehicleMonitor(
        {"ev.advice_enabled": True, "ev.soc_source": "tibber", "ev.car_id": ""}, {}
    )
    restored.attach(str(tmp_path / "ems.sqlite"), lambda: None)
    assert restored.latest.pct == 0
    setup.rotate = True
    setup.stamp = datetime.now(UTC) - timedelta(seconds=1)
    setup.pct = 70
    asyncio.run(restored.poll())
    assert restored.latest.pct == 70
    assert restored.local._load()["refresh_token"] == "rotated"
    assert post(c, "disconnect", revision="obsolete").status_code == 409
    assert (
        post(c, "disconnect", revision=response.json()["revision"]).json()["status"] == "unlinked"
    )
    assert not stored.exists()
    assert c.get("/api/car/plan").json()["soc"] is None


def test_reject_cross_flow_and_replay(setup):
    c = setup.c
    context, callback, _ = start(c)
    for wrong in (
        callback.replace("localhost", "example.org"),
        callback + "&state=other",
        callback.replace("state=", "state=x"),
        callback + "&code=two",
    ):
        assert post(c, "exchange", callback=wrong, **context).status_code == 422
    assert not setup.requests
    context, callback, _ = start(c)
    assert post(c, "exchange", callback=callback, **context).is_success
    assert post(c, "exchange", callback=callback, **context).status_code == 422
    assert post(c, "cancel", **context).is_success
    assert post(c, "exchange", callback=callback, **context).status_code == 409
    assert post(c, "status").json()["status"] == "unlinked"


def test_replacement_failure_keeps_link(setup):
    assert pair(setup).is_success
    setup.pct = None
    assert pair(setup).json()["detail"] == "no_reading"
    assert post(setup.c, "status").json()["pct"] == 0
    setup.authorized = False
    context, callback, _ = start(setup.c)
    assert post(setup.c, "exchange", callback=callback, **context).status_code == 502
    assert post(setup.c, "status").json()["pct"] == 0


def test_older_not_used_in_planning(setup):
    setup.stamp -= timedelta(hours=1)
    assert pair(setup).json()["status"] == "older"
    plan = setup.c.get("/api/car/plan").json()
    assert plan["soc"] is None and plan["plan"] is None
    assert plan["tibber_vehicle"]["pct"] == 0 and not plan["tibber_vehicle"]["fresh"]


def test_explicit_consent_required(tmp_path):
    with TestClient(_app(tmp_path, token="local-test")) as c:
        assert post(c, "status").status_code == 401
    with TestClient(_app(tmp_path)) as c:
        assert post(c, "begin", client_id="test").status_code == 403


def test_display_estimate_stays_with_same_session():
    now = datetime.now(UTC)
    m = vehicles.VehicleMonitor(
        {
            "ev.advice_enabled": True,
            "ev.soc_source": "tibber",
            "ev.battery_kwh": 75,
            "ev.charge_efficiency": 0.9,
        },
        {},
    )
    charger = SimpleNamespace(
        connection_epoch=1, driver="peblar", latest=SimpleNamespace(total_wh=5000)
    )
    charger.snapshot = lambda *_: dict(state="charging", session_wh=charger.latest.total_wh - 4500)
    m.charger = lambda: charger
    m.accept(VehicleLevel(40, now))
    then = now + timedelta(minutes=30)
    charger.latest.total_wh += 5000
    assert m.details(then)["estimated_pct"] == 46
    assert m.snapshot(then, None) == (None, "expired")
    assert not m.needs_attention(then)
    charger.connection_epoch += 1
    assert "estimated_pct" not in m.details(then)
    m.error = "authorization"
    m.failed_since = now
    assert not m.needs_attention(now + timedelta(minutes=29))
    assert m.needs_attention(then)
    m.error = "changed"
    assert not m.needs_attention(then)


def test_damaged_grant_survives_restart(setup, tmp_path):
    assert pair(setup).is_success
    stored = tmp_path / "secrets" / "tibber-vehicle.json"
    stored.write_text('{"ct":"corrupt"}')
    monitor = vehicles.VehicleMonitor({"ev.advice_enabled": True, "ev.soc_source": "tibber"}, {})
    monitor.attach(str(tmp_path / "ems.sqlite"), lambda: None)
    asyncio.run(monitor.poll())
    assert monitor.error == "authorization"
    assert monitor.latest is None
    assert monitor.needs_attention(datetime.now(UTC) + timedelta(minutes=31))


def test_live_admin_session_and_scoped_access(tmp_path, monkeypatch):
    from ems.sources.mock import MockSource
    from ems.storage.auth import AuthStore
    from ems.storage.settings import SettingsStore
    from ems.tests.test_auth_api import _hdr, _seed_user_and_token
    from ems.web.api import create_app

    db = str(tmp_path / "ems.sqlite")
    monkeypatch.delenv("EMS_EV_TIBBER_GRANT", raising=False)
    admin = _seed_user_and_token(db, "owner", "pw12345678", "admin", kind="session")
    other = _seed_user_and_token(db, "other-admin", "pw12345678", "admin", kind="session")
    limited = _seed_user_and_token(
        db, "limited", "pw12345678", "admin", kind="access", tier="operate"
    )
    app = create_app(
        MockSource(),
        dry_run=True,
        dev_mode="live",
        settings_store=SettingsStore(db),
        auth_store=AuthStore(db),
    )
    with TestClient(app, headers=_hdr(admin)) as c:
        assert c.post(
            "/api/settings", json={"ev.advice_enabled": True, "ev.soc_source": "tibber"}
        ).is_success
        assert c.post(PATH, headers=_hdr(limited), json={"action": "status"}).status_code == 403
        assert post(c, "status").json()["status"] == "unlinked"
        context, _, _ = start(c)
        for action in ("poll", "discover", "cancel"):
            data = {"action": action, **context}
            assert c.post(PATH, headers=_hdr(other), json=data).status_code == 409
            assert c.post(PATH, headers=_hdr(limited), json=data).status_code == 403
            assert (
                c.post(PATH, headers={"Origin": "https://example.test"}, json=data).status_code
                == 403
            )
        assert post(c, "cancel", **context).is_success


def test_no_vehicle_and_old_revision(setup):
    context, callback, _ = start(setup.c)
    setup.devices = False
    assert post(setup.c, "exchange", callback=callback, **context).json()["detail"] == "no_car"
    assert post(setup.c, "disconnect", revision="obsolete").status_code == 409
    assert post(setup.c, "status").json()["status"] == "unlinked"


@pytest.mark.parametrize(
    "error,detail", [(None, "no_car"), (429, "discovery_limited"), (503, "discovery_offline")]
)
def test_retry_discovery_without_reusing_code(setup, error, detail):
    c = setup.c
    context, callback, _ = start(c)
    assert c.post("/api/settings", json={"ev.tibber_smart_charging": False}).is_success
    assert (
        post(c, "exchange", callback=pairing.CALLBACK, **context).json()["detail"]
        == "invalid_callback"
    )
    assert not setup.requests
    setup.devices = False
    setup.discovery_error = error
    assert post(c, "exchange", callback=callback, **context).json()["detail"] == detail
    setup.devices = True
    setup.discovery_error = None
    cars = post(c, "discover", **context).json()["cars"]
    assert cars == post(c, "discover", **context).json()["cars"]
    assert sum(r.method == "POST" for r in setup.requests) == 1
    assert post(c, "select", choice=cars[1]["key"], **context).json()["name"] == "Model Y"


def test_relay_authorization(setup):
    c = setup.c
    setup.redirect = pairing.RELAY_CALLBACK
    assert not post(c, "status").json()["relay_callback"]
    requests = []

    async def signed(data, *, mini_id, key):
        assert mini_id == "mini" and key == "local-key"
        requests.append(data)
        if data["action"] == "start":
            return {"state": "s" * 43, "ticket": "t" * 43, "check": "012345"}
        assert data["state"] == "s" * 43
        if data["action"] == "cancel":
            return {"cancelled": True}
        return {"waiting": True} if len(requests) == 2 else {"code": "secret-code"}

    entry = SimpleNamespace(enabled=True, relay_hostname=pairing.DEFAULT_RELAY, mini_id="mini")
    c.app.state.remote_manager = SimpleNamespace(
        state=SimpleNamespace(load=lambda: entry, relay_key=lambda: "local-key"),
        client=lambda _: SimpleNamespace(tibber_handoff=signed),
    )
    status = post(c, "status").json()
    assert status["relay_callback"] == setup.redirect
    revision = status["revision"]
    session = post(c, "begin", via="relay", client_id="example", revision=revision).json()
    assert session["relay"] and session["url"].startswith(pairing.RELAY + "/start?")
    context = dict(flow=session["flow"], revision=revision)
    assert (
        post(
            c, "exchange", callback=pairing.CALLBACK + "?state=" + "s" * 43 + "&code=x", **context
        ).status_code
        == 422
    )
    assert post(c, "poll", **context).json()["waiting"]
    options = post(c, "poll", **context)
    assert "secret-code" not in options.text and "sensitive" not in options.text
    assert post(c, "poll", **context).json() == options.json()
    assert requests[0] == dict(action="start", client_id="example", challenge=setup.challenge)
    assert len(requests) == 3
    assert post(c, "select", choice=options.json()["cars"][1]["key"], **context).json()["linked"]
    revision = post(c, "status").json()["revision"]
    new = post(c, "begin", via="relay", client_id="example", revision=revision).json()
    assert post(c, "cancel", flow=new["flow"], revision=revision).json()["linked"]
    assert requests[-1]["action"] == "cancel"
    entry.enabled = False
    assert (
        post(c, "begin", via="relay", client_id="example", revision=revision).json()["detail"]
        == "relay_unavailable"
    )
    c.app.state.remote_manager = None
