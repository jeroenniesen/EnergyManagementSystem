"""The public HTTP app, behind the relay's Caddy on ``relay.<domain>``: ``/health``,
``/v1/enroll``, the signed push API for Minis (#502, docs/relay-push.md §3) and the web portal
(self sign-up, household accounts, admin; ``portal/``). The tunnel's WebSockets are served
separately (``tunnel.py``).
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from .service import ApiError, EnrollError, RateLimited, RelayService, Unavailable
from .tunnel import forwarded_ip

if TYPE_CHECKING:
    from .portal.accounts import Portal

MAX_BODY = 4096
_SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    # Not "no-referrer": with it, browsers send "Origin: null" on form posts, and the portal's
    # same-origin check then refuses every form. "same-origin" still sends nothing cross-site.
    "Referrer-Policy": "same-origin",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
}


def _error(status: int, code: str) -> JSONResponse:
    return JSONResponse({"error": code}, status_code=status)


def client_ip(request: Request) -> str:
    """The caller's IP. Only Caddy on loopback may tell us via X-Forwarded-For (last hop)."""
    peer = request.client.host if request.client else ""
    return forwarded_ip(peer, request.headers.get("x-forwarded-for"))


async def _read_capped(request: Request, cap: int) -> bytes | None:
    """The body, or None once it exceeds ``cap`` (chunked bodies included)."""
    declared = request.headers.get("content-length")
    if declared and (not declared.isdigit() or int(declared) > cap):
        return None
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > cap:
            return None
    return bytes(body)


async def _json_body(request: Request, cap: int = MAX_BODY) -> dict[str, Any] | None:
    body = await _read_capped(request, cap)
    if body is None:
        return None
    try:
        data = json.loads(body)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _supplier_presets() -> bytes:
    from importlib import resources

    return resources.files("ems_relay.data").joinpath("supplier_presets.json").read_bytes()


def public_app(service: RelayService, portal: Portal | None = None) -> FastAPI:
    from . import tibber
    from .portal import web
    from .portal.accounts import Portal

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def headers(request: Request, call_next):
        response = await call_next(request)
        for k, v in _SECURITY_HEADERS.items():
            response.headers.setdefault(k, v)
        return response

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/v1/supplier-presets")
    async def supplier_presets() -> Response:
        """Dynamic-contract supplier presets for EMS (homeowner review gap 7). Public data, no
        auth: the markups suppliers publish. Kept current here so EMS needs no release for it."""
        return Response(_supplier_presets(), media_type="application/json",
                        headers={"Cache-Control": "public, max-age=3600"})

    @app.post("/v1/enroll")
    async def enroll(request: Request):
        data = await _json_body(request)
        fields = ("invite", "public_key", "ts", "nonce", "signature")
        if data is None or any(k not in data for k in fields):
            return _error(400, "invalid_request")
        if not all(isinstance(data[k], str) for k in fields if k != "ts") \
                or not isinstance(data["ts"], int) or isinstance(data["ts"], bool) \
                or len(data["invite"]) > 64:
            return _error(400, "invalid_request")
        try:
            result = await service.enroll(
                invite=data["invite"], public_key=data["public_key"], ts=data["ts"],
                nonce=data["nonce"], signature=data["signature"], client_ip=client_ip(request),
            )
        except RateLimited:
            return _error(429, "rate_limited")
        except EnrollError:
            return _error(403, "enrollment_failed")
        except Unavailable:
            return _error(503, "unavailable")
        return JSONResponse(result, status_code=201)

    # Mini push API (#502) ----------------------------------------------------------------

    async def signed(request: Request) -> tuple[str, dict[str, Any] | None]:
        """(mini_id, JSON body or None) of a signed call; ApiError otherwise."""
        body = await _read_capped(request, MAX_BODY)
        if body is None:
            raise ApiError(413, "too_large")
        mini_id = await service.authenticate_api(
            request.headers.get("authorization", ""), request.method, request.url.path, body,
            client_ip(request))
        if not body:
            return mini_id, None
        try:
            data = json.loads(body)
        except ValueError:
            raise ApiError(400, "invalid_request") from None
        if not isinstance(data, dict):
            raise ApiError(400, "invalid_request")
        return mini_id, data

    def refused(exc: ApiError) -> JSONResponse:
        return JSONResponse(exc.body(), status_code=exc.status)

    @app.post("/v1/push/handles")
    async def push_handle_create(request: Request):
        try:
            mini_id, data = await signed(request)
            handle = await service.register_handle(mini_id, data or {})
        except ApiError as exc:
            return refused(exc)
        return JSONResponse({"handle": handle}, status_code=201)

    @app.delete("/v1/push/handles/{handle}")
    async def push_handle_delete(request: Request, handle: str):
        try:
            mini_id, _ = await signed(request)
            await service.remove_handle(mini_id, handle)
        except ApiError as exc:
            return refused(exc)
        return Response(status_code=204)

    @app.post("/v1/push")
    async def push_send(request: Request):
        try:
            mini_id, data = await signed(request)
            await service.push(mini_id, data or {})
        except ApiError as exc:
            return refused(exc)
        return Response(status_code=202)

    tibber.install(app, service, signed, refused, _read_capped)
    web.install(app, portal or Portal(service), client_ip)
    return app
