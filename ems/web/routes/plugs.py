"""Plug measurements never change the controller inputs or expose device credentials."""

from __future__ import annotations

import asyncio
import logging
import secrets
import sqlite3
import time
from datetime import UTC, datetime
from datetime import date as Date
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from ems.consumers import sockets
from ems.consumers.cycle import Cycle
from ems.consumers.plug_history import CATALOG, KINDS, PlugStore
from ems.consumers.plug_model import (
    ACTIONS,
    POWER_SETTINGS,
    SETTINGS,
    SWITCH_ACTIONS,
    AccessDenied,
    NeedsAccess,
    PartialAccess,
    PlugAdapter,
    Reading,
    Refused,
    Resolved,
)
from ems.consumers.shelly import Shelly
from ems.devices import PLATFORMS
from ems.web.authz import Tier, effective_rank, restricted_remote
from ems.web.ratelimit import FixedWindowRateLimiter

_log = logging.getLogger(__name__)


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    action: Literal["discover", "check", "save", "edit", "relink", "remove"]
    platform: Literal["homewizard", "shelly", "matter", "ha"] = "homewizard"
    id: str = Field(default="", max_length=64)
    name: str = Field(default="", max_length=40, pattern=r"^[^\x00-\x1f]*$")
    room: str = Field(default="", max_length=40, pattern=r"^[^\x00-\x1f]*$")
    kind: str = Field(default="other", max_length=24)
    parent: str = Field(default="", max_length=48)
    # Spaces can belong to a password.
    password: Annotated[str, StringConstraints(strip_whitespace=False, max_length=128)] = ""
    # Older apps do not send these. None keeps what was stored.
    purpose: Literal["appliance", "car", "solar"] | None = None
    switching: bool | None = None
    target: str = Field(default="", max_length=64)  # relink: the plug that gets new access
    keep_history: bool = False  # remove: unlink but keep what was measured


class Command(BaseModel):
    """One tap: an action, or one setting that lives in the plug itself."""

    model_config = ConfigDict(extra="forbid", strict=True)
    id: str = Field(max_length=64)
    action: str = Field(default="", max_length=24)
    setting: str = Field(default="", max_length=24)
    value: str = Field(default="", max_length=24)
    confirm: bool = False
    # The first tap on a switch also gives permission for this plug.
    allow: bool = False


def names(platform: str) -> str:
    return PLATFORMS.get(platform, platform)


class Plugs:
    def __init__(self, ctx, legacy):
        self.ctx = ctx
        self.legacy = legacy
        self.store = PlugStore(ctx.store.db_path) if ctx.store else None
        self.lock = asyncio.Lock()
        self.pending = {}
        self.adapters: dict[str, PlugAdapter] = {
            "homewizard": sockets.HomeWizard(),
            "shelly": Shelly(),
            "matter": sockets.Matter(),
            # The live settings dict, so a changed address or token applies at once.
            "ha": sockets.HomeAssistant(getattr(ctx, "settings_cache", {})),
        }
        # Last reading per plug with its extra device data. Shown, never stored.
        self.latest: dict[str, tuple[Reading, datetime]] = {}
        self.purposes: dict[str, tuple[str, str]] = {}  # id -> purpose, platform
        self.in_role = lambda uid: False  # set by the app: EMS calculates with this plug
        self.replaced = None  # set by the app: puts EMS back in Watch only
        self.unchecked: set[str] = set()  # replaced under a role: no answer until a restart
        self.credential_failures = set()
        self.names: dict[str, str] = {}
        self.kinds: dict[str, str] = {}
        self.cycles: dict[str, Cycle] = {}
        self.finished: list[tuple] = []
        self.on_done = None  # set by the app: tells that an appliance is done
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
        if restricted_remote(request) or not self.enabled:
            return False
        p = request.scope.get("auth_principal")
        return (
            effective_rank(p.role, p.kind, p.token_tier) >= int(Tier.ADMIN)
            if p
            else self.legacy(request)
        )

    def address(self, platform, source):
        """Where a plug answers, to match it with a device found on the network."""
        find = getattr(self.adapters[platform], "address", None)
        return find(source) if find else ""

    async def addresses(self):
        """Network addresses of the plugs that are linked already."""
        if not self.enabled:
            return set()
        targets = await asyncio.to_thread(self.store.targets)
        return {self.address(t["platform"], t["source"]) for t in targets} - {""}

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
                self._describe(await asyncio.to_thread(self.store.targets))
                self.ready = True
                return asyncio.create_task(self.run())
            except sqlite3.Error:
                _log.warning("Smart plug storage unavailable")
        return None

    async def secrets(self, targets):
        """Stored access per source. A secret that cannot be read stops only its own plug."""
        result = {}
        for t in targets:
            try:
                result[t["source"]] = await asyncio.to_thread(
                    self.store.credential, t["source"], t["platform"])
            except Exception:
                if t["id"] not in self.credential_failures:
                    _log.warning("Smart plug credentials could not be read")
                self.credential_failures.add(t["id"])
        return result

    async def sample(self, only=None):
        targets = await asyncio.to_thread(self.store.targets)
        readings = {}

        async def group(platform, adapter):
            subset = [t for t in targets
                      if t["platform"] == platform and (only is None or t["id"] == only)]
            linked = await self.secrets(subset)
            if not linked:
                return
            found = await adapter.sample(linked)
            for t in subset:
                value = found.get(t["source"])
                if isinstance(value, AccessDenied):
                    self.credential_failures.add(t["id"])
                elif value is not None:
                    readings[t["id"]] = value
                    self.credential_failures.discard(t["id"])

        await asyncio.gather(
            *(group(*item) for item in self.adapters.items()), return_exceptions=True
        )
        # Commands already hold the write lock. Polling only needs it to publish.
        if only is not None:
            await self._publish(targets, readings)
        else:
            async with self.lock:
                await self._publish(targets, readings)

    async def _hold(self, uid):
        self.latest.pop(uid, None)
        self.credential_failures.add(uid)
        await asyncio.to_thread(self.store.block, uid)
        if self.replaced and await asyncio.to_thread(self.in_role, uid):
            self.unchecked.add(uid)
            await self.replaced()

    async def _publish(self, previous, readings):
        now = datetime.now(UTC)
        asked = {t["id"]: (t["platform"], t["source"]) for t in previous}
        original = {t["id"]: t for t in previous}
        targets = await asyncio.to_thread(self.store.targets)
        accepted = {}
        for t in targets:
            uid = t["id"]
            value = readings.get(uid)
            if t["blocked"]:
                self.credential_failures.add(uid)
                continue
            if value is None or t != original.get(uid):
                continue
            if t["hardware"] and not value.hardware:
                # A missing registry cannot prove or disprove a replacement.
                self.credential_failures.add(uid)
                continue
            changed = t["hardware"] and value.hardware != t["hardware"]
            if changed or self.twin(targets, t["platform"], t["source"], value):
                await self._hold(uid)
                continue
            if value.hardware and not t["hardware"]:
                await asyncio.to_thread(self.store.details, uid, hardware=value.hardware)
                t["hardware"] = value.hardware
            accepted[uid] = value
        readings = accepted
        # The meter thread reads both for the device roles, so replace them in one step.
        self.purposes = {t["id"]: (t["purpose"], t["platform"]) for t in targets}
        self.latest = {
            **{k: v for k, v in self.latest.items() if k in self.purposes},
            **{k: (v, now) for k, v in readings.items()},
        }
        if readings:
            await asyncio.to_thread(self.store.record, readings, now.timestamp(), asked)

        self._finished(targets, readings, now)

    def _describe(self, targets):
        self.names = {t["id"]: t["name"] for t in targets}
        self.kinds = {t["id"]: t["kind"] if t["purpose"] == "appliance" else ""
                      for t in targets}

    def _finished(self, targets, readings, now):
        self._describe(targets)
        self.cycles = {k: v for k, v in self.cycles.items() if k in self.names}
        for uid, value in readings.items():
            cycle = self.cycles.setdefault(uid, Cycle())
            started = cycle.observe(self.kinds[uid], value.watts, now)
            if started:
                self.finished.append((uid, self.names[uid], started))

    async def _tell(self):
        """Outside the lock: a slow push service may not hold up switching a plug."""
        finished, self.finished = self.finished, []
        for item in finished if self.on_done else []:
            try:
                await self.on_done(*item)
            except Exception:
                _log.warning("Appliance notice failed")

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
                    await self._tell()
            except Exception:
                _log.warning("Smart plug sample unavailable")
            await asyncio.sleep(60)

    async def change(self, body, owner):
        platform = body.platform
        now = time.monotonic()
        self.expire()
        adapter = self.adapters[platform]
        targets = await asyncio.to_thread(self.store.targets)
        if body.action == "discover":
            used = {t["source"] for t in targets if t["platform"] == platform}
            # A search for one brand keeps the plugs already listed for another.
            self.pending = {k: v for k, v in self.pending.items()
                            if (v["owner"], v["platform"]) != (owner, platform)}
            mine = [t for t in targets if t["platform"] == platform]
            try:
                found = await adapter.discover(await self.secrets(mine))
            except AccessDenied:
                raise HTTPException(409, "access_denied") from None
            options = []
            for key, entry in list(found.items())[:256]:
                label, reading, locked, detail, other, room = entry
                ident = secrets.token_hex(16)
                # The plug being replaced may be this same one, now without its hub.
                others = [t for t in targets if t["id"] != body.target]
                twin = self.twin(others, platform, key, reading)
                # A linked plug stays selectable, to give it a new password or token.
                self.pending[ident] = dict(
                    platform=platform, source=key, expires=now + 600, owner=owner, token=None
                )
                options.append(
                    dict(
                        id=ident,
                        name=label,
                        used=key in used or twin is not None,
                        watts=reading.watts,
                        kwh=reading.kwh,
                        usable=locked or reading.usable,
                        locked=locked,
                        detail=detail,
                        other=other,
                        room=room[:40],
                        old=reading.old_since(time.time()) is not None,
                        ip=self.address(platform, key),
                        linked=next((t["id"] for t in targets if t["platform"] == platform
                                     and t["source"] == key), ""),
                    )
                )
            return {"options": options}
        if body.action == "remove":
            if await asyncio.to_thread(self.in_role, body.id):
                raise HTTPException(409, "in_role")
            if body.keep_history:
                await asyncio.to_thread(self.store.archive, body.id, time.time())
            else:
                await asyncio.to_thread(self.store.change, body.id, None)
            self.credential_failures.discard(body.id)
            self.latest = {k: v for k, v in self.latest.items() if k != body.id}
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
                entry = next((t for t in targets if t["id"] == body.id), None)
                if entry and entry["blocked"] and body.switching:
                    raise HTTPException(409, "relink_required")
                before = entry["purpose"] if entry else None
                if body.purpose not in (None, before) and await asyncio.to_thread(
                        self.in_role, body.id):
                    raise HTTPException(409, "in_role")
                details = body.model_dump(include={"purpose", "switching"}, exclude_none=True)
                await asyncio.to_thread(self.store.details, body.id, labels=values, **details)
                return {"ok": True}
        item = self.pending.get(body.id)
        if not item or item["owner"] != owner or item["platform"] != platform:
            raise HTTPException(409, "expired")
        source = item["source"]
        current = next(
            (t for t in targets if t["platform"] == platform and t["source"] == source), None)
        if current and body.target != current["id"]:
            raise HTTPException(409, "duplicate")
        if body.target and body.target not in {t["id"] for t in targets}:
            raise HTTPException(409, "expired")
        if body.action == "check" or ("reading" in item and time.time() - item["ts"] > 150):
            try:
                try:
                    found = await adapter.check(source, item["token"], body.password)
                except Resolved as exc:
                    item["token"] = exc.secret
                    if len(exc.sources) > 1:
                        return await self.outlets(targets, platform, exc, owner)
                    source = item["source"] = exc.sources[0]
                    if any(t["platform"] == platform and t["source"] == source for t in targets):
                        raise HTTPException(409, "duplicate") from None
                    found = await adapter.check(source, item["token"], "")
                reading, item["token"] = found
            except PartialAccess as exc:
                item["token"] = exc.secret
                raise HTTPException(503, "unavailable") from None
            except NeedsAccess as exc:
                if body.action != "check":
                    raise HTTPException(409, "expired") from None  # nothing was saved
                return {exc.step: True}
            except Refused as exc:
                raise HTTPException(422, exc.code) from None
            if not reading.usable:
                raise HTTPException(422, "no_measurements")
            others = [t for t in targets if t["id"] != body.target]
            if self.twin(others, platform, source, reading):
                raise HTTPException(409, "duplicate")
            item.update(reading=reading, ts=time.time())
            if body.action == "check":
                # An older value that may have changed since: say when it was measured.
                old = reading.old_since(item["ts"])
                return dict(watts=reading.watts, kwh=reading.kwh,
                            **({"since": old.isoformat()} if old else {}))
        if "reading" not in item or time.time() - item["ts"] > 150:
            raise HTTPException(409, "expired")
        access = (platform, source, item["token"], item["reading"], item["ts"])
        if body.action == "relink":
            if not body.target:
                raise HTTPException(422, "invalid_device")
            uid = body.target
            # Another plug under a device role is a new installation to check first.
            old = next(t for t in targets if t["id"] == uid)
            if old["hardware"] and not item["reading"].hardware:
                raise HTTPException(422, "identity_unverified")
            replacement = (not current or current["blocked"] or (
                current["hardware"] and current["hardware"] != item["reading"].hardware))
            restart = bool(replacement and await asyncio.to_thread(self.in_role, uid))
            if restart:
                # The running process keeps steering, so the new plug may not answer yet.
                self.unchecked.add(uid)
                if self.replaced:
                    await self.replaced()
            await asyncio.to_thread(self.store.relink, uid, *access)
            self.credential_failures.discard(uid)
        else:
            restart = False
            uid = await asyncio.to_thread(
                self.store.save, values, *access, purpose=body.purpose or "appliance",
                switching=bool(body.switching))
        if platform == "shelly":
            # One device has one password. Its other outlets use the new one as well.
            for other in targets:
                if (other["platform"] == platform and other["source"] != source
                        and other["source"].split("/")[0] == source.split("/")[0]
                        and other["id"] != uid):
                    await asyncio.to_thread(
                        self.store.update_credential, other["id"], platform,
                        other["source"], item["token"])
                    self.credential_failures.discard(other["id"])
        self.latest = self.latest | {
            uid: (item["reading"], datetime.fromtimestamp(item["ts"], UTC))}
        self.pending = {
            k: v
            for k, v in self.pending.items()
            if (v["platform"], v["source"]) != (platform, source)
        }
        return {"id": uid, **({"restart_required": True} if restart else {})}

    async def outlets(self, targets, platform, resolved, owner):
        """A device with several outlets, known only after the password. The resident picks one."""
        used = {t["source"]: t["id"] for t in targets if t["platform"] == platform}
        options = []
        for index, source in enumerate(resolved.sources, 1):
            ident = secrets.token_hex(16)
            self.pending[ident] = dict(
                platform=platform, source=source, expires=time.monotonic() + 600, owner=owner,
                token=resolved.secret)
            options.append(dict(
                id=ident, name=f"{names(platform)} · {index}", used=source in used, watts=None,
                kwh=None, usable=True, locked=False, linked=used.get(source, "")))
        return {"options": options}

    @staticmethod
    def twin(targets, platform, source, reading):
        """The same physical plug, already linked through another platform."""
        hardware = reading.details.hardware if reading.details else ""
        return next(
            (t for t in targets
             if hardware and t["hardware"] == hardware and t["platform"] != platform), None)

    async def command(self, body):
        """Switch a plug or change one of its own settings. Always a person, never the planner."""
        targets = await asyncio.to_thread(self.store.targets)
        target = next((t for t in targets if t["id"] == body.id), None)
        if target is None:
            raise HTTPException(404, "missing")
        if target["blocked"]:
            raise HTTPException(409, "relink_required")
        details = self.latest[body.id][0].details if body.id in self.latest else None
        if body.action:
            allowed = details is not None and body.action in details.actions
            powers = body.action in SWITCH_ACTIONS
        else:
            allowed = (
                details is not None and body.setting in details.settings
                and body.value in SETTINGS[body.setting][1]
            )
            # A plug that stays off after a power cut can thaw a freezer too.
            powers = body.setting in POWER_SETTINGS
        if not allowed:
            raise HTTPException(422, "unsupported")
        permit = body.allow and body.action in SWITCH_ACTIONS and not target["switching"]
        if powers and not target["switching"] and not permit:
            raise HTTPException(403, "switching_off")
        risky = (body.action == "turn_off" if body.action
                 else POWER_SETTINGS.get(body.setting) == body.value)
        if risky and not body.confirm:
            raise HTTPException(409, "confirm_required")
        if permit:
            await asyncio.to_thread(self.store.details, body.id, switching=True)
        adapter, source = self.adapters[target["platform"]], target["source"]
        try:
            secret = (await self.secrets([target])).get(source)
            if isinstance(adapter, sockets.Matter) and target["hardware"]:
                live, _ = await adapter.check(source, secret, "")
                if live.hardware != target["hardware"]:
                    raise Refused("identity_changed" if live.hardware else "identity_unverified")
            if isinstance(adapter, sockets.HomeAssistant):
                await adapter.run(source, secret, body.action, expected=target["hardware"])
            elif body.action:
                await adapter.run(source, secret, body.action)
            else:
                await adapter.configure(source, secret, body.setting, body.value)
        except AccessDenied:
            self.credential_failures.add(body.id)
            raise HTTPException(409, "access_denied") from None
        except Refused as exc:
            if exc.code == "identity_changed":
                await self._hold(body.id)
            raise HTTPException(422, exc.code) from None
        what = (ACTIONS[body.action][1] if body.action
                else f"{SETTINGS[body.setting][0][1]}: {SETTINGS[body.setting][1][body.value][1]}")
        if getattr(self.ctx, "audit_store", None) is not None:
            await self.ctx.audit_store.append(
                datetime.now(UTC).isoformat(), "config", f"Smart plug {target['name']}: {what}",
                {"plug": target["name"], "action": body.action, "setting": body.setting,
                 "value": body.value} | ({"switching_allowed": True} if permit else {}))
        # Show the result of the tap, not the state from up to a minute ago.
        try:
            await self.sample(only=body.id)
        except Exception:
            _log.debug("Smart plug reading after a command failed", exc_info=True)
        return {"ok": True}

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
                else {"devices": [], "others": [], "conflict": False}
            )
            for row in [*data["devices"], *data["others"]]:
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
                    owner = getattr(p, "device_id", None) or getattr(p, "token_id", None)
                    return await self.change(body, owner)
                except HTTPException:
                    raise
                except sqlite3.IntegrityError:
                    raise HTTPException(409, "duplicate") from None
                except Exception:
                    raise HTTPException(503, "unavailable") from None

        @router.post("/api/settings/plugs/command")
        async def command(request: Request, body: Command):
            if not self.admin(request):
                raise HTTPException(403, "local_admin_required")
            if bool(body.action) == bool(body.setting):
                raise HTTPException(422, "unsupported")
            if not self.limiter.allow("plugs"):
                raise HTTPException(429, "busy")
            try:
                # Another tap or the minute reading may just be busy: a switch waits for it.
                await asyncio.wait_for(self.lock.acquire(), 5)
            except TimeoutError:
                raise HTTPException(429, "busy") from None
            try:
                return await self.command(body)
            except HTTPException:
                raise
            except Exception:
                raise HTTPException(503, "unavailable") from None
            finally:
                self.lock.release()

        return router
