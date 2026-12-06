"""Read-only battery economics calibration (review V3 + V4).

Two numbers dominate whether winter arbitrage trades at all: the round-trip efficiency (RTE) and
the wear cost per kWh. Both are settings today (`planner.round_trip_efficiency`,
`planner.degradation_eur_per_kwh`). This module **estimates** them from the system's own history
and the owner's purchase data. It never writes settings: the values are surfaced as suggestions
next to the configured ones (`/api/advisor/battery-economics`), the owner decides.

Pure functions, no I/O.
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

_SLOT = timedelta(minutes=15)
_SLOT_HOURS = 0.25


# --------------------------------------------------------------------------------------------------
# V3 — measured round-trip efficiency
# --------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class RteEstimate:
    rte: float | None  # round-trip efficiency (0..1], None when the data cannot support it
    one_way_eta: float | None
    charged_ac_kwh: float
    discharged_ac_kwh: float
    soc_delta_kwh: float
    reason: str

    def to_dict(self) -> dict:
        def r(x: float | None, n: int) -> float | None:
            return None if x is None else round(x, n)

        return {
            "rte": r(self.rte, 3),
            "one_way_eta": r(self.one_way_eta, 4),
            "charged_ac_kwh": round(self.charged_ac_kwh, 2),
            "discharged_ac_kwh": round(self.discharged_ac_kwh, 2),
            "soc_delta_kwh": round(self.soc_delta_kwh, 2),
            "reason": self.reason,
        }


def estimate_round_trip_efficiency(
    *,
    charged_ac_kwh: float,
    discharged_ac_kwh: float,
    soc_start_pct: float,
    soc_end_pct: float,
    usable_kwh: float,
    min_throughput_cycles: float = 1.0,
    max_soc_delta_share: float = 0.5,
) -> RteEstimate:
    """Effective RTE from AC energy in/out and the SoC change over one window.

    Energy balance on the DC store with one-way efficiency η (the planners split the round trip
    as η = √RTE per side)::

        η · C  −  D / η  =  ΔE        (C = AC charged, D = AC discharged, ΔE = DC SoC change)

    Multiply by η and solve the quadratic ``C·η² − ΔE·η − D = 0`` for the positive root::

        η = (ΔE + √(ΔE² + 4·C·D)) / (2·C)        RTE = η²

    With ΔE = 0 this reduces to the familiar RTE = D / C. The result is the *effective* figure:
    standby/BMS draw during the window is folded in, which is exactly what the economics pay.

    Returns ``rte=None`` (with a reason) when the window cannot support a trustworthy figure:
    too little throughput (< ``min_throughput_cycles`` × usable), a SoC change larger than
    ``max_soc_delta_share`` of the charged energy (SoC calibration error would dominate), or a
    result outside a plausible 0.50–1.00 band.
    """
    c = max(0.0, float(charged_ac_kwh))
    d = max(0.0, float(discharged_ac_kwh))
    usable = float(usable_kwh)
    delta = (float(soc_end_pct) - float(soc_start_pct)) / 100.0 * usable if usable > 0 else 0.0

    def none(reason: str) -> RteEstimate:
        return RteEstimate(None, None, c, d, delta, reason)

    if usable <= 0:
        return none("battery capacity not configured")
    if c < max(1.0, min_throughput_cycles * usable) or d <= 0:
        return none(
            f"not enough battery throughput yet ({c:.1f} kWh charged; need "
            f"≥ {max(1.0, min_throughput_cycles * usable):.1f})"
        )
    if abs(delta) > max_soc_delta_share * c:
        return none("SoC changed too much over the window to separate losses from storage")
    eta = (delta + math.sqrt(delta * delta + 4.0 * c * d)) / (2.0 * c)
    rte = eta * eta
    if not (0.5 <= rte <= 1.0):
        return none(f"implausible result ({rte:.2f}); check meter signs or usable capacity")
    return RteEstimate(
        rte, eta, c, d, delta,
        f"measured over {c:.1f} kWh charged / {d:.1f} kWh discharged",
    )


def _parse_utc(value) -> datetime | None:
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value))
        except (TypeError, ValueError):
            return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def throughput_from_raw(rows: list[dict]) -> tuple[float, float, float | None, float | None]:
    """(charged_ac_kwh, discharged_ac_kwh, first_soc_pct, last_soc_pct) from raw samples.

    Battery power is averaged per 15-min slot (positive = discharge, negative = charge — the
    history sign convention), the same bucketing `storage.history.read_charged_discharged_kwh`
    uses. SoC is the first / last recorded value in the window.
    """
    buckets: dict[datetime, list[float]] = defaultdict(list)
    socs: list[tuple[datetime, float]] = []
    for row in rows:
        ts = _parse_utc(row.get("ts"))
        if ts is None:
            continue
        watts = row.get("battery_power_w")
        if watts is not None:
            try:
                w = float(watts)
            except (TypeError, ValueError):
                w = None
            if w is not None and math.isfinite(w):
                slot = ts.replace(minute=(ts.minute // 15) * 15, second=0, microsecond=0)
                buckets[slot].append(w)
        soc = row.get("soc_pct")
        if soc is not None:
            try:
                s = float(soc)
            except (TypeError, ValueError):
                continue
            if math.isfinite(s):
                socs.append((ts, s))
    charged = discharged = 0.0
    for samples in buckets.values():
        mean_w = sum(samples) / len(samples)
        charged += max(0.0, -mean_w) * _SLOT_HOURS / 1000.0
        discharged += max(0.0, mean_w) * _SLOT_HOURS / 1000.0
    socs.sort(key=lambda x: x[0])
    first = socs[0][1] if socs else None
    last = socs[-1][1] if socs else None
    return charged, discharged, first, last


def estimate_rte_from_raw(rows: list[dict], *, usable_kwh: float) -> RteEstimate:
    charged, discharged, first, last = throughput_from_raw(rows)
    if first is None or last is None:
        return RteEstimate(None, None, charged, discharged, 0.0, "no SoC samples in the window")
    return estimate_round_trip_efficiency(
        charged_ac_kwh=charged, discharged_ac_kwh=discharged,
        soc_start_pct=first, soc_end_pct=last, usable_kwh=usable_kwh,
    )


# --------------------------------------------------------------------------------------------------
# V4 — degradation (wear) cost per kWh
# --------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class DegradationEstimate:
    eur_per_kwh: float | None
    lifetime_throughput_kwh: float | None
    cycling_share: float | None
    reason: str

    def to_dict(self) -> dict:
        return {
            "eur_per_kwh": None if self.eur_per_kwh is None else round(self.eur_per_kwh, 4),
            "lifetime_throughput_kwh": (
                None if self.lifetime_throughput_kwh is None
                else round(self.lifetime_throughput_kwh, 0)
            ),
            "cycling_share": None if self.cycling_share is None else round(self.cycling_share, 3),
            "reason": self.reason,
        }


def degradation_eur_per_kwh(
    purchase_eur: float,
    usable_kwh: float,
    warranty_cycles: float,
    end_of_life_capacity_pct: float,
    calendar_life_years: float | None = None,
    cycles_per_year: float | None = None,
) -> DegradationEstimate:
    """Marginal wear cost of one kWh of battery throughput.

    Lifetime throughput = ``warranty_cycles × usable_kwh × average capacity``, where the
    average capacity over life is the mean of new (100 %) and end-of-life capacity (linear fade).
    Without calendar data, all of the purchase price is attributed to cycling::

        €/kWh = purchase / lifetime_throughput

    The battery also ages with time whether it cycles or not, and that share is not a cost of
    *arbitrage*. When ``calendar_life_years`` and ``cycles_per_year`` are given, the rated cycles
    are reached after ``warranty_cycles / cycles_per_year`` years; by then calendar ageing has
    consumed ``min(1, years / calendar_life_years)`` of the fade budget (linear, additive model).
    Only the remaining cycling share is charged to throughput::

        €/kWh = purchase × cycling_share / lifetime_throughput

    This is an estimate for the owner to sanity-check; residual/resale value and installation
    costs are deliberately left out (pass a net purchase figure if they matter).
    """
    try:
        price = float(purchase_eur)
        usable = float(usable_kwh)
        cycles = float(warranty_cycles)
        eol = float(end_of_life_capacity_pct)
    except (TypeError, ValueError):
        return DegradationEstimate(None, None, None, "invalid input")
    if price <= 0 or usable <= 0 or cycles <= 0 or not (0.0 < eol <= 100.0):
        return DegradationEstimate(
            None, None, None,
            "need purchase price, usable kWh, warranty cycles and end-of-life capacity (0–100 %)",
        )
    avg_capacity = (1.0 + eol / 100.0) / 2.0
    throughput = cycles * usable * avg_capacity
    share = 1.0
    reason = "all of the purchase price attributed to cycling"
    if calendar_life_years is not None and cycles_per_year is not None:
        try:
            cal = float(calendar_life_years)
            cpy = float(cycles_per_year)
        except (TypeError, ValueError):
            cal = cpy = 0.0
        if cal > 0 and cpy > 0:
            years = cycles / cpy
            share = max(0.0, 1.0 - min(1.0, years / cal))
            reason = (
                f"rated cycles reached after {years:.1f} y; calendar ageing over {cal:.0f} y "
                f"takes {1.0 - share:.0%} of the fade, cycling the rest"
            )
    return DegradationEstimate(price * share / throughput, throughput, share, reason)
