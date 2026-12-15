"""Find supported devices on the home network for the setup wizard (#94 onboarding).

Read-only and best-effort. Sweeps the private /24 this host lives on (plus the /24 of any device IP
the user already entered) and asks each address that answers on a known port what it is:

* **HomeWizard** — ``GET http://<ip>/api`` (local API v1, port 80) returns ``product_type`` such as
  ``HWE-P1`` (grid meter) or ``HWE-KWH1`` / ``SDM230-wifi`` (kWh meter, used for solar or the car).
* **Indevolt** — ``POST http://<ip>:8080/rpc/Indevolt.GetData`` with the rated-capacity key (142),
  the same OpenData read ``ems/sources/indevolt.py`` uses. It never writes to the battery.

Only RFC1918 IPv4 addresses are ever probed, and only addresses this module derived itself — no
user-supplied host reaches the network from here. mDNS (``_hwenergy._tcp``) would find HomeWizard
devices without a sweep, but needs an extra dependency; the sweep covers both brands without one.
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
    kind: str  # "battery" | "p1" | "kwh"
    ip: str
    brand: str  # "Indevolt" | "HomeWizard"
    model: str
    detail: str = ""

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
    role = _ROLE_LABEL.get(body.get(str(_K_ROLE)))  # type: ignore[arg-type]
    detail_parts = []
    if isinstance(cap, (int, float)) and cap > 0:
        detail_parts.append(f"{cap:g} kWh")
    if role in ("master", "slave"):
        detail_parts.append(role)
    return FoundDevice("battery", ip, "Indevolt", "SolidFlex / PowerFlex", " · ".join(detail_parts))


# (ip, port) -> JSON body or None. Injected in tests.
Probe = Callable[[str, int], Awaitable[object | None]]
PortCheck = Callable[[str, int], Awaitable[bool]]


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


async def discover(
    subnets: list[str],
    *,
    port_open: PortCheck = _port_open,
    probe: Probe = _http_probe,
    concurrency: int = CONCURRENCY,
) -> dict:
    """Sweep ``subnets`` and return ``{"devices": [...], "subnets": [...], "duration_ms": n}``."""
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
        if port == HOMEWIZARD_PORT:
            return classify_homewizard(ip, body)
        return classify_indevolt(ip, body)

    tasks = [check(ip, port) for ip in hosts for port in (HOMEWIZARD_PORT, INDEVOLT_PORT)]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    devices = [r for r in results if isinstance(r, FoundDevice)]
    order = {"battery": 0, "p1": 1, "kwh": 2}
    devices.sort(key=lambda d: (order.get(d.kind, 9), ipaddress.IPv4Address(d.ip)))
    return {
        "devices": [d.to_dict() for d in devices],
        "subnets": list(subnets),
        "duration_ms": int((time.monotonic() - started) * 1000),
    }
