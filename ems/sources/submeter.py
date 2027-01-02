"""One independent HomeWizard kWh measurement, never a new grid or EV input."""

import hashlib
import ipaddress
import json
import math
from urllib.parse import urlsplit

import httpx

from ems.discovery import classify_homewizard
from ems.url_safety import is_rfc1918_v4, normalize_private_ipv4, prepare_outbound_request


def _read(client, address, path):
    with client.stream("GET", "http://" + address + path) as response:
        response.raise_for_status()
        data = bytearray()
        for chunk in response.iter_bytes():
            if len(data) + len(chunk) > 65536:
                raise ValueError
            data.extend(chunk)
        value = json.loads(data)
        if not isinstance(value, dict):
            raise ValueError
        return value


def _identity(meta):
    serial = meta.get("serial")
    if not isinstance(serial, str) or not serial.strip():
        raise ValueError
    return "device:homewizard:" + hashlib.sha256(serial.strip().lower().encode()).hexdigest()


def configured_key(address):
    # A configured role may use a hostname or another IP for the same meter.
    url, _ = prepare_outbound_request(f"http://{address}/api", allow_private=True)
    ip = normalize_private_ipv4(urlsplit(url).hostname or "")
    with httpx.Client(timeout=2, trust_env=False, follow_redirects=False) as client:
        return _identity(_read(client, ip, "/api"))


def read(address, *, transport=None, kind="kwh"):
    """Identity, model and the whole answer of one meter."""
    if (
        type(address) is not str
        or str(ipaddress.IPv4Address(address)) != address
        or not is_rfc1918_v4(ipaddress.IPv4Address(address))
    ):
        raise ValueError
    with httpx.Client(timeout=2, transport=transport, trust_env=False, follow_redirects=False) as c:
        meta = _read(c, address, "/api")
        device = classify_homewizard(address, meta)
        if not device or device.kind != kind:
            raise ValueError
        key = _identity(meta)
        payload = _read(c, address, "/api/v1/data")
        watts = payload.get("active_power_w")
        if type(watts) not in (int, float) or abs(watts) > 1000000 or not math.isfinite(watts):
            raise ValueError
        return key, device.model[:36], payload


def inspect(address, *, transport=None, kind="kwh"):
    key, model, payload = read(address, transport=transport, kind=kind)
    return key, model, round(payload["active_power_w"])
