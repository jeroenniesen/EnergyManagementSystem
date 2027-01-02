"""What the resident chose per device, and the extra energy meters of the house.

Names and rooms live in the home layout, so the drawing and the device list always agree. A
device without a place in the layout keeps its name here. Messages are chosen per device. The
planner and controller do not use this module."""

from __future__ import annotations

import asyncio
import logging
from copy import deepcopy
from datetime import UTC, datetime
from typing import Any

from ems.consumers.cycle import QUIET
from ems.house_layout import KEY as HOUSE
from ems.sources import submeter

_log = logging.getLogger(__name__)

KEY = "devices.v1"
ROLE_IPS = ("meters.p1_ip", "meters.solar_ip", "meters.car_ip")
MEASURES = ("", "pump", "boiler", "other")
# These two always had a message. For every other device the resident asks for it.
ALWAYS_TOLD = frozenset({"battery", "grid"})
LABELLED = ("solar", "battery", "grid", "charger", "car-meter")
POLL_SECONDS = 60


def nodes_of(record: dict, uid: str) -> list[dict]:
    """This device in the layout in use first, then in the draft. Not copies."""
    found = []
    for version in ("active", "draft"):
        for node in (record.get(version) or {}).get("nodes", []):
            if uid.startswith("meter-"):
                hit = node["id"] == uid[6:] and node.get("source") in record.get("meters", {})
            elif uid in ("charger", "car-meter"):
                hit = node["kind"] == "charger" and node.get("source") in ("ev", "charger")
            else:
                hit = node["kind"] == uid and node.get("source") == uid
            if hit:
                found.append(node)
    return found


class HouseDevices:
    def __init__(self, storage: Any, settings: dict, read=submeter.read) -> None:
        self.storage, self.settings, self._read = storage, settings, read
        self.care: dict = {}
        self.house: dict = {}
        self.latest: dict[str, tuple[dict, datetime]] = {}  # source -> answer, time
        self.models: dict[str, str] = {}

    async def refresh(self) -> dict:
        values = await self.storage.all() if self.storage else {}
        self.care = values.get(KEY) or {}
        self.house = values.get(HOUSE) or {}
        return values

    def choice(self, uid: str) -> dict:
        value = self.care.get(uid)
        return value if isinstance(value, dict) else {}

    def tells(self, uid: str, what: str = "offline") -> bool:
        return self.choice(uid).get(what, what == "offline" and uid in ALWAYS_TOLD) is True

    def forgets(self, uid: str, incident: datetime) -> bool:
        """Was the message turned on or off after this outage began?"""
        try:
            return datetime.fromisoformat(self.choice(uid)["offline_since"]) > incident
        except (KeyError, TypeError, ValueError):
            return False

    def label(self, uid: str, brand: str = "") -> tuple[str, str]:
        """Name and room. A new layout calls the charger by its brand: that is no name yet."""
        own = self.choice(uid)
        nodes = nodes_of(self.house, uid)
        name = next((n["name"] for n in nodes if n.get("name") and n["name"] != brand), "")
        room = next((n["location"] for n in nodes if n.get("location")), "")
        return name or own.get("name", ""), room or own.get("room", "")

    def meters(self) -> list[dict]:
        """The extra energy meters that have a place in the layout."""
        registry, result, seen = self.house.get("meters") or {}, [], set()
        for version in ("active", "draft"):
            for node in (self.house.get(version) or {}).get("nodes", []):
                source = node.get("source")
                if node["kind"] != "meter" or source not in registry or source in seen:
                    continue
                seen.add(source)
                uid = "meter-" + node["id"]
                name, room = self.label(uid)
                result.append(dict(uid=uid, source=source, ip=registry[source]["ip"],
                                   name=name or registry[source]["name"], room=room,
                                   measures=self.choice(uid).get("measures", "")))
        return result

    async def poll(self) -> None:
        await self.refresh()
        known = {m["source"]: m for m in self.meters()}
        taken = {self.settings.get(k) for k in ROLE_IPS}

        async def one(source: str, ip: str) -> None:
            if ip in taken:
                return
            try:
                key, model, payload = await asyncio.wait_for(asyncio.to_thread(self._read, ip), 5)
            except Exception as exc:
                _log.debug("House meter unavailable (%s)", type(exc).__name__)
                return
            if key == source:  # another meter on this address is not this device
                self.latest[source] = payload, datetime.now(UTC)
                self.models[source] = model

        await asyncio.gather(*(one(s, m["ip"]) for s, m in known.items()))
        self.latest = {k: v for k, v in self.latest.items() if k in known}

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                if self.settings.get("connection.use_live_devices"):
                    await self.poll()
            except Exception:
                _log.warning("House meters could not be read")
            try:
                await asyncio.wait_for(stop.wait(), POLL_SECONDS)
            except TimeoutError:
                pass

    def watched(self, freshness: Any, charger: Any, plugs: Any) -> list[tuple]:
        """Devices with a message when they drop out: id, name, last reading. Caches only."""
        found: list[tuple] = []
        own: tuple | None = None
        for uid, signal, name in (("solar", "solar", "Zonnepanelen"),
                                  ("car-meter", "ev", "Meter van de laadpaal")):
            if freshness is not None:
                found.append((uid, self.label(uid)[0] or name, freshness.last_update(signal)))
        if charger is not None:
            found = [f for f in found if f[0] != "car-meter"]
            name = self.label("charger")[0] or "Laadpaal"
            found.append(("charger", name, charger.at))
            # Its own meter is part of the same device, so the same choice covers it.
            if freshness is not None and self.tells("charger"):
                own = ("charger-meter", f"Meter van {name}", freshness.last_update("ev"))
        found += [(m["uid"], m["name"], self.latest.get(m["source"], (None, None))[1])
                  for m in self.meters()]
        for uid, name in getattr(plugs, "names", {}).items():
            reading, at = plugs.latest.get(uid, (None, None))
            if reading is not None:  # a hub can keep repeating the value of a plug that is gone
                at = datetime.fromtimestamp(reading.measured_at(at.timestamp()), UTC)
            found.append(("plug-" + uid, name, at))
        return [f for f in found if self.tells(f[0])] + ([own] if own else [])


def with_choice(care: dict, uid: str, **change: Any) -> dict:
    result = deepcopy(care)
    result[uid] = {**(result.get(uid) or {}), **change}
    return result


def can_be_done(kind: str) -> bool:
    return kind in QUIET
