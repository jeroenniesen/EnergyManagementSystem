"""Plug measurements never change the controller inputs or expose device credentials."""

from __future__ import annotations

import asyncio
import logging
import secrets
import sqlite3
import time
from datetime import date as Date
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from ems.consumers import sockets
from ems.consumers.plug_history import CATALOG, KINDS, PlugStore
from ems.web.authz import Tier, effective_rank
from ems.web.ratelimit import FixedWindowRateLimiter

_log = logging.getLogger(__name__)


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    action: Literal["discover", "check", "save", "edit", "remove"]
    platform: Literal["homewizard", "matter", "ha"] = "homewizard"
    id: str = Field(default="", max_length=64)
    name: str = Field(default="", max_length=40, pattern=r"^[^\x00-\x1f]*$")
    room: str = Field(default="", max_length=40, pattern=r"^[^\x00-\x1f]*$")
    kind: str = Field(default="other", max_length=24)
    parent: str = Field(default="", max_length=48)


class Plugs:
    def __init__(self, ctx, legacy):
        self.ctx = ctx
        self.legacy = legacy
        self.store = PlugStore(ctx.store.db_path) if ctx.store else None
        self.lock = asyncio.Lock()
        self.pending = {}
        self.addresses = {}
        self.credential_failures = set()
        self.limiter = FixedWindowRateLimiter(max_calls=40, window_seconds=60)
        self.ready = False

    @property
    def enabled(self):
        # Match the live device gate in ems.connection. Never discover on a demo LAN.
        settings = self.ctx.settings_cache
        return self.ready and bool(
            settings.get("connection.use_live_devices") and settings.get("meters.p1_ip")
        )

    def admin(self, request):
        if request.scope.get("ems_remote") or not self.enabled:
            return False
        p = request.scope.get("auth_principal")
        return (
            effective_rank(p.role, p.kind, p.token_tier) >= int(Tier.ADMIN)
            if p
            else self.legacy(request)
        )

    def parents(self):
        layout = self.ctx.house_layout
        return (
            [
                dict(id=n.id, name=n.name or n.location or n.id)
                for n in layout.nodes
                if n.kind == "meter"
            ]
            if layout
            else []
        )

    async def start(self):
        if self.store and self.ctx.dev_mode == "live":
            try:
                await asyncio.to_thread(self.store.init)
                self.ready = True
                return asyncio.create_task(self.run())
            except sqlite3.Error:
                _log.warning("Smart plug storage unavailable")
        return None

    async def sample(self):
        targets = await asyncio.to_thread(self.store.targets)
        if not targets:
            return
        readings = {}

        async def group(platform):
            subset = [t for t in targets if t["platform"] == platform]
            if not subset:
                return
            if platform != "homewizard":
                found = await sockets.catalog(platform, self.ctx.settings_cache)
                for t in subset:
                    if t["source"] in found:
                        readings[t["id"]] = found[t["source"]][1]
                return
            if any(t["source"] not in self.addresses for t in subset):
                self.addresses.update(await asyncio.to_thread(sockets.sockets))
            sem = asyncio.Semaphore(5)

            async def poll(target):
                serial = target["source"]
                async with sem:
                    try:
                        token = await asyncio.to_thread(self.store.credential, serial)
                    except Exception:
                        if target["id"] not in self.credential_failures:
                            _log.warning("Smart plug credentials could not be read")
                        self.credential_failures.add(target["id"])
                        return
                    self.credential_failures.discard(target["id"])
                    try:
                        if token and serial in self.addresses:
                            readings[target["id"]] = await sockets.wizard(
                                self.addresses[serial], serial, token
                            )
                    except Exception:
                        self.addresses.pop(serial, None)

            await asyncio.gather(*(poll(t) for t in subset))

        await asyncio.gather(
            *(group(p) for p in ("homewizard", "matter", "ha")), return_exceptions=True
        )
        await asyncio.to_thread(self.store.record, readings, time.time())

    def expire(self):
        now = time.monotonic()
        self.pending = {k: v for k, v in self.pending.items() if v["expires"] > now}

    async def run(self):
        while True:
            try:
                if not self.lock.locked():
                    self.expire()
                if self.enabled:
                    await self.sample()
            except Exception:
                _log.warning("Smart plug sample unavailable")
            await asyncio.sleep(60)

    async def change(self, body, owner):
        platform = body.platform
        now = time.monotonic()
        self.expire()
        if body.action == "discover":
            targets = await asyncio.to_thread(self.store.targets)
            used = {t["source"] for t in targets if t["platform"] == platform}
            self.pending = {k: v for k, v in self.pending.items() if v["owner"] != owner}
            if platform == "homewizard":
                self.addresses.update(await asyncio.to_thread(sockets.sockets))
                found = {
                    x: ("Energy Socket · " + x[-4:].upper(), sockets.Reading())
                    for x in self.addresses
                }
            else:
                found = await sockets.catalog(platform, self.ctx.settings_cache)
            options = []
            for key, (label, reading) in list(found.items())[:256]:
                ident = secrets.token_hex(16)
                if key not in used:
                    self.pending[ident] = dict(
                        platform=platform, source=key, expires=now + 600, owner=owner, token=None
                    )
                options.append(
                    dict(
                        id=ident,
                        name=label,
                        used=key in used,
                        watts=reading.watts,
                        kwh=reading.kwh,
                        usable=platform == "homewizard" or reading.usable,
                    )
                )
            return {"options": options}
        if body.action == "remove":
            await asyncio.to_thread(self.store.change, body.id, None)
            self.credential_failures.discard(body.id)
            return {"ok": True}
        if body.action in ("save", "edit"):
            if (
                not body.name
                or body.kind not in KINDS
                or (body.parent and body.parent not in {n["id"] for n in self.parents()})
            ):
                raise HTTPException(422, "invalid_device")
            values = (body.name, body.kind, body.room, body.parent)
            if body.action == "edit":
                await asyncio.to_thread(self.store.change, body.id, values)
                return {"ok": True}
        item = self.pending.get(body.id)
        if not item or item["owner"] != owner or item["platform"] != platform:
            raise HTTPException(409, "expired")
        source = item["source"]
        if any(
            t["platform"] == platform and t["source"] == source
            for t in await asyncio.to_thread(self.store.targets)
        ):
            raise HTTPException(409, "duplicate")
        if body.action == "check" or ("reading" in item and time.time() - item["ts"] > 150):
            if platform == "homewizard":
                ip = self.addresses[source]
                if not item["token"]:
                    item["token"] = await sockets.wizard(ip, source)
                if not item["token"]:
                    return {"confirm": True}
                reading = await sockets.wizard(ip, source, item["token"])
            else:
                reading = (await sockets.catalog(platform, self.ctx.settings_cache))[source][1]
            if not reading.usable:
                raise HTTPException(422, "no_measurements")
            item.update(reading=reading, ts=time.time())
            if body.action == "check":
                return dict(watts=reading.watts, kwh=reading.kwh)
        if "reading" not in item or time.time() - item["ts"] > 150:
            raise HTTPException(409, "expired")
        uid = await asyncio.to_thread(
            self.store.save, values, platform, source, item["token"], item["reading"], item["ts"]
        )
        self.pending = {
            k: v
            for k, v in self.pending.items()
            if (v["platform"], v["source"]) != (platform, source)
        }
        return {"id": uid}

    def router(self):
        router = APIRouter()

        @router.get("/api/plugs")
        async def report(
            request: Request,
            period: Literal["now", "day", "week", "month", "year"] = "day",
            date: Date | None = None,
        ):
            if date and not 2000 <= date.year <= 2099:
                raise HTTPException(422, "invalid_date")
            editable = self.admin(request)
            data = (
                await asyncio.to_thread(
                    self.store.report, datetime.now(self.ctx.site_tz), period, date
                )
                if self.enabled
                else {"devices": [], "conflict": False}
            )
            for row in data["devices"]:
                row["credential_error"] = row["id"] in self.credential_failures
            return dict(
                **data, editable=editable, parents=self.parents() if editable else [], kinds=CATALOG
            )

        @router.post("/api/settings/plugs")
        async def update(request: Request, body: Change):
            if not self.admin(request):
                raise HTTPException(403, "local_admin_required")
            if self.lock.locked() or not self.limiter.allow("plugs"):
                raise HTTPException(429, "busy")
            p = request.scope.get("auth_principal")
            async with self.lock:
                try:
                    return await self.change(body, getattr(p, "token_id", None))
                except HTTPException:
                    raise
                except sqlite3.IntegrityError:
                    raise HTTPException(409, "duplicate") from None
                except Exception:
                    raise HTTPException(503, "unavailable") from None

        return router
