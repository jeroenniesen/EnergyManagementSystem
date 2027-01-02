"""POST /api/settings/devices: name, room, messages, switch guard and the extra energy meters.

One small change at a time, saved at once. Nothing here writes to a device."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from copy import deepcopy
from datetime import datetime
from typing import Any, Literal

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from ems.consumers.plug_model import usual_guard
from ems.house_devices import (
    HOUSE,
    KEY,
    LABELLED,
    MEASURES,
    HouseDevices,
    can_be_done,
    nodes_of,
    with_choice,
)
from ems.house_layout import Layout
from ems.sources import submeter
from ems.storage.settings import SettingsConflict
from ems.web.authz import Tier, effective_rank, restricted_remote
from ems.web.routes.house_import import linked_addresses

ROLE_KEYS = ("meters.solar_ip", "meters.car_ip")


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    action: Literal["label", "alert", "measures", "guard", "replace", "remove"]
    id: str = Field(min_length=1, max_length=80)
    name: str | None = Field(default=None, min_length=1, max_length=40, pattern=r"^[^\x00-\x1f]*$")
    room: str | None = Field(default=None, max_length=40, pattern=r"^[^\x00-\x1f]*$")
    alert: Literal["offline", "done"] = "offline"
    on: bool = False
    measures: str = Field(default="", max_length=12)
    guard: Literal["direct", "ask", "locked"] = "ask"
    ip: str = Field(default="", max_length=15)


def may_manage(request: Request, legacy: Callable[[Request], bool]) -> bool:
    if restricted_remote(request):
        return False
    p = request.scope.get("auth_principal")
    if p is None:
        return legacy(request)
    return effective_rank(p.role, p.kind, p.token_tier) >= int(Tier.ADMIN)


def _relabel(record: dict, uid: str, body: Change) -> dict:
    result = deepcopy(record)
    for node in nodes_of(result, uid):
        if body.name is not None:
            node["name"] = body.name
            if node.get("source") in (result.get("meters") or {}):
                result["meters"][node["source"]]["name"] = body.name
        if body.room is not None:
            node["location"] = body.room
    return result


def _charger_below(nodes: list[dict], meter: str) -> bool:
    above = {n["id"]: n.get("parent") for n in nodes}
    for node in nodes:
        at = node["id"] if node["kind"] == "charger" else None
        while at:
            if at == meter:
                return True
            at = above.get(at)
    return False


def _without(record: dict, uid: str) -> dict:
    """Take one meter out. What hung under it moves to where the meter was."""
    result = deepcopy(record)
    for version in ("active", "draft"):
        nodes = (result.get(version) or {}).get("nodes", [])
        gone = next((n for n in nodes if "meter-" + n["id"] == uid), None)
        if gone is None:
            continue
        source = gone.get("source")
        if any(n.get("scope") == gone["id"] or (source and n is not gone and source in
               (n.get("source"), n.get("witness"))) for n in nodes):
            raise HTTPException(409, "in_use")
        # The limit of this group also limits the charging advice. Never lift it unnoticed.
        if gone.get("limits") and _charger_below(nodes, gone["id"]):
            raise HTTPException(409, "in_use")
        nodes.remove(gone)
        # Forget its address too, so the same meter can be added again later.
        result["meters"].pop(source, None)
        for node in nodes:
            if node.get("parent") == gone["id"]:
                node["parent"] = gone["parent"]
    return result


def build_router(
    house: HouseDevices,
    plugs: Any,
    audit: Any,
    now_utc: Callable[[], datetime],
    legacy: Callable[[Request], bool],
    activated: Callable[[Layout], None],
    pairing: Callable[[Request], bool],
) -> APIRouter:
    router = APIRouter()

    async def replace(request: Request, record: dict, values: dict, body: Change) -> dict:
        """The same place in the house, measured by another meter or on a new address."""
        # Without accounts this needs the token of EMS, like linking a meter does.
        if (not getattr(request.app.state, "installation_live", False)
                or not may_manage(request, pairing)):
            raise HTTPException(403, "local_admin_required")
        old = next((m for m in house.meters() if m["uid"] == body.id), None)
        if old is None:
            raise HTTPException(404, "missing")
        # A meter that only an older layout remembers is free to use again.
        others = {m["source"]: m for m in house.meters() if m["uid"] != body.id}
        roles = linked_addresses({k: v for k, v in values.items() if k != HOUSE}, house.settings)
        if body.ip in roles | {m["ip"] for m in others.values()}:
            raise HTTPException(409, "already_used")
        try:
            source, _, _ = await asyncio.wait_for(asyncio.to_thread(submeter.read, body.ip), 5)
            keys = [await asyncio.wait_for(asyncio.to_thread(submeter.configured_key, ip), 5)
                    for k in ROLE_KEYS if (ip := house.settings.get(k))]
        except (ValueError, httpx.HTTPError, TimeoutError, RecursionError, OSError):
            raise HTTPException(422, "meter_unavailable") from None
        if source in keys or source in others:
            raise HTTPException(409, "already_used")
        result = deepcopy(record)
        entry = result["meters"].pop(old["source"])
        result["meters"][source] = entry | {"ip": body.ip}
        for version in ("active", "draft", "previous"):
            for node in (result.get(version) or {}).get("nodes", []):
                for field in ("source", "witness"):
                    if node.get(field) == old["source"]:
                        node[field] = source
        return result

    def known(uid: str) -> bool:
        return (uid in LABELLED or any(m["uid"] == uid for m in house.meters())
                or (uid.startswith("plug-") and uid[5:] in plugs.names))

    async def change(request: Request, body: Change) -> None:
        values = await house.refresh()
        record, care = house.house, house.care
        if not known(body.id):
            raise HTTPException(404, "missing")
        extra = body.id.startswith("meter-")
        if body.action == "alert":
            if body.alert == "done" and not (
                body.id.startswith("plug-") and can_be_done(plugs.kinds.get(body.id[5:], ""))
            ):
                raise HTTPException(422, "unsupported")
            # An outage from before this moment belongs to the previous choice.
            care = with_choice(care, body.id, **{
                body.alert: body.on, body.alert + "_since": now_utc().isoformat()})
        elif body.action == "guard":
            if not body.id.startswith("plug-"):
                raise HTTPException(422, "unsupported")
            # The usual choice is not stored, so it follows another kind of appliance.
            # Read it here: the names and kinds in memory are only refreshed every minute.
            plug = next((t for t in await asyncio.to_thread(plugs.store.targets)
                         if t["id"] == body.id[5:]), None)
            appliance = plug and plug["purpose"] == "appliance"
            usual = usual_guard(plug["kind"] if appliance else "other")
            care = with_choice(care, body.id, guard="" if body.guard == usual else body.guard)
        elif body.action == "measures":
            if not extra or body.measures not in MEASURES:
                raise HTTPException(422, "unsupported")
            care = with_choice(care, body.id, measures=body.measures)
        elif body.action == "label":
            # A plug keeps its name with its own measurements (/api/settings/plugs).
            if body.id.startswith("plug-") or (body.name is None and body.room is None):
                raise HTTPException(422, "unsupported")
            record = _relabel(record, body.id, body)
            said = body.model_dump(include={"name", "room"}, exclude_none=True)
            care = with_choice(care, body.id, **said)
        elif not extra:
            raise HTTPException(422, "unsupported")
        elif body.action == "replace":
            record = await replace(request, record, values, body)
        else:
            record = _without(record, body.id)
            care = {k: v for k, v in care.items() if k != body.id}
        updates: dict[str, Any] = {KEY: care} if care != house.care else {}
        if record != house.house:
            # An open drawing must load again instead of putting the old layout back.
            updates[HOUSE] = {**record, "revision": record.get("revision", 0) + 1}
        if not updates:
            return
        try:
            await house.storage.set_many(updates, expected={k: values.get(k) for k in updates})
        except SettingsConflict:
            raise HTTPException(409, "changed_elsewhere") from None
        await house.refresh()
        if HOUSE in updates and record.get("active"):
            activated(Layout.model_validate(record["active"]))
        if audit is not None:
            await audit.append(
                now_utc().isoformat(), "config_change", "Device: " + body.action,
                {"keys": list(updates), "device": body.id,
                 "actor": getattr(request.scope.get("auth_principal"), "username", None)})

    lock = asyncio.Lock()

    @router.post("/api/settings/devices")
    async def update(request: Request, body: Change) -> dict:
        if not may_manage(request, legacy):
            raise HTTPException(403, "admin_required")
        if house.storage is None:
            raise HTTPException(503, "storage_unavailable")
        async with lock:
            await change(request, body)
        return {"ok": True}

    return router
