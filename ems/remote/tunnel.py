"""The Mini's side of the relay tunnel (ADR ``docs/adr/2026-12-10-own-tunnel.md``).

The Mini keeps one signed control WebSocket to ``wss://<relay>/v1/tunnel``. For every client the
relay parks, it receives ``{"t":"open","ticket":…}`` and opens a data WebSocket to
``/v1/tunnel/data`` with that ticket, which it splices to Caddy on ``127.0.0.1``. The bytes are
TLS for Caddy: neither this module nor the relay can read them.

This module depends only on the standard library, ``websockets`` and ``cryptography``, so the
relay's tests run it against the real relay server.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import random
import secrets
import socket
import ssl
import struct
import time
from collections.abc import Callable

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus, WebSocketException

log = logging.getLogger(__name__)

CONTROL_PATH = "/v1/tunnel"
DATA_PATH = "/v1/tunnel/data"
PURPOSE = "tunnel"
MAX_FRAME = 64 * 1024
EOF = '{"t":"eof"}'
CLOSE_NORMAL = 1000
CLOSE_ABORT = 4000
CLOSE_REVOKED = 4403
CLOCK_SKEW_S = 240  # the relay accepts ±300 s; warn a little earlier

# States reported through ``on_state``.
CONNECTING, CONNECTED, ERROR, CLOCK_WRONG, REVOKED = (
    "connecting", "connected", "error", "clock_wrong", "revoked")


def b64url(data: bytes) -> str:
    import base64

    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def signing_message(purpose: str, mini_id: str, ts: int, nonce: str, digest: str = "-") -> bytes:
    return "\n".join(["ems-relay/v1", purpose, mini_id, str(ts), nonce, digest]).encode("utf-8")


def auth_header(key: Ed25519PrivateKey, mini_id: str, now: float) -> str:
    ts, nonce = int(now), secrets.token_urlsafe(16)
    sig = b64url(key.sign(signing_message(PURPOSE, mini_id, ts, nonce)))
    return f"EMS-Ed25519 mini_id={mini_id}, ts={ts}, nonce={nonce}, sig={sig}"


def reset(writer: asyncio.StreamWriter) -> None:
    """Close with a TCP reset (RST), not a FIN: ``transport.abort()`` alone sends a FIN, which
    the other side would read as a clean end."""
    sock = writer.get_extra_info("socket")
    if sock is not None:
        with contextlib.suppress(OSError):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    writer.transport.abort()


async def splice(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, ws, *,
                 idle_s: float = 600.0, linger_s: float = 30.0) -> int:
    """Copy bytes between a TCP stream and a WebSocket until both ends are done.

    Binary frames carry bytes; the text frame ``{"t":"eof"}`` carries a half-close. Returns the
    close code for the WebSocket: 1000 when both sides ended cleanly (or ``linger_s`` after the
    first EOF, or after ``idle_s`` without traffic), 4000 on a reset or error. Closes or aborts
    ``writer`` itself. The relay has the same function (``ems_relay.tunnel.splice``).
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
            await ws.send(data)
            last[0] = loop.time()

    async def ws_to_tcp() -> None:
        async for msg in ws:
            if isinstance(msg, str):
                if msg != EOF:
                    raise ValueError("unexpected text frame")
                if writer.can_write_eof():
                    writer.write_eof()
                eofs["ws"].set()
                continue
            if eofs["ws"].is_set():
                raise ValueError("data after eof")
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


class TunnelClient:
    """Keeps the tunnel up until cancelled.

    ``url`` is the relay's base URL (``wss://relay.<domain>``; ``ws://`` only in tests).
    ``on_state(state, detail)`` reports ``connecting``, ``connected``, ``error``,
    ``clock_wrong`` and ``revoked``.
    """

    def __init__(self, *, url: str, mini_id: str, key: Ed25519PrivateKey,
                 target: tuple[str, int], ssl_context: ssl.SSLContext | None,
                 on_state: Callable[[str, str], None] | None = None,
                 clock: Callable[[], float] = time.time,
                 min_backoff_s: float = 2.0, max_backoff_s: float = 300.0,
                 stable_s: float = 60.0, revoked_recheck_s: float = 6 * 3600,
                 max_streams: int = 32, idle_s: float = 600.0, linger_s: float = 30.0,
                 dial: tuple[str, int] | None = None):
        self.url = url.rstrip("/")
        self.mini_id, self.key, self.target = mini_id, key, target
        self.ssl_context = ssl_context
        self.on_state = on_state or (lambda state, detail: None)
        self.clock = clock
        self.min_backoff_s, self.max_backoff_s = min_backoff_s, max_backoff_s
        self.stable_s, self.revoked_recheck_s = stable_s, revoked_recheck_s
        self.max_streams, self.idle_s, self.linger_s = max_streams, idle_s, linger_s
        self.dial = dial  # tests only: connect here instead of the URL's host (SNI unchanged)
        self.streams: set[asyncio.Task] = set()
        self.state = ""

    def _set(self, state: str, detail: str = "") -> None:
        self.state = state
        self.on_state(state, detail)

    def _connect(self, path: str, authorization: str):
        # proxy=None: never through a system proxy; TLS interception would break the pin anyway.
        return connect(
            self.url + path, ssl=self.ssl_context if self.url.startswith("wss:") else None,
            additional_headers={"Authorization": authorization}, compression=None, proxy=None,
            max_size=MAX_FRAME, max_queue=4, ping_interval=30, ping_timeout=60,
            open_timeout=15, close_timeout=5, user_agent_header="ems-tunnel/1",
            **({"host": self.dial[0], "port": self.dial[1]} if self.dial else {}),
        )

    async def run(self) -> None:
        delay = self.min_backoff_s
        try:
            while True:
                self._set(CONNECTING)
                wait = await self._session()
                if wait is None:
                    delay = self.min_backoff_s
                    wait = delay
                elif wait == "backoff":
                    wait = delay
                    delay = min(delay * 2, self.max_backoff_s)
                await asyncio.sleep(wait * random.uniform(0.8, 1.2))  # noqa: S311 - jitter
        finally:
            for t in list(self.streams):
                t.cancel()
            await asyncio.gather(*self.streams, return_exceptions=True)

    async def _session(self) -> float | str | None:
        """One control connection. Returns the next wait: ``None`` after a stable connection
        (reset the backoff), ``"backoff"`` to back off, or a number of seconds."""
        started = None
        try:
            async with self._connect(CONTROL_PATH, auth_header(self.key, self.mini_id,
                                                               self.clock())) as ws:
                started = self.clock()
                self._set(CONNECTED)
                async for msg in ws:
                    self._on_control(msg)
                if ws.close_code == CLOSE_REVOKED:
                    self._set(REVOKED, "this Mini was removed from the relay")
                    return self.revoked_recheck_s
                self._set(CONNECTING, "connection lost; reconnecting")
        except InvalidStatus as exc:
            return self._refused(exc.response.status_code, exc.response.body or b"")
        except ConnectionClosed as exc:
            if exc.rcvd is not None and exc.rcvd.code == CLOSE_REVOKED:
                self._set(REVOKED, "this Mini was removed from the relay")
                return self.revoked_recheck_s
            self._set(CONNECTING, "connection lost; reconnecting")
        except (OSError, TimeoutError, WebSocketException) as exc:
            self._set(ERROR, f"relay unreachable ({type(exc).__name__})")
            return "backoff"
        if started is not None and self.clock() - started >= self.stable_s:
            return None
        return "backoff"

    def _refused(self, status: int, body: bytes) -> float | str:
        try:
            info = json.loads(body.decode("utf-8", "replace"))
        except ValueError:
            info = {}
        info = info if isinstance(info, dict) else {}
        if status == 403 and info.get("error") == "revoked":
            self._set(REVOKED, "this Mini was removed from the relay")
            return self.revoked_recheck_s
        relay_time = info.get("relay_time")
        if status == 401 and isinstance(relay_time, int) \
                and abs(relay_time - self.clock()) > CLOCK_SKEW_S:
            self._set(CLOCK_WRONG, "the clock of this computer is wrong")
            return "backoff"
        self._set(ERROR, f"relay refused the connection ({status} {info.get('error', '')})")
        return "backoff"

    def _on_control(self, msg: str | bytes) -> None:
        try:
            data = json.loads(msg)
        except (TypeError, ValueError):
            return
        if not isinstance(data, dict) or data.get("t") != "open":
            return
        ticket = data.get("ticket")
        if not isinstance(ticket, str) or not 16 <= len(ticket) <= 64:
            return
        if len(self.streams) >= self.max_streams:
            log.warning("remote access: stream limit reached; refusing a connection")
            return
        task = asyncio.create_task(self._stream(ticket))
        self.streams.add(task)
        task.add_done_callback(self.streams.discard)

    async def _stream(self, ticket: str) -> None:
        try:
            async with self._connect(DATA_PATH, f"EMS-Ticket {ticket}") as ws:
                try:
                    reader, writer = await asyncio.wait_for(
                        asyncio.open_connection(*self.target), 5)
                except (OSError, TimeoutError):
                    await ws.close(CLOSE_ABORT)
                    return
                code = await splice(reader, writer, ws, idle_s=self.idle_s,
                                    linger_s=self.linger_s)
                await ws.close(code)
        except (OSError, TimeoutError, WebSocketException) as exc:
            log.debug("remote access: stream ended: %s", type(exc).__name__)

