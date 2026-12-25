"""Remote listener policy (#501, ADR "Remote session policy").

Requests on the remote listener are deny by default: off unless enabled, only GET/HEAD on an
explicit allowlist, a paired phone's signed device token required (#503), VIEW for everyone,
liveness without details, a global lockout on failed credentials, and forwarded headers never
reach the app. The whole route table is enumerated against the allowlist.
"""
from __future__ import annotations

import asyncio
import base64
import secrets
import socket
import time
from types import SimpleNamespace

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from ems.authn import hash_password
from ems.remote import gate as gate_mod
from ems.remote.devices import DeviceStore, signing_message
from ems.remote.gate import LIVENESS_PATH, REMOTE_CONTROL_ROUTES, REMOTE_READ_PATHS, RemoteGate
from ems.remote.listener import RemoteListener
from ems.sources.mock import MockSource
from ems.storage.auth import AuthStore
from ems.storage.settings import SettingsStore
from ems.web.api import create_app

PW = "pw12345678"
VIEWER = SimpleNamespace(kind="device", token_tier="view", token_id=1)


TOKENS: dict[str, str] = {}


def _b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


class DeviceAuth(httpx.Auth):
    """Signs every request like the app does (docs/remote-pairing.md §3)."""

    def __init__(self, device_id: str, token: str, key: ec.EllipticCurvePrivateKey):
        self.device_id, self.token, self.key = device_id, token, key

    def auth_flow(self, request):
        ts, nonce = int(time.time()), _b64u(secrets.token_bytes(16))
        msg = signing_message(self.device_id, request.method, request.url.raw_path.decode(), ts,
                              nonce, request.content or b"")
        sig = _b64u(self.key.sign(msg, ec.ECDSA(hashes.SHA256())))
        request.headers["Authorization"] = f"Bearer {self.token}"
        request.headers["X-EMS-Signature"] = f"v1 ts={ts}, nonce={nonce}, sig={sig}"
        yield request


async def pair_device(db: str, user_id: int, name: str = "test phone") -> DeviceAuth:
    key = ec.generate_private_key(ec.SECP256R1())
    pub = key.public_key().public_bytes(serialization.Encoding.X962,
                                        serialization.PublicFormat.UncompressedPoint)
    store = DeviceStore(db)
    code, _ = await store.create_pairing_code(user_id)
    device, token = await store.claim(code, name, base64.b64encode(pub).decode())
    return DeviceAuth(device.id, token, key)


DEVICES: dict[str, DeviceAuth] = {}


def _app(tmp_path, *, with_auth: bool = True):
    """The app with an admin user and access tokens of every tier (TOKENS[tier], 'legacy' =
    NULL tier)."""
    db = str(tmp_path / "ems.sqlite")
    kwargs = {"auth_store": AuthStore(db)} if with_auth else {"web_auth_token": "legacy"}
    if with_auth:
        async def seed():
            s = AuthStore(db)
            await s.init()
            uid = await s.create_user("admin", hash_password(PW), "admin")
            for tier in ("view", "operate", "admin"):
                TOKENS[tier] = await s.create_token(uid, "access", name=tier, tier=tier)
            TOKENS["legacy"] = await s.create_token(uid, "access", name="legacy")
            await s.close()
            DEVICES["phone"] = await pair_device(db, uid)

        asyncio.run(seed())
    return create_app(
        MockSource(), dry_run=True, dev_mode="mock",
        settings_store=SettingsStore(db),
        override_store=SettingsStore(db, table="runtime_state"),
        **kwargs,
    )


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def env(tmp_path):
    """(app, LAN client, remote client, the signing auth of a phone paired by an *admin* user).
    The LAN client owns the lifespan."""
    app = _app(tmp_path)
    with TestClient(app) as lan:
        remote = TestClient(app.state.remote_app)  # no `with`: the lifespan runs once, on LAN
        yield app, lan, remote, DEVICES["phone"]


def _routes(app) -> dict[str, set[str]]:
    """Every API route with its methods, including include_router-mounted sub-routers (they sit
    under `_IncludedRouter` on this Starlette version; same walk as test_routes_wiring.py)."""
    out: dict[str, set[str]] = {}

    def walk(routes, prefix: str = "") -> None:
        for r in routes:
            if type(r).__name__ == "_IncludedRouter":
                ctx = getattr(r, "include_context", None)
                walk(r.original_router.routes, prefix + (getattr(ctx, "prefix", "") or ""))
            elif isinstance(r, APIRoute):
                out.setdefault(prefix + r.path, set()).update(r.methods)

    walk(app.routes)
    return out


def test_off_by_default(env):
    app, _, remote, auth = env
    assert app.state.remote_enabled is False
    assert remote.get("/api/status", auth=auth).status_code == 404
    assert remote.get(LIVENESS_PATH).status_code == 404


def test_allowlisted_read_needs_a_user_credential(env):
    app, _, remote, auth = env
    app.state.remote_enabled = True
    assert remote.get("/api/status", auth=auth).status_code == 200
    assert remote.get("/api/status").status_code == 401
    assert remote.get("/api/status", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert remote.get("/api/status", headers={"Authorization": "Basic abc"}).status_code == 401


@pytest.mark.parametrize(("method", "path"), [
    ("POST", "/api/settings"),
    ("POST", "/api/chat"),
    ("POST", "/api/car/soc"),
    ("PUT", "/api/car/next-trip"),
    ("DELETE", "/api/car/next-trip"),
    ("POST", "/api/notifications/read"),
    ("POST", "/api/system/restart"),
    ("POST", "/api/auth/login"),
    ("POST", "/api/auth/tokens"),
    ("POST", "/api/status"),  # an allowlisted path with a write method
])
def test_writes_are_not_found_even_for_admin(env, method, path):
    app, _, remote, auth = env
    app.state.remote_enabled = True
    assert remote.request(method, path, auth=auth).status_code == 404


@pytest.mark.parametrize("path", [
    "/api/settings", "/api/users", "/api/invites", "/api/audit", "/api/export/package",
    "/api/auth/tokens", "/api/diagnostics", "/api/push/devices", "/health/ready",
    "/", "/index.html", "/assets/app.js", "/docs", "/openapi.json", "/api/unknown",
])
def test_reads_outside_the_allowlist_are_not_found(env, path):
    app, _, remote, auth = env
    app.state.remote_enabled = True
    assert remote.get(path, auth=auth).status_code == 404


def test_liveness_has_no_details(env):
    app, lan, remote, _ = env
    app.state.remote_enabled = True
    r = remote.get(LIVENESS_PATH)
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    assert lan.get(LIVENESS_PATH).json() != {"status": "ok"}  # the LAN one says more


def test_every_allowlisted_path_is_a_get_route(env):
    app, *_ = env
    routes = _routes(app)
    missing = sorted(p for p in REMOTE_READ_PATHS if "GET" not in routes.get(p, set()))
    assert missing == []


def test_every_route_outside_the_allowlist_is_not_found(env):
    """The ADR's enumeration: walk the live route table with an admin credential."""
    app, _, remote, auth = env
    app.state.remote_enabled = True
    for path, methods in _routes(app).items():
        concrete = path.replace("{", "").replace("}", "")  # path params → a literal segment
        for method in methods - {"HEAD", "OPTIONS"}:
            status = remote.request(method, concrete, auth=auth).status_code
            if method == "GET" and path in REMOTE_READ_PATHS:
                assert status != 404, path
            elif method == "POST" and path == "/api/push/reminder":
                assert status == 409  # missing ticket
            elif (method, path) in REMOTE_CONTROL_ROUTES:
                assert status == 403, path  # this phone was not allowed control
            elif not (method == "GET" and path == LIVENESS_PATH):
                assert status == 404, f"{method} {path} -> {status}"


def test_legacy_shared_token_installs_get_nothing(tmp_path):
    app = _app(tmp_path, with_auth=False)
    app.state.remote_enabled = True
    with TestClient(app):
        remote = TestClient(app.state.remote_app)
        for headers in ({}, {"Authorization": "Bearer legacy"}):
            assert remote.get("/api/status", headers=headers).status_code == 404


@pytest.mark.parametrize("kind", ["view", "operate", "admin", "legacy", "session"])
def test_only_signed_device_tokens_work_remotely(env, kind):
    """Sessions and access tokens of every tier are LAN credentials (ADR: remote credentials are
    separate, device-bound)."""
    app, lan, remote, _ = env
    app.state.remote_enabled = True
    if kind == "session":
        r = lan.post("/api/auth/login", json={"username": "admin", "password": PW})
        token = r.json()["token"]
    else:
        token = TOKENS[kind]
    assert lan.get("/api/status", headers=_bearer(token)).status_code == 200  # fine on the LAN
    assert remote.get("/api/status", headers=_bearer(token)).status_code == 401


def test_failing_tokens_are_throttled_but_valid_ones_never(env):
    app, _, remote, auth = env
    app.state.remote_enabled = True
    for _ in range(gate_mod.FAIL_LIMIT + 1):
        assert remote.get("/api/status", headers=_bearer("x")).status_code == 401
    r = remote.get("/api/status", headers=_bearer("y"))
    assert r.status_code == 429 and r.headers["retry-after"] == str(int(gate_mod.LOCKOUT_S))
    assert remote.get("/api/status", auth=auth).status_code == 200  # the owner is not locked out


def test_a_missing_header_does_not_count_as_a_failure(env):
    app, _, remote, auth = env
    app.state.remote_enabled = True
    for _ in range(gate_mod.FAIL_LIMIT * 3):
        assert remote.get("/api/status").status_code == 401
    assert remote.get("/api/status", headers=_bearer("x")).status_code == 401  # not 429


def test_valid_tokens_are_rate_limited_per_token(env, monkeypatch):
    app, _, remote, auth = env
    app.state.remote_enabled = True
    monkeypatch.setattr(gate_mod, "PER_TOKEN_LIMIT", 3)
    codes = [remote.get("/api/status", auth=auth).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]


def test_head_only_for_liveness(env):
    app, _, remote, auth = env
    app.state.remote_enabled = True
    assert remote.head(LIVENESS_PATH).status_code == 200
    assert remote.head("/api/status", auth=auth).status_code == 404


def test_the_app_caps_remote_requests_at_view(env, monkeypatch):
    """Second layer: even if an admin-only GET slipped onto the allowlist, the app refuses it."""
    app, _, remote, _ = env
    app.state.remote_enabled = True
    monkeypatch.setattr(gate_mod, "REMOTE_READ_PATHS", REMOTE_READ_PATHS | {"/api/users"})
    assert remote.get("/api/users", auth=DEVICES["phone"]).status_code == 403


def test_lockout_expires():
    now = [0.0]
    limiter = gate_mod._FailureLimiter(clock=lambda: now[0])
    for _ in range(gate_mod.FAIL_LIMIT + 1):
        limiter.hit()
    assert limiter.locked()
    now[0] += gate_mod.LOCKOUT_S + 1
    assert not limiter.locked()


def test_forwarded_headers_never_reach_the_app():
    seen = {}

    async def inner(scope, receive, send):
        seen.update(headers=dict(scope["headers"]), remote=scope.get("ems_remote"))
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def resolve(token, scope, body=None):
        return VIEWER if token == "good" else None

    g = RemoteGate(inner, enabled=lambda: True, resolve=resolve)
    r = TestClient(g).get("/api/status", headers={
        "Authorization": "Bearer good", "X-Forwarded-For": "1.2.3.4", "Forwarded": "for=1.2.3.4",
        "X-Real-IP": "1.2.3.4", "X-Forwarded-Proto": "http",
    })
    assert r.status_code == 200
    assert seen["remote"] is True
    assert not {b"x-forwarded-for", b"forwarded", b"x-real-ip", b"x-forwarded-proto"} & set(
        seen["headers"])


def test_auth_store_error_fails_closed():
    async def inner(scope, receive, send):  # pragma: no cover - must not be reached
        raise AssertionError("reached the app")

    async def resolve(token, scope, body=None):
        raise RuntimeError("db locked")

    g = RemoteGate(inner, enabled=lambda: True, resolve=resolve)
    r = TestClient(g).get("/api/status", headers={"Authorization": "Bearer t"})
    assert r.status_code == 503


def test_websockets_are_refused():
    async def inner(scope, receive, send):  # pragma: no cover
        raise AssertionError("reached the app")

    async def resolve(token, scope, body=None):
        return VIEWER

    g = RemoteGate(inner, enabled=lambda: True, resolve=resolve)
    with pytest.raises(Exception):  # noqa: B017 - starlette raises WebSocketDisconnect on close
        with TestClient(g).websocket_connect("/api/status"):
            pass


def test_listener_serves_the_gate_on_loopback_and_stops():
    async def inner(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"app"})

    async def resolve(token, scope, body=None):
        return VIEWER if token == "good" else None

    async def go():
        listener = RemoteListener(RemoteGate(inner, enabled=lambda: True, resolve=resolve), 0)
        assert listener.start()
        base = f"http://127.0.0.1:{listener.bound_port}"
        async with httpx.AsyncClient() as c:
            for _ in range(50):
                try:
                    r = await c.get(base + "/api/status", headers={"Authorization": "Bearer good"})
                    break
                except httpx.ConnectError:
                    await asyncio.sleep(0.05)
            denied = await c.post(base + "/api/settings")
        await listener.stop()
        return r, denied

    r, denied = asyncio.run(go())
    assert r.status_code == 200 and r.text == "app"
    assert denied.status_code == 404


def test_listener_skips_a_busy_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        port = s.getsockname()[1]

        async def go():
            return RemoteListener(lambda *a: None, port).start()

        assert asyncio.run(go()) is False


@pytest.mark.parametrize("path", [
    "/api/status/", "//api/status", "/API/STATUS", "/api/status;x=1", "/api/./status",
    "/api/x/../status", "/api/%73tatus",
])
def test_path_variants_do_not_slip_through(env, path):
    """Variants of an allowlisted path never reach a route the allowlist did not name."""
    app, _, remote, auth = env
    app.state.remote_enabled = True
    r = remote.get(path, auth=auth)
    assert r.status_code in (200, 404)
    if r.status_code == 200:  # only when the client normalised it to the allowlisted path itself
        assert r.request.url.path in REMOTE_READ_PATHS


def test_signed_reminder_is_bounded_and_does_not_require_charging_access(env):
    app, lan, remote, auth = env
    app.state.remote_enabled = True
    path = "/api/push/reminder"
    for client in (lan, remote):
        body = {"handle": "a" * 32, "cancel": False}
        assert client.post(path, auth=auth, json=body).status_code == 409
        assert client.post(path, json=body).status_code == 401
    assert remote.post(path, auth=auth, content=b"x" * 2049).status_code == 413
    for _ in range(5):
        assert remote.post(path, auth=auth, json=body).status_code == 409
    assert remote.post(path, auth=auth, json=body).status_code == 429
