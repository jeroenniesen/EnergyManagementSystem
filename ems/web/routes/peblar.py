"""Owner-only, local onboarding for the read-only Peblar monitor."""

import asyncio
import json
import logging
import os
from datetime import UTC, datetime
from uuid import uuid4

from fastapi import HTTPException, Request

from ems.house_layout import BALANCE
from ems.house_layout import KEY as HOUSE
from ems.settings import PEBLAR_CONNECTION as KEY
from ems.settings import PEBLAR_TOKEN as TOKEN
from ems.sources.charger import State
from ems.sources.peblar_rest import PeblarRestReader
from ems.storage.settings import SettingsConflict
from ems.web.authz import restricted_remote
from ems.web.routes.house_import import review

_log = logging.getLogger(__name__)


def managed():
    # Never combine a stored token and a host supplied by another configuration.
    return any(
        k in os.environ
        for k in (
            "EMS_CHARGER_DRIVER",
            "EMS_PEBLAR_IP",
            "EMS_PEBLAR_TOKEN",
        )
    )


def connection(values):
    record = values.get(KEY)
    if not isinstance(record, dict) or type(record.get("revision")) is not int:
        return {}
    if record.get("ip") and (
        not isinstance(record["ip"], str) or not isinstance(record.get("history"), str)
    ):
        return {}
    return record


def monitor_options(values):
    record = connection(values)
    if managed() or not record.get("ip"):
        return {}
    return {
        "env": {
            "EMS_PEBLAR_IP": record["ip"],
            "EMS_PEBLAR_TOKEN": values.get(TOKEN, ""),
            "EMS_PEBLAR_OBSERVE_READWRITE": "1" if record.get("observe") is True else "0",
        },
        "history_id": record["history"],
    }


def status(request, values, meter_state):
    if not getattr(request.app.state, "peblar_live", False):
        return {"source": "demo"}
    if managed():
        return {"source": "environment", "state": meter_state}
    record = connection(values)
    return {
        "source": "local",
        "revision": record.get("revision", 0),
        "ip": record.get("ip"),
        "state": meter_state,
    }


def check(ip, token, observe):
    try:
        reader = PeblarRestReader(ip, token, observe_read_write=observe)
    except ValueError:
        raise HTTPException(422, "invalid_credentials") from None
    try:
        reading = reader.read()
        if reader.needs_read_only:
            raise HTTPException(412, "read_write")
        if reading.state == State.OFFLINE:
            raise HTTPException(504, "offline")
        if reading.state == State.FAULT:
            raise HTTPException(424, "charger_fault")
        if reading.state not in (State.CONNECTED, State.UNPLUGGED, State.CHARGING):
            raise HTTPException(502, "check_api")
        return (reading, datetime.now(UTC)), reader.identity
    finally:
        reader.close()


def register(router, storage, audit, admin, settings, evidence, lock):

    @router.post("/api/settings/house/peblar")
    async def pair(request: Request):
        if restricted_remote(request) or not admin(request):
            raise HTTPException(403, "local_admin_required")
        state = request.app.state
        if not state.peblar_live or storage is None or managed():
            raise HTTPException(403, "managed")
        # Never echo the body or a validation error containing a credential.
        try:
            if request.headers.get("content-type", "").split(";")[0] != "application/json":
                raise ValueError
            raw = bytearray()
            async for chunk in request.stream():
                if len(raw) + len(chunk) > 2048:
                    raise HTTPException(413, "request_too_large")
                raw.extend(chunk)
            body = json.loads(raw)
            if not isinstance(body, dict) or type(body.get("revision")) is not int:
                raise ValueError
            action = body.get("action")
            if action not in ("connect", "disconnect", "inspect", "pair"):
                raise ValueError
        except (ValueError, RecursionError):
            raise HTTPException(422, "invalid_request") from None
        importing = action in ("inspect", "pair")
        data = await evidence(request) if importing else None
        if action != "disconnect":
            if connection(await storage.all()).get("revision", 0) != body["revision"]:
                raise HTTPException(409, "connection_changed")
            ip, token = body.get("ip"), body.get("token")
            observe = body.get("observe") is True
            initial, identity = await asyncio.to_thread(check, ip, token, observe)
        else:
            initial = None
        async with lock:
            saved = await storage.all()
            old = connection(saved)
            if old.get("revision", 0) != body["revision"]:
                raise HTTPException(409, "connection_changed")
            record = {"revision": body["revision"] + 1}
            values = {KEY: record}
            if action != "disconnect":
                if importing:
                    proposal = review(body, saved, settings, data, initial[0], identity)
                    if action == "inspect":
                        return proposal
                    if proposal is not None:
                        values[HOUSE] = proposal
                # With no serial number, never mix counters across separate pairings.
                history = identity or uuid4().hex
                values[TOKEN] = token
                record.update(ip=ip, history=history, observe=observe)
            try:
                await storage.set_many(
                    values,
                    remove=() if TOKEN in values else (TOKEN,),
                    expected={
                        k: saved.get(k)
                        for k in (
                            (KEY, HOUSE, BALANCE, "ev.circuit_a", "control.grid_fuse")
                            if importing
                            else (KEY,)
                        )
                    },
                )
            except SettingsConflict:
                raise HTTPException(409, "connection_changed") from None
            try:
                await state.replace_charger(values, initial)
            except Exception:
                restore = {KEY: old or {"revision": 0}}
                if TOKEN in saved:
                    restore[TOKEN] = saved[TOKEN]
                if HOUSE in values and HOUSE in saved:
                    restore[HOUSE] = saved[HOUSE]
                await storage.set_many(
                    restore,
                    remove=tuple(k for k in (TOKEN, HOUSE) if k in values and k not in restore),
                    expected={k: values[k] for k in (KEY, HOUSE) if k in values},
                )
                await state.replace_charger(restore)
                raise HTTPException(503, "monitor_unavailable") from None
            if audit:
                try:
                    await audit.append(
                        datetime.now(UTC).isoformat(),
                        "config_change",
                        "Peblar: " + action,
                        {
                            "actor": getattr(request.scope.get("auth_principal"), "username", None),
                            "observe_read_write": record.get("observe", False),
                        },
                    )
                except Exception:
                    _log.warning("Peblar configuration audit unavailable")
            return {"ok": True}
