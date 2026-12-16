"""Minimal, dependency-free mDNS (DNS-SD) browser for the setup wizard.

One question, one short listen: we send a single PTR query for a service type (for example
``_hwenergy._tcp.local``) to the mDNS group 224.0.0.251:5353 from an ephemeral port. Per RFC 6762
§6.7 ("legacy unicast") responders answer straight back to that port, so we never bind 5353, never
join the multicast group and never announce anything. The answers carry the device's address
and its TXT record (HomeWizard puts ``product_type``, ``serial`` and, for API v1,
``api_enabled`` there).

Read-only and only on demand: nothing here runs unless an admin presses "Find devices" in setup.
The parser is pure (bytes in, records out) so tests feed it canned packets; no test touches the
network.
"""
from __future__ import annotations

import ipaddress
import logging
import secrets
import socket
import struct
import time
from dataclasses import dataclass, field

from ems.url_safety import is_rfc1918_v4

_log = logging.getLogger("ems.mdns")

MDNS_GROUP = "224.0.0.251"
MDNS_PORT = 5353
LISTEN_SECONDS = 1.5

_TYPE_A = 1
_TYPE_PTR = 12
_TYPE_TXT = 16
_TYPE_SRV = 33
_CLASS_IN = 1
_QU_BIT = 0x8000  # "unicast response requested" (RFC 6762 §5.4)


@dataclass
class ServiceInstance:
    """One DNS-SD service instance as found on the LAN."""

    name: str  # instance name, e.g. "p1meter-ABC123._hwenergy._tcp.local"
    service: str  # e.g. "_hwenergy._tcp.local"
    host: str = ""
    port: int = 0
    ipv4: str = ""
    txt: dict[str, str] = field(default_factory=dict)


# --- packet building / parsing (pure) ----------------------------------------------------------


def _encode_name(name: str) -> bytes:
    out = b""
    for label in name.rstrip(".").split("."):
        raw = label.encode("utf-8")
        if not 0 < len(raw) < 64:
            raise ValueError(f"bad DNS label in {name!r}")
        out += bytes([len(raw)]) + raw
    return out + b"\x00"


def build_query(service: str, *, query_id: int = 0) -> bytes:
    """A one-question PTR query for ``service`` with the QU bit set."""
    header = struct.pack("!HHHHHH", query_id, 0, 1, 0, 0, 0)
    return header + _encode_name(service) + struct.pack("!HH", _TYPE_PTR, _CLASS_IN | _QU_BIT)


def _read_name(buf: bytes, offset: int, depth: int = 0) -> tuple[str, int]:
    """Decode a (possibly compressed) DNS name; returns (name, offset after it)."""
    if depth > 10:
        raise ValueError("DNS name pointer loop")
    labels: list[str] = []
    while True:
        if offset >= len(buf):
            raise ValueError("truncated DNS name")
        length = buf[offset]
        if length == 0:
            return ".".join(labels), offset + 1
        if length & 0xC0 == 0xC0:
            if offset + 1 >= len(buf):
                raise ValueError("truncated DNS pointer")
            pointer = ((length & 0x3F) << 8) | buf[offset + 1]
            if pointer >= offset:
                raise ValueError("forward DNS pointer")
            rest, _ = _read_name(buf, pointer, depth + 1)
            if rest:
                labels.append(rest)
            return ".".join(labels), offset + 2
        start = offset + 1
        end = start + length
        if end > len(buf):
            raise ValueError("truncated DNS label")
        labels.append(buf[start:end].decode("utf-8", errors="replace"))
        offset = end


def _parse_txt(rdata: bytes) -> dict[str, str]:
    out: dict[str, str] = {}
    i = 0
    while i < len(rdata):
        n = rdata[i]
        item = rdata[i + 1:i + 1 + n].decode("utf-8", errors="replace")
        i += 1 + n
        if not item:
            continue
        key, _, value = item.partition("=")
        out[key.lower()] = value
    return out


def parse_response(buf: bytes) -> list[tuple[str, int, object]]:
    """All resource records (answers + authority + additional) as (name, type, value).

    PTR → target name, SRV → (port, target host), TXT → dict, A → dotted IPv4. Other types are
    skipped. Raises ValueError on a malformed packet."""
    if len(buf) < 12:
        raise ValueError("short DNS packet")
    _qid, flags, qd, an, ns, ar = struct.unpack("!HHHHHH", buf[:12])
    if not flags & 0x8000:
        return []  # a query, not a response
    offset = 12
    for _ in range(qd):
        _, offset = _read_name(buf, offset)
        offset += 4
    records: list[tuple[str, int, object]] = []
    for _ in range(an + ns + ar):
        name, offset = _read_name(buf, offset)
        if offset + 10 > len(buf):
            raise ValueError("truncated DNS record")
        rtype, _rclass, _ttl, rdlen = struct.unpack("!HHIH", buf[offset:offset + 10])
        offset += 10
        rdata_start = offset
        offset += rdlen
        if offset > len(buf):
            raise ValueError("truncated DNS rdata")
        rdata = buf[rdata_start:offset]
        if rtype == _TYPE_PTR:
            target, _ = _read_name(buf, rdata_start)
            records.append((name, rtype, target))
        elif rtype == _TYPE_SRV and rdlen >= 7:
            _prio, _weight, port = struct.unpack("!HHH", rdata[:6])
            target, _ = _read_name(buf, rdata_start + 6)
            records.append((name, rtype, (port, target)))
        elif rtype == _TYPE_TXT:
            records.append((name, rtype, _parse_txt(rdata)))
        elif rtype == _TYPE_A and rdlen == 4:
            records.append((name, rtype, socket.inet_ntoa(rdata)))
    return records


def _norm(name: str) -> str:
    return name.rstrip(".").lower()


def collect_instances(service: str, packets: list[bytes]) -> list[ServiceInstance]:
    """Join PTR/SRV/TXT/A records from all ``packets`` into service instances of ``service``.
    Only instances that resolved to an RFC1918 IPv4 address are returned."""
    svc = _norm(service)
    ptr: set[str] = set()
    srv: dict[str, tuple[int, str]] = {}
    txt: dict[str, dict[str, str]] = {}
    addr: dict[str, str] = {}
    display: dict[str, str] = {}
    for pkt in packets:
        try:
            records = parse_response(pkt)
        except (ValueError, struct.error, IndexError) as exc:
            _log.debug("mDNS: ignoring malformed packet (%s)", exc)
            continue
        for name, rtype, value in records:
            key = _norm(name)
            if rtype == _TYPE_PTR and key == svc and isinstance(value, str):
                ptr.add(_norm(value))
                display[_norm(value)] = value.rstrip(".")
            elif rtype == _TYPE_SRV and isinstance(value, tuple):
                srv[key] = (int(value[0]), _norm(str(value[1])))
            elif rtype == _TYPE_TXT and isinstance(value, dict):
                txt[key] = value
            elif rtype == _TYPE_A and isinstance(value, str):
                addr.setdefault(key, value)
    out: list[ServiceInstance] = []
    for inst in sorted(ptr):
        port, host = srv.get(inst, (0, ""))
        ip = addr.get(host, "")
        try:
            # RFC1918 only, the same rule as the /24 sweep and the setup save: `is_private`
            # would also let loopback, link-local and 0.0.0.0/8 through.
            ok = bool(ip) and is_rfc1918_v4(ipaddress.IPv4Address(ip))
        except ValueError:
            ok = False
        if not ok:
            continue
        out.append(ServiceInstance(name=display.get(inst, inst), service=service, host=host,
                                   port=port, ipv4=ip, txt=txt.get(inst, {})))
    return out


# --- network (only called from the admin-triggered setup search) --------------------------------


def browse(service: str, *, listen_seconds: float = LISTEN_SECONDS) -> list[ServiceInstance]:
    """Send ONE legacy-unicast PTR query for ``service`` and collect answers for
    ``listen_seconds``. Blocking; call it from a thread. Never raises on network errors."""
    packets: list[bytes] = []
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    except OSError as exc:
        _log.info("mDNS: no UDP socket (%s)", exc)
        return []
    try:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        sock.bind(("0.0.0.0", 0))
        sock.sendto(build_query(service, query_id=secrets.randbits(16)),
                    (MDNS_GROUP, MDNS_PORT))
        deadline = time.monotonic() + listen_seconds
        while (remaining := deadline - time.monotonic()) > 0:
            sock.settimeout(remaining)
            try:
                data, _src = sock.recvfrom(9000)
            except TimeoutError:
                break
            packets.append(data)
    except OSError as exc:
        _log.info("mDNS browse for %s failed: %s", service, exc)
    finally:
        sock.close()
    return collect_instances(service, packets)
