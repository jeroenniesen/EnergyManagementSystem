"""Local installation editor. No controller, actuator or settings side effects on preview."""

import asyncio
from datetime import UTC, datetime

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import ValidationError

from ems.house_layout import BALANCE, KEY, Change, Layout, assess, readings, seed
from ems.sources import submeter
from ems.storage.settings import SettingsConflict
from ems.url_safety import normalize_private_ipv4
from ems.web.authz import Tier, effective_rank, restricted_remote
from ems.web.routes import home_journey, peblar
from ems.web.routes.consumers import gather_consumers
from ems.web.routes.house_import import meter_record, reserved


def _reconcile(layout, previous, flag):
    """Preserve unrelated edits when Energy meters changed on another screen."""
    cars = [n for n in layout.nodes if n.kind == "charger"]
    if len(cars) == 1 and previous != flag:
        cars[0].balancing = flag
        cars[0].scope = "grid" if flag else ""


def build_router(
    settings,
    storage,
    audit,
    sample,
    cache,
    appliances,
    now_utc,
    *,
    legacy_authorized,
    activated=None,
    legacy_pairing=None,
    read_battery=None,
):
    router = APIRouter()
    lock = asyncio.Lock()

    def _admin(request):
        p = request.scope.get("auth_principal")
        if p is None:
            return legacy_authorized(request)
        return effective_rank(p.role, p.kind, p.token_tier) >= int(Tier.ADMIN)

    def can_pair(request):
        if restricted_remote(request):
            return False
        if request.scope.get("auth_principal") is None:
            return legacy_pairing is not None and legacy_pairing(request)
        return _admin(request)

    async def evidence(request, fresh=False):
        # A shared sample can be a minute old. Confirming a layout compares meters with each
        # other, so read the house again next to the charger instead of refusing the layout.
        at = cache.get("at")
        if fresh and at is not None and (now_utc() - at).total_seconds() > 5:
            cache["at"] = None
        devices = (
            await asyncio.to_thread(gather_consumers, appliances, settings)
            if appliances
            else {"devices": []}
        )
        await asyncio.to_thread(sample, now_utc())
        now = now_utc()
        monitor = getattr(request.app.state, "charger", None)
        meter = monitor.snapshot(now, settings) if monitor else {}
        power, labels, at = readings(cache, meter, devices["devices"], now)
        return {
            "power": power,
            "labels": labels,
            "at": at,
            "charger": meter.get("label"),
            "meter_state": meter.get("state"),
            "fuse": settings.get("control.grid_fuse", "unset"),
            "editable": _admin(request) and storage is not None,
        }

    peblar.register(router, storage, audit, can_pair, settings, evidence, lock)

    role_cache = {}

    async def reserved_keys(*, fresh=False):
        # A P1 is never a kWh meter. Compare serials of the dedicated kWh roles.
        roles = [settings.get(k) for k in ("meters.solar_ip", "meters.car_ip")]

        async def key(ip):
            now = asyncio.get_running_loop().time()
            known, at = role_cache.get(ip, (None, 0))
            if known and not fresh and now - at < 30:
                return known
            try:
                current = await asyncio.wait_for(asyncio.to_thread(submeter.configured_key, ip), 4)
                role_cache[ip] = current, now
                return current
            except (ValueError, httpx.HTTPError, TimeoutError, RecursionError, OSError):
                return None if fresh else known

        identities = await asyncio.gather(*(key(ip) for ip in roles if ip))
        return set(identities)

    async def meter(request, body):
        if not can_pair(request) or not getattr(request.app.state, "installation_live", False):
            raise HTTPException(403, "local_admin_required")
        data = await evidence(request)
        try:
            reading = await asyncio.wait_for(asyncio.to_thread(submeter.inspect, body.get("ip")), 5)
        except (ValueError, httpx.HTTPError, TimeoutError, RecursionError):
            raise HTTPException(422, "meter_unavailable") from None
        roles = await reserved_keys(fresh=True)
        if None in roles:
            raise HTTPException(424, "check_existing_meters")
        if reading[0] in roles:
            raise HTTPException(409, "already_used")
        async with lock:
            values = await storage.all()
            result = meter_record(body, values, settings, data, reading)
            if body["action"] == "meter_preview":
                return result
            try:
                await storage.set_many(
                    {KEY: result},
                    expected={
                        k: values.get(k)
                        for k in (KEY, BALANCE, "meters.p1_ip", "meters.solar_ip", "meters.car_ip")
                    },
                )
            except SettingsConflict:
                raise HTTPException(409, "layout_changed") from None
        if audit:
            await audit.append(
                now_utc().isoformat(),
                "config_change",
                "House meter: draft",
                {"actor": getattr(request.scope.get("auth_principal"), "username", None)},
            )
        return {"ok": True}

    async def device_check(request, body):
        """Read one HomeWizard meter before anything is saved. First-time setup may use it too."""
        owner = (getattr(request.scope.get("auth_principal"), "kind", None) == "session"
                 or request.scope.get("ems_phone_management") is True)
        live = getattr(request.app.state, "installation_live", False)
        if not can_pair(request) or not (live or owner):
            raise HTTPException(403, "local_admin_required")
        kind = body.get("kind")
        if kind not in ("p1", "kwh"):
            raise HTTPException(422, "invalid_device")
        try:
            source, model, watts = await asyncio.wait_for(
                asyncio.to_thread(submeter.inspect, body.get("ip"), kind=kind), 5
            )
        except (ValueError, httpx.HTTPError, TimeoutError, RecursionError):
            raise HTTPException(422, "meter_unavailable") from None
        used = ""
        if kind == "kwh":
            values = await storage.all()
            if source in values.get(KEY, {}).get("meters", {}):
                used = "house"
            elif settings.get("connection.use_live_devices"):
                for role in ("solar", "car"):
                    if settings.get("meters." + role + "_ip") == body["ip"]:
                        used = role
        return {"source": source, "model": model, "watts": watts, "used": used}

    async def add_reading(data, source, item):
        data["labels"][source] = item["name"]
        if not data["at"] or reserved(settings, item["ip"]):
            return
        try:
            key, _, watts = await asyncio.wait_for(
                asyncio.to_thread(submeter.inspect, item["ip"]), 5
            )
        except (ValueError, httpx.HTTPError, TimeoutError, RecursionError):
            return
        if key == source and 0 <= (now_utc() - data["at"]).total_seconds() <= 30:
            data["power"][source] = watts

    async def handle(request, change=None):
        data = await evidence(request, fresh=bool(change and change.action == "activate"))
        # Read outside the transaction. Recheck the registry before using the results.
        initial = await storage.all() if storage else {}
        old = initial.get(KEY, {})
        registry = old.get("meters", {})
        if registry and getattr(request.app.state, "installation_live", False):
            roles = await reserved_keys(fresh=bool(change and change.action == "activate"))
            if None in roles and change and change.action == "activate":
                raise HTTPException(424, "check_existing_meters")
            used = {
                n.get(field)
                for version in ("active", "draft")
                for n in (old.get(version) or {}).get("nodes", [])
                for field in ("source", "witness")
            }
            for source, item in registry.items():
                data["labels"][source] = item["name"]
            await asyncio.gather(
                *(
                    add_reading(data, key, item)
                    for key, item in registry.items()
                    if key in used and key not in roles
                )
            )
        async with lock:
            values = await storage.all() if storage else {}
            meter_state = data.pop("meter_state")
            if can_pair(request):
                data["peblar"] = peblar.status(request, values, meter_state)
            data["commissioning"] = can_pair(request) and getattr(
                request.app.state, "installation_live", False
            )
            home_journey.load(request.app.state, values)
            data["appearance"] = request.app.state.house_art
            if _admin(request) and not restricted_remote(request):
                data["journey"] = home_journey.validated(
                    home_journey.Journey, values.get(home_journey.progress_key(request))
                )
            record = dict(values.get(KEY, {}))
            if record.get("meters", {}) != registry:
                if change:
                    raise HTTPException(409, "layout_changed")
                for key in registry:
                    data["labels"].pop(key, None)
                    data["power"].pop(key, None)
            flag = values.get(BALANCE, False) is True
            revision = record.get("revision", 0) * 2 + int(flag)
            if change and (
                change.revision // 2 != revision // 2
                or (change.action in ("preview", "activate") and change.revision != revision)
            ):
                raise HTTPException(409, "layout_changed")
            current = record.get("active")
            draft = record.get("draft")
            if current:
                active = Layout.model_validate(current)
                _reconcile(active, record.get("home_balancing", flag), flag)
                current = active.model_dump()
            layout = (
                change.layout
                if change and change.action != "discard"
                else Layout.model_validate(draft)
                if draft and not change
                else Layout.model_validate(current)
                if current
                else seed(settings, data["charger"], data["power"])
            )
            if change and change.action == "draft":
                _reconcile(layout, bool(change.revision % 2), flag)
            elif draft and not change:
                _reconcile(layout, record.get("draft_balancing", flag), flag)
            report = assess(layout, data["power"], settings)
            if change and change.action != "preview":
                updates = {}
                if change.action == "activate":
                    if report["issues"]:
                        raise HTTPException(422, "incomplete")
                    record.update(
                        previous=current,
                        previous_since=record.get("since"),
                        active=layout.model_dump(),
                        since=now_utc().isoformat(),
                        draft=None,
                    )
                    current = record["active"]
                    cars = [n for n in layout.nodes if n.kind == "charger"]
                    if len(cars) == 1:
                        flag = cars[0].balancing and cars[0].scope == "grid"
                        record["home_balancing"] = flag
                        updates[BALANCE] = flag
                else:
                    record["draft_balancing"] = flag
                    record["draft"] = layout.model_dump() if change.action == "draft" else None
                    record["draft_auto"] = False  # a resident worked on it
                if record.get("meters"):
                    used = {
                        n.get(field)
                        for version in ("active", "draft", "previous")
                        for n in (record.get(version) or {}).get("nodes", [])
                        for field in ("source", "witness")
                    }
                    record["meters"] = {k: v for k, v in record["meters"].items() if k in used}
                record["revision"] = record.get("revision", 0) + 1
                revision = record["revision"] * 2 + int(flag)
                try:
                    await storage.set_many(
                        {KEY: record, **updates},
                        expected={key: values.get(key) for key in (KEY, *updates)},
                    )
                except SettingsConflict:
                    raise HTTPException(409, "layout_changed") from None
                settings.update(updates)
                if activated and change.action == "activate":
                    activated(layout)
                if audit is not None:
                    await audit.append(
                        datetime.now(UTC).isoformat(),
                        "config_change",
                        "House layout: " + change.action,
                        {
                            "keys": [KEY, *updates],
                            "actor": getattr(request.scope.get("auth_principal"), "username", None),
                        },
                    )
            return {
                **data,
                "layout": layout,
                "report": report,
                "revision": revision,
                "draft": record.get("draft") is not None,
                # Only EMS added devices to this draft, so it may also finish it.
                "draft_auto": bool(record.get("draft") and record.get("draft_auto")),
                "active": current,
                "since": record.get("since"),
            }

    @router.get("/api/settings/house")
    async def read_house(request: Request):
        return await handle(request)

    @router.post("/api/settings/house")
    async def update_house(request: Request, body: dict):
        if not _admin(request):
            raise HTTPException(403, "admin_required")
        if storage is None:
            raise HTTPException(503, "storage_unavailable")
        if body.get("action") in ("appearance", "journey"):
            if restricted_remote(request):
                raise HTTPException(403, "local_admin_required")
            return await home_journey.save(request, body, storage, lock, now_utc, evidence)
        if body.get("action") == "battery_preview":
            addresses = body.get("addresses")
            # Like discovery, explicit first-time Setup is available to an
            # interactive local owner before the live source has been wired.
            owner = (getattr(request.scope.get("auth_principal"), "kind", None) == "session"
                     or request.scope.get("ems_phone_management") is True)
            live = getattr(request.app.state, "installation_live", False)
            if not can_pair(request) or not (live or (owner and addresses is not None)):
                raise HTTPException(403, "local_admin_required")
            if addresses is not None:
                try:
                    if not isinstance(addresses, list) or not 1 <= len(addresses) <= 6:
                        raise ValueError
                    if any(
                        type(ip) is not str or normalize_private_ipv4(ip) != ip for ip in addresses
                    ):
                        raise ValueError
                    if len(set(addresses)) != len(addresses):
                        raise ValueError
                except ValueError:
                    raise HTTPException(422, "invalid_addresses") from None
            if read_battery is None:
                raise HTTPException(404, "battery_unavailable")
            result = await read_battery(addresses)
            if not result:
                raise HTTPException(409, "battery_busy")
            return {
                **result,
                "ems": {
                    k: settings.get("battery." + k)
                    for k in ("usable_kwh", "max_charge_w", "max_discharge_w", "min_reserve_soc")
                },
            }
        if body.get("action") == "device_check":
            return await device_check(request, body)
        if body.get("action") in ("meter_preview", "meter_pair"):
            return await meter(request, body)
        try:
            change = Change.model_validate(body)
        except ValidationError:
            raise HTTPException(422, "invalid_house_layout") from None
        return await handle(request, change)

    return router
