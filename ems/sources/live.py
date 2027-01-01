"""Live, READ-ONLY device adapters (SPEC §6). HomeWizard energy meters via the token-less v1
local API (`GET http://<ip>/api/v1/data`), composed into a `LiveSource` that yields a
sign-normalised `RawSample`.

NOTHING in this module ever writes to a device — it is sense-only. Network I/O is injectable
(`http_get`) so unit tests never touch hardware (CLAUDE.md: no hardware in tests).

`LiveSource.read_sample()` reports WHICH signals it actually read this cycle. The recorder marks
only those fresh, so an unreachable meter — or the battery, whose read client may be absent/
unprovisioned — ages to STALE/MISSING and the data-quality gate falls back to AUTO (fail-safe).
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Protocol

from ems.domain import MeterCounter, RawSample
from ems.meter_counters import counters_from_payload

_log = logging.getLogger("ems.sources.live")

JsonGet = Callable[[str], dict]


def _httpx_get(url: str, timeout: float) -> dict:
    from ems.http_client import request as http_request
    from ems.url_safety import prepare_outbound_request

    pinned, extra = prepare_outbound_request(url, allow_private=True)
    r = http_request("GET", pinned, profile="lan_read", timeout=timeout, headers=extra)
    r.raise_for_status()
    return r.json()


class HomeWizardMeter:
    """A HomeWizard energy meter on the local v1 API. `read()` returns the raw /api/v1/data dict."""

    def __init__(self, ip: str, *, timeout: float = 4.0, http_get: JsonGet | None = None) -> None:
        self.ip = ip
        self.url = f"http://{ip}/api/v1/data"
        self.timeout = timeout
        # Capture the timeout by value so a later attribute change can't silently alter the
        # default getter's network behaviour mid-run.
        _timeout = timeout
        self._get = http_get or (lambda url: _httpx_get(url, _timeout))

    def read(self) -> dict:
        # #232: pin/reject at the meter call so injected getters (``make_json_get`` from
        # ``build_wiring``) cannot dial DNS→loopback/metadata. Cleartext URL is rewritten to
        # the checked IP; HomeWizard's IP API does not require the original Host header.
        from ems.url_safety import prepare_outbound_request

        pinned, _extra = prepare_outbound_request(self.url, allow_private=True)
        return self._get(pinned)


# --- sign normalisation (SPEC §4.1), pure + unit-tested against real captured payloads ---


def _phase_currents(payload: dict | None) -> tuple[float, ...]:
    from math import isfinite

    if not payload:
        return ()
    values = [payload.get(f"active_current_l{line}_a") for line in (1, 2, 3)]
    if values[1:] == [None, None]:
        values = values[:1]
    if not all(type(v) in (float, int) and -1000 < v < 1000 and isfinite(v) for v in values):
        return ()
    return tuple(abs(float(v)) for v in values)


def grid_w(p1: dict) -> float:
    """P1 net grid flow, already +import / −export — matches the domain convention directly."""
    return float(p1["active_power_w"])


def solar_w(meter: dict) -> float:
    """PV production (>= 0). This solar meter registers production as EXPORT — `active_power_w` is
    NEGATIVE while producing and its import register stays ~0 (confirmed live 2026-06-28: −2027 W at
    2 kW production). So production = −active_power_w, clamped at 0. Per docs/energy-model.md we
    negate-and-clamp rather than take the magnitude, so a tiny night-time inverter *draw* (small
    positive) reads 0 instead of fake production."""
    return max(0.0, -float(meter["active_power_w"]))


def ev_w(meter: dict) -> float:
    """EV charging is consumption (>= 0); clamp any spurious negative to 0."""
    return max(0.0, float(meter["active_power_w"]))


def gas_m3(p1: dict) -> float | None:
    """Cumulative gas meter reading (m³) from the P1 dict, when a gas meter is paired to it;
    None when absent (no gas meter, or the field is missing/null)."""
    return float(p1["total_gas_m3"]) if p1.get("total_gas_m3") is not None else None


class BatteryReader(Protocol):
    """Read-only battery sense: instantaneous power (+discharge/−charge) and SoC %."""

    def read_power_soc(self) -> tuple[float, float]: ...


class RoleRoute(Protocol):
    def route(
        self, payloads: dict[str, dict], towers: list, sample: RawSample, fresh: set[str],
    ) -> tuple[RawSample, set[str]]: ...


class LiveSource:
    """Compose HomeWizard meters (grid/solar/ev) + an optional read-only battery client
    (battery power + SoC). Read-only; never commands a device."""

    def __init__(
        self,
        *,
        p1: HomeWizardMeter,
        solar: HomeWizardMeter | None = None,
        car: HomeWizardMeter | None = None,
        battery: BatteryReader | None = None,
    ) -> None:
        # A meter the operator hasn't configured is None — NOT the P1 meter standing in for it. P1
        # is net grid flow; reusing it as the solar/EV meter would corrupt load reconstruction, the
        # EV guard and forecast learning (energy review #2). An absent meter never reports fresh, so
        # its signal ages to missing and the data-quality badge degrades the feature.
        self.p1 = p1
        self.solar = solar
        self.car = car
        self.battery = battery
        # Last good value per signal, so a single failed read reuses the prior number for load
        # reconstruction while that signal is (correctly) reported as not-fresh this cycle.
        self._last = {"grid": 0.0, "solar": 0.0, "ev": 0.0, "battery": 0.0, "soc": 0.0}
        # Full payloads of the last read, for the extra data in the device overview (ems.devices
        # picks the fields). Meters that did not answer are absent.
        self.payloads: dict[str, dict] = {}
        # Set by ems.roles.attach: compares, and later answers, through the device roles.
        self.roles: RoleRoute | None = None

    def read_sample(self) -> tuple[RawSample, set[str]]:
        fresh: set[str] = set()
        # Two reads can overlap (recorder and dashboard). Each keeps to its own answers.
        values = dict(self._last)
        p1_payload: dict | None = None
        # Raw payloads of the meters read OK this cycle, for their cumulative kWh registers.
        payloads: dict[str, dict] = {}
        towers: list = []

        def attempt(signal: str, read: Callable[[], float]) -> None:
            try:
                values[signal] = self._last[signal] = read()
                fresh.add(signal)
            except Exception as exc:
                # Keep last value; the signal ages to STALE/MISSING (fail-safe). Log it so a
                # firmware field-rename looks different from an outage (explainability §).
                _log.warning("live signal %r read failed (%s: %s); keeping last value",
                             signal, type(exc).__name__, exc)

        def read_p1() -> dict:
            nonlocal p1_payload
            p1_payload = self.p1.read()
            payloads["p1"] = p1_payload
            return p1_payload

        def read_meter(role: str, meter: HomeWizardMeter) -> dict:
            payload = meter.read()
            payloads[role] = payload
            return payload

        def read_battery() -> None:
            assert self.battery is not None
            try:
                # The cluster also hands over the towers it added up, for the device roles.
                cluster = getattr(self.battery, "read_cluster", None)
                if cluster is not None:
                    power_w, soc, found = cluster()
                    towers.extend(found)
                else:
                    power_w, soc = self.battery.read_power_soc()
                values["battery"] = self._last["battery"] = power_w
                values["soc"] = self._last["soc"] = soc
                fresh.update({"battery", "soc"})
            except Exception as exc:
                _log.warning("battery read failed (%s: %s); battery/soc not fresh",
                             type(exc).__name__, exc)

        # Every device on its own thread: they answer independently, so offline devices cost one
        # timeout together instead of one each, and the readings lie closer together in time.
        # Each task writes only its own signals.
        reads: list[Callable[[], None]] = [
            lambda: attempt("grid", lambda: grid_w(read_p1())),
        ]
        if self.solar is not None:
            solar_meter = self.solar
            reads.append(
                lambda: attempt("solar", lambda: solar_w(read_meter("solar", solar_meter))))
        if self.car is not None:
            car_meter = self.car
            reads.append(lambda: attempt("ev", lambda: ev_w(read_meter("car", car_meter))))
        if self.battery is not None:
            reads.append(read_battery)
        with ThreadPoolExecutor(max_workers=len(reads)) as pool:
            for done in [pool.submit(read) for read in reads]:
                done.result()
        # Gas is best-effort and NOT a tracked freshness signal (SPEC/CO2 backlog B-02): a paired
        # gas meter surfaces its cumulative m3 reading on the P1 payload, but its absence/failure
        # must never age grid/solar/ev/battery/soc or block the sample.
        gas_value: float | None = None
        try:
            # P1 did not answer: no gas this cycle. Asking again only waits out a second timeout.
            gas_value = gas_m3(p1_payload) if p1_payload is not None else None
        except Exception as exc:
            _log.warning("gas signal read failed (%s: %s); reporting no gas reading",
                         type(exc).__name__, exc)
        # Counters are best-effort and NOT freshness signals: a payload without registers, or one
        # that fails to parse, just records nothing (daily totals fall back to power-based).
        self.payloads = payloads
        counters: list[MeterCounter] = []
        for role in ("p1", "solar", "car"):
            payload = payloads.get(role)
            if payload is None:
                continue
            try:
                counter = counters_from_payload(role, payload)
            except Exception as exc:
                _log.warning("meter counter parse failed for %s (%s: %s)",
                             role, type(exc).__name__, exc)
                continue
            if counter is not None:
                counters.append(counter)
        sample = RawSample(
            grid_power_w=values["grid"],
            solar_power_w=values["solar"],
            battery_power_w=values["battery"],
            ev_power_w=values["ev"],
            soc_pct=values["soc"],
            total_gas_m3=gas_value,
            phase_current_a=_phase_currents(p1_payload) if "grid" in fresh else (),
            meter_counters=tuple(counters),
        )
        if self.roles is not None:
            return self.roles.route(payloads, towers, sample, fresh)
        return sample, fresh

    def read(self) -> RawSample:
        return self.read_sample()[0]
