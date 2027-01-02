"""Device roles: what EMS calculates with, and how far the proof of the new route is.

Choosing is for an administrator at home, signed in with a password, exactly like going live.
Another device for solar or the car puts EMS back in Watch only until the go-live checks pass
again. Nothing changes in the running process: a choice applies at the next start."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from ems.battery_profile import normalize_tower_ips
from ems.consumers.plug_model import production
from ems.control import go_live
from ems.roles import CONFIG_KEY, METER, PLUG, PLUG_MAX_AGE, Config, Roles, fingerprint, sources
from ems.web.authz import Tier, effective_rank
from ems.web.context import AppContext
from ems.web.routes.plugs import Plugs

_log = logging.getLogger(__name__)

SERIALS_KEY = "roles.serials"
# Settings whose change can mean another device for a role, with the meter's own identity check.
_METERS = ("meters.p1_ip", "meters.solar_ip", "meters.car_ip")
_BATTERY = ("battery.indevolt_ip", "battery.indevolt_ips_extra")


class Choice(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    leading: bool
    solar: list[str] = Field(default_factory=lambda: [METER], min_length=1, max_length=8)
    ev: list[str] = Field(default_factory=lambda: [METER], min_length=1, max_length=8)
    confirm: bool = False


def in_role(roles: Roles | None, uid: str) -> bool:
    """A plug EMS calculates with, now or after the next start. Unreadable counts as yes."""
    if roles is None:
        return False
    try:
        stored = Config.parse(roles.state.get(CONFIG_KEY))
    except Exception:
        return True
    key = PLUG + uid
    return any(c.leading and key in (*c.solar, *c.ev) for c in (stored, roles.config))


def assigned(roles: Roles | None, signal: str) -> bool:
    """Whether EMS reads this signal ("solar" or "ev") through a device role."""
    config = roles.config if roles is not None else None
    return bool(config and config.leading and getattr(config, signal))


def plug_watts(plugs: Plugs, now: datetime) -> dict[str, float]:
    """Solar and car plugs that answered recently, in the direction of their role."""
    result = {}
    for uid, (reading, seen) in plugs.latest.items():
        if uid in plugs.unchecked:
            continue
        # A hub can repeat an old value. Its own time counts.
        at = min(seen, reading.at) if reading.at else seen
        purpose = plugs.purposes.get(uid, ("", ""))
        if not -PLUG_MAX_AGE <= now - at <= PLUG_MAX_AGE:
            continue
        value = None
        if purpose[0] == "solar":
            value = production(reading)
        elif purpose[0] == "car":
            value = reading.watts
        if value is not None:
            result[uid] = value
    return result


def _serial(ip: str) -> str:
    from ems.sources.live import _httpx_get

    return str(_httpx_get(f"http://{ip}/api", 4.0).get("serial") or "")


async def serials(settings: Mapping[str, Any],
                  ask: Callable[[str], str] | None = None) -> dict[str, str]:
    """Identity of the meters in use, so a new address for the same meter is not a new meter."""
    found = {}
    for key in _METERS:
        if ip := str(settings.get(key) or "").strip():
            try:
                found[key] = await asyncio.to_thread(ask or _serial, ip)
            except Exception:
                _log.info("device roles: %s did not give its serial number", key)
    return {k: v for k, v in found.items() if v}


async def replaced(roles: Roles | None, settings: Mapping[str, Any], clean: Mapping[str, Any],
                   ask: Callable[[str], str] | None = None) -> bool:
    """True when saving `clean` gives a leading role another device, or none."""
    if roles is None:
        return False
    try:
        stored = Config.parse(await asyncio.to_thread(roles.state.get, CONFIG_KEY)).leading
    except Exception:
        stored = True
    # Switched on but not restarted yet counts too.
    if not (stored or roles.config.leading):
        return False

    def changed(key: str) -> bool:
        old, new = (str(s.get(key) or "").strip() for s in (settings, clean))
        return key in clean and old != new

    if any(changed(k) for k in _BATTERY):
        return True  # the battery interface gives EMS no identity to compare
    moved = [k for k in _METERS if changed(k)]
    if not moved:
        return False
    try:
        known = await asyncio.to_thread(roles.state.get, SERIALS_KEY) or {}
    except Exception:
        known = {}
    now = await serials({k: clean[k] for k in moved}, ask)
    return any(not now.get(k) or now[k] != known.get(k) for k in moved)


async def remember(roles: Roles | None, settings: Mapping[str, Any], *,
                   only_missing: bool = False, ask: Callable[[str], str] | None = None) -> None:
    """Keep the identity of the meters behind the roles. Best effort: without it, a new address
    counts as a new meter."""
    if roles is None:
        return
    try:
        stored = Config.parse(await asyncio.to_thread(roles.state.get, CONFIG_KEY))
        if not stored.leading:
            return
        known = await asyncio.to_thread(roles.state.get, SERIALS_KEY) or {}
        wanted = {k: settings.get(k) for k in _METERS if not (only_missing and known.get(k))}
        found = await serials(wanted, ask)
        # A meter that did not answer now has no identity, rather than that of its predecessor.
        kept = {k: v for k, v in known.items() if k not in wanted}
        await asyncio.to_thread(roles.state.put, SERIALS_KEY, kept | found)
    except Exception:
        _log.warning("device roles: meter identities not stored", exc_info=True)


def settings_fingerprint(settings: Mapping[str, Any]) -> str:
    return fingerprint(*(settings.get(k) for k in _METERS),
                       normalize_tower_ips(*(settings.get(k) for k in _BATTERY)))


def build_router(ctx: AppContext, plugs: Plugs,
                 watch_only: Callable[[], Awaitable[None]]) -> APIRouter:
    router = APIRouter()

    def current() -> Roles | None:
        return getattr(ctx.source, "roles", None)

    def may_choose(request: Request) -> bool:
        if not plugs.admin(request):
            return False
        p = request.scope.get("auth_principal")
        rank = effective_rank(p.role, p.kind, p.token_tier) if p else None
        return go_live.actor_may_go_live(p, admin_rank=int(Tier.ADMIN), rank=rank)

    async def options() -> dict[str, list[dict[str, Any]]]:
        linked = await asyncio.to_thread(plugs.store.targets) if plugs.store and plugs.enabled \
            else []
        result = {}
        for role, purpose, attribute in (("solar", "solar", "solar"), ("ev", "car", "car")):
            own = [{"key": METER, "name": ""}] if getattr(ctx.source, attribute, None) else []
            choices: list[dict[str, Any]] = list(own)
            for t in linked:
                if t["purpose"] != purpose:
                    continue
                issue = None
                if any(
                    t["hardware"] and t["hardware"] == other["hardware"]
                    and t["platform"] != other["platform"] for other in linked
                ):
                    issue = "duplicate_link"
                elif t["blocked"]:
                    issue = "relink_required"
                elif not t["power"]:
                    issue = "power_required"
                choices.append({"key": PLUG + t["id"], "name": t["name"], "issue": issue})
            result[role] = choices
        return result

    async def saved(roles: Roles) -> Config | None:
        try:
            return Config.parse(await asyncio.to_thread(roles.state.get, CONFIG_KEY))
        except Exception:
            return None

    @router.get("/api/roles")
    async def get_roles(request: Request) -> dict[str, Any]:
        roles = current()
        if roles is None:
            return {"available": False, "editable": False}
        chosen = await saved(roles)
        return {
            "available": True, "editable": may_choose(request), **roles.report(),
            "options": await options(),
            "chosen": chosen.dump() if chosen else None,
            "pending": roles.broken or chosen != roles.config,
        }

    @router.post("/api/settings/roles")
    async def choose(request: Request, body: Choice) -> dict[str, Any]:
        if not may_choose(request):
            raise HTTPException(403, "local_admin_required")
        # No plug may be removed, reassigned or replaced between validation and save.
        async with plugs.lock:
            roles, wanted, moved = await save_choice(body)
        await remember(roles, ctx.settings_cache)
        if ctx.audit_store is not None:
            p = request.scope.get("auth_principal")
            await ctx.audit_store.append(
                datetime.now(UTC).isoformat(), "config_change",
                "Device roles changed" + (", back to Watch only" if moved else ""),
                {**wanted.dump(), "watch_only": moved, "actor": getattr(p, "username", None)})
        return {"restart_required": True, "watch_only": moved}

    async def save_choice(body: Choice) -> tuple[Roles, Config, bool]:
        roles = current()
        if roles is None:
            raise HTTPException(409, "unavailable")
        try:
            wanted = Config(body.leading, sources(body.solar), sources(body.ev))
        except ValueError:
            raise HTTPException(422, "invalid_source") from None
        # The stored choice counts, not the running one: two saves before a restart must not skip
        # the go-live check. An unreadable choice is always a change.
        before = await saved(roles)
        now = datetime.now(UTC)
        if wanted.leading and not (before and before.leading) and not roles.evidence.passed(now):
            raise HTTPException(409, "not_proven")
        # The proof belongs to the devices this process reads, not to ones saved since.
        if (wanted.leading and roles.identity
                and roles.identity != settings_fingerprint(ctx.settings_cache)):
            raise HTTPException(409, "restart_first")
        default = Config()
        if not wanted.leading and (wanted.solar, wanted.ev) != (default.solar, default.ev):
            raise HTTPException(422, "invalid_source")
        offered = await options()
        for role, chosen in (("solar", wanted.solar), ("ev", wanted.ev)):
            for option in offered[role]:
                if option["key"] in chosen and option.get("issue"):
                    raise HTTPException(422, option["issue"])
            known = {o["key"] for o in offered[role]}
            if chosen == (METER,):
                known.add(METER)  # default for homes without a dedicated meter
            if not set(chosen) <= known:
                raise HTTPException(422, "invalid_source")
        # A restored preference has no authority until re-proven and confirmed.
        if before and not before.leading:
            before = default
        moved = before is None or (before.solar, before.ev) != (wanted.solar, wanted.ev)
        if moved and not body.confirm:
            raise HTTPException(409, "confirm_required")
        if moved:
            await watch_only()  # first, so a failure below leaves EMS on the safe side
        await asyncio.to_thread(roles.state.put, CONFIG_KEY, wanted.dump())
        roles.pending = roles.broken or wanted != roles.config
        return roles, wanted, moved

    return router
