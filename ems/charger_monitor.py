"""Optional, read-only charger observation. Never contributes to the house load or SoC.

The charger owns its counters. Persist only session counters, boundaries and comparisons,
never credentials or raw payloads. HTTP handlers consume snapshots without touching the LAN.
"""

import asyncio
import logging
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta

from ems.meter_counters import MAX_BRACKET_GAP, delta
from ems.sources.charger import ChargerReader, Reading, State
from ems.storage.history import HistoryStore
from ems.storage.settings import SettingsStore

_log = logging.getLogger(__name__)
POLL_SECONDS = 30
MAX_AGE = 3 * POLL_SECONDS


@dataclass
class SessionLog:
    # Only a plugged-in charging observation proves this counter belongs to this car.
    base_wh: int | None = None
    start: str | None = None
    last_wh: int | None = None
    last_time: str | None = None
    idle_wh: int | None = None
    idle_time: str | None = None
    recent: list[dict] = field(default_factory=list)

    @classmethod
    def from_record(cls, record: dict) -> "SessionLog":
        # Persisted data must never inject arbitrary fields into /car/plan or break its decoder.
        log = cls(**deepcopy(record))

        def wh(value):
            return type(value) is int and 0 <= value < 2**63

        def timestamp(value):
            return isinstance(value, str) and datetime.fromisoformat(value).utcoffset() is not None

        for value in (log.base_wh, log.idle_wh, log.last_wh):
            if value is not None and not wh(value):
                raise ValueError("Invalid charger counter")
        for value in (log.start, log.idle_time, log.last_time):
            if value is not None and not timestamp(value):
                raise ValueError("Invalid charger timestamp")
        if not isinstance(log.recent, list) or len(log.recent) > 3:
            raise ValueError("Invalid charger history")
        for item in log.recent:
            if (
                not isinstance(item, dict)
                or item.keys() - {"partial"} != {"start", "end", "charger_wh", "homewizard_wh"}
                or type(item.get("partial", False)) is not bool
                or (item["start"] is not None and not timestamp(item["start"]))
                or not timestamp(item["end"])
                or not wh(item["charger_wh"])
                or (item["homewizard_wh"] is not None and not wh(item["homewizard_wh"]))
            ):
                raise ValueError("Invalid charger session")
        return log

    def matches(self, base: int) -> bool:
        # The two registers report whole Wh and may round independently.
        return self.base_wh is not None and base >= 0 and abs(self.base_wh - base) <= 1

    def _finish(self, end: datetime, confirmed_wh: int | None = None) -> None:
        # Never invent a final total or a comparison window across a missed unplug.
        partial = confirmed_wh is None
        wh = self.last_wh if partial else confirmed_wh
        stamp = self.last_time if partial else end.isoformat()
        if wh and stamp:
            self.recent = [
                {
                    "start": self.start,
                    "end": stamp,
                    "partial": partial,
                    "charger_wh": wh,
                    "homewizard_wh": None,
                },
                *self.recent[:2],
            ]
        self.base_wh = self.start = self.last_wh = self.last_time = None

    def observe(self, sample: Reading, now: datetime) -> None:
        total, session = sample.total_wh, sample.session_wh
        if total is None or session is None or session > total:
            return
        base = total - session
        if sample.state == State.UNPLUGGED:
            final = session if self.matches(base) and session > 0 else None
            self._finish(now, final)
            self.idle_wh, self.idle_time = total, now.isoformat()
        elif sample.state == State.CHARGING:
            if not self.matches(base):
                self._finish(now)
                if self.idle_wh is not None and abs(self.idle_wh - base) <= 1 and self.idle_time:
                    gap = (now - datetime.fromisoformat(self.idle_time)).total_seconds()
                    if 0 < gap <= MAX_AGE:
                        self.start = self.idle_time
                self.base_wh = base
            self.idle_wh = self.idle_time = None
        elif sample.state == State.CONNECTED and not self.matches(base):
            # A reset before authorization can be the first evidence of a quick replug.
            self._finish(now)
            self.idle_wh, self.idle_time = total, now.isoformat()

        if sample.state in (State.CHARGING, State.CONNECTED) and self.matches(base):
            if session != self.last_wh:
                self.last_wh, self.last_time = session, now.isoformat()

    async def compare(self, history: HistoryStore, now: datetime) -> None:
        for record in self.recent:
            if record.get("partial") or not record["start"] or record["homewizard_wh"] is not None:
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
        *,
        driver: str = "charger",
        history_id: str | None = None,
        label: str = "Charger",
        legacy_counter: str | None = None,
    ):
        self.driver = driver
        self.label = label
        prefix = f"{driver}.{history_id}" if history_id else driver
        self.trial_identity = prefix
        self._key = f"{prefix}.observation.v1"
        self._legacy_counter = legacy_counter
        self.reader = reader
        self.storage = storage
        self.history = history
        self.ready = asyncio.Event()
        self.connection_epoch = 0
        self.on_connected = None
        self.on_start = None
        self.on_capture_poll = None
        # No observed plug edge at boot or after replacing a reader. A paused
        # session can report zero watts and no session register.
        self.charge_seen: bool | None = None
        self.trial_recorded = False
        self._plug_wh = None
        self.log = SessionLog()
        self.archive: list[dict] = []
        self._saved_archive: list[dict] = []
        self._archive_key = f"{prefix}.history.v1"
        self.latest = Reading(State.UNKNOWN)
        self.at: datetime | None = None
        self._saved: dict | None = None

    async def restore(self) -> None:
        if self.storage is not None:
            stored = await self.storage.all()
            record = stored.get(self._key)
            if isinstance(record, dict):
                if self._legacy_counter:
                    record = deepcopy(record)
                    for item in record.get("recent", []):
                        if self._legacy_counter in item:
                            item["charger_wh"] = item.pop(self._legacy_counter)
                self.log = SessionLog.from_record(record)
                self._saved = record
            self.archive = list(self.log.recent)
            archived = stored.get(self._archive_key)
            if isinstance(archived, list):
                for entry in archived[:256]:
                    try:
                        session = SessionLog.from_record({"recent": [entry]}).recent[0]
                    except (ValueError, TypeError, OverflowError):
                        continue
                    if not any(r["end"] == session["end"] for r in self.archive):
                        self.archive.append(session)
                self._saved_archive = archived

    @property
    def awaiting_charge(self) -> bool:
        r = self.latest
        return (
            r.state == State.CONNECTED and self.charge_seen is False
            and not r.warnings and not r.errors and r.total_wh is not None
            and not (r.session_wh and self.log.matches(r.total_wh - r.session_wh))
        )

    async def poll(self) -> None:
        if self.reader is None:
            return
        sample = await asyncio.to_thread(self.reader.read)
        now = datetime.now(UTC)
        if (sample.state not in (State.CONNECTED, State.CHARGING)
                or sample.warnings or sample.errors or sample.total_wh is None
                or self.at is None or (now - self.at).total_seconds() >= MAX_AGE
                or (self.latest.total_wh is not None and sample.total_wh < self.latest.total_wh)):
            self.connection_epoch += 1
        # A charging pause is not a new opportunity to register an ex-ante plan.
        # Only a confirmed unplug resets observed charging, even after a read gap.
        was_ready = self.at is not None and self.awaiting_charge
        charged_before = self.charge_seen
        if sample.state == State.UNPLUGGED and not sample.errors and not sample.warnings:
            self.charge_seen = False if sample.total_wh is not None else None
            self.trial_recorded = False
            self._plug_wh = sample.total_wh
        elif sample.state == State.CHARGING:
            self.charge_seen = True
        elif sample.state == State.CONNECTED and sample.total_wh is not None:
            if (sample.power_w or 0) > 150 or (
                self._plug_wh is not None and sample.total_wh > self._plug_wh + 1
            ):
                self.charge_seen = True
            elif self._plug_wh is not None and sample.total_wh < self._plug_wh:
                self.charge_seen = None
        self.latest = sample
        if sample.state in (State.UNKNOWN, State.OFFLINE):
            return
        self.at = now
        self.log.observe(sample, now)
        try:
            if self.on_connected and not was_ready and self.awaiting_charge:
                self.on_connected()
            if self.on_start and self.charge_seen and charged_before is not True:
                self.on_start(self, now, charged_before is None)
            if self.on_capture_poll:
                await self.on_capture_poll(
                    sample.state == State.UNPLUGGED and not sample.errors and not sample.warnings
                )
        except Exception:
            _log.warning("Charger comparison signal unavailable")
        # Keep the existing three-row observation format readable by previous releases.
        seen = {r["end"] for r in self.log.recent}
        cutoff = now - timedelta(days=70)
        self.archive = (self.log.recent + [
            r for r in self.archive if r["end"] not in seen
            and datetime.fromisoformat(r["end"]) >= cutoff
        ])[:256]
        if self.history is not None:
            try:
                # The recent entries share their dictionaries with the archive.
                await SessionLog(recent=self.archive).compare(self.history, now)
            except Exception:
                _log.warning("Charger meter comparison unavailable")
        if self.storage is not None:
            record = asdict(self.log)
            # Keep the latest idle boundary in RAM without writing a timestamp every 30 s.
            archive_dirty = self._saved_archive != self.archive
            if not archive_dirty and self._saved is not None and all(
                self._saved.get(k) == v for k, v in record.items() if k != "idle_time"
            ):
                return
            if archive_dirty or self._saved != record:
                try:
                    stored = record
                    if self._legacy_counter:
                        # Keep the existing on-disk contract readable on downgrade.
                        stored = deepcopy(record)
                        for item in stored["recent"]:
                            item[self._legacy_counter] = item.pop("charger_wh")
                    updates = {self._key: stored}
                    if archive_dirty:
                        updates[self._archive_key] = self.archive
                    await self.storage.set_many(updates)
                except Exception:
                    _log.warning("Charger session could not be saved")
                    return
                self._saved = record
                if archive_dirty:
                    self._saved_archive = deepcopy(self.archive)

    async def run(self, stop: asyncio.Event) -> None:
        if self.reader is None:
            self.ready.set()
            return
        try:
            try:
                await self.restore()
            except Exception:
                _log.warning("Charger history unavailable")
            self.ready.set()
            while not stop.is_set():
                try:
                    await self.poll()
                except Exception:
                    self.connection_epoch += 1
                    self.latest = Reading(State.UNKNOWN)
                    _log.warning("Charger observation unavailable")
                try:
                    await asyncio.wait_for(stop.wait(), POLL_SECONDS)
                except TimeoutError:
                    pass
        finally:
            close = getattr(self.reader, "close", None)
            if close is not None:
                try:
                    close()
                except Exception:
                    _log.warning("Charger reader could not be closed")

    def snapshot(self, now: datetime, settings: Mapping[str, object] | None = None) -> dict:
        r = self.latest
        age = (now - self.at).total_seconds() if self.at else None
        state = r.state
        if age is not None and not 0 <= age < MAX_AGE:
            state = State.OFFLINE
        recent = [item.copy() for item in self.log.recent]
        if self._legacy_counter:
            for item in recent:
                item[self._legacy_counter] = item["charger_wh"]
        result = {
            "driver": self.driver,
            "label": self.label,
            "state": state.value,
            "age_s": age,
            "observed_at": self.at.isoformat() if self.at else None,
            "recent": recent,
        }
        if state not in (State.UNPLUGGED, State.CONNECTED, State.CHARGING):
            return result
        if age is not None and (limit := r.home_limit(settings)):
            result["home_limit"] = limit
        confirmed = (
            state != State.UNPLUGGED
            and r.total_wh is not None
            and r.session_wh is not None
            and self.log.matches(r.total_wh - r.session_wh)
        )
        return {
            **result,
            "power_w": r.power_w,
            "currents_ma": r.currents_ma if not r.warnings else None,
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
