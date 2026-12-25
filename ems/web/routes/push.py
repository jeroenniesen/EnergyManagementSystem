"""iOS push device registration + status + test (#483).

POST   /api/push/devices  {token, env, topic} — register / refresh this phone (own user)
DELETE /api/push/devices  {token}             — unregister (only your own registration)
GET    /api/push/status                        — is APNs configured, how many devices you have
POST   /api/push/test                          — one test push to YOUR devices (rate-limited)

VIEW tier: registering your own phone is a personal preference, like the UI language; it can't
touch control, settings or other users. Tokens are never returned or logged.
"""
from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from ems import apns
from ems.storage import push_devices
from ems.web.context import AppContext

_log = logging.getLogger(__name__)

TEST_INTERVAL_S = 60.0


def _user(request: Request) -> str | None:
    principal = request.scope.get("auth_principal")
    uid = getattr(principal, "user_id", None) if principal is not None else None
    return str(uid) if uid is not None else None


def _busy() -> JSONResponse:
    return JSONResponse({"detail": "database busy, try again"}, status_code=503)


async def _json(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except Exception:
        return {}
    return body if isinstance(body, dict) else {}


def build_router(ctx: AppContext) -> APIRouter:
    router = APIRouter()
    last_test: dict[str, float] = {}

    def db_path() -> str | None:
        return getattr(ctx.store, "db_path", None) if ctx.store is not None else None

    def configured() -> bool:
        return apns.ApnsConfig.from_settings(ctx.settings_cache, db_path=db_path()) is not None

    @router.post("/api/push/reminder", response_model=None)
    async def reminder(request: Request):
        body = await _json(request)
        handle, cancel = body.get("handle"), body.get("cancel")
        device = getattr(request.scope.get("auth_principal"), "device_id", None)
        binding = body.get("binding")
        if (ctx.notifier is None or not isinstance(handle, str) or len(handle) != 32
                or not isinstance(binding, str) or len(binding) != 64 or type(cancel) is not bool
                or not ctx.notifier.remind(handle, cancel, user=_user(request),
                                           device=device, binding=binding)):
            return JSONResponse({"detail": "reminder unavailable"}, status_code=409)
        return {"scheduled": not cancel}

    @router.post("/api/push/devices", response_model=None)
    async def register_device(request: Request):
        path = db_path()
        if path is None:
            return JSONResponse({"detail": "store not configured"}, status_code=503)
        body = await _json(request)
        token = str(body.get("token") or "").strip()
        env = str(body.get("env") or "").strip()
        topic = str(body.get("topic") or "").strip()
        if not apns.valid_token(token):
            return JSONResponse({"detail": "token must be the hex APNs device token"},
                                status_code=422)
        if not apns.valid_env(env):
            return JSONResponse({"detail": "env must be 'sandbox' or 'production'"},
                                status_code=422)
        if not apns.valid_topic(topic):
            return JSONResponse({"detail": "topic must be the app's bundle id"}, status_code=422)
        device = apns.Device(token=token.lower(), env=env, topic=topic, user=_user(request))
        alerts, tips = body.get("alerts"), body.get("tips")
        preferences = None
        if alerts is not None or tips is not None:
            if type(alerts) is not bool or type(tips) is not bool:
                return JSONResponse({"detail": "alerts and tips must be booleans"}, status_code=422)
            preferences = (alerts, tips)
        extra: dict[str, Any] = {}
        for name in ("car", "weekly"):  # null = follow the tips choice again
            if name in body:
                if body[name] is not None and type(body[name]) is not bool:
                    return JSONResponse({"detail": f"{name} must be a boolean"}, status_code=422)
                extra[name] = body[name]
        if "quiet_start" in body or "quiet_end" in body:
            qs, qe = body.get("quiet_start"), body.get("quiet_end")
            if qs is None and qe is None:
                extra["quiet_start"] = extra["quiet_end"] = None
            elif push_devices.valid_hhmm(qs) and push_devices.valid_hhmm(qe):
                extra["quiet_start"], extra["quiet_end"] = qs, qe
            else:
                return JSONResponse({"detail": "quiet_start and quiet_end must both be HH:MM "
                                               "or both null"}, status_code=422)
        if extra and preferences is None:
            return JSONResponse({"detail": "send alerts and tips with the other choices"},
                                status_code=422)
        try:
            ok = await asyncio.to_thread(push_devices.upsert, path, device,
                                         preferences=preferences, extra=extra or None)
        except sqlite3.Error:
            return _busy()
        if not ok:
            return JSONResponse({"detail": "too many registered devices"}, status_code=409)
        _log.info("push: device registered (env=%s)", env)
        return {"registered": True, "apns_configured": configured()}

    @router.delete("/api/push/devices", response_model=None)
    async def unregister_device(request: Request):
        path = db_path()
        if path is None:
            return JSONResponse({"detail": "store not configured"}, status_code=503)
        token = str((await _json(request)).get("token") or "").strip().lower()
        if not apns.valid_token(token):
            return JSONResponse({"detail": "token must be the hex APNs device token"},
                                status_code=422)
        try:
            removed = await asyncio.to_thread(push_devices.delete, path, token,
                                              user=_user(request))
        except sqlite3.Error:
            return _busy()
        return {"removed": removed}

    @router.get("/api/push/status")
    async def push_status(request: Request) -> dict:
        path = db_path()
        mine = (await asyncio.to_thread(push_devices.list_devices, path, user=_user(request))
                if path else [])
        out: dict[str, Any] = {"apns_configured": configured(), "devices": len(mine),
                               "preferences_supported": True, "categories_supported": True,
                               "quiet_hours_supported": True}
        return out

    @router.post("/api/push/test", response_model=None)
    async def push_test(request: Request):
        path = db_path()
        cfg = apns.ApnsConfig.from_settings(ctx.settings_cache, db_path=path)
        if path is None or cfg is None:
            return JSONResponse({"detail": "APNs is not configured"}, status_code=409)
        body = await _json(request)
        test_id = body.get("test_id")
        if test_id is not None:
            try:
                test_id = str(UUID(str(test_id)))
            except ValueError:
                return JSONResponse({"detail": "invalid test ID"}, status_code=422)
        user = _user(request)
        key = user or "_"
        now = time.monotonic()
        if now - last_test.get(key, -TEST_INTERVAL_S) < TEST_INTERVAL_S:
            return JSONResponse({"detail": "wait a minute between test pushes"}, status_code=429)
        last_test[key] = now
        devices = await asyncio.to_thread(push_devices.list_devices, path, user=user)
        if not devices:
            return JSONResponse({"detail": "no device registered for you"}, status_code=409)
        result = await asyncio.to_thread(
            apns.deliver, cfg, devices, "EMS testmelding",
            "Je telefoon heeft deze testmelding ontvangen.", "push_test",
            **({"test_id": test_id} if test_id is not None else {}),
        )
        if result.gone:
            try:
                await asyncio.to_thread(push_devices.delete_many, path, result.gone)
            except sqlite3.Error:
                pass  # dropped on the next push instead
        return {"sent": result.sent, "failed": result.failed, "removed": len(result.gone)}

    return router
