"""Exact kWh from the meters' own cumulative registers (HomeWizard counters).

The recorder samples power once per cycle (default 300 s) and the daily rollups integrate those
snapshots, so a 3-minute kettle can fall between two samples. Every HomeWizard meter also keeps
cumulative kWh registers (P1: import/export plus the low/normal tariff split; kWh meters: import/
export). A day's energy is then simply "register at day end − register at day start", exact to
the meter's own resolution.

Pure functions only: parsing a device payload into a :class:`MeterCounter`, and turning stored
readings into deltas over a window. No I/O, so tests use canned payloads.

Safety rules (a counter is never trusted blindly):

* The value at a boundary is interpolated linearly between the two readings around it, and only
  when they are at most :data:`MAX_BRACKET_GAP` apart. Otherwise there is no counter answer and
  the caller keeps the power-based estimate.
* A register that goes DOWN inside the window (meter swap, reset, a different device on the same
  IP) invalidates that register for the window.
* A step between two consecutive readings that rises faster than :data:`MAX_KW` is rejected as
  implausible (a swapped meter or a role change with a higher register), and so is a window
  total above it.

:func:`quarter_grid_energy` answers the same question per quarter-hour, for the money figures.

Reporting-only: nothing here feeds the planner or battery control.
"""
from __future__ import annotations

from bisect import bisect_left
from collections.abc import Iterable, Mapping
from dataclasses import fields
from datetime import UTC, datetime, timedelta

from ems.domain import MeterCounter

# Readings further apart than this can't anchor a boundary (a long outage: we don't know when
# within the gap the energy flowed, so the day split would be a guess).
MAX_BRACKET_GAP = timedelta(hours=2)
# Plausibility ceiling for any one register: a Dutch 3×25 A connection tops out near 17 kW; 50 kW
# leaves headroom for 3×80 A and still catches a swapped or reset meter.
MAX_KW = 50.0
# Rounding headroom for the per-step check (registers report to 0.001 kWh; readings can land a
# few seconds apart).
STEP_SLACK_KWH = 0.05
# How far outside a window to look for the readings that bracket its boundaries.
LOOKAROUND = MAX_BRACKET_GAP

COUNTER_FIELDS: tuple[str, ...] = tuple(
    f.name for f in fields(MeterCounter) if f.name != "meter"
)

# HomeWizard local API v1 (`/api/v1/data`) → MeterCounter field. The P1 reports per-tariff
# registers (t1..t4 — NL uses t1 = low, t2 = normal); recent firmware also reports the totals.
_V1_KEYS: dict[str, str] = {
    "import_kwh": "total_power_import_kwh",
    "export_kwh": "total_power_export_kwh",
    "import_t1_kwh": "total_power_import_t1_kwh",
    "import_t2_kwh": "total_power_import_t2_kwh",
    "export_t1_kwh": "total_power_export_t1_kwh",
    "export_t2_kwh": "total_power_export_t2_kwh",
}
# API v2 (`/api/measurement`) spells the same registers without the `total_power_` prefix.
_V2_KEYS: dict[str, str] = {
    "import_kwh": "energy_import_kwh",
    "export_kwh": "energy_export_kwh",
    "import_t1_kwh": "energy_import_t1_kwh",
    "import_t2_kwh": "energy_import_t2_kwh",
    "export_t1_kwh": "energy_export_t1_kwh",
    "export_t2_kwh": "energy_export_t2_kwh",
}


def _num(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    v = float(value)
    return v if v == v and v >= 0.0 else None  # drop NaN / negatives


def _tariff_total(payload: Mapping[str, object], direction: str, prefix: str) -> float | None:
    """Sum t1..t4 when the device only reports the per-tariff registers (older P1 firmware)."""
    parts = [_num(payload.get(f"{prefix}{direction}_t{i}_kwh")) for i in range(1, 5)]
    present = [p for p in parts if p is not None]
    return sum(present) if present else None


def counters_from_payload(meter: str, payload: object) -> MeterCounter | None:
    """Parse a HomeWizard v1 or v2 measurement payload into a :class:`MeterCounter`.

    Returns None when the payload carries no import/export register at all (a device or firmware
    without counters), so the caller simply records nothing."""
    if not isinstance(payload, Mapping):
        return None
    keys = _V2_KEYS if "energy_import_kwh" in payload or "power_w" in payload else _V1_KEYS
    values = {name: _num(payload.get(key)) for name, key in keys.items()}
    prefix = "energy_" if keys is _V2_KEYS else "total_power_"
    if values["import_kwh"] is None:
        values["import_kwh"] = _tariff_total(payload, "import", prefix)
    if values["export_kwh"] is None:
        values["export_kwh"] = _tariff_total(payload, "export", prefix)
    if values["import_kwh"] is None and values["export_kwh"] is None:
        return None
    return MeterCounter(meter=meter, **values)


def _parse_ts(value: object) -> datetime | None:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value)
        except ValueError:
            return None
    else:
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(UTC)


def _series(rows: Iterable[Mapping[str, object]], field: str) -> list[tuple[datetime, float]]:
    out: list[tuple[datetime, float]] = []
    for r in rows:
        ts = _parse_ts(r.get("ts"))
        v = _num(r.get(field))
        if ts is not None and v is not None:
            out.append((ts, v))
    out.sort(key=lambda tv: tv[0])
    return out


def value_at(series: list[tuple[datetime, float]], t: datetime) -> float | None:
    """Register value at instant ``t``: exact on a reading, else linear between the two readings
    around ``t`` when they are at most :data:`MAX_BRACKET_GAP` apart; None otherwise."""
    t = t.astimezone(UTC)
    before: tuple[datetime, float] | None = None
    for ts, v in series:
        if ts == t:
            return v
        if ts < t:
            before = (ts, v)
            continue
        if before is None:
            return None
        (t0, v0), (t1, v1) = before, (ts, v)
        if t1 - t0 > MAX_BRACKET_GAP or v1 < v0:
            return None
        frac = (t - t0).total_seconds() / (t1 - t0).total_seconds()
        return v0 + (v1 - v0) * frac
    return None


def delta(
    rows: Iterable[Mapping[str, object]], field: str, start: datetime, end: datetime
) -> float | None:
    """kWh this register advanced over [start, end), or None when the counter can't answer
    (boundaries not bracketed, a reset inside the window, or an implausible jump)."""
    series = _series(rows, field)
    if len(series) < 2:
        return None
    lo = value_at(series, start)
    hi = value_at(series, end)
    if lo is None or hi is None:
        return None
    s, e = start.astimezone(UTC), end.astimezone(UTC)
    # Every step that contributes to the window: the readings inside it plus the two that bracket
    # its boundaries. Each step is checked on its own, so a jump can't hide in a day's average.
    before = [tv for tv in series if tv[0] < s][-1:]
    after = [tv for tv in series if tv[0] > e][:1]
    steps = before + [tv for tv in series if s <= tv[0] <= e] + after
    for (t0, a), (t1, b) in zip(steps, steps[1:], strict=False):
        if b < a:
            return None  # register went backwards: reset/swap — don't trust this window
        hours_step = (t1 - t0).total_seconds() / 3600.0
        if b - a > MAX_KW * hours_step + STEP_SLACK_KWH:
            return None  # jumped up faster than any connection can deliver: swap/role change
    d = hi - lo
    hours = max((e - s).total_seconds() / 3600.0, 1e-9)
    if d < 0.0 or d > MAX_KW * hours:
        return None
    return d


def _boundary_values(
    series: list[tuple[datetime, float]], bounds: list[datetime]
) -> list[float | None]:
    """`value_at` for many ascending instants; None too where a step around it is implausible."""
    times = [ts for ts, _ in series]
    out: list[float | None] = []
    for t in bounds:
        i = bisect_left(times, t)
        if i < len(series) and times[i] == t:
            out.append(series[i][1])
            continue
        if i == 0 or i == len(series):
            out.append(None)
            continue
        out.append(value_at(series[i - 1:i + 1], t))
    return out


def quarter_grid_energy(
    p1_rows: Iterable[Mapping[str, object]], start: datetime, end: datetime
) -> dict[datetime, tuple[float, float]]:
    """``{quarter start (UTC): (import kWh, export kWh)}`` for the quarters of [start, end) that
    the P1 registers can answer. Same trust rules as :func:`delta`, applied per quarter, so one
    bad reading costs a quarter and not the day."""
    rows = list(p1_rows)
    first, last = start.astimezone(UTC), end.astimezone(UTC)
    bounds = [first]
    while bounds[-1] < last:
        bounds.append(bounds[-1] + timedelta(minutes=15))
    registers: list[list[float | None]] = []
    for field in ("import_kwh", "export_kwh"):
        series = _series(rows, field)
        # Quarters touched by a step no connection can deliver, or a register that went back.
        bad: set[int] = set()
        for (t0, a), (t1, b) in zip(series, series[1:], strict=False):
            limit = MAX_KW * (t1 - t0).total_seconds() / 3600.0 + STEP_SLACK_KWH
            if b < a or b - a > limit:
                lo = int((t0 - first).total_seconds() // 900)
                hi = int((t1 - first).total_seconds() // 900)
                bad.update(range(max(lo, 0), min(hi, len(bounds) - 1) + 1))
        values = _boundary_values(series, bounds)
        registers.append([
            None if i in bad or lo_v is None or hi_v is None else hi_v - lo_v
            for i, (lo_v, hi_v) in enumerate(zip(values, values[1:], strict=False))
        ])
    return {
        bounds[i]: (imp, exp)
        for i, (imp, exp) in enumerate(zip(*registers, strict=True))
        if imp is not None and exp is not None
    }


def window_energy(
    rows_by_meter: Mapping[str, list[Mapping[str, object]]], start: datetime, end: datetime
) -> dict[str, float]:
    """Counter-based kWh for one window, keyed like the ``daily_energy`` columns.

    Only keys the counters can answer are returned, so the caller overlays them on its
    power-based estimate:

    * ``grid_import_kwh`` / ``grid_export_kwh`` — P1 import / export registers (both required, so
      net grid flow is never half-counter, half-estimate), plus the tariff split when reported
      (``grid_import_t1_kwh`` … ``grid_export_t2_kwh``).
    * ``solar_kwh`` — the solar kWh meter's EXPORT register: it records production as export,
      the same convention ``ems.sources.live.solar_w`` applies to its power.
    * ``ev_kwh`` — the car kWh meter's IMPORT register.
    """
    out: dict[str, float] = {}
    p1 = rows_by_meter.get("p1") or []
    imp = delta(p1, "import_kwh", start, end)
    exp = delta(p1, "export_kwh", start, end)
    if imp is not None and exp is not None:
        out["grid_import_kwh"] = imp
        out["grid_export_kwh"] = exp
        for name in ("import_t1_kwh", "import_t2_kwh", "export_t1_kwh", "export_t2_kwh"):
            d = delta(p1, name, start, end)
            if d is not None:
                out[f"grid_{name}"] = d
    solar = delta(rows_by_meter.get("solar") or [], "export_kwh", start, end)
    if solar is not None:
        out["solar_kwh"] = solar
    ev = delta(rows_by_meter.get("car") or [], "import_kwh", start, end)
    if ev is not None:
        out["ev_kwh"] = ev
    return out


def overlay_daily_energy(power_based: dict, counters: Mapping[str, float]) -> dict:
    """Return the ``daily_energy`` row with counter values replacing the power-based ones.

    Counters are applied only when the P1 import AND export registers answered. Then house load
    is re-derived from the energy balance ``load = import − export + solar + discharge −
    charge`` (SPEC §4), so load stays consistent with the exact grid numbers. Battery kWh stay
    power-based: the battery has no meter here.
    ``energy_source`` says which path produced the grid numbers (``counters`` | ``power``)."""
    d = dict(power_based)
    # All-or-nothing on the grid registers: overriding solar or EV alone would leave load,
    # non-EV load and EV out of balance with each other.
    if "grid_import_kwh" in counters and "grid_export_kwh" in counters:
        if "solar_kwh" in counters:
            d["solar_kwh"] = counters["solar_kwh"]
        if "ev_kwh" in counters:
            d["ev_kwh"] = counters["ev_kwh"]
        d["grid_import_kwh"] = counters["grid_import_kwh"]
        d["grid_export_kwh"] = counters["grid_export_kwh"]
        load = (d["grid_import_kwh"] - d["grid_export_kwh"] + float(d.get("solar_kwh") or 0.0)
                + float(d.get("battery_discharge_kwh") or 0.0)
                - float(d.get("battery_charge_kwh") or 0.0))
        d["load_kwh"] = max(0.0, load)
        d["non_ev_load_kwh"] = max(0.0, d["load_kwh"] - float(d.get("ev_kwh") or 0.0))
        d["energy_source"] = "counters"
    else:
        d["energy_source"] = "power"
    for k in ("solar_kwh", "load_kwh", "non_ev_load_kwh", "ev_kwh", "grid_import_kwh",
              "grid_export_kwh"):
        if isinstance(d.get(k), float):
            d[k] = round(d[k], 3) + 0.0
    return d
