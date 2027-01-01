"""Which device answers each question EMS calculates with (SPEC "Device roles").

A *role* is a fixed question: what flows through the grid connection, what do the panels make,
what does the battery do, what does the car take. Devices only offer readings; a role names the
device that answers. This module turns device readings into the same signals ``LiveSource``
already produces.

Two stages, never skipped:

* **shadow** (default): ``LiveSource`` keeps deciding. Every read is also calculated through the
  roles and compared exactly. Differences are recorded and restart the proof.
* **leading**: only after :func:`Evidence.passed`, switched on by an administrator. Then the roles
  answer, and solar and car may come from other measured devices.

Grid and battery have exactly one source. Solar and car may add up several; when one of them is
silent the total is unknown, never lower. Nothing here contacts a device or imports control code.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import threading
from collections.abc import Callable, Iterable, Mapping
from contextlib import closing
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from ems.domain import MeterCounter, RawSample
from ems.meter_counters import counters_from_payload

_log = logging.getLogger("ems.roles")

CONFIG_KEY = "roles.config"
EVIDENCE_KEY = "roles.evidence"
METER = "meter"  # the meter configured under Settings
PLUG = "plug:"
PLUG_MAX_AGE = timedelta(seconds=150)

MIN_DAYS = 7
# EMS may be off for a moment (the proof needs a restart), but not for half the week.
MIN_HOURS = 160

Values = dict[str, float]


@dataclass(frozen=True)
class Config:
    """Chosen sources. An empty tuple means nobody has this role."""

    leading: bool = False
    solar: tuple[str, ...] = (METER,)
    ev: tuple[str, ...] = (METER,)

    @classmethod
    def parse(cls, raw: object) -> Config:
        """Stored choice. Anything unreadable raises, so a broken choice is never guessed."""
        if raw is None:
            return cls()
        if not isinstance(raw, dict) or type(raw.get("leading")) is not bool:
            raise ValueError("roles")
        return cls(raw["leading"], sources(raw.get("solar")), sources(raw.get("ev")))

    def dump(self) -> dict[str, Any]:
        return {"leading": self.leading, "solar": list(self.solar), "ev": list(self.ev)}


def reset_after_restore(db: sqlite3.Connection) -> None:
    """Preserve preferred inputs, never the authority to lead or switch hardware."""
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                  "AND name='plug_details'").fetchone():
        db.execute("UPDATE plug_details SET switching=0")
    db.execute("DELETE FROM runtime_state WHERE key=?", (EVIDENCE_KEY,))
    row = db.execute("SELECT value FROM runtime_state WHERE key=?", (CONFIG_KEY,)).fetchone()
    if row:
        try:
            choice = Config.parse(json.loads(row[0]))
        except (ValueError, TypeError, RecursionError):
            choice = Config()
        db.execute("UPDATE runtime_state SET value=? WHERE key=?",
                   (json.dumps(replace(choice, leading=False).dump()), CONFIG_KEY))


def sources(raw: object) -> tuple[str, ...]:
    if not isinstance(raw, (list, tuple)) or len(raw) > 8 or len(set(raw)) != len(raw):
        raise ValueError("roles")
    if not all(isinstance(s, str) and len(s) <= 64
               and (s == METER or (s.startswith(PLUG) and len(s) > len(PLUG))) for s in raw):
        raise ValueError("roles")
    return tuple(raw)


# --- devices: readings with one meaning each -----------------------------------------------------


def _number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def meter(payload: Mapping[str, Any]) -> Values:
    """A HomeWizard meter: power is + for import and − for export, as the device reports it."""
    values: Values = {}
    for key, name in (("power", "active_power_w"), ("gas_total", "total_gas_m3")):
        if (value := _number(payload.get(name))) is not None:
            values[key] = value
    lines = [payload.get(f"active_current_l{i}_a") for i in (1, 2, 3)]
    if lines[1] is None and lines[2] is None:
        lines = lines[:1]
    if all(type(a) in (int, float) and -1000 < a < 1000 for a in lines):
        values |= {f"current_l{i}": abs(float(a)) for i, a in enumerate(lines, 1)}
    return values


def battery(towers: Iterable[Any]) -> Values:
    """All towers as one battery. A silent tower is left out, as long as another one answers."""
    online = [t for t in towers if t.online and t.soc_pct is not None]
    if not online:
        return {}
    weights = [t.capacity_kwh for t in online]
    if not all(w and w > 0 for w in weights):
        weights = [1] * len(online)
    charge = sum(t.soc_pct * w for t, w in zip(online, weights, strict=True)) / sum(weights)
    return {"power": sum(t.power_w for t in online), "soc": charge}


# --- roles ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Signals:
    """Answers per role. A missing key means unknown."""

    values: Values = field(default_factory=dict)
    gas: float | None = None
    currents: tuple[float, ...] = ()
    counters: tuple[MeterCounter, ...] = ()


def _total(chosen: Iterable[str], readings: Mapping[str, float | None]) -> float | None:
    """The sum of all chosen sources, or unknown as soon as one of them is."""
    found = [readings.get(source) for source in chosen]
    if not found or any(v is None for v in found):
        return None
    return sum(v for v in found if v is not None)


def resolve(config: Config, payloads: Mapping[str, Mapping[str, Any]], towers: Iterable[Any],
            plugs: Mapping[str, float]) -> Signals:
    """Every role from the devices that answered. `plugs` holds watts in the role's direction."""
    meters = {name: meter(payload) for name, payload in payloads.items()}
    cells = battery(towers)
    values: Values = {}

    def answer(role: str, value: float | None) -> None:
        if value is not None:
            values[role] = value

    grid = meters.get("p1", {})
    answer("grid", grid.get("power"))
    answer("battery", cells.get("power"))
    answer("soc", cells.get("soc"))
    # A solar meter counts production as export. A small draw at night is not production.
    made = meters.get("solar", {}).get("power")
    answer("solar", _total(config.solar, {
        METER: None if made is None else max(0.0, -made), **plugs}))
    taken = meters.get("car", {}).get("power")
    answer("ev", _total(config.ev, {METER: None if taken is None else max(0.0, taken), **plugs}))

    # A register only counts for a role when that one meter is the whole answer. Otherwise the
    # daily totals come from power, as they do for a meter without registers.
    whole = {"p1": True, "solar": config.solar == (METER,), "car": config.ev == (METER,)}
    counters = []
    for name in ("p1", "solar", "car"):
        if whole[name] and name in payloads:
            try:
                counter = counters_from_payload(name, payloads[name])
            except Exception:
                continue
            if counter is not None:
                counters.append(counter)
    currents = tuple(grid[k] for k in ("current_l1", "current_l2", "current_l3") if k in grid)
    return Signals(values, grid.get("gas_total"), currents if "grid" in values else (),
                   tuple(counters))


def differences(sample: RawSample, fresh: set[str], signals: Signals,
                compared: Iterable[str] = ("grid", "solar", "ev", "battery", "soc")) -> list[str]:
    """Names of everything that is not exactly the same through both routes."""
    current = {
        "grid": sample.grid_power_w, "solar": sample.solar_power_w, "ev": sample.ev_power_w,
        "battery": sample.battery_power_w, "soc": sample.soc_pct,
    }
    compared = set(compared)
    wrong = [
        name for name, value in current.items()
        if name in compared and (
            (name in fresh) != (name in signals.values)
            or (name in fresh and value != signals.values[name]))
    ]
    if "grid" in compared:
        if sample.total_gas_m3 != signals.gas:
            wrong.append("gas")
        if sample.phase_current_a != signals.currents:
            wrong.append("phase_current")
    names = {"p1": "grid", "solar": "solar", "car": "ev"}

    def counted(counters: Iterable[MeterCounter]) -> dict[str, MeterCounter]:
        return {c.meter: c for c in counters if names.get(c.meter) in compared}

    if counted(sample.meter_counters) != counted(signals.counters):
        wrong.append("counters")
    return wrong


# --- proof ---------------------------------------------------------------------------------------


@dataclass
class Evidence:
    """What the comparison has shown since `since`. One difference starts it over."""

    devices: str = ""  # which meters were compared; another set needs its own proof
    since: str = ""
    samples: int = 0
    hours: int = 0
    last_hour: str = ""
    outages: int = 0
    awaiting_recovery: bool = False
    restarts: int = 0
    last_difference: str = ""
    different: list[str] = field(default_factory=list)

    def checks(self, now: datetime) -> dict[str, bool]:
        try:
            days = (now - datetime.fromisoformat(self.since)) / timedelta(days=1)
        except (ValueError, TypeError):
            days = 0.0
        return {
            "days": days >= MIN_DAYS,
            "hours": self.hours >= MIN_HOURS,
            "outage": self.outages >= 1 and not self.awaiting_recovery,
            "restart": self.restarts >= 1,
        }

    def passed(self, now: datetime) -> bool:
        return all(self.checks(now).values())

    def report(self, now: datetime) -> dict[str, Any]:
        return {
            "since": self.since or None, "samples": self.samples, "hours": self.hours,
            "min_days": MIN_DAYS, "min_hours": MIN_HOURS,
            "outages": self.outages, "restarts": self.restarts,
            "last_difference": self.last_difference or None, "different": self.different,
            "checks": self.checks(now), "passed": self.passed(now),
        }


class State:
    """Two keys in `runtime_state`. Synchronous, because reads happen on worker threads."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path

    def get(self, key: str) -> Any:
        with closing(sqlite3.connect(self.db_path, timeout=2)) as db, db:
            self._table(db)
            row = db.execute("SELECT value FROM runtime_state WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, key: str, value: object) -> None:
        with closing(sqlite3.connect(self.db_path, timeout=2)) as db, db:
            self._table(db)
            db.execute("INSERT OR REPLACE INTO runtime_state (key, value) VALUES (?, ?)",
                       (key, json.dumps(value)))

    @staticmethod
    def _table(db: sqlite3.Connection) -> None:
        db.execute("CREATE TABLE IF NOT EXISTS runtime_state "
                   "(key TEXT PRIMARY KEY, value TEXT NOT NULL)")


class Roles:
    """Sits behind ``LiveSource.read_sample``. Never lets a problem of its own reach the meters."""

    ORDER = ("grid", "solar", "ev", "battery", "soc")

    def __init__(self, state: State, installed: Iterable[str],
                 clock: Callable[[], datetime] = lambda: datetime.now(UTC),
                 identity: str = "") -> None:
        self.state = state
        self.installed = set(installed)  # roles with a configured device: grid, solar, ev, battery
        self.identity = identity  # of the addresses this process reads
        self.clock = clock
        # uid -> watts, filled by the plug poll. Only plugs that answered recently.
        self.plugs: Callable[[], Mapping[str, float]] = dict
        self.lock = threading.Lock()
        self.broken = False
        self.pending = False  # another choice was saved and waits for a restart
        try:
            self.config = Config.parse(state.get(CONFIG_KEY))
        except Exception:
            # An unreadable choice must not fall back to another device without anyone knowing.
            _log.exception("device roles could not be read; EMS stays on automatic")
            self.config, self.broken = Config(leading=True), True
        self.evidence = self._load()
        self._last = dict.fromkeys(self.ORDER, 0.0)

    def _load(self) -> Evidence:
        # Previous proof counted hours when every meter was silent.
        devices = ",".join(["coverage-v2", *sorted(self.installed), self.identity])
        try:
            saved = Evidence(**self.state.get(EVIDENCE_KEY))
        except Exception:
            saved = Evidence()
        if saved.devices != devices or not saved.since:
            return Evidence(devices=devices)
        saved.restarts += 1
        return saved

    def _save(self) -> None:
        try:
            self.state.put(EVIDENCE_KEY, asdict(self.evidence))
        except sqlite3.Error:
            _log.warning("device role comparison could not be saved")

    def route(self, payloads: Mapping[str, Mapping[str, Any]], towers: Iterable[Any],
              sample: RawSample, fresh: set[str]) -> tuple[RawSample, set[str]]:
        """Compare, and answer through the roles once they lead. Called for every read."""
        with self.lock:
            try:
                if self.broken:
                    return sample, set()
                wrong = self._compare(payloads, towers, sample, fresh)
                if not self.config.leading:
                    return sample, fresh
                return self._lead(payloads, towers, sample, wrong)
            except Exception:
                _log.exception("device roles failed")
                # Leading without an answer means no fresh signal at all, so AUTO.
                return (sample, set()) if self.config.leading else (sample, fresh)

    def required_signals(self) -> set[str]:
        """A missing selected source invalidates a combined load sample."""
        needed = self.installed & {"grid", "battery"}
        if "battery" in needed:
            needed.add("soc")
        for role, sources_used in (("ev", self.config.ev), ("solar", self.config.solar)):
            if any(s != METER or role in self.installed for s in sources_used):
                needed.add(role)
        return needed

    def _standard(self) -> list[str]:
        """Roles still answered by their own meter, so both routes must agree."""
        chosen = {"solar": self.config.solar, "ev": self.config.ev}
        return [r for r in self.ORDER if not self.config.leading
                or chosen.get(r, (METER,)) == (METER,)]

    def _compare(self, payloads: Mapping[str, Mapping[str, Any]], towers: Iterable[Any],
                 sample: RawSample, fresh: set[str]) -> list[str]:
        now = self.clock()
        try:
            wrong = differences(
                sample, fresh, resolve(Config(), payloads, towers, {}), self._standard())
        except Exception:
            _log.exception("device role comparison failed")
            wrong = ["error"]
        proof, save = self.evidence, False
        if wrong:
            if proof.different != wrong:
                _log.warning("device roles differ from the current route: %s", ", ".join(wrong))
            self.evidence = Evidence(devices=proof.devices, last_difference=now.isoformat(),
                                     different=wrong)
            self._save()
            return wrong
        expected = self.installed | ({"soc"} if "battery" in self.installed else set())
        missing = expected - fresh
        if not missing:
            if not proof.since:
                proof.since, save = now.isoformat(), True
            if proof.awaiting_recovery:
                proof.awaiting_recovery, save = False, True
                proof.outages += 1
            proof.samples += 1
            hour = now.astimezone(UTC).strftime("%Y-%m-%dT%H")
            if hour > proof.last_hour:
                proof.last_hour, save = hour, True
                proof.hours += 1
        elif proof.since and not proof.awaiting_recovery:
            # Matching silence tests outage handling, never measurement coverage.
            proof.awaiting_recovery, save = True, True
        if save:
            self._save()
        return []

    def _lead(self, payloads: Mapping[str, Mapping[str, Any]], towers: Iterable[Any],
              sample: RawSample, wrong: list[str]) -> tuple[RawSample, set[str]]:
        plugs = {PLUG + uid: watts for uid, watts in self.plugs().items()}
        signals = resolve(self.config, payloads, towers, plugs)
        # Two routes that disagree about the same meter: neither is trusted.
        found = {k: v for k, v in signals.values.items() if k not in wrong and "error" not in wrong}
        self._last.update(found)
        last = self._last
        return replace(
            sample, grid_power_w=last["grid"], solar_power_w=last["solar"],
            ev_power_w=last["ev"], battery_power_w=last["battery"], soc_pct=last["soc"],
            total_gas_m3=signals.gas, phase_current_a=signals.currents if "grid" in found else (),
            meter_counters=signals.counters,
        ), set(found)

    def report(self) -> dict[str, Any]:
        with self.lock:
            return {
                "leading": self.config.leading and not self.broken, "broken": self.broken,
                "solar": list(self.config.solar) if self.config.leading else [METER],
                "ev": list(self.config.ev) if self.config.leading else [METER],
                "evidence": self.evidence.report(self.clock()),
            }


def fingerprint(p1: object, solar: object, car: object, towers: Iterable[str]) -> str:
    """Which devices are read, without storing their addresses. Another address starts a new
    proof: a few days of waiting is better than trusting a week of somebody else's readings."""
    parts = [str(x or "").strip() for x in (p1, solar, car)] + list(towers)
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]


def attach(source: Any, db_path: str) -> None:
    """Give a live source its roles. The demo source has nothing to compare."""
    if not hasattr(source, "roles"):
        return
    installed = {"grid"} | {role for role, name in
                            (("solar", "solar"), ("ev", "car"), ("battery", "battery"))
                            if getattr(source, name, None) is not None}
    meters = [getattr(getattr(source, name, None), "ip", "") for name in ("p1", "solar", "car")]
    towers = getattr(getattr(source, "battery", None), "addresses", [])
    source.roles = Roles(State(db_path), installed, identity=fingerprint(*meters, towers))
