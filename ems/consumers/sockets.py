"""Read-only smart plug adapters. Only explicit HomeWizard enrolment creates a user."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import math
import re
import ssl
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx
from websockets.asyncio.client import connect

from ems import mdns
from ems.discovery import HW_MDNS_V2
from ems.ha_url import normalize_ha_url
from ems.url_safety import is_rfc1918_v4


@dataclass(frozen=True)
class Reading:
    watts: float | None = None
    kwh: float | None = None

    @property
    def usable(self):
        return self.watts is not None or self.kwh is not None


def number(x, scale=1):
    if isinstance(x, bool):
        return None
    try:
        v = float(x) * scale
        return v if math.isfinite(v) and v >= 0 else None
    except (ValueError, TypeError, OverflowError):
        return None


def sockets():
    found = {}
    for entry in mdns.browse(HW_MDNS_V2):
        serial = entry.txt.get("serial", "").lower()
        if entry.txt.get("product_type") == "HWE-SKT" and re.fullmatch("[a-f0-9]{12}", serial):
            if entry.ipv4 and is_rfc1918_v4(ipaddress.IPv4Address(entry.ipv4)):
                found[serial] = entry.ipv4
    return found


async def wizard(ip, serial, token=None):
    if not is_rfc1918_v4(ipaddress.IPv4Address(ip)) or not re.fullmatch("[a-f0-9]{12}", serial):
        raise ValueError("socket")
    # HomeWizard Appliance Access CA. Bind the TLS peer to the selected socket even after DHCP.
    ctx = ssl.create_default_context(cafile=str(Path(__file__).with_name("homewizard-ca.pem")))
    ctx.hostname_checks_common_name = True
    ext = {"sni_hostname": f"appliance/energysocket/{serial}"}
    async with httpx.AsyncClient(verify=ctx, trust_env=False, timeout=4) as client:
        if token is None:
            resp = await client.post(
                f"https://{ip}/api/user", extensions=ext, json={"name": "local/ems-monitor"}
            )
            if resp.status_code == 403:
                return None
            resp.raise_for_status()
            value = resp.json()["token"]
            if not re.fullmatch("[a-fA-F0-9]{32}", value):
                raise ValueError("token")
            return value
        resp = await client.get(
            f"https://{ip}/api/measurement",
            extensions=ext,
            headers={"Authorization": "Bearer " + token},
        )
        resp.raise_for_status()
        data = resp.json()
        return Reading(number(data.get("power_w")), number(data.get("energy_import_kwh")))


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
            value = Reading(number(attrs.get(ep + "/144/8"), 0.001), number(energy, 0.000001))
            result[key] = (f"{str(name)[:48]} · {key}", value)
    return result


async def matter():
    # The local controller owns commissioning, Thread credentials and subscriptions.
    async with (
        asyncio.timeout(6),
        connect("ws://127.0.0.1:5580/ws", proxy=None, max_size=8 * 1024 * 1024) as ws,
    ):
        await ws.recv()
        await ws.send(json.dumps({"message_id": "ems", "command": "get_nodes", "args": {}}))
        reply = json.loads(await ws.recv())
        if reply.get("message_id") != "ems":
            raise ValueError("controller")
        return matter_readings(reply["result"])


def ha_readings(states, now):
    result = {}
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
            if not -30 <= (now - stamp).total_seconds() <= 600:
                continue
        except (ValueError, TypeError, KeyError):
            continue
        value = number(entity.get("state"), {"kW": 1000, "Wh": 0.001}.get(unit, 1))
        if value is None:
            continue
        if unit in ("Wh", "kWh") and attrs.get("state_class") != "total_increasing":
            continue
        # HA often exposes two entities per outlet. Only group exact matching
        # _power / _energy siblings. Keep the same key if one goes stale.
        power = unit in ("W", "kW")
        suffix = "_power" if power else "_energy"
        source = "pair:" + key.removesuffix(suffix) if key.endswith(suffix) else key
        old_label, old = result.get(source, (None, Reading()))
        reading = Reading(value, old.kwh) if power else Reading(old.watts, value)
        label = str(attrs.get("friendly_name") or key)[:64]
        result[source] = (label if power else old_label or label, reading)
    return result


async def assistant(settings):
    if not settings.get("consumers.ha.enabled") or not settings.get("consumers.ha.token"):
        raise ValueError("ha")
    url = normalize_ha_url(settings["consumers.ha.url"])
    async with httpx.AsyncClient(trust_env=False, timeout=5) as client:
        response = await client.get(
            url + "/api/states",
            headers={"Authorization": "Bearer " + settings["consumers.ha.token"]},
        )
        response.raise_for_status()
        return ha_readings(response.json(), datetime.now(UTC))


async def catalog(platform, settings):
    if platform == "matter":
        return await matter()
    if platform == "ha":
        return await assistant(settings)
    return {
        serial: ("Energy Socket · " + serial[-4:].upper(), Reading())
        for serial in await asyncio.to_thread(sockets)
    }
