"""HomeWizard sockets, and plugs behind a Matter Server or Home Assistant.

Reading is the normal case. A plug is only switched or configured after an explicit tap by a local
administrator (`run` / `configure`). Only explicit HomeWizard enrolment creates a user."""

from __future__ import annotations

import asyncio
import base64
import ipaddress
import json
import re
import ssl
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from websockets.asyncio.client import connect

from ems import mdns
from ems.consumers.plug_model import (
    SWITCH_ACTIONS,
    AccessDenied,
    Details,
    Found,
    NeedsAccess,
    PartialAccess,
    Reading,
    Refused,
    flow,
    known,
    mac,
    number,
    text,
)
from ems.discovery import HW_MDNS_V2
from ems.ha_url import normalize_ha_url
from ems.url_safety import is_rfc1918_v4


def sockets():
    found = {}
    for entry in mdns.browse(HW_MDNS_V2):
        serial = entry.txt.get("serial", "").lower()
        if entry.txt.get("product_type") == "HWE-SKT" and re.fullmatch("[a-f0-9]{12}", serial):
            if entry.ipv4 and is_rfc1918_v4(ipaddress.IPv4Address(entry.ipv4)):
                found[serial] = entry.ipv4
    return found


def _wizard_client(ip, serial):
    if not is_rfc1918_v4(ipaddress.IPv4Address(ip)) or not re.fullmatch("[a-f0-9]{12}", serial):
        raise ValueError("socket")
    # HomeWizard Appliance Access CA. Bind the TLS peer to the selected socket even after DHCP.
    ctx = ssl.create_default_context(cafile=str(Path(__file__).with_name("homewizard-ca.pem")))
    ctx.hostname_checks_common_name = True
    return httpx.AsyncClient(
        base_url=f"https://{ip}", verify=ctx, trust_env=False, timeout=4,
        headers={"X-Api-Version": "2"},
    )


async def _wizard_call(client, serial, token, method, path, **kwargs):
    resp = await client.request(
        method,
        path,
        extensions={"sni_hostname": f"appliance/energysocket/{serial}"},
        headers={"Authorization": "Bearer " + token},
        **kwargs,
    )
    if resp.status_code in (401, 403):
        raise AccessDenied
    if resp.status_code == 400:
        raise Refused("locked" if "switch-lock" in resp.text else "device_refused")
    resp.raise_for_status()
    return resp.json() if resp.content else {}


def wizard_reading(serial, data, system, info):
    used, fed_in = flow(data.get("power_w"))
    on, lock = system.get("power_on"), system.get("switch_lock")
    return Reading(
        used,
        number(data.get("energy_import_kwh")),
        Details(
            model=text(info.get("product_name")) or "Energy Socket",
            firmware=text(info.get("firmware_version")),
            values=known({
                "switch": on if isinstance(on, bool) else None,
                "feed_in": fed_in or None,
                "returned_total": number(data.get("energy_export_kwh")) or None,
                "voltage": number(data.get("voltage_v")),
                "current": number(data.get("current_a")),
                "frequency": number(data.get("frequency_hz")),
                "power_factor": number(data.get("power_factor"), signed=True),
                "reactive_power": number(data.get("reactive_power_var"), signed=True),
                "apparent_power": number(data.get("apparent_power_va"), signed=True),
                "signal": number(system.get("wifi_rssi_db"), signed=True) or None,
                "uptime": number(system.get("uptime_s"), 1 / 3600),
            }),
            settings={"switch_lock": "on" if lock else "off"} if isinstance(lock, bool) else {},
            actions=(
                *(SWITCH_ACTIONS if isinstance(on, bool) else ()),
                *(("identify",) if system else ()),
            ),
            hardware=serial,
            directional=True,
        ),
    )


async def wizard(ip, serial, token=None):
    async with _wizard_client(ip, serial) as client:
        if token is None:
            resp = await client.post(
                "/api/user",
                extensions={"sni_hostname": f"appliance/energysocket/{serial}"},
                json={"name": "local/ems-monitor"},
            )
            if resp.status_code == 403:
                return None
            resp.raise_for_status()
            value = resp.json()["token"]
            if not re.fullmatch("[a-fA-F0-9]{32}", value):
                raise ValueError("token")
            return value
        data = await _wizard_call(client, serial, token, "GET", "/api/measurement")
        extra = []
        for path in ("/api/system", "/api"):
            try:
                value = await _wizard_call(client, serial, token, "GET", path)
                extra.append(value if isinstance(value, dict) else {})
            except (AccessDenied, Refused, httpx.HTTPError, ValueError):
                extra.append({})  # a measurement is worth more than its extras
        return wizard_reading(serial, data, *extra)


class HomeWizard:
    """Energy Sockets with the local API v2. A token is made after a press on the button."""

    def __init__(self):
        self.addresses = {}

    async def discover(self, linked):
        self.addresses.update(await asyncio.to_thread(sockets))
        return {
            serial: Found("Energy Socket · " + serial[-4:].upper(),
                          Reading(details=Details(hardware=serial)), locked=True)
            for serial in self.addresses
        }

    def address(self, source):
        return self.addresses.get(source, "")

    async def check(self, source, secret, password):
        ip = self.addresses[source]
        secret = secret or await wizard(ip, source)
        if not secret:
            raise NeedsAccess("confirm")
        try:
            return await wizard(ip, source, secret), secret
        except (httpx.HTTPError, ValueError):
            # The button was pressed for this token. Asking for it again would make a second one.
            raise PartialAccess(secret) from None

    async def sample(self, linked):
        if any(serial not in self.addresses for serial in linked):
            self.addresses.update(await asyncio.to_thread(sockets))
        limit = asyncio.Semaphore(5)
        result = {}

        async def poll(serial, token):
            async with limit:
                try:
                    if token and serial in self.addresses:
                        result[serial] = await wizard(self.addresses[serial], serial, token)
                except AccessDenied as exc:
                    result[serial] = exc
                except Exception:
                    self.addresses.pop(serial, None)

        await asyncio.gather(*(poll(*item) for item in linked.items()))
        return result

    async def _put(self, source, secret, path, **kwargs):
        if source not in self.addresses:
            self.addresses.update(await asyncio.to_thread(sockets))
        async with _wizard_client(self.addresses[source], source) as client:
            await _wizard_call(client, source, secret or "", "PUT", path, **kwargs)

    async def run(self, source, secret, action):
        if action == "identify":
            await self._put(source, secret, "/api/system/identify")
        elif action in SWITCH_ACTIONS:
            await self._put(source, secret, "/api/system", json={"power_on": action == "turn_on"})
        else:
            raise Refused("unsupported")

    async def configure(self, source, secret, key, value):
        if key != "switch_lock":
            raise Refused("unsupported")
        await self._put(source, secret, "/api/system", json={"switch_lock": value == "on"})


def matter_readings(nodes):
    # Matter Server uses endpoint/cluster/attribute paths. One entry per power outlet.
    result = {}
    for node in nodes:
        if not node.get("available"):
            continue
        attrs = node["attributes"]
        for path in attrs:
            if not re.fullmatch(r"[0-9]+/(?:144/8|145/1|6/0)", path):
                continue
            ep = path.split("/")[0]
            key = f"{int(node['node_id'])}/{ep}"
            energy = attrs.get(ep + "/145/1")
            if isinstance(energy, dict):
                energy = energy.get("0", energy.get("energy"))
            else:
                energy = None
            name = attrs.get(ep + "/57/5") or attrs.get("0/40/5") or attrs.get("0/40/3") or "Matter"
            used, fed_in = flow(number(attrs.get(ep + "/144/8"), 0.001, signed=True))
            value = Reading(used, number(energy, 0.000001), _matter_details(attrs, ep, fed_in))
            result[key] = (f"{str(name)[:48]} · {key}", value)
    return result


_MATTER_START = {0: "off", 1: "on", None: "restore"}


def _matter_mac(attrs):
    """Wi-Fi MAC from General Diagnostics. Thread plugs have a longer address and no match."""
    interfaces = attrs.get("0/51/0")
    for item in interfaces if isinstance(interfaces, list) else ():
        raw = item.get("4", item.get("hardwareAddress")) if isinstance(item, dict) else None
        try:
            found = mac(base64.b64decode(raw, validate=True).hex()) if raw else ""
        except (ValueError, TypeError):
            found = ""
        if found:
            return found
    return ""


def _matter_details(attrs, ep, fed_in):
    def first(*paths, scale=0.001):
        return next((v for p in paths if (v := number(attrs.get(f"{ep}/{p}"), scale)) is not None),
                    None)

    on = attrs.get(ep + "/6/0")
    switchable = isinstance(on, bool)
    start = attrs.get(ep + "/6/16387", "absent")
    return Details(
        model=" ".join(x for x in (text(attrs.get("0/40/1")), text(attrs.get("0/40/3"))) if x),
        firmware=text(attrs.get("0/40/10")),
        values=known({
            "switch": on if switchable else None,
            "feed_in": fed_in or None,
            "voltage": first("144/11", "144/4"),
            "current": first("144/12", "144/5"),
            "frequency": first("144/14"),
            "power_factor": first("144/17", scale=0.0001),
        }),
        settings=(
            {"power_on_state": _MATTER_START[start]}
            if switchable and start in _MATTER_START
            else {}
        ),
        actions=SWITCH_ACTIONS if switchable else (),
        hardware=_matter_mac(attrs),
    )


async def matter_call(command, **args):
    # The local controller owns commissioning, Thread credentials and subscriptions.
    async with (
        asyncio.timeout(6),
        connect("ws://127.0.0.1:5580/ws", proxy=None, max_size=8 * 1024 * 1024) as ws,
    ):
        await ws.recv()
        await ws.send(json.dumps({"message_id": "ems", "command": command, "args": args}))
        reply = json.loads(await ws.recv())
        if reply.get("message_id") != "ems":
            raise ValueError("controller")
        if "error_code" in reply:
            raise Refused("device_refused")
        return reply.get("result")


async def matter():
    return matter_readings(await matter_call("get_nodes"))


# Longer than this without a report and a hub may have lost the plug.
_HA_RECENT = 150
# The clock of Home Assistant may differ this much.
_HA_SKEW = timedelta(seconds=30)
# With a meter reading beside it the power is for display only, so it may be a little older.
_HA_HOLD = 600


def ha_readings(states, now):
    """Power and energy sensors by outlet. Home Assistant marks a lost device as unavailable, but
    repeats an unchanged value only when the device reports it again. An outlet that is off can
    stay silent for days: 0 W therefore holds. Any other power could be frozen, so it keeps its
    own time and never becomes energy."""
    parts = {}
    for entity in states:
        key = entity.get("entity_id", "")
        if not re.fullmatch(r"sensor\.[a-z0-9_]+", key):
            continue
        attrs = entity.get("attributes") or {}
        unit = attrs.get("unit_of_measurement")
        if unit not in ("W", "kW", "Wh", "kWh"):
            continue
        try:
            stamp = datetime.fromisoformat(entity.get("last_reported") or entity["last_updated"])
            if stamp - now > _HA_SKEW:
                continue
        except (ValueError, TypeError, KeyError):
            continue
        power = unit in ("W", "kW")
        value = number(entity.get("state"), {"kW": 1000, "Wh": 0.001}.get(unit, 1), signed=power)
        if value is None or not power and attrs.get("state_class") != "total_increasing":
            continue
        # HA often exposes two entities per outlet. Only group exact matching
        # _power / _energy siblings. Keep the same key if one goes missing.
        suffix = "_power" if power else "_energy"
        source = "pair:" + key.removesuffix(suffix) if key.endswith(suffix) else key
        label = str(attrs.get("friendly_name") or key)[:64]
        parts.setdefault(source, {})[power] = (value, stamp, label)
    result = {}
    for source, part in parts.items():
        signed, at, label = part.get(True) or (None, None, None)
        kwh, counter_at, counter_label = part.get(False) or (None, None, None)
        used, fed_in = flow(signed)
        age = (now - at).total_seconds() if at else 0
        # A change that was reported just now must always be newer than this.
        held = now - _HA_SKEW
        idle = signed == 0
        result[source] = (label or counter_label, Reading(
            used, kwh, Details(values={"feed_in": fed_in} if fed_in else {}),
            at or counter_at, counter_at,
            power_holds=held if idle or (kwh is not None and age <= _HA_HOLD) else None,
            counter_holds=held if idle and kwh is not None else None))
    return result


# Home Assistant's own unit per device class, and the entity it fills in EMS.
_HA_EXTRA = {
    "voltage": ("voltage", {"V": 1, "mV": 0.001}),
    "current": ("current", {"A": 1, "mA": 0.001}),
    "temperature": ("temperature", {"°C": 1}),
    "frequency": ("frequency", {"Hz": 1}),
    "power_factor": ("power_factor", {"%": 0.01, None: 1, "": 1}),
    "signal_strength": ("signal", {"dBm": 1}),
}
# Which other entities belong to the same device. Home Assistant only answers this for an admin.
_HA_TEMPLATE = """{%% set out = namespace(d={}) %%}{%% for s in %s %%}{%% set d = device_id(s) %%}
{%% if d %%}{%% set out.d = dict(out.d, **{s: {"entities": device_entities(d) | list,
"model": device_attr(d, "model") | string, "maker": device_attr(d, "manufacturer") | string,
"firmware": device_attr(d, "sw_version") | string,
"area": area_name(s) | string,
"connections": device_attr(d, "connections") | list}}) %%}{%% endif %%}{%% endfor %%}
{{ out.d | to_json }}"""


def _ha_sensor(source, states):
    """A sensor that stands for this outlet. `pair:` sources have a _power or _energy sibling."""
    if not source.startswith("pair:"):
        return source
    stem = source.removeprefix("pair:")
    return next((stem + end for end in ("_power", "_energy") if stem + end in states), None)


def ha_details(source, device, states, reading):
    """Extra data of the Home Assistant device behind one outlet."""
    members = [e for e in device.get("entities") or () if isinstance(e, str)]
    values = dict(reading.details.values) if reading.details else {}
    for member in members:
        state = states.get(member) or {}
        attrs = state.get("attributes") or {}
        key, units = _HA_EXTRA.get(attrs.get("device_class"), (None, {}))
        unit = attrs.get("unit_of_measurement")
        if key and key not in values and member.startswith("sensor.") and unit in units:
            value = number(state.get("state"), units[unit], signed=True)
            if value is not None:
                values[key] = value
    # A power strip has one switch per outlet. Never guess which one belongs to this sensor.
    switches = [m for m in members if re.fullmatch(r"switch\.[a-z0-9_]+", m)]
    stem = source.removeprefix("pair:").split(".", 1)[1]
    # Nor that a lone switch is the outlet: a meter can have one for its cloud connection.
    switch = next((s for s in switches if s == "switch." + stem), None) or next(
        (s for s in switches if len(switches) == 1
         and ((states.get(s) or {}).get("attributes") or {}).get("device_class") == "outlet"),
        None)
    on = {"on": True, "off": False}.get((states.get(switch) or {}).get("state", ""))
    if on is not None:
        values["switch"] = on
    hardware = next(
        (mac(c[1]) for c in device.get("connections") or ()
         if isinstance(c, list) and len(c) == 2 and c[0] == "mac"), "")
    clean = {k: "" if device.get(k) == "None" else text(device.get(k))
             for k in ("maker", "model", "firmware")}
    return Details(
        model=" ".join(x for x in (clean["maker"], clean["model"]) if x),
        firmware=clean["firmware"],
        values=known(values),
        actions=SWITCH_ACTIONS if on is not None else (),
        hardware=hardware,
    ), switch


def _ha_switch(source, states):
    """The switch whose name starts the sensor's name, such as `switch.hall` for
    `sensor.hall_power`. Good enough to sort a list, never to switch something."""
    stem = source.removeprefix("pair:").split(".", 1)[1]
    while stem:
        if "switch." + stem in states:
            return "switch." + stem
        stem = stem.rpartition("_")[0]
    return ""


_HA_PERIOD = re.compile(r"_(today|day|daily|week|weekly|month|monthly|year|yearly|vandaag)(_|$)")


def ha_found(readings, devices, states):
    """Plugs first, by name. Each plug is listed once, with its most complete sensor."""
    best = {}
    for source, (_, reading) in readings.items():
        # Power with a counter, then the lifetime counter, then power, then a daily counter.
        rank = (reading.kwh is None or reading.watts is None,
                bool(_HA_PERIOD.search(source)), reading.kwh is None, source)
        if switch := _ha_switch(source, states):
            best[switch] = min(best.get(switch, rank), rank)
    found = {}
    for source, (label, reading) in readings.items():
        switch = _ha_switch(source, states)
        plug = bool(switch) and best[switch][-1] == source
        if plug:
            attrs = states[switch].get("attributes") or {}
            label = text(attrs.get("friendly_name"), 64) or label
        area = (devices.get(source) or {}).get("area")
        room = "" if area == "None" else text(area)
        model = reading.details.model if reading.details else ""
        found[source] = Found(label, reading, other=not plug, room=room, detail=" · ".join(
            x for x in (room, model) if x))
    return dict(sorted(found.items(), key=lambda i: (i[1].other, i[1].label.casefold())))


class HomeAssistant:
    def __init__(self, settings, transport=None):
        self.settings = settings
        self.transport = transport  # tests only
        self.denied_until = 0.0
        self.denied_account = None

    def _client(self):
        settings = self.settings
        if not settings.get("consumers.ha.enabled") or not settings.get("consumers.ha.token"):
            raise ValueError("ha")
        return httpx.AsyncClient(
            base_url=normalize_ha_url(settings["consumers.ha.url"]),
            headers={"Authorization": "Bearer " + settings["consumers.ha.token"]},
            trust_env=False,
            timeout=5,
            transport=self.transport,
        )

    async def _registry(self, client, sensors):
        """Without an administrator token this stays empty and only power and energy remain."""
        account = (self.settings.get("consumers.ha.url"), self.settings.get("consumers.ha.token"))
        if not sensors or (self.denied_account == account and time.monotonic() < self.denied_until):
            return {}
        try:
            response = await client.post(
                "/api/template", json={"template": _HA_TEMPLATE % json.dumps(sensors)})
            if response.status_code in (401, 403):
                self.denied_account = account
                self.denied_until = time.monotonic() + 3600
            response.raise_for_status()
            self.denied_account = None
            found = json.loads(response.text)
        except (httpx.HTTPError, ValueError):
            return {}
        if not isinstance(found, dict):
            return {}
        return {k: v for k, v in found.items() if isinstance(v, dict)}

    async def readings(self, only=None, *, command=None, listing=False):
        # Keep the association local to this one status + registry snapshot. A sensor
        # can disappear or move between devices without its entity name changing.
        async with self._client() as client:
            asked = datetime.now(UTC)
            response = await client.get("/api/states")
            if response.status_code in (401, 403):
                raise AccessDenied
            response.raise_for_status()
            rows = response.json()
            states = {s.get("entity_id"): s for s in rows if isinstance(s, dict)}
            found = ha_readings(rows, asked)

            def rank(source):
                at = found[source][1].at
                return not _ha_switch(source, states), (asked - at).total_seconds() > _HA_RECENT

            # Plugs first, so that a large home does not push them off the list.
            wanted = (sorted(found, key=rank)[:256] if only is None
                      else [s for s in found if s in only])
            chosen = {source: _ha_sensor(source, states) for source in wanted}
            devices = await self._registry(client, [s for s in chosen.values() if s])
            if command:
                source, action, expected = command
                device = devices.get(chosen.get(source))
                if not device:
                    raise Refused("unsupported")
                details, switch = ha_details(source, device, states, found[source][1])
                if expected is not None and details.hardware != expected:
                    raise Refused("identity_changed" if details.hardware else "identity_unverified")
                if not switch or action not in details.actions:
                    raise Refused("unsupported")
                response = await client.post(
                    f"/api/services/switch/{action}", json={"entity_id": switch})
                if response.status_code in (401, 403):
                    raise AccessDenied
                response.raise_for_status()
                return {}
        result, about = {}, {}
        for source, sensor in chosen.items():
            label, reading = found[source]
            device = devices.get(sensor)
            if device:
                details, _ = ha_details(source, device, states, reading)
                reading = replace(reading, details=details)
                about[source] = device
            result[source] = (label, reading)
        return ha_found(result, about, states) if listing else result

    async def discover(self, linked):
        return await self.readings(listing=True)

    async def check(self, source, secret, password):
        return (await self.readings({source}))[source][1], None

    async def sample(self, linked):
        return {k: v[1] for k, v in (await self.readings(set(linked))).items()}

    async def run(self, source, secret, action, *, expected=None):
        if action not in SWITCH_ACTIONS:
            raise Refused("unsupported")
        await self.readings({source}, command=(source, action, expected))

    async def configure(self, source, secret, key, value):
        raise Refused("unsupported")


class Matter:
    async def discover(self, linked):
        return {k: Found(*v) for k, v in (await matter()).items()}

    async def check(self, source, secret, password):
        return (await matter())[source][1], None

    async def sample(self, linked):
        found = await matter()
        return {k: found[k][1] for k in linked if k in found}

    async def run(self, source, secret, action):
        if action not in SWITCH_ACTIONS:
            raise Refused("unsupported")
        node, endpoint = source.split("/")
        await matter_call(
            "device_command", node_id=int(node), endpoint_id=int(endpoint), cluster_id=6,
            command_name="On" if action == "turn_on" else "Off", payload={})

    async def configure(self, source, secret, key, value):
        if key != "power_on_state":
            raise Refused("unsupported")
        node, endpoint = source.split("/")
        states = {v: k for k, v in _MATTER_START.items()}
        await matter_call("write_attribute", node_id=int(node),
                          attribute_path=f"{int(endpoint)}/6/16387", value=states[value])
