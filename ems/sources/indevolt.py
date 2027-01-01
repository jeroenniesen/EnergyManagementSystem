"""Indevolt SolidFlex OpenData — READ-ONLY client (SPEC §6.5).

Read protocol (matched to the official INDEVOLT/homeassistant-indevolt integration, which needs
only the device IP — no key, no provisioning):

    POST http://<ip>:8080/rpc/Indevolt.GetData?config={"t":[<keys>]}   (JSON, spaces stripped)
    -> {"<key>": value, ...}   (request at most 8 keys per call)

Read-only by design — there is NO SetData/charge/discharge here; the user's battery is never
changed. Network I/O is injectable so unit tests never touch hardware.

Data-point keys (SF2000 / Gen-2):
  6002 = Battery SoC (%)        6000 = Battery power (W, magnitude)
  6001 = Charge/discharge state (1000 static · 1001 charging · 1002 discharging)
  7101 = Working mode (0 outdoor · 1 self-consumption · 4 real-time · 5 schedule)
  142  = Rated capacity (kWh)   7120 = Meter connection status (1000 on · 1001 off)
"""
from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass

_log = logging.getLogger("ems.sources.indevolt")

DEFAULT_PORT = 8080
K_SOC, K_POWER, K_STATE, K_MODE, K_CAPACITY, K_METER_CONN = 6002, 6000, 6001, 7101, 142, 7120
K_ROLE = 606  # Master/Slave identification (1000 master · 1001 slave · 1002 none)
_STATE_CHARGING, _STATE_DISCHARGING = 1001, 1002
_ROLE_LABEL = {1000: "master", 1001: "slave", 1002: "none"}
# Working-mode register (7101) values; the car-guard-critical distinction is "self-consumption"
# (the battery WILL discharge to cover the car) vs "standby" (it won't).
_MODE_OUTDOOR, _MODE_SELF, _MODE_REALTIME, _MODE_SCHEDULE = 0, 1, 4, 5


def tower_mode_label(mode_reg: object, state_reg: object) -> str | None:
    """Human label for a tower's actual working mode (7101) + state (6001). This is what reveals
    whether a tower really went to standby on an idle command, or is still self-consuming (and so
    discharging into the car). None when the register is missing/unrecognised."""
    try:
        m = int(mode_reg)
    except (TypeError, ValueError):
        return None
    if m == _MODE_SELF:
        return "self-consumption"
    if m == _MODE_REALTIME:
        if state_reg == _STATE_CHARGING:
            return "charging"
        if state_reg == _STATE_DISCHARGING:
            return "discharging"
        return "standby"
    return {_MODE_OUTDOOR: "outdoor", _MODE_SCHEDULE: "schedule"}.get(m)

# (keys) -> {"<key>": value}. Default does the real POST; tests inject a stub.
GetDataPost = Callable[[Iterable[int]], dict]


class BatteryUnavailable(RuntimeError):
    """The OpenData read returned nothing usable (unreachable / unexpected response)."""


def _post_getdata(url: str, keys: Iterable[int], timeout: float) -> dict:
    from ems.http_client import request as http_request
    from ems.url_safety import prepare_outbound_request

    config = json.dumps({"t": list(keys)}).replace(" ", "")
    pinned, extra = prepare_outbound_request(url, allow_private=True)
    r = http_request(
        "POST", pinned, profile="lan_read", params={"config": config}, timeout=timeout,
        headers=extra,
    )
    r.raise_for_status()
    return r.json()


def signed_battery_power(power_magnitude: float, state: object) -> float:
    """Domain sign (+discharge / −charge) from the |power| value + the state register."""
    p = abs(power_magnitude)
    if state == _STATE_CHARGING:
        return -p
    if state == _STATE_DISCHARGING:
        return p
    return 0.0  # static / unknown


class IndevoltReadClient:
    """Read-only battery sense. Implements the LiveSource BatteryReader protocol
    (`read_power_soc() -> (power_w, soc_pct)`). Never writes to the device."""

    def __init__(
        self,
        ip: str,
        *,
        port: int = DEFAULT_PORT,
        timeout: float = 4.0,
        rpc_post: GetDataPost | None = None,
    ) -> None:
        self.ip = ip
        self._url = f"http://{ip}:{port}/rpc/Indevolt.GetData"
        _timeout = timeout
        self._post = rpc_post or (lambda keys: _post_getdata(self._url, keys, _timeout))

    def read_keys(self, keys: Iterable[int]) -> dict:
        return self._post(keys)

    def read_power_soc(self) -> tuple[float, float]:
        """Return (battery_power_w, soc_pct). Raises BatteryUnavailable on any failure so the
        caller treats battery/soc as not-fresh (fail-safe)."""
        try:
            data = self.read_keys([K_SOC, K_POWER, K_STATE])
        except Exception as exc:
            raise BatteryUnavailable(f"Indevolt read failed: {type(exc).__name__}: {exc}") from exc
        if not data:
            raise BatteryUnavailable("Indevolt GetData returned empty")
        soc, mag, state = data.get(str(K_SOC)), data.get(str(K_POWER)), data.get(str(K_STATE))
        if soc is None or mag is None:
            raise BatteryUnavailable(f"Indevolt response missing SoC/power; keys: {sorted(data)}")
        try:
            return signed_battery_power(float(mag), state), float(soc)
        except (TypeError, ValueError) as exc:
            raise BatteryUnavailable(f"Indevolt SoC/power not numeric: {exc}") from exc


@dataclass(frozen=True)
class TowerReading:
    """One tower's read-only state. `soc_pct`/`power_w` are None/0 when the tower is offline this
    cycle; `capacity_kwh`/`role` may be cached from an earlier read."""

    ip: str
    soc_pct: float | None
    power_w: float
    capacity_kwh: float | None
    role: str | None
    online: bool
    mode: str | None = None  # actual working mode (self-consumption / standby / charging / …)
    # Unsigned K_POWER. Signed ``power_w`` is 0 while the state is static, even when this
    # register is still hundreds of watts — the stall check needs the magnitude to tell
    # a real stop from that idle label.
    power_magnitude_w: float | None = None


def aggregate_soc(readings: list[TowerReading]) -> float:
    """System SoC % from per-tower readings. Capacity-weighted when every tower reports a usable
    capacity (a half-full big tower outweighs a half-full small one); plain mean otherwise.
    Readings without a SoC are ignored; raises ValueError if none has one."""
    valid = [r for r in readings if r.soc_pct is not None]
    if not valid:
        raise ValueError("aggregate_soc requires at least one reading with a SoC")
    caps = [r.capacity_kwh for r in valid]
    if all(c and c > 0 for c in caps):
        return sum(r.soc_pct * r.capacity_kwh for r in valid) / sum(caps)  # type: ignore[operator,arg-type]
    return sum(r.soc_pct for r in valid) / len(valid)  # type: ignore[misc]


class DeviceQuiesce:
    """Per-MASTER coordination between the battery WRITE path (IndevoltBatteryDriver.apply's SetData
    sequence) and the cluster READ path (IndevoltClusterReader) — F1 device-I/O quiesce.

    The Indevolt exposes ONE small embedded HTTP server, shared with Home Assistant and the vendor
    app; under ~10 kW car charging it saturates. If the EMS's ~8-10 s reads pile onto it exactly
    while a 4-POST charge sequence is trying to land, the write fails and its retries amplify the
    load (the diagnosed production failure). While a write sequence is IN FLIGHT — plus a short
    SETTLE TAIL after it — this suppresses device reads: the reader serves its last cached value
    instead of issuing a fresh round-trip.

    Reads do a NON-BLOCKING check (`reads_suppressed`) and fall back to cache; they NEVER wait on
    the writer, so a slow/wedged write can't starve reads — the settle tail is time-bounded and the
    in-flight count is released in a `finally`. The write path likewise never blocks on a read
    (reads hold no lock the writer needs), so a write acquires even mid read-burst.

    Thread-safe with a `threading.Lock`: both paths run on `asyncio.to_thread` worker threads, so an
    `asyncio.Lock` (event-loop-bound, not thread-safe) would be wrong here. Share ONE instance by
    threading it through both the reader and the driver addressing the same master IP (see
    ems/connection.py). Default is per-object (quiesce=None → each builds its own), so a standalone
    reader/driver behaves exactly as before — F1 is inert until a writer shares the lock."""

    def __init__(
        self, *, settle_seconds: float = 4.0, clock: Callable[[], float] | None = None,
    ) -> None:
        self._settle_seconds = max(0.0, float(settle_seconds))
        self._clock = clock or time.monotonic
        self._guard = threading.Lock()  # guards the counters below; held only momentarily
        self._in_flight = 0             # active write sequences (writes may overlap → a count)
        self._quiet_until = 0.0         # settle-tail deadline after the last write released

    @contextmanager
    def writing(self):
        """Hold around a write's ACTUAL HTTP calls. Reads are suppressed while held and for
        `settle_seconds` after release — whether the write succeeded, was rejected, or timed out
        (the finally always sets the settle deadline, so reads recover on their own)."""
        with self._guard:
            self._in_flight += 1
        try:
            yield
        finally:
            with self._guard:
                self._in_flight -= 1
                self._quiet_until = self._clock() + self._settle_seconds

    def reads_suppressed(self) -> bool:
        """True while a write is in flight OR we are still inside the settle tail — the reader
        should serve its cached value rather than add a read to the shared device."""
        with self._guard:
            return self._in_flight > 0 or self._clock() < self._quiet_until


class IndevoltClusterReader:
    """Read several Indevolt towers as ONE logical battery (SPEC §6.5). Aggregates SoC
    (capacity-weighted) and power (signed sum) and exposes per-tower detail. Implements the
    LiveSource BatteryReader protocol (`read_power_soc()`), so a single- or multi-tower cluster is
    wired identically. Read-only: never writes. Tolerant of a tower dropping out — it aggregates
    over whatever is reachable and only fails when NONE responds (fail-safe)."""

    # SoC/power/mode are dynamic (read every cycle); capacity/role are static (read once, cached).
    _KEYS = (K_SOC, K_POWER, K_STATE, K_MODE, K_ROLE, K_CAPACITY)

    def __init__(
        self, clients: list[IndevoltReadClient], *, cache_seconds: float = 10.0,
        clock: Callable[[], float] | None = None,
        quiesce: DeviceQuiesce | None = None,
    ) -> None:
        self._clients = list(clients)
        self.addresses = [c.ip for c in self._clients]
        self._cap_cache: dict[str, float] = {}
        self._role_cache: dict[str, str] = {}
        # F1: shared with the write path so device reads back off while a SetData sequence (+ settle
        # tail) lands. None → own instance (never triggered standalone; behaviour unchanged).
        self._quiesce = quiesce or DeviceQuiesce()
        # Coalesce the actual device read across the several callers that want tower data in quick
        # succession (the live sample's read_power_soc AND /api/battery's read_towers, the control
        # loop, multiple endpoints). The Indevolt's little embedded server is SHARED with Home
        # Assistant and the Indevolt app, so this keeps a burst of internal callers down to ONE
        # round-trip per `cache_seconds`. The recorder runs far slower than this, so its history
        # samples are always fresh.
        import time as _time

        self._cache_seconds = cache_seconds
        self._clock = clock or _time.monotonic
        self._cache: tuple[float, list[TowerReading]] | None = None
        # One device read at a time: a second caller waits for it and reuses the result.
        self._read_lock = threading.Lock()

    def read_installation(self, addresses: list[str] | None = None) -> dict | None:
        from ems.sources.battery_installation import indevolt_tower, installation

        # Preview newly entered addresses using the standard API port. Reuse
        # the configured transport (and its port) for already linked towers.
        existing = {c.ip: c for c in self._clients}
        clients = self._clients if addresses is None else [
            existing.get(ip) or IndevoltReadClient(ip, timeout=2.5) for ip in addresses
        ]
        towers = []
        for client in clients:
            if self._quiesce.reads_suppressed():
                return None
            towers.append(indevolt_tower(client, _ROLE_LABEL))
        return installation(towers)

    def _read_one(self, client: IndevoltReadClient) -> TowerReading:
        try:
            data = client.read_keys(self._KEYS)
            soc = float(data[str(K_SOC)])
            raw_power = float(data[str(K_POWER)])
            power = signed_battery_power(raw_power, data.get(str(K_STATE)))
            magnitude = abs(raw_power)
        except Exception as exc:  # one tower down must not sink the cluster read
            _log.warning("Indevolt tower %s read failed (%s: %s)", client.ip,
                         type(exc).__name__, exc)
            # Offline this cycle: no current SoC/power (None/0 per the contract); capacity/role
            # may still be shown from an earlier read.
            return TowerReading(client.ip, None, 0.0,
                                self._cap_cache.get(client.ip),
                                self._role_cache.get(client.ip), online=False)
        cap = data.get(str(K_CAPACITY))
        if cap is not None and float(cap) > 0:
            self._cap_cache[client.ip] = float(cap)
        # The device returns the role register as a STRING ("1000"); coerce before mapping.
        role = None
        raw_role = data.get(str(K_ROLE))
        if raw_role is not None:
            try:
                role = _ROLE_LABEL.get(int(raw_role))
            except (TypeError, ValueError):
                role = None
        if role is not None:
            self._role_cache[client.ip] = role
        mode = tower_mode_label(data.get(str(K_MODE)), data.get(str(K_STATE)))
        return TowerReading(client.ip, soc, power, self._cap_cache.get(client.ip),
                            self._role_cache.get(client.ip), online=True, mode=mode,
                            power_magnitude_w=magnitude)

    def _cached_towers(self) -> list[TowerReading] | None:
        """The snapshot to serve instead of a device read, or None when a read is needed."""
        if self._cache is None:
            return None
        # A recent snapshot is reused (eases load on the shared device).
        if self._clock() - self._cache[0] < self._cache_seconds:
            return self._cache[1]
        # F1: while a battery write sequence (+ its settle tail) is landing on the device's single
        # embedded HTTP server, do NOT add a read — serve the last cached value even if it is now
        # stale (the write path shares this quiesce per master). Without a cache there is nothing
        # to serve, so that case does a real read.
        if self._quiesce.reads_suppressed():
            return self._cache[1]
        return None

    def read_towers(self) -> list[TowerReading]:
        cached = self._cached_towers()
        if cached is not None:
            return cached
        with self._read_lock:
            cached = self._cached_towers()
            if cached is not None:
                return cached
            # Towers are separate devices: read them side by side, so two offline towers cost one
            # timeout instead of two. Stamp AFTER the read: an outage outlasts the window, and
            # stamping before it made the next caller in the same cycle wait all over again.
            if len(self._clients) > 1:
                with ThreadPoolExecutor(max_workers=len(self._clients)) as pool:
                    towers = list(pool.map(self._read_one, self._clients))
            else:
                towers = [self._read_one(c) for c in self._clients]
            self._cache = (self._clock(), towers)
            return towers

    def read_cluster(self) -> tuple[float, float, list[TowerReading]]:
        """Power, charge level and the tower readings they were calculated from."""
        towers = self.read_towers()
        online = [t for t in towers if t.online and t.soc_pct is not None]
        if not online:
            raise BatteryUnavailable("no Indevolt tower reachable")
        return sum(t.power_w for t in online), aggregate_soc(online), towers

    def read_power_soc(self) -> tuple[float, float]:
        return self.read_cluster()[:2]
