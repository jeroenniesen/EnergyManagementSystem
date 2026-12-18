"""Optional, read-only charger observation. Never contributes to the house load or SoC.

The charger owns its counters. Persist only session boundaries and matched comparisons,
never credentials or raw payloads. HTTP handlers consume snapshots without touching the LAN.
"""

import asyncio
import logging
import os
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta

from ems.meter_counters import MAX_BRACKET_GAP, delta
from ems.sources.peblar import ChargerReader, Reading, State
from ems.sources.peblar_rest import PeblarRestReader
from ems.storage.history import HistoryStore
from ems.storage.settings import SettingsStore

_log = logging.getLogger(__name__)
_KEY = "peblar.observation.v1"
POLL_SECONDS = 30
MAX_AGE = 3 * POLL_SECONDS


@dataclass
class SessionLog:
    # Only a plugged-in charging observation proves this counter belongs to this car.
    base_wh: int | None = None
    start: str | None = None
    idle_wh: int | None = None
    idle_time: str | None = None
    recent: list[dict] = field(default_factory=list)

    def observe(self, sample: Reading, now: datetime) -> None:
        total, session = sample.total_wh, sample.session_wh
        if total is None or session is None or session > total:
            return
        base = total - session
        if sample.state == State.UNPLUGGED:
            if self.base_wh == base and session > 0:
                self.recent = [
                    {
                        "start": self.start,
                        "end": now.isoformat(),
                        "peblar_wh": session,
                        "homewizard_wh": None,
                    },
                    *self.recent[:2],
                ]
            self.base_wh = self.start = None
            self.idle_wh, self.idle_time = total, now.isoformat()
        elif sample.state == State.CHARGING:
            if self.base_wh != base:
                self.start = None
                if self.idle_wh == base and self.idle_time:
                    gap = (now - datetime.fromisoformat(self.idle_time)).total_seconds()
                    if 0 < gap <= MAX_AGE:
                        self.start = self.idle_time
                self.base_wh = base
            self.idle_wh = self.idle_time = None
        elif sample.state == State.CONNECTED and self.base_wh is None:
            # Waiting for authorization, with no energy yet. Never reuse the previous session.
            self.idle_wh, self.idle_time = total, now.isoformat()

    async def compare(self, history: HistoryStore, now: datetime) -> None:
        for record in self.recent:
            if not record["start"] or record["homewizard_wh"] is not None:
                continue
            start = datetime.fromisoformat(record["start"])
            end = datetime.fromisoformat(record["end"])
            # Wait for the next meter sample to bracket the cable removal.
            if now - end > MAX_BRACKET_GAP or not timedelta(0) < end - start <= timedelta(days=7):
                continue
            rows = await history.meter_counters_between(
                (start - MAX_BRACKET_GAP).isoformat(), (end + MAX_BRACKET_GAP).isoformat()
            )
            kwh = delta((r for r in rows if r["meter"] == "car"), "import_kwh", start, end)
            if kwh is not None:
                record["homewizard_wh"] = round(kwh * 1000)


class Monitor:
    def __init__(
        self,
        reader: ChargerReader | None,
        storage: SettingsStore | None,
        history: HistoryStore | None,
    ):
        self.reader = reader
        self.storage = storage
        self.history = history
        self.log = SessionLog()
        self.latest = Reading(State.UNKNOWN)
        self.at: datetime | None = None
        self._saved: dict | None = None

    async def restore(self) -> None:
        if self.storage is not None:
            record = (await self.storage.all()).get(_KEY)
            if isinstance(record, dict):
                self.log = SessionLog(**record)
                self._saved = record

    async def poll(self) -> None:
        if self.reader is None:
            return
        sample = await asyncio.to_thread(self.reader.read)
        now = datetime.now(UTC)
        self.latest = sample
        if sample.state in (State.UNKNOWN, State.OFFLINE):
            return
        self.at = now
        self.log.observe(sample, now)
        if self.history is not None:
            await self.log.compare(self.history, now)
        if self.storage is not None:
            record = asdict(self.log)
            # Keep the latest idle boundary in RAM without writing a timestamp every 30 s.
            if self._saved is not None and all(
                self._saved.get(k) == v for k, v in record.items() if k != "idle_time"
            ):
                return
            if self._saved != record:
                await self.storage.set_many({_KEY: record})
                self._saved = record

    async def run(self, stop: asyncio.Event) -> None:
        if self.reader is None:
            return
        try:
            try:
                await self.restore()
            except Exception:
                _log.warning("Charger history unavailable")
            while not stop.is_set():
                try:
                    await self.poll()
                except Exception:
                    self.latest = Reading(State.UNKNOWN)
                    _log.warning("Charger observation unavailable")
                try:
                    await asyncio.wait_for(stop.wait(), POLL_SECONDS)
                except TimeoutError:
                    pass
        finally:
            if isinstance(self.reader, PeblarRestReader):
                self.reader.close()

    def snapshot(self, now: datetime) -> dict:
        r = self.latest
        age = (now - self.at).total_seconds() if self.at else None
        state = r.state
        if age is not None and not 0 <= age < MAX_AGE:
            state = State.OFFLINE
        result = {
            "state": state.value,
            "observed_at": self.at.isoformat() if self.at else None,
            "recent": self.log.recent,
        }
        if state not in (State.UNPLUGGED, State.CONNECTED, State.CHARGING):
            return result
        confirmed = (
            state != State.UNPLUGGED
            and r.total_wh is not None
            and r.session_wh is not None
            and self.log.base_wh == r.total_wh - r.session_wh
        )
        return {
            **result,
            "power_w": r.power_w,
            "session_wh": r.session_wh if confirmed else None,
            "capacity_w": (
                round(230 * (1 if r.forced_single else r.phase_count) * r.effective_ma / 1000)
                if r.phase_count and r.effective_ma is not None
                else None
            ),
            "limit_ma": r.effective_ma,
            "phase_count": r.phase_count,
            "warning": bool(r.warnings),
        }


def configured_monitor(
    mode: str, storage: SettingsStore | None, history: HistoryStore | None
) -> Monitor | None:
    ip, token = os.getenv("EMS_PEBLAR_IP"), os.getenv("EMS_PEBLAR_TOKEN")
    if mode != "live" or not (ip or token):
        return None
    try:
        reader = PeblarRestReader(ip or "", token or "")
    except ValueError:
        _log.warning("Invalid Peblar read-only configuration")
        reader = None
    return Monitor(reader, storage, history)
