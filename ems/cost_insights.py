"""Where the money went (Insights redesign, 2026-12-13): what each consumer cost, the household's
always-on load, and the expensive moments of a window — measured from recorded history.

Pure: the caller supplies the window's raw samples (``ts``, ``grid_power_w``, ``battery_power_w``,
``solar_power_w``, ``ev_power_w``) and price slots (objects with ``start`` + raw
``eur_per_kwh``; slots up to 24 h past the window let a late-evening moment find its cheaper
alternative overnight). Display only — the planner never reads any of this.

Cost of what the house used, per 15-minute quarter (SPEC §4: load = grid + solar + battery):

- own solar used directly is free;
- battery energy costs what it cost to store (owner decision 2026-12-13): solar charged in is free,
  grid charged in pays that quarter's import price, tracked as one running average stock.
  Discharge with nothing on record (a window that starts with a charged battery) is valued at the
  window's average import price;
- grid energy pays the quarter's import price (tariff policy applied, as in ``finance``).

That quarter's cost per kWh is then shared over the car (``ev_power_w``), the always-on part of
the house and the rest of the house, by their kWh. Without a night on record yet the always-on
part stays inside the house. Export credits and battery wear are left out on purpose: this
answers "what did my use cost", while ``/api/finance`` answers "what did I pay".

Always-on load = the 10th percentile of the house's non-car power over the quarters between
00:00 and 06:00 local, once there are at least 8 such quarters.

An expensive moment = a run of quarters in the dearest quarter of the local day
(``ems.price_tiers``) where the car charged, or where the house used at least 1.6 kW above its
always-on load. Each carries what it cost and what the same kWh would have cost in the cheapest
equally long run of priced quarters in the 24 hours from its start. At most three are returned,
largest difference first, only when the difference is at least ``MIN_MOMENT_DELTA_EUR``.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from typing import Any

from ems.price_tiers import EXPENSIVE, tier_by_start
from ems.tariffs import TariffPolicy
from ems.timeseries import observed_segments

QUARTER = timedelta(minutes=15)
_FIELDS = ("grid_power_w", "battery_power_w", "solar_power_w", "ev_power_w")
MIN_NIGHT_QUARTERS = 8
BASE_PERCENTILE = 0.10
CAR_MIN_KWH_PER_QUARTER = 0.1        # ~0.4 kW: the car is really charging
HOUSE_PEAK_MIN_KWH_PER_QUARTER = 0.4  # 1.6 kW above the always-on load
MIN_MOMENT_DELTA_EUR = 0.25
MAX_MOMENTS = 3
MIN_DAYS_FOR_YEARLY_TIP = 3.0


@dataclass
class _Quarter:
    seconds: float = 0.0
    imp: float = 0.0
    exp: float = 0.0
    chg: float = 0.0
    dis: float = 0.0
    solar: float = 0.0
    ev: float = 0.0


def _floor(dt: datetime) -> datetime:
    dt = dt.astimezone(UTC)
    return dt.replace(minute=dt.minute - dt.minute % 15, second=0, microsecond=0)


def _price_map(price_slots: list[Any], policy: TariffPolicy) -> dict[datetime, float]:
    out: dict[datetime, float] = {}
    for slot in price_slots:
        raw = getattr(slot, "eur_per_kwh", None)
        start = getattr(slot, "start", None)
        if start is None or isinstance(raw, bool) or not isinstance(raw, (int, float)):
            continue
        if not math.isfinite(float(raw)):
            continue
        out[_floor(start)] = policy.normalize(float(raw)).import_eur_per_kwh
    return out


def _quarters(raw_rows: list[dict], start: datetime, end: datetime, *,
              sample_interval_seconds: float,
              max_hold_seconds: float | None) -> dict[datetime, _Quarter]:
    rows = [{**r, "solar_power_w": r.get("solar_power_w", 0.0) or 0.0,
             "ev_power_w": r.get("ev_power_w", 0.0) or 0.0} for r in raw_rows]
    segments = observed_segments(
        rows, start=start, end=end, fields=_FIELDS,
        nominal_interval_seconds=sample_interval_seconds, max_hold_seconds=max_hold_seconds,
    )
    out: dict[datetime, _Quarter] = {}
    for seg in segments:
        q = out.setdefault(_floor(seg.start), _Quarter())
        k = seg.duration_seconds / 3_600_000.0  # W·s → kWh factor
        grid, batt = seg.values["grid_power_w"], seg.values["battery_power_w"]
        q.seconds += seg.duration_seconds
        q.imp += max(0.0, grid) * k
        q.exp += max(0.0, -grid) * k
        q.dis += max(0.0, batt) * k
        q.chg += max(0.0, -batt) * k
        q.solar += max(0.0, seg.values["solar_power_w"]) * k
        q.ev += max(0.0, seg.values["ev_power_w"]) * k
    return out


def _load(q: _Quarter) -> float:
    # house load = grid + solar + battery (SPEC §4), as energy over the quarter.
    return max(0.0, q.imp - q.exp + q.solar + q.dis - q.chg)


def _percentile(values: list[float], p: float) -> float:
    s = sorted(values)
    idx = max(0, min(len(s) - 1, int(math.floor(p * (len(s) - 1)))))
    return s[idx]


def _cheapest_block(prices: dict[datetime, float], start: datetime, n: int) -> float | None:
    """Lowest mean import price over n consecutive priced quarters inside [start, start + 24 h)."""
    best: float | None = None
    for i in range(0, 96 - n + 1):
        block = [prices.get(start + QUARTER * (i + j)) for j in range(n)]
        if any(p is None for p in block):
            continue
        mean = sum(block) / n  # type: ignore[arg-type]
        if best is None or mean < best:
            best = mean
    return best


def cost_insights(
    raw_rows: list[dict],
    price_slots: list[Any],
    *,
    start: datetime,
    end: datetime,
    tz: tzinfo,
    policy: TariffPolicy | None = None,
    sample_interval_seconds: float = 900.0,
    max_hold_seconds: float | None = None,
) -> dict[str, Any] | None:
    """The ``costs`` block of ``/api/report``. ``None`` when nothing was measured."""
    policy = policy or TariffPolicy()
    quarters = _quarters(raw_rows, start, end, sample_interval_seconds=sample_interval_seconds,
                         max_hold_seconds=max_hold_seconds)
    if not quarters:
        return None
    prices = _price_map(price_slots, policy)
    window_prices = [p for s, p in prices.items() if s in quarters]
    avg_import = sum(window_prices) / len(window_prices) if window_prices else None

    # Always-on load from the night quarters (non-car power, in W).
    night_w = []
    for s, q in quarters.items():
        if q.seconds < 600 or s.astimezone(tz).hour >= 6:
            continue
        non_ev = max(0.0, _load(q) - q.ev)
        night_w.append(non_ev * 3_600_000.0 / q.seconds)
    base_w = _percentile(night_w, BASE_PERCENTILE) if len(night_w) >= MIN_NIGHT_QUARTERS else None

    stock_kwh = stock_eur = 0.0
    kwh = {"car": 0.0, "base": 0.0, "house": 0.0}
    eur = {"car": 0.0, "base": 0.0, "house": 0.0}
    priced_kwh = total_kwh = total_eur = 0.0
    observed = 0.0
    per_quarter: dict[datetime, tuple[float, float, float]] = {}  # cost/kWh, car kWh, peak kWh
    for s in sorted(quarters):
        q = quarters[s]
        observed += q.seconds
        load = _load(q)
        ev = min(q.ev, load)
        base = min(load - ev, (base_w or 0.0) * q.seconds / 3_600_000.0)
        house = load - ev - base
        kwh["car"] += ev
        kwh["base"] += base
        kwh["house"] += house
        total_kwh += load
        price = prices.get(s)
        solar_to_load = min(q.solar, load)
        batt_to_load = min(q.dis, load - solar_to_load)
        grid_to_load = max(0.0, load - solar_to_load - batt_to_load)
        solar_chg = min(q.chg, max(0.0, q.solar - solar_to_load))
        grid_chg = q.chg - solar_chg
        if price is None:
            # Unpriced quarter: the energy still moves through the battery stock. Discharge leaves
            # at the stock's average unit cost; charge of unknown cost enters at that same unit
            # cost (so the average is unchanged and never blows up from leftover euros).
            unit_now = stock_eur / stock_kwh if stock_kwh > 1e-9 else 0.0
            stock_kwh = max(0.0, stock_kwh + q.chg - q.dis)
            stock_eur = stock_kwh * unit_now
            continue
        unit = stock_eur / stock_kwh if stock_kwh > 1e-9 else (avg_import or price)
        cost = grid_to_load * price + batt_to_load * unit
        # Stock: discharge leaves at the average unit cost, charge enters at what it cost.
        out = min(q.dis, stock_kwh)
        stock_eur -= out * unit
        stock_kwh -= out
        stock_kwh += q.chg
        stock_eur += grid_chg * price
        if stock_kwh <= 1e-9:
            stock_kwh = stock_eur = 0.0
        per_kwh = cost / load if load > 1e-9 else price
        eur["car"] += ev * per_kwh
        eur["base"] += base * per_kwh
        eur["house"] += house * per_kwh
        priced_kwh += load
        total_eur += cost
        per_quarter[s] = (per_kwh, ev, house)

    has_prices = priced_kwh > 0
    days = observed / 86400.0
    by_consumer = [
        {"key": key, "kwh": round(kwh[key], 2),
         "eur": round(eur[key], 2) if has_prices else None}
        for key in ("car", "base", "house")
        if not (key == "base" and base_w is None) and not (key == "car" and kwh["car"] < 0.05)
    ]
    moments = _moments(per_quarter, prices, tz, base_w) if has_prices else []
    tips: list[dict[str, Any]] = []
    car_delta = sum(m["delta_eur"] for m in moments if m["source"] == "car")
    if car_delta > 0 and days >= MIN_DAYS_FOR_YEARLY_TIP:
        tips.append({"id": "car_later", "year_eur": round(car_delta / days * 365.0, 0)})
    year_price = (total_eur / priced_kwh) if has_prices else avg_import
    if base_w is not None and year_price is not None:
        tips.append({
            "id": "base_load",
            "base_load_w": round(base_w, 0),
            "year_eur": round(base_w * 8.76 * year_price, 0),
            "per_10w_year_eur": round(10 * 8.76 * year_price, 2),
        })

    return {
        "has_prices": has_prices,
        "price_coverage": round(priced_kwh / total_kwh, 3) if total_kwh > 0 else 0.0,
        "used_kwh": round(total_kwh, 2),
        "used_eur": round(total_eur, 2) if has_prices else None,
        "eur_per_kwh": round(total_eur / priced_kwh, 4) if has_prices else None,
        "base_load_w": round(base_w, 0) if base_w is not None else None,
        "by_consumer": by_consumer,
        "expensive_moments": moments,
        "tips": tips,
    }


def _moments(per_quarter: dict[datetime, tuple[float, float, float]],
             prices: dict[datetime, float], tz: tzinfo,
             base_w: float | None) -> list[dict[str, Any]]:
    slots = [_Slot(s, p) for s, p in prices.items()]
    tiers = tier_by_start(slots, tz)
    found: list[dict[str, Any]] = []
    for source, idx, floor in (("car", 1, CAR_MIN_KWH_PER_QUARTER),
                               ("house", 2, HOUSE_PEAK_MIN_KWH_PER_QUARTER)):
        if source == "house" and base_w is None:
            continue
        run: list[datetime] = []
        for s in sorted(per_quarter) + [None]:  # type: ignore[list-item]
            hit = (s is not None and tiers.get(s) == EXPENSIVE
                   and per_quarter[s][idx] >= floor
                   and (not run or s - run[-1] == QUARTER))
            if hit:
                run.append(s)
                continue
            if run:
                found.extend(_moment(run, source, idx, per_quarter, prices))
            run = [s] if (s is not None and tiers.get(s) == EXPENSIVE
                          and per_quarter[s][idx] >= floor) else []
    found.sort(key=lambda m: m["delta_eur"], reverse=True)
    return found[:MAX_MOMENTS]


def _moment(run: list[datetime], source: str, idx: int,
            per_quarter: dict[datetime, tuple[float, float, float]],
            prices: dict[datetime, float]) -> list[dict[str, Any]]:
    kwh = sum(per_quarter[s][idx] for s in run)
    cost = sum(per_quarter[s][0] * per_quarter[s][idx] for s in run)
    alt = _cheapest_block(prices, run[0], len(run))
    if alt is None or kwh <= 0:
        return []
    alt_cost = kwh * alt
    delta = cost - alt_cost
    if delta < MIN_MOMENT_DELTA_EUR:
        return []
    alt_start = next(
        (run[0] + QUARTER * i for i in range(0, 96 - len(run) + 1)
         if all(prices.get(run[0] + QUARTER * (i + j)) is not None for j in range(len(run)))
         and abs(sum(prices[run[0] + QUARTER * (i + j)] for j in range(len(run))) / len(run)
                 - alt) < 1e-9),
        None,
    )
    return [{
        "source": source,
        "start": run[0].isoformat(),
        "end": (run[-1] + QUARTER).isoformat(),
        "kwh": round(kwh, 2),
        "eur": round(cost, 2),
        "eur_per_kwh": round(cost / kwh, 4),
        "alt_start": alt_start.isoformat() if alt_start is not None else None,
        "alt_eur": round(alt_cost, 2),
        "alt_eur_per_kwh": round(alt, 4),
        "delta_eur": round(delta, 2),
    }]


@dataclass(frozen=True)
class _Slot:
    start: datetime
    eur_per_kwh: float
    origin: str = "live"
