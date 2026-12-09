"""Remote listener policy (#501, ADR "Remote session policy").

Requests on the remote listener are deny by default: off unless enabled, only GET/HEAD on an
explicit allowlist, a user credential required, VIEW for everyone, liveness without details, a
global lockout on failed credentials, and forwarded headers never reach the app. The whole route
table is enumerated against the allowlist.
"""
from __future__ import annotations

import asyncio
import socket

import httpx
import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from ems.authn import hash_password
from ems.remote import gate as gate_mod
from ems.remote.gate import LIVENESS_PATH, REMOTE_READ_PATHS, RemoteGate
from ems.remote.listener import RemoteListener
from ems.sources.mock import MockSource
from ems.storage.auth import AuthStore
from ems.storage.settings import SettingsStore
from ems.web.api import create_app

PW = "pw12345678"


def _app(tmp_path, *, with_auth: bool = True):
    db = str(tmp_path / "ems.sqlite")
    kwargs = {"auth_store": AuthStore(db)} if with_auth else {"web_auth_token": "legacy"}
    if with_auth:
        async def seed():
            s = AuthStore(db)
            await s.init()
            await s.create_user("admin", hash_password(PW), "admin")
            await s.close()

        asyncio.run(seed())
    return create_app(
        MockSource(), dry_run=True, dev_mode="mock",
        settings_store=SettingsStore(db),
        override_store=SettingsStore(db, table="runtime_state"),
        **kwargs,
    )


@pytest.fixture
def env(tmp_path):
    """(LAN client, remote client, admin bearer headers). The LAN client owns the lifespan."""
    app = _app(tmp_path)
    with TestClient(app) as lan:
        r = lan.post("/api/auth/login", json={"username": "admin", "password": PW})
        assert r.status_code == 200, r.text
        auth = {"Authorization": f"Bearer {r.json()['token']}"}
        remote = TestClient(app.state.remote_app)  # no `with`: the lifespan runs once, on LAN
        yield app, lan, remote, auth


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
    assert remote.get("/api/status", headers=auth).status_code == 404
    assert remote.get(LIVENESS_PATH).status_code == 404


def test_allowlisted_read_needs_a_user_credential(env):
    app, _, remote, auth = env
    app.state.remote_enabled = True
    assert remote.get("/api/status", headers=auth).status_code == 200
    assert remote.get("/api/status").status_code == 401
    assert remote.get("/api/status", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert remote.get("/api/status", headers={"Authorization": "Basic abc"}).status_code == 401


@pytest.mark.parametrize(("method", "path"), [
    ("POST", "/api/override"),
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
    assert remote.request(method, path, headers=auth).status_code == 404


@pytest.mark.parametrize("path", [
    "/api/settings", "/api/users", "/api/invites", "/api/audit", "/api/export/package",
    "/api/auth/tokens", "/api/diagnostics", "/api/push/devices", "/health/ready",
    "/", "/index.html", "/assets/app.js", "/docs", "/openapi.json", "/api/unknown",
])
def test_reads_outside_the_allowlist_are_not_found(env, path):
    app, _, remote, auth = env
    app.state.remote_enabled = True
    assert remote.get(path, headers=auth).status_code == 404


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
            status = remote.request(method, concrete, headers=auth).status_code
            if method == "GET" and path in REMOTE_READ_PATHS:
                assert status != 404, path
            elif not (method == "GET" and path == LIVENESS_PATH):
                assert status == 404, f"{method} {path} -> {status}"


def test_legacy_shared_token_installs_get_nothing(tmp_path):
    app = _app(tmp_path, with_auth=False)
    app.state.remote_enabled = True
    with TestClient(app):
        remote = TestClient(app.state.remote_app)
        for headers in ({}, {"Authorization": "Bearer legacy"}):
            assert remote.get("/api/status", headers=headers).status_code == 404


def test_failed_credentials_trip_a_lockout(env, monkeypatch):
    app, _, remote, auth = env
    app.state.remote_enabled = True
    for _ in range(gate_mod.FAIL_LIMIT + 1):
        assert remote.get("/api/status", headers={"Authorization": "Bearer x"}).status_code == 401
    r = remote.get("/api/status", headers=auth)
    assert r.status_code == 429 and r.headers["retry-after"] == str(int(gate_mod.LOCKOUT_S))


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

    async def resolve(token):
        return object() if token == "good" else None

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

    async def resolve(token):
        raise RuntimeError("db locked")

    g = RemoteGate(inner, enabled=lambda: True, resolve=resolve)
    r = TestClient(g).get("/api/status", headers={"Authorization": "Bearer t"})
    assert r.status_code == 503


def test_websockets_are_refused():
    async def inner(scope, receive, send):  # pragma: no cover
        raise AssertionError("reached the app")

    async def resolve(token):
        return object()

    g = RemoteGate(inner, enabled=lambda: True, resolve=resolve)
    with pytest.raises(Exception):  # noqa: B017 - starlette raises WebSocketDisconnect on close
        with TestClient(g).websocket_connect("/api/status"):
            pass


def test_listener_serves_the_gate_on_loopback_and_stops():
    async def inner(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"app"})

    async def resolve(token):
        return object() if token == "good" else None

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
            denied = await c.post(base + "/api/override")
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
