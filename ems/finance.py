"""Daily finance: what the grid cost, what the battery cost in wear, and what the EMS saved —
measured from recorded history, not from the plan (backlog B-03; spec 2026-07-03).

Pure — the caller supplies one local day's raw rows and stored price slots. The baseline is the
"no battery, same solar + loads" counterfactual: removing the battery from the meter balance gives
`grid'_w = grid_w + battery_w` per slot (battery + grid + solar = load). Export is credited via
the contract for the local delivery day. With no FeedIn policy the legacy calculation remains
available for older callers. The same tariff is applied to BOTH
the actual and the baseline cost so the comparison stays honest (under a low feed-in the baseline
household, which exports more, is penalised more, so the battery's measured benefit honestly grows).
Fixed fees and taxes are the same in both worlds and cancel out of `saved_eur`.

Battery wear is charged per **kWh discharged** (`degradation_eur_per_kwh`), which prices a
charge→discharge cycle once on the energy delivered — the same basis the planner spends in its
arbitrage break-even.

Every € figure is computed over the SAME priced slots (cost, baseline, and the wear inside
`saved`), so a partial-price day yields a correct partial-window saving — it can't mix partial
revenue with a full day of wear. A day with no priced slots at all reports energy only (€ = None);
otherwise `price_coverage` (0..1) signals how much of the day the money figures cover.

**Savings breakdown (B-36 / #80).** When € figures exist, `saved_eur` is also split into three
plain-language parts that sum to it (wear included in each discharged kWh):

- `solar_self_use_eur` — own solar stored in the battery and used later (vs exporting it)
- `avoided_expensive_eur` — grid energy shifted off expensive hours (cheap charge → dear discharge)
- `battery_contribution_eur` — residual (unmatched discharge / rounding) so the three sum to
  `saved_eur`

**Energy-tax refund (from 2027, `prices.battery_tax_refund`).** A supplier may leave grid power out
of the energy tax when it was only stored in the battery and fed back through the same connection
(Staatscourant 2026, 41157). `tax_refund_eur` is that tax over the grid-charged kWh the battery
exported: what is used at home, charging loss and own solar get nothing. It lowers the actual grid
cost only (a home without a battery has nothing to refund), so `grid_cost = import_cost −
export_credit − tax_refund`, and it counts as shifted grid energy in the breakdown. What is
in the battery at midnight counts as not bought and leaves first, so power charged before midnight
and exported after it is not refunded: the figure errs on the low side.

**Meter readings instead of snapshots.** With `meter_quarters` the grid energy of a quarter comes
from the P1 registers, which also see what happens between two samples. The net difference with the
snapshots is house load the samples missed, so it lands in the baseline too. A quarter without a
register answer, or with less than half of it sampled, keeps the snapshots. Battery energy always
comes from the snapshots: the battery has no meter. `day_vs_auto` stays on snapshots on both sides.

Attribution uses a same-day FIFO of priced charge packets (solar-first vs grid), matching the
energy-flow solar-first intuition. Comparison baseline stays "without a battery".

**EMS vs battery AUTO (#131).** `day_vs_auto` answers "is EMS worth it vs the vendor default?" by
simulating Indevolt self-consumption (`auto_selfuse`) on the same reconstructed load + solar, then
pricing BOTH the measured meter and the simulation on the same quarter-hour basis via
`EconomicSnapshot.from_tariff_policy` (import fee / `price_includes_all_fees` included) — not via
replay's simpler spot×kWh cost. The simulation is a model (fixed η=0.90, no 50 W floor, no dead
zone or standby loss); EV charging sits inside reconstructed load while EMS would hold the battery.
Computed per request only — never written into `daily_finance`.
"""
from __future__ import annotations

import math
from collections import defaultdict, deque
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from ems.economics import EconomicSnapshot
from ems.feed_in import FeedIn
from ems.retrospect import _floor, _mean, _parse
from ems.saldering import ENERGY_TAX_2027_EUR_PER_KWH as ETAX_2027
from ems.tariffs import TariffPolicy
from ems.timeseries import ObservedSegment, observed_segments

# Ephemeral vs-AUTO fields attached to a finance day dict for the API response only. MUST be
# stripped before any `daily_finance` upsert so a simulation never lands in the long-horizon store
# and never bumps `_FINANCE_CALC_VERSION`.
VS_AUTO_EPHEMERAL_KEYS = (
    "saved_vs_auto_eur",
    "auto_cost_eur",
    "auto_grid_cost_eur",
    "auto_battery_cost_eur",
    "vs_auto_has_sim",
)

VS_AUTO_MODEL_NOTE = (
    "Simulated model of the battery's own default (self-consumption): fixed round-trip "
    "efficiency 0.90, no 50 W floor, no dead zone or standby loss. The EV charger is inside "
    "house load — this model lets AUTO discharge into it, while EMS holds the battery during "
    "car charging."
)

_SLOT_H = 0.25  # hours per 15-min quarter
_AUTO_ETA = 0.90  # fixed model efficiency (AC #131) — not the live settings knob


@dataclass(frozen=True)
class DayFinance:
    day: str  # local YYYY-MM-DD
    has_data: bool
    price_coverage: float  # 0..1 — share of sampled slots with a stored price
    sample_coverage: float  # 0..1 — share of the requested window with observed samples
    grid_cost_eur: float | None
    battery_cost_eur: float | None
    baseline_cost_eur: float | None
    saved_eur: float | None
    grid_import_kwh: float
    grid_export_kwh: float
    battery_charge_kwh: float
    battery_discharge_kwh: float
    # B-36 breakdown — None when saved_eur is None (no priced window).
    solar_self_use_eur: float | None = None
    avoided_expensive_eur: float | None = None
    battery_contribution_eur: float | None = None
    import_cost_eur: float | None = None
    export_credit_eur: float | None = None
    # Share of the sampled time whose grid energy came from the meter readings (0 = snapshots).
    meter_coverage: float = 0.0
    export_basis: str | None = None
    tax_refund_eur: float | None = None  # only when the supplier refunds

    def to_dict(self) -> dict:
        def r2(x: float | None) -> float | None:
            return None if x is None else round(x, 2)

        return {
            "day": self.day, "has_data": self.has_data,
            "price_coverage": round(self.price_coverage, 3),
            "sample_coverage": round(self.sample_coverage, 3),
            "meter_coverage": round(self.meter_coverage, 3),
            **({"export_basis": self.export_basis} if self.export_basis else {}),
            "grid_cost_eur": r2(self.grid_cost_eur),
            "import_cost_eur": r2(self.import_cost_eur),
            "export_credit_eur": r2(self.export_credit_eur),
            **({"tax_refund_eur": r2(self.tax_refund_eur)}
               if self.tax_refund_eur is not None else {}),
            "battery_cost_eur": r2(self.battery_cost_eur),
            "baseline_cost_eur": r2(self.baseline_cost_eur),
            "saved_eur": r2(self.saved_eur),
            "grid_import_kwh": round(self.grid_import_kwh, 2),
            "grid_export_kwh": round(self.grid_export_kwh, 2),
            "battery_charge_kwh": round(self.battery_charge_kwh, 2),
            "battery_discharge_kwh": round(self.battery_discharge_kwh, 2),
            "solar_self_use_eur": r2(self.solar_self_use_eur),
            "avoided_expensive_eur": r2(self.avoided_expensive_eur),
            "battery_contribution_eur": r2(self.battery_contribution_eur),
        }


@dataclass(frozen=True)
class _MeterFix:
    """How one quarter's snapshots differ from the meter registers."""

    net_w: float  # constant power that makes the quarter's net energy match
    both_ways_kwh_per_s: float  # import AND export the snapshots did not see, per sampled second


def _meter_fixes(
    segments: list[ObservedSegment], quarters: Mapping[datetime, tuple[float, float]],
) -> dict[datetime, _MeterFix]:
    by_quarter: dict[datetime, list[ObservedSegment]] = defaultdict(list)
    for segment in segments:
        by_quarter[_floor(segment.start)].append(segment)
    out: dict[datetime, _MeterFix] = {}
    for quarter, parts in by_quarter.items():
        meter = quarters.get(quarter)
        seconds = sum(s.duration_seconds for s in parts)
        if meter is None or seconds < 450.0:
            continue
        net_kwh = sum(s.values["grid_power_w"] * s.duration_seconds for s in parts) / 3.6e6
        net_w = (meter[0] - meter[1] - net_kwh) * 3.6e6 / seconds
        seen_import = sum(
            max(0.0, s.values["grid_power_w"] + net_w) * s.duration_seconds for s in parts
        ) / 3.6e6
        out[quarter] = _MeterFix(net_w, (meter[0] - seen_import) / seconds)
    return out


@dataclass
class _ChargePacket:
    kwh: float
    unit_cost: float  # €/kWh paid (grid import) or forgone (export credit) to store
    source: str  # "solar" | "grid"


class _StoredGridPower:
    """Follows within one day how much of what the battery exports was bought from the grid."""

    def __init__(self, start_kwh: float = 0.0) -> None:
        # [kWh that can come out again, bought?]; the origin of the starting charge is unknown.
        self._queue: deque[list] = deque([[start_kwh, False]] if start_kwh > 0.0 else [])

    @classmethod
    def starting_at(cls, soc_pct: float | None, usable_kwh: float, reserve_soc: float):
        """Charge above the reserve counts as present. No reading, or the 0 a battery reports
        before its first one, counts as a full battery: unknown origin earns nothing."""
        return cls(max(0.0, (soc_pct or 100.0) - reserve_soc) / 100.0 * usable_kwh
                   * math.sqrt(_AUTO_ETA))

    def step(self, *, grid_w: float, solar_w: float, batt_w: float, hours: float) -> float:
        """Returns the bought kWh that left the battery AND the home in this step. Solar serves
        the house first; what the battery discharges is exported before solar is."""
        kwh = abs(batt_w) * hours / 1000.0
        if kwh <= 0.0:
            return 0.0
        if batt_w < 0.0:
            load_w = grid_w + solar_w + batt_w
            solar = min(kwh, max(0.0, solar_w - max(0.0, load_w)) * hours / 1000.0)
            for part, bought in ((solar, False), (kwh - solar, True)):
                if part > 0.0:
                    self._queue.append([part * _AUTO_ETA, bought])
            return 0.0
        exported = min(1.0, max(0.0, -grid_w) / batt_w)
        bought_kwh = 0.0
        while kwh > 1e-12 and self._queue:
            packet = self._queue[0]
            take = min(kwh, packet[0])
            bought_kwh += take if packet[1] else 0.0
            packet[0] -= take
            kwh -= take
            if packet[0] <= 1e-12:
                self._queue.popleft()
        return bought_kwh * exported


def day_finance(
    raw_rows: list[dict],
    price_rows: list[dict],
    *,
    day: str,
    degradation_eur_per_kwh: float = 0.05,
    export_price_model: str = "net_metering",
    energy_tax_eur_per_kwh: float = ETAX_2027,
    fixed_feed_in_eur_per_kwh: float = 0.01,
    price_includes_all_fees: bool = False,
    import_fee_eur_per_kwh: float = 0.0,
    export_fee_eur_per_kwh: float = 0.0,
    feed_in: FeedIn | None = None,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
    sample_interval_seconds: float = 900.0,
    max_hold_seconds: float | None = None,
    meter_quarters: Mapping[datetime, tuple[float, float]] | None = None,
    usable_kwh: float = 10.8,
    min_reserve_soc: float = 10.0,
) -> DayFinance:
    """One day's finance from raw samples (`ts`, `grid_power_w`, `battery_power_w`, optional
    `solar_power_w`; the caller windows the rows to the local day) and stored price slots
    (`start_ts`, `eur_per_kwh`).

    `meter_quarters` (`meter_counters.quarter_grid_energy`) replaces the grid energy of the
    quarters it covers; None keeps every quarter on the snapshots.

    `usable_kwh` and `min_reserve_soc` only size the charge the day starts with (tax refund).

    `export_price_model` (+ `energy_tax_eur_per_kwh` / `fixed_feed_in_eur_per_kwh`) picks how
    exported energy is valued (see module docstring / `economics.export_value`); the default
    `net_metering` credits export at the full spot price — today's saldering behaviour."""
    # Ensure solar is present so observed_segments can require the field without dropping rows
    # from older callers that only passed grid + battery.
    normalized = [
        {**r, "solar_power_w": r.get("solar_power_w", 0.0)} for r in raw_rows
    ]
    timestamps = [dt for row in normalized if (dt := _parse(row.get("ts"))) is not None]
    if window_start is None and timestamps:
        window_start = _floor(min(timestamps))
    if window_end is None and timestamps:
        window_end = _floor(max(timestamps)) + timedelta(minutes=15)
    if window_start is None or window_end is None:
        return DayFinance(day, False, 0.0, 0.0, None, None, None, None,
                          0.0, 0.0, 0.0, 0.0)

    segments = observed_segments(
        normalized, start=window_start, end=window_end,
        fields=("grid_power_w", "battery_power_w", "solar_power_w"),
        nominal_interval_seconds=sample_interval_seconds,
        max_hold_seconds=max_hold_seconds,
    )

    price_by: dict[datetime, float] = {}
    market_by = {}
    for p in price_rows:
        dt = _parse(p.get("start_ts"))
        if dt is not None:
            price_by[_floor(dt)] = float(p.get("eur_per_kwh", 0.0))
            market_by[_floor(dt)] = p.get("market_eur_per_kwh")

    imp = exp = chg = dis = 0.0  # full-day physical energy (always reported)
    dis_priced = 0.0             # discharge over PRICED slots only → wear inside `saved`
    cost = base_cost = import_cost = export_credit = 0.0
    priced_seconds = 0.0
    observed_seconds = 0.0
    solar_self_use = 0.0
    avoided_expensive = 0.0
    residual_benefit = 0.0
    charge_q: deque[_ChargePacket] = deque()
    # Keep all measured cost calculations on the same normalized economic boundary used by
    # planning and savings.  Tibber totals already include the import fee, so suppress it here.
    tariff_policy = TariffPolicy(
        import_fee_eur_per_kwh=0.0 if price_includes_all_fees else import_fee_eur_per_kwh,
        export_fee_eur_per_kwh=export_fee_eur_per_kwh,
    )
    sources: set[str] = set()
    socs = [(at, float(r["soc_pct"])) for r in raw_rows
            if r.get("soc_pct") is not None and (at := _parse(r.get("ts"))) is not None]
    first_soc = min(socs)[1] if socs else None
    stored = _StoredGridPower.starting_at(first_soc, usable_kwh, min_reserve_soc)
    refund = 0.0
    fixes = _meter_fixes(segments, meter_quarters) if meter_quarters else {}
    metered_seconds = 0.0
    for segment in segments:
        fix = fixes.get(_floor(segment.start))
        grid_w = segment.values["grid_power_w"]
        both_ways_kwh = 0.0
        if fix is not None:
            grid_w += fix.net_w
            both_ways_kwh = fix.both_ways_kwh_per_s * segment.duration_seconds
            metered_seconds += segment.duration_seconds
        batt_w = segment.values["battery_power_w"]  # + discharge / − charge
        solar_w = max(0.0, segment.values["solar_power_w"])
        hours = segment.duration_seconds / 3600.0
        observed_seconds += segment.duration_seconds
        import_kwh = max(0.0, grid_w) * hours / 1000.0 + both_ways_kwh
        export_kwh = max(0.0, -grid_w) * hours / 1000.0 + both_ways_kwh
        imp += import_kwh
        exp += export_kwh
        dis += max(0.0, batt_w) * hours / 1000.0
        chg += max(0.0, -batt_w) * hours / 1000.0
        price = price_by.get(_floor(segment.start))
        if price is None:
            continue
        priced_seconds += segment.duration_seconds
        snapshot = EconomicSnapshot.from_tariff_policy(
            tariff_policy,
            raw_price_eur_per_kwh=price,
            degradation_eur_per_kwh=degradation_eur_per_kwh,
            export_model=export_price_model,
            energy_tax_eur_per_kwh=energy_tax_eur_per_kwh,
            fixed_feed_in_eur_per_kwh=fixed_feed_in_eur_per_kwh,
        )
        import_price = snapshot.import_price_eur_per_kwh
        # Import costs the full price; export earns the feed-in VALUE (full price under saldering,
        # less post-2027 — may even be negative). Same credit in both worlds so `saved` stays fair.
        if feed_in:
            at = _floor(segment.start)
            credit, source = feed_in.quote(price, at, market_by.get(at))
            if export_kwh > 0:
                sources.add(source)
        else:
            credit = snapshot.export_credit(price)
        cost += import_kwh * import_price - export_kwh * credit
        import_cost += import_kwh * import_price
        export_credit += export_kwh * credit
        baseline_w = grid_w + batt_w  # the meter with the battery removed
        base_cost += (max(0.0, baseline_w) * import_price
                      - max(0.0, -baseline_w) * credit) * hours / 1000.0
        # What the samples missed in both directions is not the battery's doing: the same amount
        # stands on both sides, so it never shows up as a saving or a loss.
        base_cost += both_ways_kwh * (import_price - credit)
        dis_kwh = max(0.0, batt_w) * hours / 1000.0
        chg_kwh = max(0.0, -batt_w) * hours / 1000.0
        dis_priced += dis_kwh
        if feed_in and feed_in.refund:
            refund += feed_in.refund_rate(_floor(segment.start)) * stored.step(
                grid_w=grid_w, solar_w=solar_w, batt_w=batt_w, hours=hours)

        # FIFO charge packets for the B-36 breakdown (priced slots only).
        if chg_kwh > 0.0:
            # Solar-first: load = grid + solar + battery; solar left after serving load can charge.
            load_w = grid_w + solar_w + batt_w
            solar_to_load = min(solar_w, max(0.0, load_w))
            solar_left = solar_w - solar_to_load
            solar_chg = min(chg_kwh, solar_left * hours / 1000.0)
            grid_chg = chg_kwh - solar_chg
            # Storing solar forgoes the export credit; storing grid energy pays the import price.
            if solar_chg > 0.0:
                charge_q.append(_ChargePacket(solar_chg, credit, "solar"))
            if grid_chg > 0.0:
                charge_q.append(_ChargePacket(grid_chg, import_price, "grid"))
        if dis_kwh > 0.0:
            remaining = dis_kwh
            while remaining > 1e-12 and charge_q:
                pkt = charge_q[0]
                take = min(remaining, pkt.kwh)
                # Benefit of discharging this packet now (vs having no battery): avoid import_price,
                # minus what it cost to store, minus wear on the delivered kWh.
                benefit = take * (import_price - pkt.unit_cost - degradation_eur_per_kwh)
                if pkt.source == "solar":
                    solar_self_use += benefit
                else:
                    avoided_expensive += benefit
                pkt.kwh -= take
                remaining -= take
                if pkt.kwh <= 1e-12:
                    charge_q.popleft()
            if remaining > 1e-12:
                # Discharge with no same-day priced charge to match (overnight carry / gap) —
                # count as residual battery contribution at avoided import minus wear.
                residual_benefit += remaining * (import_price - degradation_eur_per_kwh)

    coverage = priced_seconds / observed_seconds if observed_seconds else 0.0
    meter_coverage = metered_seconds / observed_seconds if observed_seconds else 0.0
    # DST-safe window length: subtract in UTC so a spring-forward / fall-back local day is 23 h /
    # 25 h (92 / 100 quarters), not a naive 24 h wall-clock difference.
    window_seconds = max(
        0.0,
        (window_end.astimezone(UTC) - window_start.astimezone(UTC)).total_seconds(),
    )
    sample_coverage = observed_seconds / window_seconds if window_seconds else 0.0
    # Give € figures whenever ANY slot is priced. Charging wear only over PRICED-slot discharge
    # (`dis_priced`) keeps cost, baseline and wear on the SAME window, so a partial-price day yields
    # a correct partial-window saving (never full-day wear against priced-only revenue). Confidence
    # is signalled by `price_coverage`, not by blanking the numbers.
    if priced_seconds:
        cost -= refund
        avoided_expensive += refund
        battery_cost = dis_priced * degradation_eur_per_kwh
        saved = base_cost - cost - battery_cost
        # Reconcile FIFO attribution to the exact measured `saved` (floating residuals + unmatched
        # charge left in the queue that never discharged today).
        attributed = solar_self_use + avoided_expensive + residual_benefit
        battery_contribution = residual_benefit + (saved - attributed)
        return DayFinance(
            day, True, coverage, sample_coverage, cost, battery_cost, base_cost, saved,
            imp, exp, chg, dis,
            solar_self_use_eur=solar_self_use,
            avoided_expensive_eur=avoided_expensive,
            battery_contribution_eur=battery_contribution,
            import_cost_eur=import_cost,
            export_credit_eur=export_credit,
            export_basis=("estimate" if "estimate" in sources else next(iter(sources), None)),
            meter_coverage=meter_coverage,
            tax_refund_eur=refund if feed_in and feed_in.refund else None,
        )
    # No priced slots at all → can't compute money figures; report energy only.
    return DayFinance(day, bool(segments), coverage, sample_coverage,
                      None, None, None, None, imp, exp, chg, dis,
                      meter_coverage=meter_coverage)


METER_CHECK_DAYS = 7


def meter_check_day(samples: DayFinance, meter: DayFinance, energy: Mapping | None) -> dict:
    """One completed day: money from the snapshots, from the meter readings, and the registers.

    `ok` means the readings explain the day: nearly every quarter has one and import and export
    are within 0.5% (or 0.05 kWh) of the registers' own day totals."""
    registers = energy if energy and energy.get("energy_source") == "counters" else None

    def close(value: float, key: str) -> bool:
        total = float((registers or {}).get(key) or 0.0)
        return abs(value - total) <= max(0.005 * total, 0.05)

    ok = (registers is not None and meter.meter_coverage >= 0.95
          and close(meter.grid_import_kwh, "grid_import_kwh")
          and close(meter.grid_export_kwh, "grid_export_kwh"))
    keep = ("grid_import_kwh", "grid_export_kwh", "grid_cost_eur", "saved_eur")
    was, now = samples.to_dict(), meter.to_dict()
    return {
        "day": meter.day, "ok": ok, "meter_coverage": now["meter_coverage"],
        "samples": {k: was[k] for k in keep}, "meter": {k: now[k] for k in keep},
        "registers": None if registers is None else {
            k: registers[k] for k in ("grid_import_kwh", "grid_export_kwh")},
    }


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _slot_series(
    raw_rows: list[dict],
) -> tuple[
    dict[datetime, float], dict[datetime, float], dict[datetime, float], dict[datetime, float]
]:
    """Mean grid/solar/battery/SoC per 15-min slot (SPEC §4 load reconstruction)."""
    grid_by: dict[datetime, list[float]] = defaultdict(list)
    solar_l: dict[datetime, list[float]] = defaultdict(list)
    batt_by: dict[datetime, list[float]] = defaultdict(list)
    soc_by: dict[datetime, list[float]] = defaultdict(list)
    for r in raw_rows:
        dt = _parse(r.get("ts"))
        if dt is None:
            continue
        s = _floor(dt)
        grid_by[s].append(float(r.get("grid_power_w", 0.0)))
        solar_l[s].append(float(r.get("solar_power_w", 0.0) or 0.0))
        batt_by[s].append(float(r.get("battery_power_w", 0.0)))
        if r.get("soc_pct") is not None:
            soc_by[s].append(float(r["soc_pct"]))
    load_by: dict[datetime, float] = {}
    solar_by: dict[datetime, float] = {}
    batt_meas: dict[datetime, float] = {}
    for s in grid_by:
        solar = _mean(solar_l[s])
        # house_load = grid + solar + battery (SPEC §4 / load_model) — includes EV on P1.
        load_by[s] = _mean(grid_by[s]) + solar + _mean(batt_by[s])
        solar_by[s] = solar
        batt_meas[s] = _mean(batt_by[s])
    start_soc_by: dict[datetime, float] = {s: _mean(v) for s, v in soc_by.items()}
    return load_by, solar_by, batt_meas, start_soc_by


def _price_grid_cost(
    grid_w_by: dict[datetime, float],
    price_by: dict[datetime, float],
    *,
    degradation_eur_per_kwh: float,
    discharge_kwh: float,
    export_price_model: str,
    energy_tax_eur_per_kwh: float,
    fixed_feed_in_eur_per_kwh: float,
    price_includes_all_fees: bool,
    import_fee_eur_per_kwh: float,
    export_fee_eur_per_kwh: float,
    feed_in: FeedIn | None,
    market_by: dict,
) -> tuple[float | None, float]:
    """Price a quarter-hour grid series via the same EconomicSnapshot path as `day_finance`.

    Returns `(grid_cost_eur or None if no priced slots, battery_wear_eur)`. Wear uses the caller's
    discharge total (priced-window discharge for honesty with day_finance's `dis_priced` basis when
    the caller passes only priced-slot discharge)."""
    tariff_policy = TariffPolicy(
        import_fee_eur_per_kwh=0.0 if price_includes_all_fees else import_fee_eur_per_kwh,
        export_fee_eur_per_kwh=export_fee_eur_per_kwh,
    )
    cost = 0.0
    priced = 0
    for slot, grid_w in grid_w_by.items():
        price = price_by.get(slot)
        if price is None:
            continue
        priced += 1
        snapshot = EconomicSnapshot.from_tariff_policy(
            tariff_policy,
            raw_price_eur_per_kwh=price,
            degradation_eur_per_kwh=degradation_eur_per_kwh,
            export_model=export_price_model,
            energy_tax_eur_per_kwh=energy_tax_eur_per_kwh,
            fixed_feed_in_eur_per_kwh=fixed_feed_in_eur_per_kwh,
        )
        import_price = snapshot.import_price_eur_per_kwh
        credit = (feed_in.quote(price, slot, market_by.get(slot))[0] if feed_in
                  else snapshot.export_credit(price))
        cost += (max(0.0, grid_w) * import_price - max(0.0, -grid_w) * credit) * _SLOT_H / 1000.0
    wear = discharge_kwh * degradation_eur_per_kwh
    return (cost if priced else None), wear


def _simulate_auto_battery(
    slots: list[datetime],
    load_by: dict[datetime, float],
    solar_by: dict[datetime, float],
    *,
    start_soc: float,
    usable_kwh: float,
    max_charge_w: float,
    max_discharge_w: float,
    min_reserve_soc: float,
) -> tuple[dict[datetime, float], dict[datetime, float]]:
    """Vendor AUTO / self-consumption trajectory (mirrors replay `auto_selfuse` / projection).

    Fixed η = `_AUTO_ETA` (0.90). No 50 W dead-band, no standby loss — deliberate model limits
    called out in `VS_AUTO_MODEL_NOTE`. Returns `(grid_w_by_slot, battery_w_by_slot)`."""
    eta = math.sqrt(_clamp(_AUTO_ETA, 1e-6, 1.0))
    usable = max(1e-6, usable_kwh)
    reserve_kwh = _clamp(min_reserve_soc, 0.0, 100.0) / 100.0 * usable
    soc_kwh = _clamp(start_soc, 0.0, 100.0) / 100.0 * usable
    grid_by: dict[datetime, float] = {}
    batt_by: dict[datetime, float] = {}
    for slot in slots:
        solar = solar_by.get(slot, 0.0)
        load = load_by.get(slot, 0.0)
        net = load - solar  # + deficit / − surplus
        headroom_kwh = max(0.0, usable - soc_kwh)
        avail_kwh = max(0.0, soc_kwh - reserve_kwh)
        max_charge_ac = min(max_charge_w, headroom_kwh / eta / _SLOT_H * 1000.0)
        max_discharge_ac = min(max_discharge_w, avail_kwh * eta / _SLOT_H * 1000.0)
        if net > 0:
            battery_w = min(net, max_discharge_ac)
        elif net < 0:
            battery_w = -min(-net, max_charge_ac)
        else:
            battery_w = 0.0
        if battery_w < 0:
            soc_kwh += (-battery_w) * eta * _SLOT_H / 1000.0
        elif battery_w > 0:
            soc_kwh -= battery_w / eta * _SLOT_H / 1000.0
        soc_kwh = _clamp(soc_kwh, 0.0, usable)
        batt_by[slot] = battery_w
        grid_by[slot] = load - solar - battery_w
    return grid_by, batt_by


@dataclass(frozen=True)
class DayVsAuto:
    """Per-request EMS-vs-AUTO comparison for one local day (never persisted)."""

    day: str
    has_sim: bool
    actual_cost_eur: float | None  # measured grid + wear, finance-priced
    auto_cost_eur: float | None  # simulated AUTO grid + wear, finance-priced
    auto_grid_cost_eur: float | None
    auto_battery_cost_eur: float | None
    saved_vs_auto_eur: float | None  # auto_cost − actual_cost (negative stays visible)

    def to_ephemeral_dict(self) -> dict:
        def r2(x: float | None) -> float | None:
            return None if x is None else round(x, 2)

        return {
            "vs_auto_has_sim": self.has_sim,
            "auto_cost_eur": r2(self.auto_cost_eur),
            "auto_grid_cost_eur": r2(self.auto_grid_cost_eur),
            "auto_battery_cost_eur": r2(self.auto_battery_cost_eur),
            "saved_vs_auto_eur": r2(self.saved_vs_auto_eur),
        }


def day_vs_auto(
    raw_rows: list[dict],
    price_rows: list[dict],
    *,
    day: str,
    usable_kwh: float = 10.8,
    max_charge_w: float = 4000.0,
    max_discharge_w: float = 4000.0,
    min_reserve_soc: float = 10.0,
    degradation_eur_per_kwh: float = 0.05,
    export_price_model: str = "net_metering",
    energy_tax_eur_per_kwh: float = ETAX_2027,
    fixed_feed_in_eur_per_kwh: float = 0.01,
    price_includes_all_fees: bool = False,
    import_fee_eur_per_kwh: float = 0.0,
    export_fee_eur_per_kwh: float = 0.0,
    feed_in: FeedIn | None = None,
) -> DayVsAuto:
    """Simulate battery AUTO on this day's reconstructed load and compare to measured cost.

    Both legs are priced on the same 15-min slots via `EconomicSnapshot.from_tariff_policy` (same
    import-fee / feed-in boundary as `day_finance`). Returns `has_sim=False` when there are no
    usable samples — never invents a € figure. Pure; the caller must NOT persist the result."""
    load_by, solar_by, batt_meas, soc_by = _slot_series(raw_rows)
    if not load_by:
        return DayVsAuto(day, False, None, None, None, None, None)

    price_by: dict[datetime, float] = {}
    market_by = {}
    for p in price_rows:
        dt = _parse(p.get("start_ts"))
        if dt is not None:
            price_by[_floor(dt)] = float(p.get("eur_per_kwh", 0.0))
            market_by[_floor(dt)] = p.get("market_eur_per_kwh")

    slots = sorted(load_by)
    start_soc = soc_by[slots[0]] if slots[0] in soc_by else (
        next(iter(soc_by.values())) if soc_by else 50.0
    )

    # Measured meter on the same quarter-hour grid (grid_w already recorded).
    actual_grid = {
        s: load_by[s] - solar_by.get(s, 0.0) - batt_meas.get(s, 0.0) for s in slots
    }
    # Discharge only over priced slots — same wear window as day_finance's `dis_priced`.
    actual_dis = sum(
        max(0.0, batt_meas.get(s, 0.0)) * _SLOT_H / 1000.0
        for s in slots if s in price_by
    )
    actual_grid_cost, actual_wear = _price_grid_cost(
        actual_grid, price_by, feed_in=feed_in, market_by=market_by,
        degradation_eur_per_kwh=degradation_eur_per_kwh,
        discharge_kwh=actual_dis,
        export_price_model=export_price_model,
        energy_tax_eur_per_kwh=energy_tax_eur_per_kwh,
        fixed_feed_in_eur_per_kwh=fixed_feed_in_eur_per_kwh,
        price_includes_all_fees=price_includes_all_fees,
        import_fee_eur_per_kwh=import_fee_eur_per_kwh,
        export_fee_eur_per_kwh=export_fee_eur_per_kwh,
    )

    if actual_grid_cost is not None and feed_in and feed_in.refund:
        # AUTO never buys to store, so only the measured side can earn the energy tax back.
        stored = _StoredGridPower.starting_at(
            soc_by.get(slots[0]), usable_kwh, min_reserve_soc)
        actual_grid_cost -= sum(
            feed_in.refund_rate(s) * stored.step(
                grid_w=actual_grid[s], solar_w=max(0.0, solar_by.get(s, 0.0)),
                batt_w=batt_meas.get(s, 0.0), hours=_SLOT_H)
            for s in slots if s in price_by)

    auto_grid, auto_batt = _simulate_auto_battery(
        slots, load_by, solar_by,
        start_soc=start_soc,
        usable_kwh=usable_kwh,
        max_charge_w=max_charge_w,
        max_discharge_w=max_discharge_w,
        min_reserve_soc=min_reserve_soc,
    )
    auto_dis_priced = sum(
        max(0.0, auto_batt.get(s, 0.0)) * _SLOT_H / 1000.0
        for s in slots if s in price_by
    )
    auto_grid_cost, auto_wear = _price_grid_cost(
        auto_grid, price_by, feed_in=feed_in, market_by=market_by,
        degradation_eur_per_kwh=degradation_eur_per_kwh,
        discharge_kwh=auto_dis_priced,
        export_price_model=export_price_model,
        energy_tax_eur_per_kwh=energy_tax_eur_per_kwh,
        fixed_feed_in_eur_per_kwh=fixed_feed_in_eur_per_kwh,
        price_includes_all_fees=price_includes_all_fees,
        import_fee_eur_per_kwh=import_fee_eur_per_kwh,
        export_fee_eur_per_kwh=export_fee_eur_per_kwh,
    )

    if actual_grid_cost is None or auto_grid_cost is None:
        return DayVsAuto(day, bool(slots), None, None, None, None, None)

    actual_total = actual_grid_cost + actual_wear
    auto_total = auto_grid_cost + auto_wear
    return DayVsAuto(
        day, True, actual_total, auto_total, auto_grid_cost, auto_wear,
        auto_total - actual_total,
    )


def strip_vs_auto_ephemeral(data: dict) -> dict:
    """Return a shallow copy of a finance day dict without per-request vs-AUTO fields."""
    return {k: v for k, v in data.items() if k not in VS_AUTO_EPHEMERAL_KEYS}


def _rows_by_local_day(
    rows: list[dict], ts_field: str, start: datetime, end: datetime, tz: ZoneInfo,
) -> dict[str, list[dict]]:
    """Group already-fetched rows (spanning [start, end) in `tz`) by their LOCAL calendar day
    (YYYY-MM-DD) — the shared grouping behind `raw_rows_by_local_day`/`price_rows_by_local_day`.

    BACKLOG B-49: lets `/api/finance` fetch a WHOLE window's rows in ONE round trip instead of one
    round trip PER local day (up to 365 for a year view), then slice them back into day_finance()'s
    per-day inputs in memory. Every local day in [start, end) is present as a key (possibly an
    empty list) so a day with zero samples still gets a data-less day_finance() row — matching the
    unbatched per-day fetch's behaviour exactly."""
    by_day: dict[str, list[dict]] = {}
    cur = start
    while cur < end:
        by_day[cur.date().isoformat()] = []
        cur += timedelta(days=1)
    for r in rows:
        dt = _parse(r.get(ts_field))
        if dt is None:
            continue
        local = dt.astimezone(tz)
        if local < start or local >= end:
            continue
        key = local.date().isoformat()
        bucket = by_day.get(key)
        if bucket is not None:
            bucket.append(r)
    return by_day


def raw_rows_by_local_day(
    raw_rows: list[dict], start: datetime, end: datetime, tz: ZoneInfo,
) -> dict[str, list[dict]]:
    """Group already-fetched raw rows (`ts`) by LOCAL calendar day — see `_rows_by_local_day`."""
    return _rows_by_local_day(raw_rows, "ts", start, end, tz)


def price_rows_by_local_day(
    price_rows: list[dict], start: datetime, end: datetime, tz: ZoneInfo,
) -> dict[str, list[dict]]:
    """Group already-fetched price-slot rows (`start_ts`) by LOCAL calendar day — see
    `_rows_by_local_day`."""
    return _rows_by_local_day(price_rows, "start_ts", start, end, tz)
