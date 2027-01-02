"""Policy for requests on the remote listener (ADR "Remote session policy").

The remote listener is a second socket on 127.0.0.1 that only the Mini's own Caddy connects to,
after the relay passed the TLS stream through untouched. EMS knows a request is remote from the
socket it came in on, never from a header. Everything here is deny by default:

- remote access off (``remote.enabled``, default off) → every request is 404;
- ``GET`` on an explicit allowlist and signed per-phone reminder requests.
  Separately approved admin phones also have an exact set of native app calls
  (PHONE_ROUTES). No user management, pairing, token issuance, login or SPA. Only approved
  devices can use the signed control and plan preference routes (``REMOTE_CONTROL_ROUTES``),
  with a tight per-phone budget. Plan preference writes also require the admin role.
- the credential must be a paired phone's **device token with a valid signature** (#503,
  ``docs/remote-pairing.md``): VIEW-scoped and bound to a Secure Enclave key. Sessions and LAN
  access tokens are refused remotely: the ADR wants remote credentials separate from LAN ones.
  Without an identity system (legacy shared-token installs) nothing is served;
- ``_AccessMiddleware`` caps other remote requests at VIEW as a second layer;
- ``/health/live`` answers liveness only, with no details;
- failed credentials are throttled: after a burst, *failing* tokens get 429 without a lookup for a
  while. A valid token always gets through, so nobody can lock the owner out; a missing header is
  a plain 401 and does not count. Valid tokens are rate limited per token;
- forwarded headers are dropped before the app sees them.
"""

from __future__ import annotations

import json
import time
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Any

from .devices import (
    LARGE_PHONE_PATHS,
    MAX_SIGNED_BODY,
    OPTIONS_PATH,
    PHONE_BODY_LIMIT,
    PHONE_BODY_ROUTES,
    PHONE_ROUTES,
    PHONE_WRITES,
    PREFERENCES_PATH,
    REMINDER_PATH,
    REMOTE_CONTROL_BODY_PATHS,
    REMOTE_CONTROL_ROUTES,
    SIGNATURE_HEADER,
    can_manage_phone,
)
from .devices import DeviceAuthError as DeviceRefused

# Read routes the iOS app uses, exact paths only. Adding a route here is a security decision:
# it must be a read without side effects and must not expose general settings, credentials, users or
# audit/auth data. tests/test_remote_gate.py checks every entry exists as a GET route.
REMOTE_READ_PATHS: frozenset[str] = frozenset({
    OPTIONS_PATH,
    PREFERENCES_PATH,  # Only the fixed, non-secret plan preferences. Never /api/settings.
    "/api/auth",
    "/api/dashboard",
    "/api/status",
    "/api/battery",
    "/api/battery-day",
    "/api/battery-plan",
    "/api/battery/cycles",
    "/api/decision",
    "/api/strategy",
    "/api/savings",
    "/api/finance",
    "/api/savings/since-install",
    "/api/tibber/bill",           # Tibber's billed totals per period (cached, no settings)
    "/api/report",
    "/api/digest",
    "/api/energy-story",
    "/api/energy-distribution",
    "/api/plugs",
    "/api/devices",               # Cached readings only. No addresses, serials or credentials.
    "/api/moment",
    "/api/prices",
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
    "/api/override",              # the state the battery screen shows (no side effects)
    "/api/override/must-charge",
})
LIVENESS_PATH = "/health/live"
# FastAPI GET routes do not answer HEAD (405), so HEAD is only served for liveness.
READ_METHODS = frozenset({"GET"})
LIVENESS_METHODS = frozenset({"GET", "HEAD"})
REMOTE_TOKEN_KIND = "device"
REMOTE_TOKEN_TIER = "view"
_DROP_HEADERS = frozenset({
    b"x-forwarded-for", b"x-forwarded-host", b"x-forwarded-proto", b"x-forwarded-port",
    b"x-real-ip", b"forwarded", b"x-client-ip", b"true-client-ip", b"cf-connecting-ip",
})

FAIL_WINDOW_S = 60.0
FAIL_LIMIT = 20
LOCKOUT_S = 300.0
PER_TOKEN_WINDOW_S = 60.0
PER_TOKEN_LIMIT = 240
# Battery commands per phone: a person, not a loop (each one may write the battery at once).
CONTROL_WINDOW_S = 3600.0
CONTROL_LIMIT = 6
CONTROL_DAY_LIMIT = 12

# (token, ASGI scope, signed body or None) -> principal or None; raises DeviceRefused for a
# refused device token.
Resolver = Callable[[str, Any, bytes | None], Awaitable[Any]]


class _FailureLimiter:
    """Global: more than FAIL_LIMIT failed credentials within FAIL_WINDOW_S throttles *failing*
    credentials for LOCKOUT_S (every remote request reaches EMS from 127.0.0.1, so it cannot be
    per client). It only caps junk; valid tokens are never blocked by it."""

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


class _TokenRate:
    """At most `limit` requests per `window` seconds per token (fixed window)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic, *,
                 window: float | None = None, limit: int | None = None):
        self._clock = clock
        self._window = window
        self._limit = limit
        self._windows: dict[Any, tuple[float, int]] = {}

    def allow(self, key: Any) -> bool:
        now = self._clock()
        start, count = self._windows.get(key, (now, 0))
        window = PER_TOKEN_WINDOW_S if self._window is None else self._window
        limit = PER_TOKEN_LIMIT if self._limit is None else self._limit
        if now - start >= window:
            start, count = now, 0
        if len(self._windows) > 10_000:
            self._windows.clear()
        self._windows[key] = (start, count + 1)
        return count + 1 <= limit


def remote_credential_ok(principal: Any) -> bool:
    return (getattr(principal, "kind", None) == REMOTE_TOKEN_KIND
            and getattr(principal, "token_tier", None) == REMOTE_TOKEN_TIER)


async def _json(send, status: int, body: dict[str, Any], extra: list | None = None) -> None:
    data = json.dumps(body).encode()
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(data)).encode()),
               (b"cache-control", b"no-store"), *(extra or [])]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": data})


async def _read_body(receive, limit: int) -> bytes | None:
    """The whole request body, or None once it passes ``limit`` bytes."""
    chunks, size = [], 0
    while True:
        message = await receive()
        if message["type"] != "http.request":
            return b"".join(chunks)
        chunk = message.get("body", b"")
        size += len(chunk)
        if size > limit:
            return None
        if chunk:
            chunks.append(chunk)
        if not message.get("more_body", False):
            return b"".join(chunks)


def _replay(body: bytes):
    sent = False

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    return receive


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
        self.rate = _TokenRate(clock)
        self.management_rate = _TokenRate(clock, window=60.0, limit=30)
        self.discovery_rate = _TokenRate(clock, window=60.0, limit=5)
        self.reminder_rate = _TokenRate(clock, window=60.0, limit=6)
        self.control_rate = _TokenRate(clock, window=CONTROL_WINDOW_S, limit=CONTROL_LIMIT)
        self.control_day = _TokenRate(clock, window=86400.0, limit=CONTROL_DAY_LIMIT)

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
        if path == LIVENESS_PATH and method in LIVENESS_METHODS:
            await _json(send, 200, {"status": "ok"})
            return
        is_control = (method, path) in REMOTE_CONTROL_ROUTES
        # A signed, one-use reminder ticket can only address the original phone.
        reminder = method == "POST" and path == REMINDER_PATH
        existing = is_control or reminder or (method in READ_METHODS and path in REMOTE_READ_PATHS)
        management = (method, path) in PHONE_ROUTES
        mutation = (method, path) in PHONE_WRITES
        local_update = method == "POST" and path == "/api/system/software/approval"
        if local_update or (not existing and not management):
            await _json(send, 404, {"detail": "not found"})
            return
        if self._resolve is None:
            await _json(send, 404, {"detail": "not found"})
            return
        token = _bearer(scope)
        if not token and not existing:
            await _json(send, 404, {"detail": "not found"})
            return
        if not token:
            await _json(send, 401, {"detail": "unauthorized"})
            return
        body: bytes | None = None
        if (method, path) in PHONE_BODY_ROUTES or reminder or (
                is_control and path in REMOTE_CONTROL_BODY_PATHS):
            large = mutation and path in LARGE_PHONE_PATHS
            if large and not any(k.lower() == SIGNATURE_HEADER.encode() and v
                                 for k, v in scope.get("headers", [])):
                await _json(send, 404, {"detail": "not found"})
                return
            body = await _read_body(receive, PHONE_BODY_LIMIT if large else MAX_SIGNED_BODY)
            if body is None:
                await _json(send, 413, {"detail": "request body too large"})
                return
        try:
            principal = await self._resolve(token, scope, body)
        except DeviceRefused as exc:
            # A known device token (256-bit, so not a guess), refused with a reason the app acts
            # on (re-pair, fix the clock): no failure count or lockout, which would hide it.
            await _json(send, 401, exc.body())
            return
        except Exception:
            await _json(send, 503, {"detail": "auth temporarily unavailable"})
            return
        if principal is None or not remote_credential_ok(principal):
            if self.failures.locked():
                await _json(send, 429, {"detail": "too many failed attempts"},
                            [(b"retry-after", str(int(LOCKOUT_S)).encode())])
                return
            self.failures.hit()
            await _json(send, 401, {"detail": "unauthorized"})
            return
        rate_key = getattr(principal, "device_id", None) or getattr(principal, "token_id", token)
        if not self.rate.allow(rate_key):  # per phone
            await _json(send, 429, {"detail": "slow down"},
                        [(b"retry-after", str(int(PER_TOKEN_WINDOW_S)).encode())])
            return
        if not existing and not can_manage_phone(principal):
            await _json(send, 404, {"detail": "not found"})
            return
        if reminder and not self.reminder_rate.allow(rate_key):
            await _json(send, 429, {"detail": "slow down"})
            return
        if is_control:
            if not getattr(principal, "remote_control", False):
                await _json(send, 403, {"detail": "remote_control_off"})
                return
            if not (self.control_rate.allow(rate_key) and self.control_day.allow(rate_key)):
                await _json(send, 429, {"detail": "slow down"},
                            [(b"retry-after", str(int(CONTROL_WINDOW_S)).encode())])
                return
        if body is not None:
            receive = _replay(body)
        headers = [(k, v) for k, v in scope.get("headers", []) if k not in _DROP_HEADERS]
        # The device's signature (and its one-time nonce) is checked once, here; the app takes the
        # principal from the scope, which no client can set.
        await self.app({**scope, "headers": headers, "ems_remote": True,
                        "ems_remote_control": is_control,
                        "ems_device_principal": principal}, receive, send)
