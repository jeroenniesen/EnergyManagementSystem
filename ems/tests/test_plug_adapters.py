"""Every plug connection against an imitated device. No network and no hardware."""

import asyncio
import base64
import hashlib
import http.server
import json
import re
import ssl
import subprocess
import threading
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve

from ems.consumers import shelly, sockets
from ems.consumers.plug_history import PlugStore
from ems.consumers.plug_model import (
    AccessDenied,
    NeedsAccess,
    PartialAccess,
    Reading,
    Refused,
    Resolved,
    production,
)
from ems.consumers.shelly import Host, Shelly
from ems.web.routes.plugs import Plugs

NOW = datetime(2027, 1, 1, 12, tzinfo=UTC)
MAC = "aabbccddeeff"
PLUG = MAC + "/switch:0"
LOCKED = f"{MAC}/{shelly.LOCKED}"


@pytest.fixture()
def anyio_backend():
    return "asyncio"


class FakeShelly:
    """Plug S Gen3 over RPC, with the SHA-256 digest login of firmware 1.x and 2.x."""

    def __init__(self, password=""):
        self.password = password
        self.nonces = 0
        self.calls = []
        self.app = {
            "switch:0": {
                "id": 0, "output": True, "apower": 85.3, "voltage": 231.2, "current": 0.41,
                "freq": 50.0, "aenergy": {"total": 12500.0}, "ret_aenergy": {"total": 500.0},
                "temperature": {"tC": 31.5},
            },
            "sys": {"mac": MAC.upper(), "uptime": 7200, "cfg_rev": 4,
                    "available_updates": {"stable": {"version": "1.8.0"}}},
            "wifi": {"rssi": -58, "ssid": "PrivateNet"},
        }
        self.state = "restore_last"
        self.led = "power"
        self.moved = False

    def _login(self, request):
        if not self.password:
            return True
        found = dict(re.findall(r'(\w+)="?([^",]+)"?', request.headers.get("authorization", "")))
        if not found:
            return False

        def h(x):
            return hashlib.sha256(x.encode()).hexdigest()

        ha1 = h(f"admin:{found['realm']}:{self.password}")
        ha2 = h(f"POST:{found['uri']}")
        return found["response"] == h(
            f"{ha1}:{found['nonce']}:{found['nc']}:{found['cnonce']}:{found['qop']}:{ha2}")

    def handle(self, request):
        if request.url.path == "/shelly":
            return httpx.Response(200, json={
                "name": None, "mac": MAC.upper(), "gen": 3, "app": "PlugSG3", "ver": "1.7.1",
                "auth_en": bool(self.password)})
        if not self._login(request):
            self.nonces += 1
            return httpx.Response(401, headers={"www-authenticate": (
                f'Digest qop="auth", realm="shellyplugsg3-{MAC}", nonce="{self.nonces}", '
                "algorithm=SHA-256")})
        body = json.loads(request.content)
        method, params = body["method"], body.get("params", {})
        self.calls.append((method, params))
        if method == "Shelly.GetStatus":
            status = json.loads(json.dumps(self.app))
            if self.moved:
                status["sys"]["mac"] = "112233445566"
            result = status
        elif method == "Switch.GetConfig":
            result = {"initial_state": self.state}
        elif method == "PLUGS_UI.GetConfig":
            result = {"leds": {"mode": self.led}}
        elif method == "Switch.Set":
            self.app["switch:0"]["output"] = params["on"]
            result = {"was_on": True}
        elif method == "Switch.SetConfig":
            self.state = params["config"]["initial_state"]
            self.app["sys"]["cfg_rev"] += 1
            result = {}
        elif method == "PLUGS_UI.SetConfig":
            self.led = params["config"]["leds"]["mode"]
            result = {}
        else:
            return httpx.Response(200, json={"error": {"code": 404}})
        return httpx.Response(200, json={"result": result})


@pytest.fixture()
def found(monkeypatch):
    entries = [SimpleNamespace(ipv4="192.168.1.50"), SimpleNamespace(ipv4="8.8.8.8")]
    monkeypatch.setattr(shelly.mdns, "browse", lambda *_: entries)
    return entries


def adapter(fake):
    return Shelly(httpx.MockTransport(fake.handle))


@pytest.mark.anyio
async def test_shelly_without_password_reads_everything(found):
    plug = adapter(FakeShelly())
    [(source, offer)] = (await plug.discover({})).items()
    assert source == PLUG and not offer.locked
    reading, secret = await plug.check(source, None, "")
    assert secret is None
    # Wh to kWh, without the part that was fed in.
    assert (reading.watts, reading.kwh) == (85.3, 12.0)
    details = reading.details
    assert details.model == "Shelly Plug S Gen3" and details.firmware == "1.7.1"
    assert details.values["voltage"] == 231.2 and details.values["returned_total"] == 0.5
    assert details.values["update"] == "1.8.0" and details.values["uptime"] == 2
    assert details.settings == {"power_on_state": "restore", "led": "power"}
    assert "PrivateNet" not in repr(details)


@pytest.mark.anyio
async def test_shelly_password_is_asked_checked_and_reuses_its_login(found):
    fake = FakeShelly("geheim")
    plug = adapter(fake)
    assert (await plug.discover({}))[LOCKED].locked
    assert list(await plug.discover({PLUG: None})) == [PLUG]  # linked: its outlet is known
    with pytest.raises(Resolved) as outlets:
        await plug.check(LOCKED, None, "geheim")
    assert outlets.value.sources == [PLUG]
    with pytest.raises(NeedsAccess) as step:
        await plug.check(PLUG, None, "")
    assert step.value.step == "password"
    with pytest.raises(Refused, match="wrong_password"):
        await plug.check(PLUG, None, "fout")
    _, secret = await plug.check(PLUG, None, "geheim")
    used = fake.nonces
    for _ in range(3):
        assert (await plug.sample({PLUG: secret}))[PLUG].watts == 85.3
    assert fake.nonces == used


@pytest.mark.anyio
async def test_shelly_changed_password_stops_instead_of_locking_the_owner_out(found):
    fake = FakeShelly("nieuw")
    plug = adapter(fake)
    old = json.dumps({"password": "oud"})
    assert isinstance((await plug.sample({PLUG: old}))[PLUG], AccessDenied)
    tried = fake.nonces
    assert isinstance((await plug.sample({PLUG: old}))[PLUG], AccessDenied)
    assert fake.nonces == tried


@pytest.mark.anyio
async def test_shelly_feeding_in_uses_nothing(found):
    fake = FakeShelly()
    fake.app["switch:0"]["apower"] = -310.0
    reading = (await adapter(fake).sample({PLUG: None}))[PLUG]
    assert reading.watts == 0 and reading.details.values["feed_in"] == 310


@pytest.mark.anyio
async def test_shelly_without_direction_shows_solar_as_a_plain_amount(found):
    fake = FakeShelly()
    plug = adapter(fake)
    assert production((await plug.sample({PLUG: None}))[PLUG]) == 0  # its own use at night
    del fake.app["switch:0"]["ret_aenergy"]
    assert production((await plug.sample({PLUG: None}))[PLUG]) == 85.3


@pytest.mark.anyio
async def test_shelly_old_password_does_not_block_the_new_one(found):
    plug = adapter(FakeShelly("nieuw"))
    old, new = (json.dumps({"password": p}) for p in ("oud", "nieuw"))
    for _ in range(2):
        assert isinstance((await plug.sample({PLUG: old}))[PLUG], AccessDenied)
    assert (await plug.sample({PLUG: new}))[PLUG].watts == 85.3


@pytest.mark.anyio
async def test_shelly_address_taken_by_another_plug_is_not_booked(found):
    fake = FakeShelly()
    plug = adapter(fake)
    await plug.discover({})
    fake.moved = True
    assert await plug.sample({PLUG: None}) == {}


@pytest.mark.anyio
async def test_shelly_one_missed_answer_does_not_cost_ten_minutes(found):
    plug = adapter(FakeShelly())
    await plug.discover({})
    fake, plug._transport = plug._transport, httpx.MockTransport(lambda _: httpx.Response(503))
    assert await plug.sample({PLUG: None}) == {}
    plug._transport = fake
    assert (await plug.sample({PLUG: None}))[PLUG].watts == 85.3


@pytest.mark.anyio
async def test_shelly_busy_answer_is_not_remembered_as_no_settings(found):
    fake, busy = FakeShelly(), [True]

    def handle(request):
        if busy[0] and b"GetConfig" in request.content:
            return httpx.Response(429)
        return fake.handle(request)

    plug = Shelly(httpx.MockTransport(handle))
    assert (await plug.sample({PLUG: None}))[PLUG].details.settings == {}
    busy[0] = False
    assert (await plug.sample({PLUG: None}))[PLUG].details.settings["led"] == "power"


@pytest.mark.anyio
async def test_shelly_switches_and_keeps_settings(found):
    fake = FakeShelly()
    plug = adapter(fake)
    await plug.sample({PLUG: None})
    await plug.run(PLUG, None, "turn_off")
    await plug.configure(PLUG, None, "power_on_state", "on")
    await plug.configure(PLUG, None, "led", "off")
    reading = (await plug.sample({PLUG: None}))[PLUG]
    assert reading.details.values["switch"] is False
    assert reading.details.settings == {"power_on_state": "on", "led": "off"}
    with pytest.raises(Refused):
        await plug.run(PLUG, None, "reboot")


@pytest.mark.anyio
async def test_shelly_certificate_or_downgrade_mismatch_is_refused(found):
    plug = adapter(FakeShelly())
    await plug.discover({})
    pinned = json.dumps({"password": "x", "cert": "other"})
    assert isinstance((await plug.sample({PLUG: pinned}))[PLUG], AccessDenied)


@pytest.mark.anyio
async def test_shelly_pins_the_exact_certificate(tmp_path):
    def make(name):
        key, cert = tmp_path / (name + ".key"), tmp_path / (name + ".pem")
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
             "-subj", "/CN=" + name, "-keyout", str(key), "-out", str(cert)],
            check=True, capture_output=True)
        return key, cert

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *_):
            pass

    key, cert = make("plug")
    _, other = make("other")
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, key)
    server.socket = tls.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        address = f"127.0.0.1:{server.server_port}"
        seen = await asyncio.to_thread(shelly._certificate, address)
        plug = Shelly()
        async with plug._client(address, seen) as client:
            assert (await client.get("/shelly")).status_code == 200
        async with plug._client(address, other.read_text()) as client:
            with pytest.raises(httpx.ConnectError):
                await client.get("/shelly")
    finally:
        server.shutdown()
        server.server_close()


# --- HomeWizard --------------------------------------------------------------------------------

TOKEN = "a1" * 16


class FakeSocket:
    def __init__(self):
        self.pressed = self.down = False
        self.system = {"power_on": True, "switch_lock": False, "wifi_rssi_db": -60,
                       "wifi_ssid": "PrivateNet", "uptime_s": 3600}

    def handle(self, request):
        path = request.url.path
        if path == "/api/user":
            return httpx.Response(200, json={"token": TOKEN}) if self.pressed else (
                httpx.Response(403))
        if request.headers.get("authorization") != "Bearer " + TOKEN:
            return httpx.Response(401)
        if path == "/api/measurement" and self.down:
            return httpx.Response(503)
        if path == "/api/measurement":
            return httpx.Response(200, json={
                "power_w": 123, "energy_import_kwh": 45.6, "energy_export_kwh": 0,
                "voltage_v": 230, "current_a": 0.6, "frequency_hz": 50, "power_factor": 0.95})
        if path == "/api":
            return httpx.Response(200, json={
                "product_name": "Energy Socket", "firmware_version": "5.1", "serial": MAC})
        if path == "/api/system/identify":
            return httpx.Response(204)
        if request.method == "PUT":
            change = json.loads(request.content)
            if change.get("power_on") is False and self.system["switch_lock"]:
                return httpx.Response(400, json={"error": "request:switch-lock-enabled"})
            self.system.update(change)
        return httpx.Response(200, json=self.system)


@pytest.fixture()
def wizard(monkeypatch):
    fake = FakeSocket()
    monkeypatch.setattr(sockets, "sockets", lambda: {MAC: "192.168.1.60"})
    monkeypatch.setattr(sockets, "_wizard_client", lambda ip, serial: httpx.AsyncClient(
        base_url="https://" + ip, transport=httpx.MockTransport(fake.handle)))
    return fake


@pytest.mark.anyio
async def test_homewizard_button_extras_and_switching(wizard):
    plug = sockets.HomeWizard()
    assert (await plug.discover({}))[MAC].locked
    with pytest.raises(NeedsAccess):
        await plug.check(MAC, None, "")
    wizard.pressed = wizard.down = True
    with pytest.raises(PartialAccess) as kept:  # the token survives a failed first reading
        await plug.check(MAC, None, "")
    assert kept.value.secret == TOKEN
    wizard.down = False
    reading, secret = await plug.check(MAC, None, "")
    assert (reading.watts, reading.kwh, secret) == (123, 45.6, TOKEN)
    assert reading.details.values["switch"] is True and reading.details.values["signal"] == -60
    assert reading.details.settings == {"switch_lock": "off"}
    assert "PrivateNet" not in repr(reading.details)
    await plug.run(MAC, secret, "identify")
    await plug.configure(MAC, secret, "switch_lock", "on")
    with pytest.raises(Refused, match="locked"):
        await plug.run(MAC, secret, "turn_off")
    await plug.configure(MAC, secret, "switch_lock", "off")
    await plug.run(MAC, secret, "turn_off")
    assert (await plug.sample({MAC: secret}))[MAC].details.values["switch"] is False
    assert isinstance((await plug.sample({MAC: "b2" * 16}))[MAC], AccessDenied)


# --- Matter ------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_matter_reads_and_writes_through_the_controller(monkeypatch):
    attrs = {
        "0/40/1": "Aqara", "0/40/3": "Smart Plug", "0/40/10": "1.2",
        "0/51/0": [{"4": base64.b64encode(bytes.fromhex(MAC)).decode()}],
        "1/6/0": True, "1/6/16387": None, "1/144/8": 12300, "1/144/11": 229500,
        "1/144/12": 54, "1/144/14": 50000, "1/145/1": {"0": 1234000},
    }
    asked = []

    async def controller(ws):
        await ws.send("{}")
        message = json.loads(await ws.recv())
        asked.append((message["command"], message["args"]))
        reply = {"message_id": message["message_id"], "result": None}
        if message["command"] == "get_nodes":
            reply["result"] = [{"node_id": 7, "available": True, "attributes": attrs}]
        elif message["args"].get("value") == 1:
            reply = {"message_id": message["message_id"], "error_code": 5}
        await ws.send(json.dumps(reply))

    async with serve(controller, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        monkeypatch.setattr(
            sockets, "connect", lambda _, **kw: connect(f"ws://127.0.0.1:{port}", **kw))
        plug = sockets.Matter()
        reading, _ = await plug.check("7/1", None, "")
        assert (reading.watts, reading.kwh) == (12.3, 1.234)
        assert reading.details.model == "Aqara Smart Plug"
        assert reading.details.hardware == MAC
        assert reading.details.values == {
            "switch": True, "voltage": 229.5, "current": 0.054, "frequency": 50}
        assert reading.details.settings == {"power_on_state": "restore"}
        await plug.run("7/1", None, "turn_off")
        await plug.configure("7/1", None, "power_on_state", "off")
        assert asked[-2] == ("device_command", {
            "node_id": 7, "endpoint_id": 1, "cluster_id": 6, "command_name": "Off", "payload": {}})
        assert asked[-1] == ("write_attribute", {
            "node_id": 7, "attribute_path": "1/6/16387", "value": 0})
        with pytest.raises(Refused):
            await plug.configure("7/1", None, "power_on_state", "on")


# --- Home Assistant ----------------------------------------------------------------------------


class FakeHome:
    def __init__(self, admin=True):
        self.admin = admin
        self.services = []
        self.templates = 0
        self.on = "on"

    def handle(self, request):
        if request.headers["authorization"] != "Bearer token":
            return httpx.Response(401)
        path = request.url.path
        if path == "/api/states":
            def sensor(name, state, unit, kind, **extra):
                return {"entity_id": name, "state": state, "attributes": {
                    "unit_of_measurement": unit, "device_class": kind, **extra},
                    "last_updated": datetime.now(UTC).isoformat()}
            return httpx.Response(200, json=[
                sensor("sensor.kitchen_power", "500", "W", "power"),
                sensor("sensor.kitchen_energy", "780", "Wh", "energy",
                       state_class="total_increasing"),
                sensor("sensor.kitchen_voltage", "231", "V", "voltage"),
                {"entity_id": "switch.kitchen", "state": self.on, "attributes": {}},
            ])
        if path == "/api/template":
            self.templates += 1
            if not self.admin:
                return httpx.Response(401)
            return httpx.Response(200, text=json.dumps({"sensor.kitchen_power": {
                "entities": ["sensor.kitchen_power", "sensor.kitchen_voltage", "switch.kitchen"],
                "model": "Plug S", "maker": "Shelly", "firmware": "None",
                "connections": [["mac", "AA:BB:CC:DD:EE:FF"]]}}))
        self.services.append((path, json.loads(request.content)))
        self.on = "off"
        return httpx.Response(200, json=[])


def home(fake):
    settings = {"consumers.ha.enabled": True, "consumers.ha.token": "token",
                "consumers.ha.url": "http://192.168.1.5:8123"}
    return sockets.HomeAssistant(settings, httpx.MockTransport(fake.handle))


@pytest.mark.anyio
async def test_home_assistant_adds_the_rest_of_the_device():
    fake = FakeHome()
    plug = home(fake)
    source = "pair:sensor.kitchen"
    reading, _ = await plug.check(source, None, "")
    assert (reading.watts, reading.kwh) == (500, 0.78)
    assert reading.details.model == "Shelly Plug S" and reading.details.firmware == ""
    assert reading.details.hardware == MAC
    assert reading.details.values == {"voltage": 231, "switch": True}
    await plug.run(source, None, "turn_off")
    assert fake.services == [("/api/services/switch/turn_off", {"entity_id": "switch.kitchen"})]
    assert (await plug.sample({source: None}))[source].details.values["switch"] is False
    assert fake.templates == 3  # fresh identity for every poll and command


@pytest.mark.anyio
async def test_home_assistant_without_admin_token_still_measures():
    fake = FakeHome(admin=False)
    plug = home(fake)
    reading, _ = await plug.check("pair:sensor.kitchen", None, "")
    assert (reading.watts, reading.kwh) == (500, 0.78)
    assert reading.details is None or not reading.details.actions
    with pytest.raises(Refused):
        await plug.run("pair:sensor.kitchen", None, "turn_on")


def test_home_assistant_template_renders():
    jinja2 = pytest.importorskip("jinja2")
    env = jinja2.Environment()
    env.filters["to_json"] = json.dumps
    env.globals.update(
        device_id=lambda s: "d1" if s == "sensor.a" else None, area_name=lambda s: "Hall",
        device_entities=lambda d: ["sensor.a", "switch.a"],
        device_attr=lambda d, k: {("mac", "aa")} if k == "connections" else None)
    out = json.loads(env.from_string(
        sockets._HA_TEMPLATE % json.dumps(["sensor.a", "sensor.b"])).render())
    assert out == {"sensor.a": {
        "entities": ["sensor.a", "switch.a"], "model": "None", "maker": "None",
        "firmware": "None", "area": "Hall",
        "connections": [["mac", "aa"]]}}


@pytest.mark.anyio
@pytest.mark.parametrize("admin", [True, False])
async def test_home_assistant_lists_plugs_before_other_meters(admin):
    """A home also has price, battery and grid sensors in watts and kWh."""
    old = (datetime.now(UTC) - timedelta(hours=3)).isoformat()

    def sensor(name, value, unit, label):
        return {"entity_id": name, "state": value, "last_updated": old, "attributes": {
            "unit_of_measurement": unit, "friendly_name": label, "state_class": "total_increasing"}}

    stem = "smart_plug_overloop_2e"
    device = {"area": "Overloop 2e",
              "maker": "Aqara", "model": "Smart Plug EU", "connections": [],
              "entities": [f"sensor.{stem}_power", f"sensor.{stem}_energy",
                           f"sensor.{stem}_energy_month", f"switch.{stem}"]}
    rows = [
        sensor("sensor.accu_power", "800", "W", "Accu Power"),
        sensor("sensor.tibber_consumption", "4.1", "kWh", "Tibber consumption"),
        sensor(f"sensor.{stem}_energy_month", "1", "kWh", "Smart Plug Overloop 2e Month"),
        sensor(f"sensor.{stem}_energy", "0.924", "kWh", "Smart Plug Overloop 2e Energy"),
        sensor(f"sensor.{stem}_power", "0.00", "W", "Smart Plug Overloop 2e Power"),
        {"entity_id": "switch." + stem, "state": "off",
         "attributes": {"device_class": "outlet", "friendly_name": "Smart Plug Overloop 2e"}},
        # A Z-Wave plug with other names, and a meter whose only switch is its cloud connection.
        sensor("sensor.wall_plug_electric_w", "3", "W", "Wall plug [W]"),
        sensor("sensor.wall_plug_electric_kwh", "9", "kWh", "Wall plug [kWh]"),
        {"entity_id": "switch.wall_plug", "state": "on", "attributes": {}},
        sensor("sensor.car_meter_power", "0", "W", "Car meter Power"),
        {"entity_id": "switch.car_meter_cloud_connection", "state": "on", "attributes": {}},
    ]

    def handle(request):
        if request.url.path == "/api/states":
            return httpx.Response(200, json=rows)
        if not admin:
            return httpx.Response(401)
        return httpx.Response(200, text=json.dumps(
            {f"sensor.{stem}_{kind}": device for kind in ("power", "energy_month")}))

    found = await home(SimpleNamespace(handle=handle)).discover({})
    first, second, *rest = found
    assert second == "sensor.wall_plug_electric_kwh" and not found[second].other
    assert found[first].label == "Smart Plug Overloop 2e"
    assert first == "pair:sensor." + stem and not found[first].other
    assert (found[first].reading.watts, found[first].reading.kwh) == (0, 0.924)
    assert len(rest) == 5 and all(found[k].other for k in rest)
    if admin:
        assert found[first].detail == "Overloop 2e · Aqara Smart Plug EU"
        assert found[first].room == "Overloop 2e"


def test_power_strip_switch_is_never_guessed():
    device = {"entities": ["switch.strip_1", "switch.strip_2"]}
    states = {"switch.strip_1": {"state": "on"}, "switch.strip_2": {"state": "on"}}
    details, switch = sockets.ha_details("pair:sensor.strip", device, states, Reading(1))
    assert switch is None and details.actions == ()
    details, switch = sockets.ha_details("pair:sensor.strip_2", device, states, Reading(1))
    assert switch == "switch.strip_2" and details.actions
    # A lone switch can be something else, like the cloud connection of a meter.
    device = {"entities": ["switch.p1_cloud"]}
    states = {"switch.p1_cloud": {"state": "on", "attributes": {}}}
    assert sockets.ha_details("pair:sensor.p1", device, states, Reading(1))[1] is None
    states["switch.p1_cloud"]["attributes"]["device_class"] = "outlet"
    assert sockets.ha_details("pair:sensor.p1", device, states, Reading(1))[1]


@pytest.mark.anyio
async def test_home_assistant_asks_again_after_a_failure_and_reads_a_late_sensor():
    fake, failing = FakeHome(), [True]

    def handle(request):
        if failing[0] and request.url.path == "/api/template":
            return httpx.Response(503)
        answer = fake.handle(request)
        if request.url.path == "/api/states":
            [power, *rest] = answer.json()
            many = [power | {"entity_id": f"sensor.a{i}_power"} for i in range(300)]
            return httpx.Response(200, json=many + [power, *rest])
        return answer

    plug = home(SimpleNamespace(handle=handle))
    source = "pair:sensor.kitchen"
    reading = (await plug.sample({source: None}))[source]
    assert reading.watts == 500 and reading.details.model == "" and reading.at
    failing[0] = False
    assert (await plug.sample({source: None}))[source].details.model == "Shelly Plug S"


# --- linking, switching and history through the API ---------------------------------------------

WRITE, COMMAND = "/api/settings/plugs", "/api/settings/plugs/command"


@pytest.fixture()
def api(tmp_path, found):
    store = PlugStore(str(tmp_path / "data.sqlite"))
    store.init()
    with store.connection() as db:
        db.execute("CREATE TABLE derived_samples(ts TEXT, non_ev_load_w REAL)")
        db.execute("CREATE TABLE price_slots(start_ts TEXT, eur_per_kwh REAL)")
    log = []

    class Audit:
        async def append(self, *row):
            log.append(row)

    ctx = SimpleNamespace(
        store=SimpleNamespace(db_path=store.path), audit_store=Audit(), site_tz=UTC,
        house_layout=None, dev_mode="live",
        settings_cache={"connection.use_live_devices": True, "meters.p1_ip": "10.0.0.1"})
    plugs = Plugs(ctx, lambda req: req.headers.get("demo") == "admin")
    plugs.ready = True
    plugs.limiter = SimpleNamespace(allow=lambda _: True)
    fake = FakeShelly("geheim")
    plugs.adapters["shelly"] = adapter(fake)
    app = FastAPI()
    app.include_router(plugs.router())
    with TestClient(app, headers={"demo": "admin"}) as client:
        yield SimpleNamespace(client=client, plugs=plugs, store=store, fake=fake, log=log)


def link(api, **extra):
    def post(action, **kw):
        return api.client.post(WRITE, json={"action": action, "platform": "shelly", **kw})

    choice = post("discover").json()["options"][0]
    assert choice["locked"] and choice["usable"]
    assert post("check", id=choice["id"]).json() == {"password": True}
    assert post("check", id=choice["id"], password="nee").json()["detail"] == "wrong_password"
    assert post("check", id=choice["id"], password="geheim").json() == {"watts": 85.3, "kwh": 12.0}
    return post("save", id=choice["id"], name="Vriezer", kind="freezer", **extra).json()["id"]


def test_switching_needs_permission_and_confirmation(api):
    uid = link(api)

    def command(**kw):
        return api.client.post(COMMAND, json={"id": uid, **kw})

    assert command(action="turn_off", confirm=True).json()["detail"] == "switching_off"
    assert command(setting="power_on_state", value="off").json()["detail"] == "switching_off"
    # Locked on is switching as well: it turns the plug on.
    api.plugs.latest[uid][0].details.settings["switch_lock"] = "off"
    assert command(setting="switch_lock", value="on").json()["detail"] == "switching_off"
    assert command(setting="led", value="off").status_code == 200
    assert command(setting="led", value="disco").status_code == 422
    api.client.post(WRITE, json={"action": "edit", "id": uid, "name": "Vriezer",
                                 "kind": "freezer", "switching": True})
    assert command(action="turn_off").json()["detail"] == "confirm_required"
    api.plugs.latest[uid][0].details.settings["switch_lock"] = "off"
    assert command(setting="switch_lock", value="on").json()["detail"] == "confirm_required"
    assert api.fake.app["switch:0"]["output"] is True
    assert command(action="turn_off", confirm=True).status_code == 200
    assert api.fake.app["switch:0"]["output"] is False
    assert api.plugs.latest[uid][0].details.values["switch"] is False
    assert [row[1] for row in api.log] == ["config", "config"]
    assert api.log[-1][2] == "Smart plug Vriezer: Turn off"
    api.client.headers.pop("demo")
    assert command(action="turn_on").status_code == 403


def test_first_tap_gives_permission_for_this_plug_only_with_a_confirmation(api):
    uid = link(api)

    def command(**kw):
        return api.client.post(COMMAND, json={"id": uid, **kw})

    def allowed():
        return next(t for t in api.store.targets() if t["id"] == uid)["switching"]

    assert command(action="turn_off", allow=True).json()["detail"] == "confirm_required"
    # Permission comes with a tap on the switch, never with a setting.
    refused = command(setting="power_on_state", value="off", allow=True, confirm=True)
    assert refused.json()["detail"] == "switching_off"
    assert not allowed()
    assert command(action="turn_off", allow=True, confirm=True).status_code == 200
    assert allowed() and api.fake.app["switch:0"]["output"] is False
    assert api.log[-1][3]["switching_allowed"] is True
    assert command(action="turn_on").status_code == 200
    api.client.headers.pop("demo")
    assert command(action="turn_on", allow=True).status_code == 403


def test_several_outlets_are_offered_after_the_password(api):
    api.fake.app["switch:1"] = api.fake.app["switch:0"] | {"id": 1, "apower": 12}
    api.fake.password = " met spatie "

    def post(action, **kw):
        return api.client.post(WRITE, json={"action": action, "platform": "shelly", **kw}).json()

    [choice] = post("discover")["options"]
    options = post("check", id=choice["id"], password=" met spatie ")["options"]
    assert [o["name"] for o in options] == ["Shelly · 1", "Shelly · 2"]
    assert post("check", id=options[1]["id"])["watts"] == 12
    assert post("save", id=options[1]["id"], name="Lamp", kind="other")["id"]
    assert [t["source"] for t in api.store.targets()] == [MAC + "/switch:1"]


def test_new_password_reaches_every_outlet_of_the_device(api):
    api.fake.app["switch:1"] = api.fake.app["switch:0"] | {"id": 1}
    other = api.store.save(("Lamp", "other", "", ""), "shelly", MAC + "/switch:1",
                           json.dumps({"password": "oud"}), Reading(1, 1), 1)
    asyncio.run(api.plugs.sample())
    assert other in api.plugs.credential_failures

    def post(action, **kw):
        return api.client.post(WRITE, json={"action": action, "platform": "shelly", **kw}).json()

    [choice] = post("discover")["options"]
    post("check", id=choice["id"], target=other, password="geheim")
    api.store.save(("TV", "tv", "", ""), "shelly", PLUG, json.dumps({"password": "oud"}),
                   Reading(1, 1), 1)
    post("relink", id=choice["id"], target=other)
    for source in (PLUG, MAC + "/switch:1"):
        assert json.loads(api.store.credential(source, "shelly"))["password"] == "geheim"


def test_plug_moves_from_home_assistant_to_its_own_connection(api):
    api.fake.password = ""
    uid = api.store.save(("TV", "tv", "", ""), "ha", "pair:sensor.tv", None, Reading(1, 1), 1)
    api.store.details(uid, hardware=MAC)

    def options(**kw):
        return api.client.post(WRITE, json={
            "action": "discover", "platform": "shelly", **kw}).json()["options"]

    assert options()[0]["used"] is True
    assert options(target=uid)[0]["used"] is False


def test_saving_never_claims_success_when_access_was_lost(api):
    api.fake.password = ""

    def post(action, **kw):
        return api.client.post(WRITE, json={"action": action, "platform": "shelly", **kw})

    [choice] = post("discover").json()["options"]
    assert post("check", id=choice["id"]).is_success
    api.plugs.pending[choice["id"]]["ts"] -= 200
    api.fake.password = "net ingesteld"
    answer = post("save", id=choice["id"], name="Lamp", kind="other")
    assert (answer.status_code, answer.json()["detail"]) == (409, "expired")
    assert api.store.targets() == []


def test_plug_replaced_under_a_role_gives_no_answer_until_a_restart(api):
    from ems.web.routes.roles import plug_watts

    calls = []

    async def watch_only():
        calls.append(1)

    uid = api.store.save(("Zon", "other", "", ""), "matter", "1/1", None, Reading(0, 5), 1,
                         purpose="solar")
    api.plugs.in_role, api.plugs.replaced = lambda _: True, watch_only
    api.plugs.purposes = {uid: ("solar", "shelly")}

    def post(action, **kw):
        return api.client.post(WRITE, json={"action": action, "platform": "shelly", **kw}).json()

    [choice] = post("discover")["options"]
    post("check", id=choice["id"], target=uid, password="geheim")
    assert post("relink", id=choice["id"], target=uid) == {"id": uid, "restart_required": True}
    assert calls == [1] and uid in api.plugs.latest
    assert plug_watts(api.plugs, datetime.now(UTC)) == {}


def test_reading_of_a_plug_replaced_meanwhile_is_not_booked(api):
    store, ts = api.store, NOW.timestamp()
    uid = store.save(("Was", "washer", "", ""), "matter", "1/1", None, Reading(100, 5), ts)
    store.relink(uid, "shelly", PLUG, None, Reading(0, 1), ts + 10)
    store.record({uid: Reading(100, 5.5)}, ts + 60, {uid: ("matter", "1/1")})
    store.record({uid: Reading(0, 1.25)}, ts + 120, {uid: ("shelly", PLUG)})
    with store.connection() as db:
        assert db.execute("SELECT sum(energy) FROM plug_intervals").fetchone()[0] == 0.25


def test_password_is_encrypted_and_never_returned(api):
    link(api)
    with api.store.connection() as db:
        stored = db.execute("SELECT credential FROM smart_plugs").fetchone()[0]
    assert "geheim" not in stored
    out = api.client.get("/api/plugs").text
    assert "geheim" not in out and MAC not in out
    assert json.loads(api.store.credential(PLUG, "shelly"))["password"] == "geheim"


def test_new_password_keeps_history_and_permission(api):
    uid = link(api, switching=True)
    api.fake.password = "nieuw"
    asyncio.run(api.plugs.sample())
    assert uid in api.plugs.credential_failures

    def post(action, **kw):
        return api.client.post(WRITE, json={"action": action, "platform": "shelly", **kw})

    choice = post("discover").json()["options"][0]
    assert choice["linked"] == uid
    assert post("check", id=choice["id"], password="nieuw").status_code == 409
    assert post("check", id=choice["id"], target=uid, password="nieuw").status_code == 200
    assert post("relink", id=choice["id"], target=uid).json() == {"id": uid}
    assert uid not in api.plugs.credential_failures
    [target] = api.store.targets()
    assert target["switching"] == 1
    asyncio.run(api.plugs.sample())
    assert uid not in api.plugs.credential_failures


def test_same_plug_through_home_assistant_is_refused(api):
    link(api)
    api.plugs.adapters["ha"] = home(FakeHome())

    def post(action, **kw):
        return api.client.post(WRITE, json={"action": action, "platform": "ha", **kw})

    [option] = post("discover").json()["options"]
    assert option["used"]
    assert post("check", id=option["id"]).status_code == 409


def test_replacement_starts_at_its_own_register(api):
    store, ts = api.store, NOW.timestamp()
    uid = store.save(("Was", "washer", "", ""), "matter", "1/1", None, Reading(100, 5), ts)
    store.details(uid, switching=1, purpose="appliance")
    store.record({uid: Reading(100, 5.5)}, ts + 60)
    store.relink(uid, "shelly", PLUG, None, Reading(0, 900), ts + 120)
    store.record({uid: Reading(0, 900.1)}, ts + 180)
    with store.connection() as db:
        total = db.execute("SELECT sum(energy) FROM plug_intervals WHERE id=?", (uid,)).fetchone()
    assert total[0] == pytest.approx(0.6)
    assert store.targets()[0]["switching"] == 0


def test_car_and_solar_on_a_plug_do_not_count_as_appliances(api):
    store, ts = api.store, NOW.timestamp()
    with store.connection() as db:
        db.execute("INSERT INTO derived_samples VALUES(?,?)", (NOW.isoformat(), 1000))
    values = ("Auto", "other", "", "")
    car = store.save(values, "matter", "1/1", None, Reading(2000, 5), ts)
    store.details(car, purpose="car")
    store.save(values, "matter", "1/2", None, Reading(200, 5), ts)
    report = store.report(NOW, "now")
    assert [d["watts"] for d in report["devices"]] == [200]
    assert [d["watts"] for d in report["others"]] == [2000]
    assert report["other"] == 800 and not report["conflict"]


def test_removing_can_keep_what_was_measured(api):
    store, ts = api.store, NOW.timestamp()
    uid = store.save(("Was", "washer", "", ""), "matter", "1/1", None, Reading(100, 5), ts)
    store.record({uid: Reading(100, 5.5)}, ts + 60)
    body = {"action": "remove", "id": uid, "keep_history": True}
    assert api.client.post(WRITE, json=body).is_success
    assert store.targets() == []
    later = NOW + timedelta(minutes=10)
    [row] = store.report(later, "day")["devices"]
    assert row["archived"] and row["value"] == pytest.approx(0.5)
    assert store.report(later, "now")["devices"] == []
    assert api.client.post(WRITE, json={"action": "remove", "id": uid}).is_success
    assert store.report(later, "day")["devices"] == []


def test_host_is_kept_private():
    assert "address" in Host.__dataclass_fields__  # never part of Details
    assert "address" not in Reading.__dataclass_fields__


@pytest.mark.anyio
@pytest.mark.parametrize("change", ["absent", "new_mac", "registry_offline"])
async def test_switch_needs_a_current_confirmed_association(change):
    fake = FakeHome()
    replaced = False

    def handle(request):
        if replaced and change == "absent" and request.url.path == "/api/states":
            return httpx.Response(200, json=[])
        if replaced and request.url.path == "/api/template":
            if change == "registry_offline":
                return httpx.Response(503)
            original = fake.handle(request)
            return httpx.Response(200, text=original.text.replace("AA:BB:", "00:11:"))
        return fake.handle(request)

    plug = home(SimpleNamespace(handle=handle))
    key = "pair:sensor.kitchen"
    before, _ = await plug.check(key, None, "")
    replaced = True
    with pytest.raises(Refused):
        await plug.run(key, None, "turn_off", expected=before.hardware)
    assert not fake.services


def test_changed_hardware_is_held_even_after_restart_and_relink_resets_counter(api):
    from unittest.mock import AsyncMock

    from ems.consumers.plug_model import Details
    from ems.web.routes.roles import plug_watts

    source = "pair:sensor.kitchen"
    old = Reading(20, 0.76, Details(hardware="000000000001"))
    uid = api.store.save(("Car", "other", "", ""), "ha", source, None, old,
                         NOW.timestamp(), purpose="car", switching=True)
    api.plugs.adapters = {"ha": home(FakeHome())}
    api.plugs.in_role = lambda _: True
    api.plugs.replaced = AsyncMock()
    asyncio.run(api.plugs.sample())
    [target] = api.store.targets()
    assert target["hardware"] == old.hardware and not target["switching"]
    assert target["blocked"] and api.plugs.replaced.await_count == 1
    assert not plug_watts(api.plugs, datetime.now(UTC))
    api.store.init()
    assert api.store.targets()[0]["blocked"]
    assert api.client.post(COMMAND, json={"id": uid, "action": "turn_on"}).status_code == 409

    def post(action, **kw):
        return api.client.post(WRITE, json=dict(action=action, platform="ha", target=uid, **kw))

    [choice] = post("discover").json()["options"]
    assert post("check", id=choice["id"]).is_success
    assert post("relink", id=choice["id"]).json()["restart_required"]
    [target] = api.store.targets()
    assert not target["blocked"] and not target["switching"] and target["hardware"] == MAC
    with api.store.connection() as db:
        assert not db.execute("SELECT 1 FROM plug_intervals").fetchone()


def test_second_checked_platform_must_revalidate_at_save(api):
    import sqlite3

    from ems.consumers.plug_model import Details

    reading = Reading(500, details=Details(hardware=MAC))
    name = ("Test", "other", "", "")
    api.store.save(name, "ha", "one", None, reading, 1)
    with pytest.raises(sqlite3.IntegrityError):
        api.store.save(name, "shelly", PLUG, None, reading, 2)
    assert len(api.store.targets()) == 1


def test_sibling_password_refresh_does_not_unblock_or_reset_its_counter(api):
    from ems.consumers.plug_model import Details

    uid = api.store.save(("Lamp", "other", "", ""), "shelly", PLUG, None,
                         Reading(10, 5, Details(hardware=MAC)), 1)
    api.store.block(uid)
    api.store.update_credential(uid, "shelly", PLUG, "updated")
    assert api.store.credential(PLUG, "shelly") == "updated"
    assert api.store.targets()[0]["blocked"]
    with api.store.connection() as db:
        assert db.execute("SELECT kwh FROM smart_plugs").fetchone()[0] is None


def test_relink_requires_identity_if_previously_known(api):
    from ems.consumers.plug_model import Details

    uid = api.store.save(("Lamp", "other", "", ""), "ha", "lamp", None,
                         Reading(10, 5, Details(hardware=MAC)), 1)
    api.store.block(uid)
    with pytest.raises(ValueError, match="identity_unverified"):
        api.store.relink(uid, "ha", "lamp", None, Reading(10, 6), 2)
    assert api.store.targets()[0]["blocked"] and api.store.targets()[0]["hardware"] == MAC


@pytest.mark.anyio
async def test_denied_home_assistant_registry_backs_off_without_reusing_a_switch():
    fake = FakeHome(admin=False)
    plug = home(fake)
    source = "pair:sensor.kitchen"
    for _ in range(2):
        assert (await plug.sample({source: None}))[source].watts == 500
    assert fake.templates == 1
    assert not fake.services


@pytest.mark.anyio
async def test_idle_ha_switch_still_requires_a_current_registry():
    fake = FakeHome()

    def handle(request):
        result = fake.handle(request)
        if request.url.path != "/api/states":
            return result
        data = result.json()
        for item in data:
            item["last_updated"] = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
        return httpx.Response(200, json=data)

    plug = home(SimpleNamespace(handle=handle))
    source = "pair:sensor.kitchen"
    assert (await plug.sample({source: None}))[source].old_since(datetime.now(UTC).timestamp())
    await plug.run(source, None, "turn_off", expected=MAC)
    assert len(fake.services) == 1
