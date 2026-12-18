"""One car, one selected read-only source. The web and planner only see cached observations."""

import asyncio
import logging
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ems.sources.vehicle import VehicleLevel, VehicleReader
from ems.sources.vehicle_ha import HomeAssistantVehicle
from ems.sources.vehicle_tibber import TibberVehicle

_log = logging.getLogger(__name__)
MAX_AGE = timedelta(minutes=15)
POLL_SECONDS = 300


@dataclass(frozen=True)
class Adapter:
    label: str
    connect: Callable[[Mapping[str, str], Mapping[str, object]], VehicleReader]


ADAPTERS = {
    "home_assistant": Adapter("Home Assistant", HomeAssistantVehicle),
    "tibber": Adapter("Tibber", lambda env, _: TibberVehicle(Path(env["EMS_EV_TIBBER_GRANT"]))),
}


class VehicleMonitor:
    """A single worker owns a single reader. Saving a different selection drops its cache."""

    def __init__(self, settings: Mapping[str, object], env: Mapping[str, str]):
        self.settings = settings
        self.env = env
        self.changed = asyncio.Event()
        self.reader: VehicleReader | None = None
        self.latest: VehicleLevel | None = None
        self.key = "manual"
        self.model_id = None
        self.configure()

    def selection(self):
        if not self.settings.get("ev.advice_enabled"):
            return "manual"
        return self.settings.get("ev.soc_source", "manual")

    def configure(self, *, refresh_ha=False):
        key = self.selection()
        car_id = self.settings.get("ev.car_id")
        if (
            key == self.key
            and car_id == self.model_id
            and self.reader is not None
            and not (key == "home_assistant" and refresh_ha)
        ):
            return
        self.key = key
        self.model_id = car_id
        self.reader = None
        self.latest = None
        if key != "manual":
            try:
                self.reader = ADAPTERS[key].connect(self.env, self.settings)
            except Exception:
                _log.warning("Selected car battery source unavailable. Check its configuration.")
        self.changed.set()

    async def poll(self):
        reader = self.reader
        if reader is None or self.key != self.selection():
            return
        try:
            async with asyncio.timeout(20):
                level = await reader.read()
            if (
                self.reader is reader
                and isinstance(level, VehicleLevel)
                and level.reported_at <= datetime.now(UTC)
                and (self.latest is None or level.reported_at > self.latest.reported_at)
            ):
                self.latest = level
        except Exception:
            # Never log provider errors containing URLs, vehicle IDs or credentials.
            # An outage cannot extend the previous observation's lifetime.
            return

    async def run(self, stop: asyncio.Event):
        while not stop.is_set():
            self.changed.clear()
            await self.poll()
            try:
                await asyncio.wait_for(self.changed.wait(), POLL_SECONDS)
            except TimeoutError:
                pass

    def snapshot(
        self, now: datetime, anchor: tuple[float, str] | None
    ) -> tuple[dict | None, str | None]:
        key = self.selection()
        if key == "manual":
            return None, None
        if key != self.key or self.settings.get("ev.car_id") != self.model_id:
            return None, "unavailable"
        level = self.latest
        if level is None:
            return None, None if anchor else "unavailable"
        if anchor:
            try:
                manual = datetime.fromisoformat(anchor[1])
                if level.reported_at <= manual <= now:
                    return None, None
            except (TypeError, ValueError):
                pass
        if not timedelta(0) <= now - level.reported_at <= MAX_AGE:
            return None, "expired"
        return {
            "soc_pct": level.pct,
            "anchor_pct": level.pct,
            "anchor_ts": level.reported_at.astimezone(UTC).isoformat(),
            "added_kwh": 0.0,
            "sessions_since_anchor": 0,
            "age_hours": round((now - level.reported_at).total_seconds() / 3600, 4),
            "stale": False,
            "source": key,
            "source_label": ADAPTERS[key].label,
        }, None


def configured_vehicle(
    mode: str, settings: Mapping[str, object], *, env=None
) -> VehicleMonitor | None:
    if mode != "live":
        return None
    return VehicleMonitor(settings, os.environ if env is None else env)
