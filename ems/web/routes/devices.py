"""GET /api/devices: every device in one list, from values EMS already has.

Opening this screen must not cost a device or vendor request, so the router only gets caches and
local database reads. It deliberately has no access to `_current_sample` or `_current_towers`,
which refresh their cache from the hardware."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Request

from ems import cars, devices
from ems.consumers.selection import INTEGRATION_DEVICE_ID_KEYS, opted_in_ids
from ems.house_devices import LABELLED, HouseDevices, can_be_done
from ems.roles import CONFIG_KEY, METER, PLUG, Config
from ems.web.context import AppContext
from ems.web.routes.car import car_soc_estimate
from ems.web.routes.plugs import Plugs

_log = logging.getLogger(__name__)


def _roles(source: Any, live: bool) -> set[str]:
    """Which meters this process really reads. The demo source stands in for all of them."""
    optional = {"solar", "car", "battery"}
    return {"grid"} | {r for r in optional if not live or getattr(source, r, None) is not None}


async def _car(ctx: AppContext, now: datetime) -> dict | None:
    """Same order as the Car screen: linked car first, then the level the resident entered."""
    settings = ctx.settings_cache
    if not settings.get("ev.advice_enabled"):
        return None
    model = cars.by_id(str(settings.get("ev.car_id") or ""))
    name = f"{model.brand} {model.model}" if model else ""
    anchor = await ctx.store.get_car_soc_anchor() if ctx.store is not None else None
    soc, issue = ctx.vehicle.snapshot(now, anchor) if ctx.vehicle else (None, None)
    if soc is None and anchor is not None and not issue:
        soc = await car_soc_estimate(ctx, now, anchor_pct=anchor[0], anchor_ts=anchor[1])
        soc = soc and soc | {"estimated": True}
    return devices.car(name, soc, now, getattr(ctx.vehicle, "latest", None))


async def source_changes(source, plugs: Plugs) -> list[dict]:
    """Pending changes for the device overview. Never send hardware identifiers."""
    roles = getattr(source, "roles", None)
    if roles is None or roles.broken or not roles.pending:
        return []
    chosen = Config.parse(await asyncio.to_thread(roles.state.get, CONFIG_KEY))
    linked = await asyncio.to_thread(plugs.store.targets) if plugs.store and plugs.enabled else []
    names = {PLUG + t["id"]: t["name"] for t in linked}

    def labels(keys, meter):
        result = []
        for key in keys:
            if key == METER:
                if getattr(source, meter, None) is not None:
                    result.append(devices.words("De ingestelde meter", "The configured meter"))
            elif key in names:
                result.append(devices.words(names[key], names[key]))
            else:
                result.append(devices.words("Bron ontbreekt", "Source missing"))
        return result

    changes = []
    for role, meter in (("solar", "solar"), ("ev", "car")):
        active = getattr(roles.config, role) if roles.config.leading else (METER,)
        saved = getattr(chosen, role) if chosen.leading else (METER,)
        if set(active) != set(saved):
            changes.append(dict(role=role, active=labels(active, meter),
                                saved=labels(saved, meter)))
    return changes


def _personal(house: HouseDevices, found: list[dict], now: datetime) -> None:
    """What the resident chose: names, rooms, messages, and the meters they added."""
    place = next((i for i, d in enumerate(found) if d["kind"] in ("car", "appliance", "plug")),
                 len(found))
    found[place:place] = devices.extra_meters(house.meters(), house.latest, house.models, now)
    for d in found:
        if d["id"] in LABELLED:
            name, room = house.label(d["id"], d["brand"])
            if name:
                d["name"] = devices.words(name, name)
            d["room"] = room
        if d["kind"] in ("car", "appliance"):
            continue
        if d["kind"] == "plug":
            devices.guarded(d, house.choice(d["id"]).get("guard", ""))
        d["alerts"] = {"offline": house.tells(d["id"])}
        if can_be_done(d.get("appliance", "")) and d.get("purpose") == "appliance":
            d["alerts"]["done"] = house.tells(d["id"], "done")


def build_router(
    ctx: AppContext,
    plugs: Plugs,
    towers: Callable[[], tuple[list | None, datetime | None]],
    now_utc: Callable[[], datetime],
    driver: Callable[[], Any] = lambda: None,
    house: HouseDevices | None = None,
    manage: Callable[[Request], bool] = lambda request: False,
) -> APIRouter:
    router = APIRouter()

    @router.get("/api/devices")
    async def get_devices(request: Request) -> dict:
        now = now_utc()
        live = hasattr(ctx.source, "read_sample")
        observation = devices.newest(
            (ctx.house_observations or {}).get("house_observation"),
            ctx.recorder.latest if ctx.recorder else None,
        )
        found = devices.metered(
            observation, _roles(ctx.source, live), towers(), now, live=live,
            payloads=getattr(ctx.source, "payloads", None),
            probed=getattr(driver(), "probed", None),
            own=bool(getattr(getattr(ctx.source, "roles", None), "config", None)
                     and ctx.source.roles.config.leading))

        monitor = getattr(request.app.state, "charger", None)
        if monitor is not None:
            snapshot = monitor.snapshot(now, ctx.settings_cache)
            found.append(devices.charger(snapshot, monitor.latest, now))
            meter = next((d for d in found if d["id"] == "car-meter"), None)
            if meter:  # one charger at home is one device, with its own meter inside
                found.remove(meter)
                found[-1]["parts"] = [meter | {
                    "name": devices.words("Controlemeter", "Check meter")}]
        # A database problem in one of these must not hide the meters above.
        try:
            car = await _car(ctx, now)
            found += [car] if car else []
        except Exception:
            _log.warning("devices: car unavailable", exc_info=True)
        chosen = {
            (integration, uid)
            for integration in INTEGRATION_DEVICE_ID_KEYS
            for uid in opted_in_ids(ctx.settings_cache, integration)
        }
        found += devices.appliances(ctx.consumers_seen, chosen, now)
        try:
            if plugs.enabled and plugs.store:
                report = await asyncio.to_thread(
                    plugs.store.report, now.astimezone(ctx.site_tz), "day")
                rows = [*report["devices"], *report["others"]]
                for row in rows:
                    row["credential_error"] = row["id"] in plugs.credential_failures
                found += devices.plugs(rows, now, plugs.latest)
        except Exception:
            _log.warning("devices: smart plugs unavailable", exc_info=True)
        if house is not None:
            try:
                await house.refresh()
                _personal(house, found, now)
            except Exception:
                _log.warning("devices: names and messages unavailable", exc_info=True)
        changes = []
        try:
            changes = await source_changes(ctx.source, plugs)
        except Exception:
            _log.warning("devices: source changes unavailable", exc_info=True)
        return {
            "source_changes": changes,
            "as_of": now.isoformat(),
            "demo": not live,
            # Settings and switching only at home, for an administrator.
            "editable": plugs.admin(request),
            # Names, rooms and messages: an administrator, also without plugs.
            "manage": house is not None and house.storage is not None and manage(request),
            # Chosen appliances that no screen has read since EMS started.
            "appliances_pending": bool(chosen) and ctx.consumers_seen is None,
            "devices": found,
        }

    return router
