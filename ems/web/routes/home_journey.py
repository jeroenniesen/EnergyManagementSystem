"""Presentation and installation progress, outside the energy settings and control loop."""

from datetime import datetime
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from ems.storage.settings import SettingsConflict

ART = "house.art.v1"
WEEK = "house.first_week.v1"


class Versioned(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int = Field(ge=0)


class Appearance(Versioned):
    action: Literal["appearance"]
    code: str = Field(pattern=r"^(standard|[0-5][0-5][0-4][0-5])$")


class Journey(Versioned):
    action: Literal["journey"]
    step: Literal["choose", "find", "verify", "review", "complete"]
    kinds: list[Literal["p1", "kwh", "battery", "charger"]] = Field(max_length=4)

    @model_validator(mode="after")
    def check_devices(self):
        if "p1" not in self.kinds or len(self.kinds) != len(set(self.kinds)):
            raise ValueError("invalid devices")
        return self


def progress_key(request):
    principal = request.scope.get("auth_principal")
    return "house.journey.v1." + (str(principal.user_id) if principal else "owner")


def validated(model, value):
    try:
        return model.model_validate(value).model_dump() if value is not None else None
    except ValidationError:
        return None


def load(state, values):
    state.house_art = validated(Appearance, values.get(ART))
    state.house_week = None
    try:
        if WEEK in values:
            start = datetime.fromisoformat(values[WEEK])
            if start.tzinfo:
                state.house_week = start
    except (TypeError, ValueError):
        pass


def dashboard(state, now, zone):
    result = {}
    if art := getattr(state, "house_art", None):
        result["appearance"] = art
    if start := getattr(state, "house_week", None):
        day = (now.astimezone(zone).date() - start.astimezone(zone).date()).days + 1
        if 1 <= day <= 7:
            result["first_week_day"] = day
    return result


async def save(request, body, storage, lock, now_utc, evidence):
    visual = body["action"] == "appearance"
    key = ART if visual else progress_key(request)
    try:
        change = (Appearance if visual else Journey).model_validate(body)
    except ValidationError:
        raise HTTPException(422, "invalid_home_preferences") from None
    state = request.app.state
    complete = change.action == "journey" and change.step == "complete"
    if complete:
        # Discovery and a layout draft do not prove that the meter works.
        data = await evidence(request)
        at = data.get("at")
        if (
            not getattr(state, "installation_live", False)
            or not getattr(state, "live_grid_source", False)
            or not isinstance(at, datetime)
            or not at.tzinfo
            or data.get("power", {}).get("grid") is None
            or not 0 <= (now_utc() - at).total_seconds() < 90
        ):
            raise HTTPException(424, "fresh_grid_required")
    async with lock:
        values = await storage.all()
        current = validated(Appearance if visual else Journey, values.get(key))
        if change.revision != (current or {}).get("revision", 0):
            raise HTTPException(409, "home_changed")
        record = change.model_dump()
        record["revision"] += 1
        updates = {key: record}
        if complete and WEEK not in values:
            updates[WEEK] = now_utc().isoformat()
        try:
            await storage.set_many(updates, expected={k: values.get(k) for k in updates})
        except SettingsConflict:
            raise HTTPException(409, "home_changed") from None
        if visual:
            state.house_art = record
        if WEEK in updates:
            state.house_week = datetime.fromisoformat(updates[WEEK])
        return record
