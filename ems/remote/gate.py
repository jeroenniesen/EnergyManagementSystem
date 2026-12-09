"""Policy for requests on the remote listener (ADR "Remote session policy").

The remote listener is a second socket on 127.0.0.1 that only the Mini's own Caddy connects to,
after the relay passed the TLS stream through untouched. EMS knows a request is remote from the
socket it came in on, never from a header. Everything here is deny by default:

- remote access off (``remote.enabled``, default off) → every request is 404;
- only ``GET``/``HEAD`` on an explicit allowlist of read routes; anything else is 404 — writes,
  settings, users, tokens, invites, export, admin, restart, login and the SPA alike;
- a user credential is required (session or access token from the identity system). Without an
  identity system (legacy shared-token installs) remote access refuses everything;
- remote is VIEW for everyone: only reads are reachable, whatever the role;
- ``/health/live`` answers liveness only, with no details;
- repeated failed credentials trip a short global lockout (the relay's per-IP limits sit in
  front; behind Caddy every request comes from 127.0.0.1);
- forwarded headers are dropped before the app sees them.
"""

from __future__ import annotations

import json
import time
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Any

# Read routes the iOS app uses, exact paths only. Adding a route here is a security decision:
# it must be a read without side effects and must not expose settings, credentials, users or
# audit/auth data. tests/test_remote_gate.py checks every entry exists as a GET route.
REMOTE_READ_PATHS: frozenset[str] = frozenset({
    "/api/auth",
    "/api/dashboard",
    "/api/status",
    "/api/battery",
    "/api/battery-plan",
    "/api/decision",
    "/api/strategy",
    "/api/savings",
    "/api/finance",
    "/api/report",
    "/api/digest",
    "/api/energy-story",
    "/api/alerts",
    "/api/notifications",
    "/api/freshness",
    "/api/device-health",
    "/api/opportunities",
    "/api/appliance-tip",
    "/api/charge-need",
    "/api/cars",
    "/api/car/plan",
    "/api/car/next-trip",
    "/api/car/sessions",
    "/api/explainer",
    "/api/faq",
})
LIVENESS_PATH = "/health/live"
READ_METHODS = frozenset({"GET", "HEAD"})
_DROP_HEADERS = frozenset({
    b"x-forwarded-for", b"x-forwarded-host", b"x-forwarded-proto", b"x-forwarded-port",
    b"x-real-ip", b"forwarded", b"x-client-ip", b"true-client-ip", b"cf-connecting-ip",
})

FAIL_WINDOW_S = 60.0
FAIL_LIMIT = 20
LOCKOUT_S = 300.0

Resolver = Callable[[str], Awaitable[Any]]


class _FailureLimiter:
    """Global: more than FAIL_LIMIT failed credentials within FAIL_WINDOW_S locks remote auth for
    LOCKOUT_S. Global because every remote request reaches EMS from 127.0.0.1."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._fails: deque[float] = deque()
        self._locked_until = 0.0

    def locked(self) -> bool:
        return self._clock() < self._locked_until

    def hit(self) -> None:
        now = self._clock()
        self._fails.append(now)
        while self._fails and now - self._fails[0] > FAIL_WINDOW_S:
            self._fails.popleft()
        if len(self._fails) > FAIL_LIMIT:
            self._locked_until = now + LOCKOUT_S
            self._fails.clear()


async def _json(send, status: int, body: dict[str, Any], extra: list | None = None) -> None:
    data = json.dumps(body).encode()
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(data)).encode()),
               (b"cache-control", b"no-store"), *(extra or [])]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": data})


def _bearer(scope) -> str:
    for k, v in scope.get("headers", []):
        if k == b"authorization":
            scheme, _, token = v.decode("latin-1").partition(" ")
            return token.strip() if scheme == "Bearer" else ""
    return ""


class RemoteGate:
    """Pure-ASGI wrapper around the EMS app, used only by the remote listener."""

    def __init__(self, app, *, enabled: Callable[[], bool], resolve: Resolver | None,
                 clock: Callable[[], float] = time.monotonic):
        self.app = app
        self._enabled = enabled
        self._resolve = resolve
        self.failures = _FailureLimiter(clock)

    async def __call__(self, scope, receive, send):
        kind = scope["type"]
        if kind == "lifespan":  # the LAN server owns the lifespan; pass through for tests
            await self.app(scope, receive, send)
            return
        if kind != "http":  # websockets: never remotely
            if kind == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            return
        path = scope.get("path", "")
        method = scope.get("method", "GET").upper()
        if not self._enabled():
            await _json(send, 404, {"detail": "not found"})
            return
        if path == LIVENESS_PATH and method in READ_METHODS:
            await _json(send, 200, {"status": "ok"})
            return
        if method not in READ_METHODS or path not in REMOTE_READ_PATHS:
            await _json(send, 404, {"detail": "not found"})
            return
        if self._resolve is None:
            await _json(send, 404, {"detail": "not found"})
            return
        if self.failures.locked():
            await _json(send, 429, {"detail": "too many failed attempts"},
                        [(b"retry-after", str(int(LOCKOUT_S)).encode())])
            return
        token = _bearer(scope)
        try:
            principal = await self._resolve(token) if token else None
        except Exception:
            await _json(send, 503, {"detail": "auth temporarily unavailable"})
            return
        if principal is None:
            self.failures.hit()
            await _json(send, 401, {"detail": "unauthorized"})
            return
        headers = [(k, v) for k, v in scope.get("headers", []) if k not in _DROP_HEADERS]
        await self.app({**scope, "headers": headers, "ems_remote": True}, receive, send)
