"""HTTP surfaces, as two separate apps on two loopback ports:

- **public** (behind the relay's Caddy on ``relay.<domain>``): ``/health``, ``/v1/enroll`` and
  ``/v1/session`` (current frp token for an enrolled Mini, signed with its key).
  The admin portal joins it later.
- **plugin** (frps only, never routed by Caddy): ``/frp/handler``.
"""

from __future__ import annotations

import ipaddress
import json
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .service import EnrollError, RateLimited, RelayService, Unavailable

MAX_BODY = 4096
_SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
}


def _error(status: int, code: str) -> JSONResponse:
    return JSONResponse({"error": code}, status_code=status)


def client_ip(request: Request) -> str:
    """The caller's IP. Only Caddy on loopback may tell us via X-Forwarded-For (last hop)."""
    peer = request.client.host if request.client else ""
    try:
        loopback = ipaddress.ip_address(peer).is_loopback
    except ValueError:
        loopback = False
    if loopback:
        xff = request.headers.get("x-forwarded-for", "")
        last = xff.split(",")[-1].strip()
        try:
            return str(ipaddress.ip_address(last))
        except ValueError:
            pass
    return peer or "?"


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


def public_app(service: RelayService) -> FastAPI:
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

    @app.post("/v1/session")
    async def session(request: Request):
        """Current connection details (frp token) for an enrolled Mini; Ed25519-signed."""
        data = await _json_body(request)
        fields = ("mini_id", "ts", "nonce", "signature")
        if data is None or any(k not in data for k in fields):
            return _error(400, "invalid_request")
        if not all(isinstance(data[k], str) for k in fields if k != "ts") \
                or not isinstance(data["ts"], int) or isinstance(data["ts"], bool):
            return _error(400, "invalid_request")
        try:
            result = await service.session(
                mini_id=data["mini_id"], ts=data["ts"], nonce=data["nonce"],
                signature=data["signature"], client_ip=client_ip(request),
            )
        except RateLimited:
            return _error(429, "rate_limited")
        except EnrollError:
            return _error(403, "unauthorized")
        except Unavailable:
            return _error(503, "unavailable")
        return result

    return app


def plugin_app(service: RelayService) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.post("/frp/handler")
    async def handler(request: Request):
        data = await _json_body(request, cap=64 * 1024)
        try:
            if data is None:
                raise ValueError
            op = str(data["op"])
            content = data["content"]
            if not isinstance(content, dict):
                raise TypeError
        except (ValueError, KeyError, TypeError):
            return {"reject": True, "reject_reason": "unauthorized"}
        return await service.plugin(op, content)

    return app
