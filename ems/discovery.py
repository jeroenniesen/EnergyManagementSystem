"""Find supported devices on the home network for the setup wizard (#94 onboarding).

Read-only and best-effort. Sweeps the private /24 this host lives on (plus the /24 of any device IP
the user already entered) and asks each address that answers on a known port what it is:

* **HomeWizard** — ``GET http://<ip>/api`` (local API v1, port 80) returns ``product_type`` such as
  ``HWE-P1`` (grid meter) or ``HWE-KWH1`` / ``SDM230-wifi`` (kWh meter, used for solar or the car).
* **Indevolt** — ``POST http://<ip>:8080/rpc/Indevolt.GetData`` with the rated-capacity key (142),
  the same OpenData read ``ems/sources/indevolt.py`` uses. It never writes to the battery.

Only RFC1918 IPv4 addresses are ever probed, and only addresses this module derived itself — no
user-supplied host reaches the network from here.

HomeWizard meters are also looked up with one mDNS question per service type (``ems.mdns``, no
extra dependency): ``_hwenergy._tcp`` (API v1) and ``_homewizard._tcp`` (API v2). That finds
meters the /24 sweep can't reach (a bigger subnet) and, more usefully, meters whose *Local API* is
switched off in the HomeWizard app — the sweep can't see those at all. They are listed with
``needs_local_api`` so setup can say which switch to flip instead of "nothing found".
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import socket
import time
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import asdict, dataclass

_log = logging.getLogger("ems.discovery")

HOMEWIZARD_PORT = 80
INDEVOLT_PORT = 8080
_K_CAPACITY = 142  # Indevolt rated capacity (kWh)
_K_ROLE = 606  # Indevolt cluster role (1000 master · 1001 slave · 1002 none)
_ROLE_LABEL = {1000: "master", 1001: "slave", 1002: "none"}

# HomeWizard product types (api-documentation.homewizard.com) → the role EMS can use them for.
_HW_P1 = {"HWE-P1"}
_HW_KWH = {"HWE-KWH1", "HWE-KWH3", "SDM230-wifi", "SDM630-wifi", "HWE-KWH1-2", "HWE-KWH3-2"}

# Cap work per scan: two /24s at most (≈ 500 hosts × 2 ports).
MAX_SUBNETS = 2
CONNECT_TIMEOUT_S = 0.6
HTTP_TIMEOUT_S = 2.0
CONCURRENCY = 96


@dataclass(frozen=True)
class FoundDevice:
    kind: str  # "battery" | "p1" | "kwh" | "charger" | "plug" | "ha" (last two when asked)
    ip: str
    brand: str  # "Indevolt" | "HomeWizard" | "Peblar" | "Shelly"
    model: str
    detail: str = ""
    # HomeWizard found via mDNS whose local API v1 is off: EMS can't read it until the user
    # enables "Local API" in the HomeWizard app. Setup shows that hint instead of "use" buttons.
    needs_local_api: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


def _is_private_v4(ip: ipaddress.IPv4Address) -> bool:
    return any(ip in net for net in (
        ipaddress.IPv4Network("10.0.0.0/8"),
        ipaddress.IPv4Network("172.16.0.0/12"),
        ipaddress.IPv4Network("192.168.0.0/16"),
    ))


def local_ipv4_addresses() -> list[str]:
    """Best-effort private IPv4 addresses of this host (no packets are sent)."""
    found: list[str] = []
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        # UDP connect only picks a route; nothing is transmitted.
        s.connect(("192.168.255.255", 1))
        found.append(s.getsockname()[0])
    except OSError:
        pass
    finally:
        s.close()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.append(str(info[4][0]))
    except OSError:
        pass
    out: list[str] = []
    for raw in found:
        try:
            ip = ipaddress.IPv4Address(raw)
        except ValueError:
            continue
        if _is_private_v4(ip) and raw not in out:
            out.append(raw)
    return out


def candidate_subnets(local_ips: Iterable[str], hint_ips: Iterable[str] = ()) -> list[str]:
    """Private /24 networks to sweep: the user's known device IPs first, then this host's."""
    nets: list[str] = []
    for raw in [*hint_ips, *local_ips]:
        try:
            ip = ipaddress.IPv4Address(str(raw).strip())
        except ValueError:
            continue
        if not _is_private_v4(ip):
            continue
        net = str(ipaddress.IPv4Network(f"{ip}/24", strict=False))
        if net not in nets:
            nets.append(net)
    return nets[:MAX_SUBNETS]


def classify_homewizard(ip: str, body: object) -> FoundDevice | None:
    if not isinstance(body, dict):
        return None
    ptype = str(body.get("product_type") or "")
    name = str(body.get("product_name") or ptype)
    if ptype in _HW_P1:
        return FoundDevice("p1", ip, "HomeWizard", name or "P1 meter")
    if ptype in _HW_KWH:
        return FoundDevice("kwh", ip, "HomeWizard", name or "kWh meter")
    return None  # sockets, water meters, … are not used by EMS


def classify_indevolt(ip: str, body: object) -> FoundDevice | None:
    if not isinstance(body, dict) or str(_K_CAPACITY) not in body:
        return None
    cap = body.get(str(_K_CAPACITY))
    # The device returns the role register as a string ("1000"), as in sources/indevolt.py.
    try:
        role = _ROLE_LABEL.get(int(body.get(str(_K_ROLE))))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        role = None
    detail_parts = []
    if isinstance(cap, (int, float)) and cap > 0:
        detail_parts.append(f"{cap:g} kWh")
    if role in ("master", "slave"):
        detail_parts.append(role)
    return FoundDevice("battery", ip, "Indevolt", "SolidFlex / PowerFlex", " · ".join(detail_parts))


HW_MDNS_V1 = "_hwenergy._tcp.local"
HW_MDNS_V2 = "_homewizard._tcp.local"


def homewizard_from_mdns(v1: list, v2: list) -> list[FoundDevice]:
    """HomeWizard meters seen over mDNS (``ems.mdns.ServiceInstance`` lists per service type).

    v1 TXT ``api_enabled=1`` ⇒ readable today. ``api_enabled=0``, or a meter that only answers
    as v2, ⇒ ``needs_local_api`` (EMS reads the v1 API). Sockets, water meters and other product
    types EMS does not use are dropped, as in the sweep."""
    found: dict[str, FoundDevice] = {}
    for inst, version in [(i, 1) for i in v1] + [(i, 2) for i in v2]:
        ip = getattr(inst, "ipv4", "")
        txt = getattr(inst, "txt", {}) or {}
        ptype = str(txt.get("product_type") or "")
        name = str(txt.get("product_name") or ptype)
        if ptype in _HW_P1:
            kind = "p1"
        elif ptype in _HW_KWH:
            kind = "kwh"
        else:
            continue
        enabled = version == 1 and str(txt.get("api_enabled", "1")) == "1"
        prev = found.get(ip)
        if prev is not None and not prev.needs_local_api:
            continue  # already known as readable
        found[ip] = FoundDevice(kind, ip, "HomeWizard", name or ptype,
                                needs_local_api=not enabled)
    return list(found.values())


SHELLY_MDNS = "_shelly._tcp.local"


def plugs_from_mdns(homewizard: list, shelly: list) -> list[FoundDevice]:
    """Smart plugs, to point to the step that links them. Nothing is read from a plug here."""
    found: dict[str, FoundDevice] = {}
    for inst in homewizard:
        txt = getattr(inst, "txt", {}) or {}
        ip = getattr(inst, "ipv4", "")
        if ip and str(txt.get("product_type") or "") == "HWE-SKT":
            found[ip] = FoundDevice("plug", ip, "HomeWizard", "Energy Socket")
    for inst in shelly:
        ip = getattr(inst, "ipv4", "")
        txt = getattr(inst, "txt", {}) or {}
        # First-generation models have another interface, which EMS does not read.
        if ip and str(txt.get("gen") or "") not in ("", "1"):
            found[ip] = FoundDevice("plug", ip, "Shelly", str(txt.get("app") or "Shelly")[:40])
    return list(found.values())


HA_MDNS = "_home-assistant._tcp.local"


def ha_from_mdns(instances: list) -> list[FoundDevice]:
    """Home Assistant on the home network. `detail` is the address the resident then confirms.

    Built from the address and port. Of the URL it announces, which can point anywhere, only
    the scheme counts."""
    found = {}
    for inst in instances:
        ip, port = getattr(inst, "ipv4", ""), getattr(inst, "port", 0) or 8123
        try:
            private = _is_private_v4(ipaddress.IPv4Address(ip))
        except ValueError:
            continue
        if private:
            txt = getattr(inst, "txt", {}) or {}
            own = str(txt.get("internal_url") or txt.get("base_url") or "")
            scheme = "https" if own.lower().startswith("https://") else "http"
            found[ip] = FoundDevice("ha", ip, "Home Assistant", "", f"{scheme}://{ip}:{port}")
    return list(found.values())


# (ip, port) -> JSON body or None. Injected in tests.
Probe = Callable[[str, int], Awaitable[object | None]]
PortCheck = Callable[[str, int], Awaitable[bool]]
# service type -> instances (ems.mdns.ServiceInstance). Blocking; run in a thread. None = no mDNS.
Browse = Callable[[str], list]


async def _port_open(ip: str, port: int) -> bool:
    try:
        _r, w = await asyncio.wait_for(asyncio.open_connection(ip, port), CONNECT_TIMEOUT_S)
    except (TimeoutError, OSError):
        return False
    w.close()
    try:
        await w.wait_closed()
    except OSError:
        pass
    return True


async def _http_probe(ip: str, port: int) -> object | None:
    import httpx

    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_S, trust_env=False) as client:
            if port == HOMEWIZARD_PORT:
                r = await client.get(f"http://{ip}/api")
            else:
                cfg = json.dumps({"t": [_K_CAPACITY, _K_ROLE]}).replace(" ", "")
                r = await client.post(
                    f"http://{ip}:{port}/rpc/Indevolt.GetData", params={"config": cfg}
                )
            if r.status_code != 200:
                return None
            return r.json()
    except Exception:
        return None


async def _charger(ip: str) -> FoundDevice | None:
    """Optional house wizard only. No credentials in discovery."""
    import httpx

    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_S, trust_env=False) as client:
            response = await client.get(f"http://{ip}/api/wlac/v1/health")
            response.raise_for_status()
            body = response.json()
            if body.get("ApiVersion") == "1.0" and body.get("AccessMode") in (
                "ReadOnly", "ReadWrite"
            ):
                return FoundDevice("charger", ip, "Peblar", "REST API")
    except (httpx.HTTPError, ValueError, AttributeError, RecursionError):
        pass
    return None


async def discover(
    subnets: list[str],
    *,
    port_open: PortCheck = _port_open,
    probe: Probe = _http_probe,
    house: bool = False,
    concurrency: int = CONCURRENCY,
    browse: Browse | None = None,
    plugs: bool = False,
) -> dict:
    """Sweep ``subnets`` (plus, when ``browse`` is given, ask mDNS for HomeWizard meters) and
    return ``{"devices": [...], "subnets": [...], "duration_ms": n}``. A meter the sweep could
    read always wins over its mDNS entry."""
    started = time.monotonic()
    sem = asyncio.Semaphore(concurrency)
    hosts: list[str] = []
    for net in subnets:
        network = ipaddress.IPv4Network(net, strict=False)
        if not _is_private_v4(network.network_address):
            continue
        hosts.extend(str(h) for h in network.hosts())

    async def check(ip: str, port: int) -> FoundDevice | None:
        async with sem:
            if not await port_open(ip, port):
                return None
            body = await probe(ip, port)
            if house and port == HOMEWIZARD_PORT and not classify_homewizard(ip, body):
                return await _charger(ip)
        if port == HOMEWIZARD_PORT:
            return classify_homewizard(ip, body)
        return classify_indevolt(ip, body)

    async def mdns() -> list[FoundDevice]:
        if browse is None:
            return []
        try:
            v1, v2 = await asyncio.gather(
                asyncio.to_thread(browse, HW_MDNS_V1), asyncio.to_thread(browse, HW_MDNS_V2))
        except Exception as exc:
            _log.info("mDNS lookup failed (sweep results only): %s", exc)
            return []
        meters = homewizard_from_mdns(v1, v2)
        if not plugs:
            return meters
        try:
            shelly = await asyncio.to_thread(browse, SHELLY_MDNS)
        except Exception as exc:
            _log.info("mDNS lookup for Shelly failed: %s", exc)
            shelly = []
        try:
            hubs = ha_from_mdns(await asyncio.to_thread(browse, HA_MDNS))
        except Exception as exc:
            _log.info("mDNS lookup for Home Assistant failed: %s", exc)
            hubs = []
        return meters + plugs_from_mdns([*v1, *v2], shelly) + hubs

    tasks = [check(ip, port) for ip in hosts for port in (HOMEWIZARD_PORT, INDEVOLT_PORT)]
    results, mdns_devices = await asyncio.gather(
        asyncio.gather(*tasks, return_exceptions=True), mdns())
    devices = [r for r in results if isinstance(r, FoundDevice)]
    seen = {d.ip for d in devices}
    devices.extend(d for d in mdns_devices if d.ip not in seen)
    order = {"battery": 0, "p1": 1, "kwh": 2, "charger": 3, "plug": 4, "ha": 5}
    devices.sort(key=lambda d: (order.get(d.kind, 9), ipaddress.IPv4Address(d.ip)))
    return {
        "devices": [d.to_dict() for d in devices],
        "subnets": list(subnets),
        "duration_ms": int((time.monotonic() - started) * 1000),
    }
