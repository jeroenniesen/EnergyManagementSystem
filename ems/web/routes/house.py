"""Local installation editor. No controller, actuator or settings side effects on preview."""

import asyncio
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Request
from pydantic import ValidationError

from ems.house_layout import BALANCE, KEY, Change, Layout, assess, readings, seed
from ems.storage.settings import SettingsConflict
from ems.web.authz import Tier, effective_rank
from ems.web.routes import peblar
from ems.web.routes.consumers import gather_consumers


def _reconcile(layout, previous, flag):
    """Preserve unrelated edits when Energy meters changed on another screen."""
    cars = [n for n in layout.nodes if n.kind == "charger"]
    if len(cars) == 1 and previous != flag:
        cars[0].balancing = flag
        cars[0].scope = "grid" if flag else ""


def build_router(
    settings, storage, audit, sample, cache, appliances, now_utc, *, legacy_authorized,
    activated=None, legacy_pairing=None,
):
    router = APIRouter()
    lock = asyncio.Lock()

    def _admin(request):
        p = request.scope.get("auth_principal")
        if p is None:
            return legacy_authorized(request)
        return effective_rank(p.role, p.kind, p.token_tier) >= int(Tier.ADMIN)

    def can_pair(request):
        if request.scope.get("ems_remote"):
            return False
        if request.scope.get("auth_principal") is None:
            return legacy_pairing is not None and legacy_pairing(request)
        return _admin(request)

    peblar.register(router, storage, audit, can_pair)

    async def evidence(request):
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

    async def handle(request, change=None):
        data = await evidence(request)
        async with lock:
            values = await storage.all() if storage else {}
            meter_state = data.pop("meter_state")
            if can_pair(request):
                data["peblar"] = peblar.status(request, values, meter_state)
            record = dict(values.get(KEY, {}))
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
        try:
            change = Change.model_validate(body)
        except ValidationError:
            raise HTTPException(422, "invalid_house_layout") from None
        return await handle(request, change)

    return router
