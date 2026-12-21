"""Read-only Peblar WLAC v1 REST reader (phase 26). Four GETs, no writes, no retries.

Deliberately not ``ems.http_client.request``: its ``lan_read`` profile retries via tenacity
and the shared client trusts proxy environment variables. This reader owns one private
client with ``trust_env=False`` (no proxies/netrc), no redirects, one connection and a short
timeout. The adapter reports failures as states without exposing credentials.
"""

import ipaddress
import json
import threading

import httpx

from ems.sources.charger import Reading, State
from ems.sources.peblar import decode
from ems.url_safety import is_rfc1918_v4

_ENDPOINTS = ("health", "system", "evinterface", "meter")
_TIMEOUT = httpx.Timeout(2.0, connect=1.5)


def _private_ipv4(ip: object) -> str:
    try:
        if type(ip) is not str:
            raise ValueError
        addr = ipaddress.IPv4Address(ip)  # strict dotted quad: no ports, paths, names
        if str(addr) != ip or not is_rfc1918_v4(addr):
            raise ValueError
    except ValueError:
        raise ValueError("Peblar address must be a private IPv4 literal") from None
    return ip


def _token(token: object) -> str:
    if type(token) is not str or len(token) != 64 or not all("!" <= c <= "~" for c in token):
        raise ValueError("Peblar token must be 64 visible ASCII characters")
    return token


class PeblarRestReader:
    """``ChargerReader`` over the local REST API. Requires ApiVersion 1.0 and ReadOnly access."""

    def __init__(self, ip: str, token: str, *, transport: httpx.BaseTransport | None = None):
        self._base = f"http://{_private_ipv4(ip)}/api/wlac/v1/"
        self._headers = {"Authorization": _token(token), "Accept": "application/json"}
        self._lock = threading.Lock()
        self.needs_read_only = False
        self._client = httpx.Client(
            transport=transport or httpx.HTTPTransport(retries=0),
            timeout=_TIMEOUT,
            follow_redirects=False,
            trust_env=False,
            limits=httpx.Limits(max_connections=1, max_keepalive_connections=1),
        )

    def __repr__(self) -> str:
        return "PeblarRestReader()"

    def close(self) -> None:
        self._client.close()

    def _get(self, endpoint: str) -> dict:
        # WLAC health is public. Do not send the credential before checking access mode.
        headers = {} if endpoint == "health" else self._headers
        with self._client.stream("GET", self._base + endpoint, headers=headers) as response:
            if response.status_code != 200:
                raise ValueError
            data = bytearray()
            for chunk in response.iter_bytes():
                if len(data) + len(chunk) > 65536:
                    raise ValueError
                data.extend(chunk)
        body = json.loads(data)
        if not isinstance(body, dict):
            raise ValueError
        return body

    def read(self) -> Reading:
        with self._lock:
            try:
                self.needs_read_only = False
                health = self._get(_ENDPOINTS[0])
                self.needs_read_only = health.get("AccessMode") == "ReadWrite"
                if health.get("ApiVersion") != "1.0" or health.get("AccessMode") != "ReadOnly":
                    return Reading(State.UNKNOWN)
                parts = [self._get(endpoint) for endpoint in _ENDPOINTS[1:]]
            except httpx.TransportError:
                return Reading(State.OFFLINE)
            except (httpx.HTTPError, ValueError, RecursionError):
                return Reading(State.UNKNOWN)
        return decode(health, *parts)
