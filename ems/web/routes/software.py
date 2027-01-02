"""Authenticated local requests for one verified Core update, plus recovery observations."""

from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from ems.remote.devices import can_manage_phone
from ems.runtime import panel_mail
from ems.runtime.maintenance import mini_is_watching
from ems.web.ratelimit import FixedWindowRateLimiter

PATH = "/api/system/software"
ALERTS = "system.software.alerts"


class Choice(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["check", "schedule", "reschedule", "cancel", "alerts"]
    revision: int = Field(ge=0)
    sequence: str = Field(pattern=r"^(0|[1-9][0-9]{0,18})$")
    at: int = Field(ge=0, le=2**53 - 1)
    confirmed: bool


def managed():
    return os.getenv("EMS_MINI_HANDOVER") == "1" and os.getenv("EMS_CONTAINER_MANAGED") == "1"


def local_admin(request: Request) -> bool:
    who = request.scope.get("auth_principal")
    return bool(
        not request.scope.get("ems_remote")
        and who
        and who.role == "admin"
        and (who.kind == "session" or can_manage_phone(who))
    )


def observe():
    if not managed():
        return {}
    try:
        data = panel_mail.read()
        if 0 <= time.monotonic() - data["received"] <= 25:
            data.pop("received")
            if abs(time.time() - data["observed"]) > 25:
                data.update(enabled=False, health="clock_skew")
            return data
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return {}


def measurements(path, cadence):
    """Report observed sample times only, including the latest long interval, if any."""
    try:
        uri = Path(path).resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=0.1)) as db:
            rows = db.execute("SELECT ts FROM raw_samples ORDER BY ts DESC LIMIT 288")
            times = [int(datetime.fromisoformat(ts).timestamp()) for (ts,) in rows]
        if times:
            gap = next(
                ([a, b] for b, a in zip(times, times[1:], strict=False) if b - a > 1.5 * cadence),
                None,
            )
            return {"sample": times[0], "gap": gap}
    except (OSError, sqlite3.Error, TypeError, ValueError, OverflowError):
        pass
    return {}


def notices(data):
    result = data["result"]
    if result in {
        "rolled_back",
        "recovery_required",
        "window_expired",
        "release_changed",
        "installed",
        "stopped_unverified",
    }:
        text = (
            "De update is geïnstalleerd."
            if result == "installed"
            else "Controleer het resultaat van de update."
        )
        yield "result", f"{result}-{data['revision']}", text
    if data["available"] and not data["planned"]:
        yield "offer", "available-" + data["sequence"], "Er staat een gecontroleerde update klaar."
    if data["health"] == "healthy":
        for event in data["events"]:
            if (
                event["code"] in {"start_limit", "engine_offline", "degraded", "unexpected_exit"}
                and 0 <= time.time() - event["at"] <= 86400
            ):
                yield (
                    "recovery",
                    f"interruption-{event['at']}",
                    "EMS is weer bereikbaar. Bekijk de recente onderbreking.",
                )
                break


class Software:
    def __init__(self):
        self.alerts = False
        self.last = {}
        self.budget = FixedWindowRateLimiter(max_calls=8, window_seconds=60)

    async def monitor(self, notifier):
        while True:
            await asyncio.sleep(15)
            try:
                data = observe()
                if not data or not self.alerts or not notifier:
                    continue
                for category, key, text in notices(data):
                    if self.last.get(category) == key:
                        continue
                    # The notification store persists dedupe keys across restarts.
                    await notifier.send(
                        "software_update",
                        "EMS · Systeem",
                        text + " Open Instellingen → Systeem.",
                        dedupe_key="software-" + key,
                    )
                    self.last[category] = key
            except Exception:
                logging.getLogger(__name__).warning("Software notification unavailable")

    def register(self, app, *, runtime, store, dry_run, settings, audit, backup, zone, cadence=300):
        def watching():
            return bool(dry_run and store and mini_is_watching(str(store.db_path)))

        @app.get(PATH)
        async def software_status(request: Request):
            data = observe()
            admin = local_admin(request)
            safe = await asyncio.to_thread(watching) if data else False
            samples = await asyncio.to_thread(measurements, store.db_path, cadence) if store else {}
            return JSONResponse(
                {
                    **data,
                    **samples,
                    "managed": managed(),
                    "version": app.version,
                    "zone": str(zone),
                    "fresh": bool(data),
                    "watching": safe,
                    "can_manage": admin,
                    "alerts": self.alerts,
                    "tibber": bool(settings.get("ev.tibber_smart_charging")),
                    "nightly": bool(settings.get("strategy.nightly_full")),
                    "last_backup": backup["last_backup_ts"],
                    "backup_ok": backup["last_backup_ok"],
                    "pending": bool(data and panel_mail.pending(data)),
                },
                headers={"Cache-Control": "no-store"},
            )

        @app.post(PATH + "/approval")
        async def software_action(request: Request, choice: Choice):
            if not local_admin(request):
                raise HTTPException(403, "local_admin_required")
            if not self.budget.allow("alerts" if choice.action == "alerts" else "software"):
                raise HTTPException(429, "busy")
            if choice.action == "alerts":
                if not managed() or not runtime:
                    raise HTTPException(409, "unavailable")
                await runtime.set_many({ALERTS: choice.confirmed})
                self.alerts = choice.confirmed
                return {"ticket": ""}
            data = observe()
            if (
                not data
                or choice.revision != data["revision"]
                or choice.sequence != data["sequence"]
            ):
                raise HTTPException(409, "refresh")
            if not choice.confirmed or not data["enabled"] or not data["trusted"]:
                raise HTTPException(403, "approval_required")
            if choice.action in ("schedule", "reschedule"):
                if not data["available"] or not await asyncio.to_thread(watching):
                    raise HTTPException(409, "control_active")
                if choice.at and not time.time() < choice.at <= time.time() + 30 * 86400:
                    raise HTTPException(409, "invalid_time")
                if choice.at:
                    local = datetime.fromtimestamp(choice.at, zone)
                    if local.replace(fold=0).utcoffset() != local.replace(fold=1).utcoffset():
                        raise HTTPException(409, "ambiguous_time")
            try:
                ticket = panel_mail.submit(
                    choice.action, int(choice.sequence), choice.revision, choice.at
                )
            except (OSError, ValueError):
                raise HTTPException(409, "refresh") from None
            await audit(
                "software_request",
                "Requested local software action",
                action=choice.action,
                sequence=choice.sequence,
            )
            return JSONResponse({"ticket": ticket}, status_code=202)
