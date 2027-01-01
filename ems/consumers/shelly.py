"""Shelly plugs and relays with a meter, second generation and newer, over the local RPC API.

Docs: https://shelly-api-docs.shelly.cloud/gen2/. Nothing here uses the Shelly cloud.

* Found with one mDNS question (`_shelly._tcp`, Gen2+ only); identity is the MAC from `/shelly`,
  so a plug keeps its history when its IP address changes.
* A device password is digest authentication (SHA-256, user `admin`). The digest state is kept per
  device: firmware 2.0 tracks 32 nonces that live an hour, so a new nonce each minute would
  exhaust them.
* Firmware 2.0 with enhanced security answers on HTTPS with a certificate from Shelly's private
  CA. We pin the exact certificate seen when the resident linked the plug. A different certificate,
  or a fall back to plain HTTP, stops the readings until the resident links it again.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import re
import ssl
import time
from collections.abc import Mapping
from dataclasses import dataclass

import httpx

from ems import mdns
from ems.consumers.plug_model import (
    SWITCH_ACTIONS,
    AccessDenied,
    Details,
    Found,
    NeedsAccess,
    Reading,
    Refused,
    Resolved,
    flow,
    known,
    number,
    text,
)
from ems.url_safety import is_rfc1918_v4

SERVICE = "_shelly._tcp.local"
TIMEOUT = 4.0
LOCATE_SECONDS = 300  # an unplugged plug must not cause a network question every minute
DENIED_SECONDS = 900  # retrying a wrong password locks the owner out of the plug too
_CHANNEL = re.compile(r"(?:switch|pm1):[0-9]{1,2}")
_APPS = {
    "PlugSG3": "Plug S Gen3",
    "PlugMG3": "Plug M Gen3",
    "PlugPMG3": "Plug PM Gen3",
    "OutdoorPlugSG3": "Outdoor Plug S Gen3",
    "AZPlug": "AZ Plug",
    "PlusPlugS": "Plus Plug S",
}
LOCKED = "locked"  # stands for the outlets of a device that first wants its password
_START = {"restore_last": "restore", "on": "on", "off": "off"}


@dataclass(frozen=True)
class Host:
    address: str
    cert: str | None
    info: dict


def _pinned(cert: str) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False  # reached by IP; the exact certificate is the identity
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    ctx.load_verify_locations(cadata=cert)
    return ctx


def _certificate(address: str) -> str:
    host, _, port = address.partition(":")
    return ssl.get_server_certificate((host, int(port or 443)), timeout=TIMEOUT)


def _unpack(secret: str | None) -> tuple[str, str | None]:
    data = json.loads(secret) if secret else {}
    return data.get("password") or "", data.get("cert")


def channels(status: Mapping) -> list[str]:
    """Outlets of one device. Only a channel that reports power can be measured."""
    return [
        k
        for k, v in status.items()
        if _CHANNEL.fullmatch(k) and isinstance(v, dict) and "apower" in v
    ]


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def reading(status: Mapping, channel: str, info: Mapping, settings: Mapping) -> Reading:
    """Map one channel of `Shelly.GetStatus` onto the shared entities."""
    part = _dict(status.get(channel))
    system = _dict(status.get("sys"))
    used, fed_in = flow(part.get("apower"))
    total = number(_dict(part.get("aenergy")).get("total"))
    back = number(_dict(part.get("ret_aenergy")).get("total"))
    update = _dict(_dict(system.get("available_updates")).get("stable")).get("version")
    errors = part.get("errors")
    on = part.get("output")
    values = known({
        "switch": on if isinstance(on, bool) else None,
        "feed_in": fed_in or None,
        "returned_total": back / 1000 if back else None,
        "voltage": number(part.get("voltage")),
        "current": number(part.get("current")),
        "temperature": number(_dict(part.get("temperature")).get("tC"), signed=True),
        "problem": text(", ".join(map(str, errors))) if isinstance(errors, list) else None,
        "frequency": number(part.get("freq")),
        "power_factor": number(part.get("pf"), signed=True),
        "signal": number(_dict(status.get("wifi")).get("rssi"), signed=True) or None,
        "uptime": number(system.get("uptime"), 1 / 3600),
        "update": text(update),
    })
    return Reading(
        used,
        # `aenergy` counts both directions. `ret_aenergy` is the part that was fed in. Both Wh.
        None if total is None else max(0.0, total - (back or 0)) / 1000,
        Details(
            model=_model(info),
            firmware=text(info.get("ver")),
            values=values,
            settings=dict(settings),
            actions=SWITCH_ACTIONS if channel.startswith("switch:") else (),
            hardware=str(info.get("mac") or "").lower(),
            # Older plugs, like the Plus Plug S, count both directions as use.
            directional="ret_aenergy" in part,
        ),
    )


def _model(info: Mapping) -> str:
    app = text(info.get("app"))
    return "Shelly " + _APPS.get(app, app)


class Shelly:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport  # tests only
        self._hosts: dict[str, Host] = {}
        self._digest: dict[str, tuple[str, httpx.DigestAuth]] = {}
        self._settings: dict[str, tuple[object, dict]] = {}
        # Per password, so a stored old one never blocks the new one.
        self._denied: dict[tuple[str, str | None], float] = {}
        self._silent: set[str] = set()  # did not answer on its known address
        self._located = -LOCATE_SECONDS * 2.0

    # --- transport ---------------------------------------------------------------------------

    def _client(self, address: str, cert: str | None) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=f"{'https' if cert else 'http'}://{address}",
            verify=_pinned(cert) if cert else True,
            trust_env=False,
            timeout=TIMEOUT,
            transport=self._transport,
        )

    async def _identify(self, address: str) -> Host:
        """`/shelly` needs no password. Plain HTTP that moved to HTTPS is the secured variant."""
        try:
            async with self._client(address, None) as client:
                response = await client.get("/shelly")
            secured = response.is_redirect and response.headers.get("location", "").startswith(
                "https:"
            )
        except httpx.ConnectError:
            secured = True
        cert = None
        if secured:
            cert = await asyncio.to_thread(_certificate, address)
            async with self._client(address, cert) as client:
                response = await client.get("/shelly")
        response.raise_for_status()
        info = response.json()
        if not re.fullmatch("[0-9A-Fa-f]{12}", str(info.get("mac"))) or int(info["gen"]) < 2:
            raise ValueError("shelly")
        return Host(address, cert, info)

    async def locate(self) -> None:
        self._located = time.monotonic()
        limit = asyncio.Semaphore(8)

        async def look(address):
            async with limit:
                return await self._identify(address)

        found = {
            entry.ipv4
            for entry in await asyncio.to_thread(mdns.browse, SERVICE)
            if entry.ipv4 and is_rfc1918_v4(ipaddress.IPv4Address(entry.ipv4))
        }
        for host in await asyncio.gather(*map(look, sorted(found)[:64]), return_exceptions=True):
            if isinstance(host, Host):
                self._hosts[host.info["mac"].lower()] = host
                self._silent.discard(host.info["mac"].lower())

    async def _host(self, mac: str, *, now: bool = False) -> Host:
        if (mac not in self._hosts or mac in self._silent) and (
            now or time.monotonic() - self._located >= LOCATE_SECONDS
        ):
            await self.locate()
        return self._hosts[mac]

    async def _call(self, mac: str, host: Host, secret: str | None, method: str, **params):
        password, cert = _unpack(secret)
        if cert != host.cert:
            raise AccessDenied
        auth = None
        if password:
            kept = self._digest.get(mac)
            if kept is None or kept[0] != password:
                kept = self._digest[mac] = (password, httpx.DigestAuth("admin", password))
            auth = kept[1]
        async with self._client(host.address, cert) as client:
            response = await client.post(
                "/rpc", json={"id": 1, "method": method, "params": params}, auth=auth
            )
        if response.status_code in (401, 403):
            self._digest.pop(mac, None)
            raise AccessDenied
        if response.status_code == 429:
            raise Refused("throttled")
        response.raise_for_status()
        body = response.json()
        if "error" in body:
            raise Refused("device_refused")
        return body.get("result")

    # --- reading -----------------------------------------------------------------------------

    async def _status(self, mac: str, secret: str | None, *, now: bool = False):
        host = await self._host(mac, now=now)
        try:
            status = await self._call(mac, host, secret, "Shelly.GetStatus")
            # An address can move to another plug. Never book its use on this appliance.
            if status["sys"]["mac"].lower() != mac:
                raise ValueError("mac")
        except httpx.HTTPError:
            # One missed answer. Try the same address again until a search finds another.
            self._silent.add(mac)
            raise
        except (ValueError, TypeError, KeyError, AttributeError):
            self._hosts.pop(mac, None)
            raise
        self._silent.discard(mac)
        return host, status

    async def _config(self, mac, host, secret, channel, revision) -> dict:
        """Settings of one channel, asked again only when the device reports a change."""
        source = f"{mac}/{channel}"
        kept = self._settings.get(source)
        if kept and revision is not None and kept[0] == revision:
            return kept[1]
        result: dict[str, str] = {}
        complete = True
        if channel.startswith("switch:"):
            try:
                config = await self._call(
                    mac, host, secret, "Switch.GetConfig", id=int(channel[7:])
                )
                if config["initial_state"] in _START:
                    result["power_on_state"] = _START[config["initial_state"]]
            except Refused as exc:
                complete = exc.code != "throttled"
            except (KeyError, TypeError):
                pass
        try:
            led = (await self._call(mac, host, secret, "PLUGS_UI.GetConfig"))["leds"]["mode"]
            if led in ("power", "switch", "off"):
                result["led"] = led
        except Refused as exc:  # a built-in relay has no light ring
            complete = complete and exc.code != "throttled"
        except (KeyError, TypeError):
            pass
        if complete:
            self._settings[source] = (revision, result)
        return result

    async def _reading(self, mac, host, secret, status, channel) -> Reading:
        try:
            settings = await self._config(
                mac, host, secret, channel, _dict(status.get("sys")).get("cfg_rev")
            )
        except (httpx.HTTPError, ValueError):
            settings = {}  # a measurement is worth more than its settings
        return reading(status, channel, host.info, settings)

    def address(self, source: str) -> str:
        host = self._hosts.get(source.split("/")[0])
        return host.address if host else ""

    async def discover(self, linked):
        await self.locate()
        result: dict[str, Found] = {}

        async def look(mac: str, host: Host):
            name = text(host.info.get("name"), 32) or _model(host.info)
            label = f"{name} · {mac[-4:].upper()}"
            secret = next((s for k, s in linked.items() if k.startswith(mac + "/")), None)
            secret = secret or self._secret("", host)
            try:
                status = await self._call(mac, host, secret, "Shelly.GetStatus")
            except AccessDenied:
                # Its outlets are only known after the password. Linked ones already are.
                known = [k for k in linked if k.startswith(mac + "/")] or [mac + "/" + LOCKED]
                for source in known:
                    suffix = f" · {int(source.split(':')[1]) + 1}" if len(known) > 1 else ""
                    result[source] = Found(label + suffix, Reading(), locked=True)
                return
            outlets = channels(status)
            for channel in outlets:
                result[f"{mac}/{channel}"] = Found(
                    label + (f" · {int(channel.split(':')[1]) + 1}" if len(outlets) > 1 else ""),
                    reading(status, channel, host.info, {}),
                )
            if not outlets:
                result[mac + "/switch:0"] = Found(label, Reading())

        await asyncio.gather(
            *(look(m, h) for m, h in list(self._hosts.items())), return_exceptions=True
        )
        return dict(sorted(result.items(), key=lambda item: item[1].label))

    @staticmethod
    def _secret(password: str, host: Host) -> str | None:
        data = {k: v for k, v in (("password", password), ("cert", host.cert)) if v}
        return json.dumps(data) if data else None

    async def check(self, source, secret, password):
        mac, channel = source.split("/")
        host = await self._host(mac, now=True)
        if password or secret is None:
            secret = self._secret(password, host)
        try:
            host, status = await self._status(mac, secret, now=True)
        except AccessDenied:
            if password:
                raise Refused("wrong_password") from None
            raise NeedsAccess("password") from None
        self._denied.pop((mac, secret), None)
        outlets = channels(status)
        if channel == LOCKED and outlets:
            raise Resolved([f"{mac}/{c}" for c in outlets], secret)
        if channel not in outlets:
            raise Refused("no_measurements")
        return await self._reading(mac, host, secret, status, channel), secret

    async def sample(self, linked):
        result: dict[str, Reading | AccessDenied] = {}
        groups: dict[tuple[str, str | None], list[str]] = {}
        for source, key in linked.items():
            groups.setdefault((source.split("/")[0], key), []).append(source)
        # Settle the address question once, before the plugs are read side by side.
        if any(m not in self._hosts or m in self._silent for m, _ in groups) and (
            time.monotonic() - self._located >= LOCATE_SECONDS
        ):
            await self.locate()

        async def read(key, sources):
            mac, secret = key
            if time.monotonic() < self._denied.get(key, 0):
                result.update(dict.fromkeys(sources, AccessDenied()))
                return
            try:
                host, status = await self._status(mac, secret)
                for source in sources:
                    channel = source.split("/")[1]
                    if channel in channels(status):
                        result[source] = await self._reading(mac, host, secret, status, channel)
            except AccessDenied as exc:
                self._denied[key] = time.monotonic() + DENIED_SECONDS
                result.update(dict.fromkeys(sources, exc))

        await asyncio.gather(*(read(*g) for g in groups.items()), return_exceptions=True)
        return result

    # --- writing: only from an explicit tap by a local administrator ---------------------------

    async def _write(self, source, secret, method, **params):
        mac, _ = source.split("/")
        # Confirms the identity behind the address right before the change.
        host, _ = await self._status(mac, secret, now=True)
        await self._call(mac, host, secret, method, **params)

    async def run(self, source, secret, action):
        if action not in SWITCH_ACTIONS:
            raise Refused("unsupported")
        await self._write(
            source, secret, "Switch.Set", id=int(source.split(":")[1]), on=action == "turn_on"
        )

    async def configure(self, source, secret, key, value):
        if key == "led":
            await self._write(
                source, secret, "PLUGS_UI.SetConfig", config={"leds": {"mode": value}}
            )
        elif key == "power_on_state":
            state = {v: k for k, v in _START.items()}[value]
            await self._write(
                source,
                secret,
                "Switch.SetConfig",
                id=int(source.split(":")[1]),
                config={"initial_state": state},
            )
        else:
            raise Refused("unsupported")
        self._settings.pop(source, None)
