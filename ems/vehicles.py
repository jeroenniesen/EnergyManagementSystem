"""One car, one selected read-only source. The web and planner only see cached observations."""

import asyncio
import logging
import os
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

from ems.sources.tibber_inventory import describe
from ems.sources.vehicle import VehicleLevel, VehicleReader
from ems.sources.vehicle_ha import HomeAssistantVehicle
from ems.sources.vehicle_tibber import GrantUnreadable, TibberVehicle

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
        self.lock = asyncio.Lock()
        self.inventory = None
        self.local: TibberVehicle | None = None
        self.charger = lambda: None
        self.last_check = self.baseline = self.error = None
        self.revision = secrets.token_hex(12)
        self.name = None
        self.failed_since = None
        self.reader: VehicleReader | None = None
        self.on_level = None
        self.latest: VehicleLevel | None = None
        self.key = "manual"
        self.model_id = None
        self.configure()

    def attach(self, db_path, charger):
        from ems.storage.secret_box import key_path_for

        self.charger = charger
        if "EMS_EV_TIBBER_GRANT" not in self.env:
            path = key_path_for(db_path).with_name("tibber-vehicle.json")
            self.local = TibberVehicle(path, db_path=db_path)
            if self.selection() == "tibber" and self.reader is None:
                self.configure()

    def selection(self):
        if not self.settings.get("ev.advice_enabled"):
            return "manual"
        return self.settings.get("ev.soc_source", "manual")

    def configure(self, *, refresh_ha=False, force=False):
        key = self.selection()
        car_id = self.settings.get("ev.car_id")
        if (
            not force
            and key == self.key
            and car_id == self.model_id
            and (
                self.reader is not None
                or (
                    key == "tibber"
                    and self.local
                    and not self.error
                    and not self.local.path.exists()
                )
            )
            and not (key == "home_assistant" and refresh_ha)
        ):
            return
        self.inventory = None
        self.key = key
        self.model_id = car_id
        self.reader = None
        self.latest = self.baseline = self.last_check = self.error = self.name = None
        self.failed_since = None
        self.revision = secrets.token_hex(12)
        if key == "tibber" and self.local:
            if self.local.path.exists():
                self.reader = self.local
                try:
                    record = self.local._load()
                    self.name = record.get("name")
                    if record.get("car") != self.model_id:
                        self.reader = None
                        self.error = "changed"
                    elif record.get("reading"):
                        pct, ts = record["reading"]
                        self.latest = VehicleLevel.parse(pct, "%", ts)
                except (ValueError, KeyError, TypeError, OSError) as exc:
                    self.error = failure(exc)
        elif key != "manual":
            try:
                self.reader = ADAPTERS[key].connect(self.env, self.settings)
            except Exception:
                if key != "tibber" or "EMS_EV_TIBBER_GRANT" in self.env:
                    _log.warning("Selected car battery source unavailable. Check configuration.")
        self.changed.set()

    async def poll(self):
        async with self.lock:
            await self._poll()

    async def _poll(self):
        reader, revision = self.reader, self.revision
        if reader is None or self.key != self.selection():
            return
        if isinstance(reader, TibberVehicle):
            reader.inventory = None
        try:
            async with asyncio.timeout(20):
                level = await reader.read()
            if self.reader is not reader or self.revision != revision:
                return
            recovered = self.error is not None
            self.error = None
            if (
                self.reader is reader
                and isinstance(level, VehicleLevel)
                and level.reported_at <= datetime.now(UTC)
                and (self.latest is None or level.reported_at > self.latest.reported_at)
            ):
                self.accept(level)
            elif level.reported_at > datetime.now(UTC):
                self.error = "invalid"
            elif (
                recovered
                and level == self.latest
                and datetime.now(UTC) - level.reported_at <= MAX_AGE
            ):
                # The same reading can become usable again after a temporary outage.
                # Preserve the original timestamp and charger baseline.
                self._notify_level()
        except Exception as exc:
            if self.reader is reader and self.revision == revision:
                self.error = failure(exc)
        finally:
            if self.reader is reader and self.revision == revision:
                if isinstance(reader, TibberVehicle):
                    self.inventory = reader.inventory
                self.last_check = datetime.now(UTC)
                self.failed_since = (self.failed_since or self.last_check) if self.error else None

    def tibber_diagnostics(self, now):
        if (
            self.key == self.selection() == "tibber"
            and self.model_id == self.settings.get("ev.car_id")
            and self.inventory
            and self.last_check
            and timedelta(0) <= now - self.last_check <= MAX_AGE
        ):
            return describe(self.inventory, now)
        return None

    def needs_attention(self, now):
        if self.selection() != "tibber" or self.key != "tibber":
            return False
        # A sleeping car alone should never generate a push.
        return bool(
            self.failed_since
            and now - self.failed_since >= timedelta(minutes=30)
            and self.error in ("limited", "offline", "authorization", "storage", "invalid")
        )

    def accept(self, level):
        self.latest = level
        self.baseline = None
        charger = self.charger()
        if charger and abs((level.reported_at - datetime.now(UTC)).total_seconds()) <= 90:
            self.baseline = counter(charger, datetime.now(UTC), self.settings)
        self._notify_level()

    def _notify_level(self):
        if self.on_level:
            try:
                self.on_level()
            except Exception:
                _log.warning("Vehicle comparison signal unavailable")

    def details(self, now):
        """For display only. Never feed an extrapolation into the scheduler or trial."""
        data = {
            "status": "unlinked",
            "revision": self.revision,
            "linked": bool(self.reader or (self.local and self.local.path.exists())),
            "managed": "EMS_EV_TIBBER_GRANT" in self.env,
        }
        if self.last_check:
            data["checked_at"] = self.last_check.isoformat()
        if self.error:
            data["status"] = self.error
        elif self.reader:
            data["status"] = "waiting"
        level = self.latest
        if not level:
            return data
        age = now - level.reported_at
        fresh = timedelta(0) <= age <= MAX_AGE
        if not self.error:
            data["status"] = "current" if fresh else "older"
        data.update(pct=level.pct, reported_at=level.reported_at.isoformat(), fresh=fresh)
        if not fresh and self.baseline and MAX_AGE < age < timedelta(hours=24):
            end = counter(self.charger(), now, self.settings)
            if end and end[:-1] == self.baseline[:-1]:
                wh = end[-1] - self.baseline[-1]
                capacity = float(self.settings.get("ev.battery_kwh") or 0)
                efficiency = float(self.settings.get("ev.charge_efficiency") or 0)
                if 0 < wh <= capacity * 1200 and 0 < efficiency <= 1:
                    data["estimated_pct"] = round(
                        min(100, level.pct + wh * efficiency / (10 * capacity)), 1
                    )
        return data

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


def failure(exc):
    if isinstance(exc, GrantUnreadable):
        return "authorization"
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if code in (400, 401, 403, 404):
            return "authorization"
        if code == 429:
            return "limited"
    if isinstance(exc, (TimeoutError, httpx.HTTPError)):
        return "offline"
    if isinstance(exc, OSError):
        return "storage"
    return "invalid"


def counter(charger, now, settings):
    if not charger or charger.driver != "peblar":
        return None
    snap = charger.snapshot(now, settings)
    if snap["state"] not in ("connected", "charging") or snap.get("warning"):
        return None
    if snap.get("session_wh") is None or charger.latest.total_wh is None:
        return None
    return (
        charger,
        charger.connection_epoch,
        charger.latest.total_wh - snap["session_wh"],
        charger.latest.total_wh,
    )
