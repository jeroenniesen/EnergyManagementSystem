"""Remote access through the EMS relay (#501): enrol with an invite code, switch on/off, status.

GET    /api/remote            status (enrolment, tunnel, certificate, pins)
POST   /api/remote/enroll     {code}     — enrol this Mini with the relay
POST   /api/remote/enabled    {enabled}  — switch remote access on or off
DELETE /api/remote            forget the enrolment on this Mini

Paired phones (#503, docs/remote-pairing.md):

POST   /api/remote/pairing               a one-time pairing code for the QR, for the caller's own
                                         phone (any user, password session)
GET    /api/remote/phones                the caller's own phones + whether pairing is available
DELETE /api/remote/phones/{id}           remove one of the caller's own phones
GET    /api/remote/devices               all paired phones (admin)
DELETE /api/remote/devices/{id}          remove any phone (admin)
POST   /api/remote/devices/{id}/control  {enabled} allow battery control from this phone away
                                         from home (admin; homeowner review gap 2)
POST   /api/remote/devices               a phone claims its device token with the code (no auth)
POST   /api/remote/devices/self/renew    a phone extends its own token (signed device token)
DELETE /api/remote/devices/self          a phone removes itself (signed device token)
POST   /api/remote/devices/self/push     a phone registers for push through the relay (#502;
                                         signed, the signature covers the JSON body)
DELETE /api/remote/devices/self/push     a phone stops push through the relay (signed)
POST   /api/remote/devices/self/push/test  one encrypted test push to this phone via the relay
                                         (signed, no body, once a minute)

ADMIN and interactive-session only (ems/web/authz.py), except the pairing and own-phone routes
(any user, still session-only) and the claim and device-self routes, which authz lists
separately. None of them is reachable on the remote listener.
"""
from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from ems import apns
from ems.remote.devices import DEVICE_IDLE, PairingError
from ems.remote.manager import RemoteError
from ems.remote.push import decode_push_key
from ems.remote.relay_client import RelayError
from ems.web.context import AppContext

_PAIRING_STATUS = {"invalid_request": 400, "invalid_code": 403, "too_many_devices": 409,
                   "rate_limited": 429}
RELAY_TEST_INTERVAL_S = 60.0
_RELAY_TEST_TEXT = {
    "nl": ("EMS testmelding",
           "Deze melding kwam versleuteld via de relay en is op je telefoon geopend."),
    "en": ("EMS test notification",
           "This notification came encrypted through the relay and was opened on your phone."),
}
_RELAY_TEST_STATUS = {"not_enrolled": 404, "not_registered": 409, "rate_limited": 429}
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

    def _devices(request: Request):
        return getattr(request.app.state, "device_store", None)

    async def _drop_push(request: Request, device_id: str) -> None:
        """A removed phone loses its relay push registration too (#502); best effort."""
        relay = getattr(request.app.state, "relay_push", None)
        if relay is not None:
            await relay.unregister(device_id)
        else:
            store = _devices(request)
            if store is not None:
                await store.clear_push(device_id)

    def _principal(request: Request):
        return request.scope.get("auth_principal")

    def _enrolled(request: Request) -> dict[str, Any] | None:
        m = _manager(request)
        st = m.status() if m is not None else None
        return st if st and st.get("enrolled") and st.get("pins") else None

    @router.post("/api/remote/pairing", response_model=None)
    async def remote_pairing(request: Request):
        store, st, who = _devices(request), _enrolled(request), _principal(request)
        if store is None or _manager(request) is None or who is None:
            return _off()
        if st is None:
            return JSONResponse({"detail": "not_enrolled"}, status_code=409)
        code, expires = await store.create_pairing_code(who.user_id)
        return {"code": code, "expires_at": expires.isoformat(timespec="seconds"),
                "remote_url": st["url"], "pins": st["pins"]}

    @router.get("/api/remote/phones", response_model=None)
    async def remote_own_phones(request: Request):
        store, who = _devices(request), _principal(request)
        if store is None or _manager(request) is None or who is None:
            return _off()
        return {"available": _enrolled(request) is not None,
                "devices": await store.list_devices(user_id=who.user_id)}

    @router.delete("/api/remote/phones/{device_id}", response_model=None)
    async def remote_own_phone_remove(request: Request, device_id: str):
        store, who = _devices(request), _principal(request)
        if store is None or who is None:
            return _off()
        if not await store.revoke(device_id, user_id=who.user_id):  # only your own
            return JSONResponse({"detail": "not found"}, status_code=404)
        await _drop_push(request, device_id)
        return Response(status_code=204)

    @router.post("/api/remote/devices", response_model=None, status_code=201)
    async def remote_device_claim(request: Request):
        store, st = _devices(request), _enrolled(request)
        if store is None or st is None:
            return _off()
        body = await _json(request)
        try:
            device, token = await store.claim(body.get("code"), body.get("name"),
                                              body.get("public_key"),
                                              request.client.host if request.client else "")
        except PairingError as exc:
            return JSONResponse({"detail": exc.code}, status_code=_PAIRING_STATUS[exc.code])
        return JSONResponse({
            "device_id": device.id, "token": token, "remote_url": st["url"],
            "relay_url": f"https://{st['relay']}", "pins": st["pins"],
            "expires_at": device.expires_at, "idle_days": DEVICE_IDLE.days,
        }, status_code=201, headers={"cache-control": "no-store"})

    @router.get("/api/remote/devices", response_model=None)
    async def remote_devices(request: Request):
        store = _devices(request)
        return {"devices": await store.list_devices()} if store is not None else _off()

    def _self_device(request: Request):
        who = _principal(request)
        return who.device_id if who is not None and who.kind == "device" else None

    @router.post("/api/remote/devices/self/renew", response_model=None)
    async def remote_device_renew(request: Request):
        store, device_id = _devices(request), _self_device(request)
        if store is None:
            return _off()
        if device_id is None:
            return JSONResponse({"detail": "device token required"}, status_code=403)
        return {"expires_at": await store.renew(device_id)}

    # Declared before /{device_id}: "self" is never a device id.
    @router.delete("/api/remote/devices/self", response_model=None)
    async def remote_device_leave(request: Request):
        store, device_id = _devices(request), _self_device(request)
        if store is None:
            return _off()
        if device_id is None:
            return JSONResponse({"detail": "device token required"}, status_code=403)
        await store.revoke(device_id)
        await _drop_push(request, device_id)
        return Response(status_code=204)

    @router.post("/api/remote/devices/self/push", response_model=None)
    async def remote_device_push(request: Request):
        """#502 (docs/relay-push.md §2): register this phone for end-to-end encrypted push
        through the relay. The access middleware has already verified the signature over the
        body."""
        store, device_id = _devices(request), _self_device(request)
        if store is None:
            return _off()
        if device_id is None:
            return JSONResponse({"detail": "device token required"}, status_code=403)
        body = await _json(request)
        token, env, topic = (str(body.get(k) or "") for k in ("apns_token", "env", "topic"))
        push_key = decode_push_key(body.get("push_key"))
        alerts, tips = body.get("alerts"), body.get("tips")
        if not (apns.valid_token(token) and apns.valid_env(env) and apns.valid_topic(topic)
                and push_key is not None and isinstance(alerts, bool | None)
                and isinstance(tips, bool | None)):
            return JSONResponse({"detail": "invalid_request"}, status_code=400)
        relay = getattr(request.app.state, "relay_push", None)
        if relay is None or not relay.available():
            return JSONResponse({"detail": "relay_unavailable"}, status_code=409)
        try:
            await relay.register(device_id, token=token, env=env, topic=topic,
                                 push_key=push_key, alerts=alerts, tips=tips)
        except RelayError as exc:
            if exc.code == "invalid_request":  # e.g. a topic the relay does not push to
                return JSONResponse({"detail": "invalid_request"}, status_code=400)
            return JSONResponse({"detail": "relay_unavailable"}, status_code=409)
        return Response(status_code=204)

    relay_tests: dict[str, float] = {}

    @router.post("/api/remote/devices/self/push/test", response_model=None)
    async def remote_device_push_test(request: Request):
        """#502: an end-to-end test of relay push for this phone: encrypted on the Mini, through
        the relay and Apple, opened by the phone's Notification Service Extension."""
        store, device_id = _devices(request), _self_device(request)
        if store is None:
            return _off()
        if device_id is None:
            return JSONResponse({"detail": "device token required"}, status_code=403)
        relay = getattr(request.app.state, "relay_push", None)
        if relay is None:
            return JSONResponse({"detail": "not_enrolled"}, status_code=404)
        now = time.monotonic()
        if now - relay_tests.get(device_id, -RELAY_TEST_INTERVAL_S) < RELAY_TEST_INTERVAL_S:
            return JSONResponse({"detail": "rate_limited"}, status_code=429)
        relay_tests[device_id] = now
        language = "nl"
        who = _principal(request)
        if ctx.auth_store is not None and who is not None:
            try:
                language = await ctx.auth_store.get_language(who.user_id) or "nl"
            except Exception:  # the user's language is a nicety, never a reason to fail
                language = "nl"
        title, text = _RELAY_TEST_TEXT.get(language, _RELAY_TEST_TEXT["nl"])
        error = await relay.send_test(device_id, title, text)
        if error is not None:
            return JSONResponse({"detail": error},
                                status_code=_RELAY_TEST_STATUS.get(error, 502))
        return {"sent": True}

    @router.delete("/api/remote/devices/self/push", response_model=None)
    async def remote_device_push_stop(request: Request):
        store, device_id = _devices(request), _self_device(request)
        if store is None:
            return _off()
        if device_id is None:
            return JSONResponse({"detail": "device token required"}, status_code=403)
        await _drop_push(request, device_id)
        return Response(status_code=204)

    @router.post("/api/remote/devices/{device_id}/management", response_model=None)
    async def remote_device_management(request: Request, device_id: str):
        # /api/remote requires a local interactive administrator session.
        store = _devices(request)
        if store is None:
            return _off()
        body = await _json(request)
        enabled = body.get("enabled")
        if type(enabled) is not bool or (enabled and body.get("confirm") != device_id):
            return JSONResponse({"detail": "confirm_phone"}, status_code=422)
        if not await store.set_management(device_id, enabled):
            return JSONResponse({"detail": "active_admin_phone_required"}, status_code=409)
        audit = getattr(ctx, "audit_store", None)
        if audit is not None:
            from datetime import UTC, datetime

            await audit.append(
                datetime.now(UTC).isoformat(), "auth",
                f"Phone management {'allowed' if enabled else 'stopped'}",
                {"action": "phone_management", "device_id": device_id, "enabled": enabled,
                 "by": getattr(_principal(request), "username", None)})
        return {"device_id": device_id, "management": enabled}

    @router.post("/api/remote/devices/{device_id}/control", response_model=None)
    async def remote_device_control(request: Request, device_id: str):
        store = _devices(request)
        if store is None:
            return _off()
        enabled = (await _json(request)).get("enabled")
        if type(enabled) is not bool:
            return JSONResponse({"detail": "enabled must be a boolean"}, status_code=422)
        result = await store.set_control(device_id, enabled)
        if result == "not_found":
            return JSONResponse({"detail": "not found"}, status_code=404)
        if result == "reader":
            return JSONResponse({"detail": "reader_cannot_control"}, status_code=409)
        audit = getattr(ctx, "audit_store", None)
        if audit is not None:
            from datetime import UTC, datetime

            who = _principal(request)
            await audit.append(
                datetime.now(UTC).isoformat(), "auth",
                f"Remote battery control {'allowed' if enabled else 'stopped'} for a phone",
                {"action": "remote_control", "device_id": device_id, "enabled": enabled,
                 "by": getattr(who, "username", None)})
        return {"device_id": device_id, "control": enabled}

    @router.delete("/api/remote/devices/{device_id}", response_model=None)
    async def remote_device_remove(request: Request, device_id: str):
        store = _devices(request)
        if store is None:
            return _off()
        if not await store.revoke(device_id):
            return JSONResponse({"detail": "not found"}, status_code=404)
        await _drop_push(request, device_id)
        return Response(status_code=204)

    return router
