"""The tunnel between Minis and the relay (ADR ``docs/adr/2026-12-10-own-tunnel.md``).

Three pieces, in one process, sharing the state below:

- **SNI listener** (loopback, behind nginx): reads nginx's PROXY header and the client's TLS
  ClientHello (never decrypts), finds the Mini by exact name, parks the client and asks that
  Mini for a data connection.
- **Control WebSocket** ``/v1/tunnel``: one per Mini, signed (Ed25519). Carries ``open`` requests.
- **Data WebSocket** ``/v1/tunnel/data``: one per client connection, authorised by a single-use
  ticket from ``open``. Its bytes are spliced to the parked client.

Authentication happens in ``process_request``, before the upgrade, so a refusal is a plain HTTP
response with a definite status (401 / 403 revoked / 429 / 503).
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import json
import logging
import re
import secrets
import socket
import struct
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from websockets.asyncio.server import ServerConnection
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response

from .ratelimit import ip_key

if TYPE_CHECKING:
    from .service import RelayService

log = logging.getLogger(__name__)

CONTROL_PATH = "/v1/tunnel"
DATA_PATH = "/v1/tunnel/data"
HEALTH_PATH = "/health"  # loopback only (Caddy routes just the two tunnel paths here)
MAX_FRAME = 64 * 1024
MAX_HELLO = 16 * 1024
MAX_PROXY_LINE = 107  # PROXY protocol v1, CRLF included
HELLO_TIMEOUT_S = 5.0
EOF = '{"t":"eof"}'
CLOSE_NORMAL = 1000
CLOSE_ABORT = 4000
CLOSE_REVOKED = 4403
CLOSE_REPLACED = 4409


@dataclass(frozen=True)
class Limits:
    streams_per_mini: int = 32
    streams_per_ip_per_mini: int = 8
    parked_per_mini: int = 8
    wait_for_mini_s: float = 10.0
    idle_s: float = 600.0
    linger_s: float = 30.0
    rate_bps: float = 1_000_000
    burst_bytes: float = 4_000_000


# --------------------------------------------------------------------------- parsing


class ParseError(ValueError):
    """Malformed or ambiguous input; the connection is dropped."""


NEED_MORE = object()


def parse_proxy_v1(line: bytes) -> str:
    """The client address from a PROXY protocol v1 line (``PROXY TCP4 src dst sport dport``)."""
    if len(line) > MAX_PROXY_LINE or not line.endswith(b"\r\n"):
        raise ParseError("proxy line")
    parts = line[:-2].split(b" ")
    if parts == [b"PROXY", b"UNKNOWN"] or parts[:2] == [b"PROXY", b"UNKNOWN"]:
        return "?"
    if len(parts) != 6 or parts[0] != b"PROXY" or parts[1] not in (b"TCP4", b"TCP6"):
        raise ParseError("proxy line")
    try:
        ip = ipaddress.ip_address(parts[2].decode("ascii"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ParseError("proxy address") from exc
    if (ip.version == 4) != (parts[1] == b"TCP4"):
        raise ParseError("proxy family")
    return str(ip)


def client_hello_sni(buf: bytes) -> str | None | object:
    """The SNI of a complete ClientHello at the start of ``buf``.

    Returns ``NEED_MORE`` while the hello is incomplete, ``None`` when it has no SNI, and raises
    ``ParseError`` on anything malformed, ambiguous or over ``MAX_HELLO``. The hello may span
    several TLS records.
    """
    hs = bytearray()
    pos = 0
    while True:
        if len(buf) - pos < 5:
            return NEED_MORE
        ctype, major, minor = buf[pos], buf[pos + 1], buf[pos + 2]
        length = int.from_bytes(buf[pos + 3:pos + 5], "big")
        if ctype != 22 or major != 3 or minor not in (1, 2, 3) or not 0 < length <= 16384:
            raise ParseError("record")
        if len(buf) - pos - 5 < length:
            if len(hs) + length > MAX_HELLO:
                raise ParseError("hello too large")
            return NEED_MORE
        hs += buf[pos + 5:pos + 5 + length]
        pos += 5 + length
        if len(hs) > MAX_HELLO + 4:
            raise ParseError("hello too large")
        if len(hs) >= 4:
            if hs[0] != 1:
                raise ParseError("not a ClientHello")
            size = int.from_bytes(hs[1:4], "big")
            if size > MAX_HELLO:
                raise ParseError("hello too large")
            if len(hs) >= 4 + size:
                if len(hs) != 4 + size:
                    raise ParseError("trailing handshake data")
                return _hello_sni(bytes(hs[4:]))


def _hello_sni(body: bytes) -> str | None:
    r = _Reader(body)
    r.take(2 + 32)  # legacy_version, random
    sid = r.take(r.u8())
    if len(sid) > 32:
        raise ParseError("session id")
    suites = r.take(r.u16())
    if not suites or len(suites) % 2:
        raise ParseError("cipher suites")
    if not r.take(r.u8()):
        raise ParseError("compression")
    if r.left() == 0:
        return None
    ext = _Reader(r.take(r.u16()))
    if r.left():
        raise ParseError("trailing hello data")
    name: str | None = None
    seen: set[int] = set()
    while ext.left():
        etype, data = ext.u16(), ext.take(ext.u16())
        if etype in seen:
            raise ParseError("duplicate extension")
        seen.add(etype)
        if etype != 0:
            continue
        sn = _Reader(data)
        entries = _Reader(sn.take(sn.u16()))
        if sn.left():
            raise ParseError("server_name length")
        names = []
        while entries.left():
            ntype, value = entries.u8(), entries.take(entries.u16())
            names.append((ntype, value))
        if len(names) != 1 or names[0][0] != 0:
            raise ParseError("server_name entries")
        raw = names[0][1]
        if not 0 < len(raw) <= 253 or not re.fullmatch(rb"[A-Za-z0-9.-]+", raw):
            raise ParseError("server_name value")
        name = raw.decode("ascii").lower()
    return name


class _Reader:
    def __init__(self, data: bytes):
        self.data, self.pos = data, 0

    def left(self) -> int:
        return len(self.data) - self.pos

    def take(self, n: int) -> bytes:
        if n > self.left():
            raise ParseError("truncated")
        out = self.data[self.pos:self.pos + n]
        self.pos += n
        return out

    def u8(self) -> int:
        return self.take(1)[0]

    def u16(self) -> int:
        return int.from_bytes(self.take(2), "big")


async def read_client_hello(reader: asyncio.StreamReader) -> tuple[str | None, bytes]:
    buf = b""
    while True:
        sni = client_hello_sni(buf)
        if sni is not NEED_MORE:
            return sni, buf  # type: ignore[return-value]
        chunk = await reader.read(4096)
        if not chunk:
            raise ParseError("closed before hello")
        buf += chunk
        if len(buf) > 2 * MAX_HELLO:  # tiny records: 5 header bytes each
            raise ParseError("hello too large")


# --------------------------------------------------------------------------- splice


class Bucket:
    """Token bucket shared by all streams of one Mini; ``take`` delays, it never buffers."""

    def __init__(self, rate: float, burst: float, clock=time.monotonic):
        self.rate, self.burst, self.clock = rate, burst, clock
        self.tokens, self.at = burst, clock()

    async def take(self, n: int) -> None:
        n = min(n, int(self.burst))  # a frame larger than the burst would otherwise wait forever
        while True:
            now = self.clock()
            self.tokens = min(self.burst, self.tokens + (now - self.at) * self.rate)
            self.at = now
            if self.tokens >= n:
                self.tokens -= n
                return
            await asyncio.sleep(max((n - self.tokens) / self.rate, 0.001))


def reset(writer: asyncio.StreamWriter) -> None:
    """Close with a TCP reset (RST), not a FIN: ``transport.abort()`` alone sends a FIN, which
    the other side would read as a clean end."""
    sock = writer.get_extra_info("socket")
    if sock is not None:
        with contextlib.suppress(OSError):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    writer.transport.abort()


async def splice(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, ws, *,
                 take=None, idle_s: float = 600.0, linger_s: float = 30.0) -> int:
    """Copy bytes between a TCP stream and a WebSocket until both ends are done.

    Binary frames carry bytes; the text frame ``{"t":"eof"}`` carries a half-close. Returns the
    WebSocket close code to use: 1000 when both sides ended cleanly (or after ``linger_s`` past
    the first EOF, or ``idle_s`` without traffic), 4000 on a reset or error. Closes or aborts
    ``writer`` itself.
    """
    loop = asyncio.get_running_loop()
    last = [loop.time()]
    eofs = {"tcp": asyncio.Event(), "ws": asyncio.Event()}

    async def tcp_to_ws() -> None:
        while True:
            data = await reader.read(MAX_FRAME)
            if not data:
                await ws.send(EOF)
                eofs["tcp"].set()
                return
            if take is not None:
                await take(len(data))
            await ws.send(data)
            last[0] = loop.time()

    async def ws_to_tcp() -> None:
        async for msg in ws:
            if isinstance(msg, str):
                if msg != EOF:
                    raise ParseError("unexpected text frame")
                if writer.can_write_eof():
                    writer.write_eof()
                eofs["ws"].set()
                continue
            if eofs["ws"].is_set():
                raise ParseError("data after eof")
            if take is not None:
                await take(len(msg))
            writer.write(msg)
            await writer.drain()
            last[0] = loop.time()

    up = asyncio.create_task(tcp_to_ws())
    down = asyncio.create_task(ws_to_tcp())
    code = CLOSE_NORMAL
    try:
        first_eof: float | None = None
        while True:
            # Only wait on what still runs: a finished task would return at once (busy loop).
            running = {t for t in (up, down) if not t.done()}
            done, _ = await asyncio.wait(running, timeout=1.0,
                                         return_when=asyncio.FIRST_COMPLETED)
            if down.done():
                # The peer closed the WebSocket (or broke the protocol).
                exc = down.exception()
                peer_code = getattr(ws, "close_code", None)
                if exc is not None or peer_code not in (None, CLOSE_NORMAL):
                    code = CLOSE_ABORT
                break
            if up.done() and up.exception() is not None:
                code = CLOSE_ABORT
                break
            if eofs["tcp"].is_set() and eofs["ws"].is_set():
                break
            now = loop.time()
            if (eofs["tcp"].is_set() or eofs["ws"].is_set()) and first_eof is None:
                first_eof = now
            # Linger counts from the first EOF or the last data after it, whichever is later:
            # a long answer after a half-close keeps flowing.
            if first_eof is not None and now - max(first_eof, last[0]) > linger_s:
                break
            if now - last[0] > idle_s:
                break
    except asyncio.CancelledError:
        code = CLOSE_ABORT  # revoked or shutting down: reset the TCP side, never a clean FIN
        raise
    finally:
        for t in (up, down):
            t.cancel()
        for t in (up, down):
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t
        if code == CLOSE_ABORT:
            reset(writer)
        else:
            writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()
    return code


# --------------------------------------------------------------------------- servers


def ws_server_options() -> dict[str, Any]:
    """Settings of the tunnel's WebSocket server, shared by ``serve`` and the tests.

    Pings every 30 s, closed after 60 s more without a pong. No compression (the bytes are TLS).
    Small frames and queues keep memory per stream bounded.
    """
    return {"compression": None, "max_size": MAX_FRAME, "max_queue": 4, "ping_interval": 30,
            "ping_timeout": 60, "server_header": None, "open_timeout": 10, "close_timeout": 5}


SNI_READ_LIMIT = MAX_HELLO  # StreamReader limit of the SNI listener


# --------------------------------------------------------------------------- hub


@dataclass
class Control:
    mini_id: str
    ws: ServerConnection
    session: str = field(default_factory=lambda: secrets.token_hex(8))


@dataclass
class Parked:
    mini_id: str
    session: str
    expires: float
    future: asyncio.Future
    done: asyncio.Event = field(default_factory=asyncio.Event)
    code: int = CLOSE_ABORT


class TunnelDenied(Exception):
    def __init__(self, status: int, error: str, **extra: Any):
        super().__init__(error)
        self.status, self.error, self.extra = status, error, extra

    def body(self) -> str:
        return json.dumps({"error": self.error, **self.extra})


def forwarded_ip(peer: str, xff: str | None) -> str:
    """The caller's IP: from Caddy on loopback via the last X-Forwarded-For hop, else the peer."""
    try:
        loopback = ipaddress.ip_address(peer).is_loopback
    except ValueError:
        loopback = False
    if loopback and xff:
        last = xff.split(",")[-1].strip()
        try:
            return str(ipaddress.ip_address(last))
        except ValueError:
            pass
    return peer or "?"


class TunnelHub:
    def __init__(self, service: RelayService, limits: Limits | None = None,
                 clock=time.monotonic):
        self.service = service
        self.limits = limits or Limits()
        self.clock = clock
        self.controls: dict[str, Control] = {}
        self.tickets: dict[str, Parked] = {}
        self.tasks: dict[str, set[asyncio.Task]] = {}
        self.per_ip: Counter[tuple[str, str]] = Counter()
        self.buckets: dict[str, Bucket] = {}
        self._background: set[asyncio.Task] = set()
        zone = re.escape(service.cfg.mini_zone)
        self._name_re = re.compile(rf"([a-z2-9]{{12}})\.{zone}")

    # state -------------------------------------------------------------------------------

    def connected(self) -> list[str]:
        return list(self.controls)

    def known(self) -> set[str]:
        """Minis with a control connection or with open streams (which outlive control)."""
        return set(self.controls) | {m for m, tasks in self.tasks.items() if tasks}

    def _later(self, coro) -> None:
        task = asyncio.ensure_future(coro)
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    def mini_for(self, sni: str | None) -> str | None:
        m = self._name_re.fullmatch(sni or "")
        return m.group(1) if m else None

    def _parked(self, mini_id: str) -> int:
        return sum(1 for p in self.tickets.values() if p.mini_id == mini_id)

    def _purge(self, session: str) -> None:
        for t, p in list(self.tickets.items()):
            if p.session == session:
                del self.tickets[t]
                if not p.future.done():
                    p.future.cancel()

    def drop(self, mini_id: str) -> None:
        """Revocation: close the control connection, tickets, parked clients and streams."""
        c = self.controls.pop(mini_id, None)
        if c is not None:
            self._purge(c.session)
            self._later(c.ws.close(CLOSE_REVOKED, "revoked"))
        for t, p in list(self.tickets.items()):
            if p.mini_id == mini_id:
                del self.tickets[t]
                p.future.cancel()
        for task in list(self.tasks.get(mini_id, ())):
            task.cancel()
        log.info("tunnel dropped", extra={"mini_id": mini_id})

    # WebSocket side ----------------------------------------------------------------------

    async def process_request(self, conn: ServerConnection, request: Request) -> Response | None:
        path = request.path.split("?", 1)[0]
        peer = conn.remote_address[0] if conn.remote_address else ""
        ip = forwarded_ip(peer, request.headers.get("X-Forwarded-For"))
        auth = request.headers.get("Authorization", "")
        try:
            if path == HEALTH_PATH:
                return conn.respond(200, "ok\n")
            if path == CONTROL_PATH:
                conn.ems_mini = await self.service.authenticate_tunnel(auth, ip)  # type: ignore[attr-defined]
            elif path == DATA_PATH:
                conn.ems_parked = self._claim(auth)  # type: ignore[attr-defined]
            else:
                raise TunnelDenied(404, "not_found")
        except TunnelDenied as d:
            return conn.respond(d.status, d.body() + "\n")
        return None

    def _claim(self, auth: str) -> Parked:
        scheme, _, ticket = auth.partition(" ")
        p = self.tickets.pop(ticket.strip(), None) if scheme == "EMS-Ticket" else None
        if p is None or p.expires < self.clock() or p.future.done() \
                or self.controls.get(p.mini_id) is None \
                or self.controls[p.mini_id].session != p.session:
            raise TunnelDenied(401, "bad_ticket")
        return p

    async def ws_handler(self, ws: ServerConnection) -> None:
        if hasattr(ws, "ems_mini"):
            await self._control(ws, ws.ems_mini)
        elif hasattr(ws, "ems_parked"):
            await self._data(ws, ws.ems_parked)

    async def _control(self, ws: ServerConnection, mini_id: str) -> None:
        c = Control(mini_id, ws)
        old = self.controls.get(mini_id)
        self.controls[mini_id] = c
        if old is not None:
            self._purge(old.session)
            self._later(old.ws.close(CLOSE_REPLACED, "replaced"))
        if self.service.active_mini(mini_id) is None:  # revoked while upgrading
            del self.controls[mini_id]
            await ws.close(CLOSE_REVOKED, "revoked")
            return
        log.info("tunnel connected", extra={"mini_id": mini_id})
        try:
            async for _ in ws:
                await ws.close(1008, "no messages expected")
                break
        except ConnectionClosed:
            pass
        finally:
            if self.controls.get(mini_id) is c:
                del self.controls[mini_id]
            self._purge(c.session)
            log.info("tunnel disconnected", extra={"mini_id": mini_id})

    async def _data(self, ws: ServerConnection, p: Parked) -> None:
        if p.future.done():
            await ws.close(CLOSE_ABORT)
            return
        p.future.set_result(ws)
        await p.done.wait()
        await ws.close(p.code)

    # client side -------------------------------------------------------------------------

    async def handle_client(self, reader: asyncio.StreamReader,
                            writer: asyncio.StreamWriter) -> None:
        mini_id: str | None = None
        ip = "?"
        ticket: str | None = None
        p: Parked | None = None
        task = asyncio.current_task()
        counted = False
        try:
            async with asyncio.timeout(HELLO_TIMEOUT_S):
                ip = ip_key(parse_proxy_v1(await reader.readuntil(b"\n")))  # IPv6 per /64
                sni, hello = await read_client_hello(reader)
            mini_id = self.mini_for(sni)
            if mini_id is None or self.service.active_mini(mini_id) is None:
                return
            control = self.controls.get(mini_id)
            if control is None:
                return
            mine = self.tasks.setdefault(mini_id, set())
            if len(mine) >= self.limits.streams_per_mini \
                    or self.per_ip[(mini_id, ip)] >= self.limits.streams_per_ip_per_mini \
                    or self._parked(mini_id) >= self.limits.parked_per_mini:
                log.info("tunnel stream refused: limit", extra={"mini_id": mini_id})
                return
            mine.add(task)
            self.per_ip[(mini_id, ip)] += 1
            counted = True
            ticket = secrets.token_urlsafe(16)
            p = Parked(mini_id, control.session, self.clock() + self.limits.wait_for_mini_s,
                       asyncio.get_running_loop().create_future())
            self.tickets[ticket] = p
            await control.ws.send(json.dumps({"t": "open", "ticket": ticket}))
            async with asyncio.timeout(self.limits.wait_for_mini_s):
                ws = await p.future
            bucket = self.buckets.setdefault(
                mini_id, Bucket(self.limits.rate_bps, self.limits.burst_bytes))
            await bucket.take(len(hello))
            await ws.send(hello)
            p.code = await splice(reader, writer, ws, take=bucket.take,
                                  idle_s=self.limits.idle_s, linger_s=self.limits.linger_s)
        except (TimeoutError, ParseError, asyncio.IncompleteReadError,
                asyncio.LimitOverrunError, ConnectionError, ConnectionClosed,
                asyncio.CancelledError):
            pass
        finally:
            if ticket is not None:
                self.tickets.pop(ticket, None)
            if p is not None:
                if not p.future.done():
                    p.future.cancel()
                p.done.set()
            if counted and mini_id is not None:
                self.tasks.get(mini_id, set()).discard(task)
                self.per_ip[(mini_id, ip)] -= 1
                if self.per_ip[(mini_id, ip)] <= 0:
                    del self.per_ip[(mini_id, ip)]
            if not writer.is_closing():
                if p is None or p.code == CLOSE_ABORT:
                    reset(writer)
                else:
                    writer.close()
