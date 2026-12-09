"""Remote access through the EMS relay (#501): enrol with an invite code, switch on/off, status.

GET    /api/remote            status (enrolment, tunnel, certificate, pins)
POST   /api/remote/enroll     {code}     — enrol this Mini with the relay
POST   /api/remote/enabled    {enabled}  — switch remote access on or off
DELETE /api/remote            forget the enrolment on this Mini

ADMIN and interactive-session only (ems/web/authz.py). Never reachable on the remote listener.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from ems.remote.manager import RemoteError
from ems.web.context import AppContext

_STATUS = {"invalid_code": 400, "already_enrolled": 409, "not_enrolled": 409,
           "state_damaged": 409, "start_failed": 500,
           "rate_limited": 429, "unavailable": 503, "unreachable": 502, "bad_response": 502,
           "unauthorized": 403}


def _manager(request: Request):
    return getattr(request.app.state, "remote_manager", None)


def _off() -> JSONResponse:
    return JSONResponse({"detail": "remote access is not available on this install"},
                        status_code=404)


def _err(exc: RemoteError) -> JSONResponse:
    return JSONResponse({"detail": exc.code}, status_code=_STATUS.get(exc.code, 500))


async def _json(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except Exception:
        return {}
    return body if isinstance(body, dict) else {}


def build_router(ctx: AppContext) -> APIRouter:
    del ctx
    router = APIRouter()

    @router.get("/api/remote", response_model=None)
    async def remote_status(request: Request):
        m = _manager(request)
        return m.status() if m is not None else _off()

    @router.post("/api/remote/enroll", response_model=None)
    async def remote_enroll(request: Request):
        m = _manager(request)
        if m is None:
            return _off()
        code = (await _json(request)).get("code")
        if not isinstance(code, str) or len(code) > 64:
            return JSONResponse({"detail": "invalid_code"}, status_code=400)
        try:
            return await m.enroll(code)
        except RemoteError as exc:
            return _err(exc)

    @router.post("/api/remote/enabled", response_model=None)
    async def remote_enabled(request: Request):
        m = _manager(request)
        if m is None:
            return _off()
        enabled = (await _json(request)).get("enabled")
        if not isinstance(enabled, bool):
            return JSONResponse({"detail": "enabled must be true or false"}, status_code=400)
        try:
            return await m.set_enabled(enabled)
        except RemoteError as exc:
            return _err(exc)

    @router.delete("/api/remote", response_model=None)
    async def remote_leave(request: Request):
        m = _manager(request)
        return await m.leave() if m is not None else _off()

    return router
