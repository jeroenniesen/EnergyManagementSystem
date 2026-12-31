"""Advisory single-EV, multi-day charge planner ("car journey").

Pure, deterministic, stdlib-only. Given the car's SoC, a target and a deadline, it picks *when* to
charge so the car is ready at the lowest grid cost plus lost export revenue. Negative rates are
included. It never issues commands: the result is advice for the UI.

Model per 15-minute quarter, clipped to ``[now, deadline)``. All times are handled in UTC, so DST is
safe. Power is in kW internally:

* surplus = solar - house - planned home-battery charge. The home battery's planned charge takes
  solar first, and the battery never discharges into the car (``battery_w`` is clamped >= 0).
* car cap = min(max_w, grid_limit + solar - house - battery): respect net import.
* car draw is 0 or within [min, cap], where min = 6 A x 230 V x phases when phases are known.
* solar used by the car costs ``sell`` (lost export, possibly negative); the rest costs ``buy``.

Each quarter yields at most two blocks: the cheap first block (surplus, or the 6 A minimum topped up
from the grid) and the grid remainder. Blocks are filled greedily. The normal mode orders them
known-price first, then cheapest, then solar before grid, then earliest. ``immediate`` mode fills
them earliest first, unknown prices included. Only quarters that were supplied are used, so a plan
never claims more than the data supports.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from typing import Any

QUARTER = timedelta(minutes=15)
MIN_KW_PER_PHASE = 6 * 230 / 1000  # 6 A minimum charge current at 230 V
MAX_QUARTERS = 14 * 96  # hard bound: two weeks of quarters
EPS = 1e-9


def _num(v) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _kw(v) -> float:
    x = _num(v)
    return 0.0 if x is None else max(0.0, x) / 1000


def _slots(
    quarters, now: datetime, end: datetime, max_kw: float, lo: float, limit_kw: float | None
) -> list[dict]:
    rows = sorted(
        (
            (q["start"].astimezone(UTC), q)
            for q in quarters or ()
            if isinstance(q, dict)
            and isinstance(q.get("start"), datetime)
            and q["start"].utcoffset() is not None
        ),
        key=lambda r: r[0],
    )
    slots: list[dict] = []
    last_end: datetime | None = None
    for s0, q in rows:
        if last_end is not None and s0 < last_end:
            continue  # duplicate/overlapping quarter: the first one wins
        last_end = s0 + QUARTER
        a, b = max(s0, now), min(last_end, end)
        if b <= a:
            continue
        if len(slots) >= MAX_QUARTERS:
            break
        solar, house, batt = _kw(q.get("solar_w")), _kw(q.get("house_w")), _kw(q.get("battery_w"))
        cap = max_kw if limit_kw is None else min(max_kw, limit_kw + solar - house - batt)
        if q.get("blocked") or cap < max(lo, EPS):
            cap = 0.0  # cannot even reach the minimum charge current
        s = min(max(0.0, solar - house - batt), cap)
        slots.append(
            {
                "t0": a,
                "t1": b,
                "dur": (b - a).total_seconds() / 3600,
                "cap": cap,
                "supply": (
                    solar if q.get("pv_known", True) else None,
                    house,
                    batt if q.get("battery_known", True) else None,
                ),
                "s": s,
                "first": max(s, lo) if cap else 0.0,
                "buy": _num(q.get("buy")),
                "sell": _num(q.get("sell")),
            }
        )
    return slots


def _blocks(slots: list[dict]) -> list[tuple]:
    """(slot index, block index, kWh, eur/kWh or None, pure solar) per chargeable block."""
    out = []
    for i, sl in enumerate(slots):
        cap, s, first, dur, buy, sell = (
            sl["cap"],
            sl["s"],
            sl["first"],
            sl["dur"],
            sl["buy"],
            sl["sell"],
        )
        parts: list[tuple[float, Any, bool]] = []
        if first > EPS:
            g = first - s
            price = None
            if (s <= EPS or sell is not None) and (g <= EPS or buy is not None):
                price = ((sell or 0) * s + (buy or 0) * g) / first
            parts.append((first * dur, price, g <= EPS))
        if cap - first > EPS:
            parts.append(((cap - first) * dur, buy, False))
        if len(parts) == 2 and parts[0][1] is None:
            # Grid energy above the surplus cannot be bought independently.
            parts = [(cap * dur, None, False)]
        if len(parts) == 2 and None not in (parts[0][1], parts[1][1]) and parts[1][1] < parts[0][1]:
            kwh = parts[0][0] + parts[1][0]  # grid cheaper than lost export
            parts = [(kwh, (parts[0][0] * parts[0][1] + parts[1][0] * parts[1][1]) / kwh, False)]
        out += [(i, j, kwh, price, pure) for j, (kwh, price, pure) in enumerate(parts)]
    return out


def _continuous(blocks, slots, need):
    result = []
    used = set()
    while blocks and need > EPS:
        lowest = blocks[0][3]
        pick = 0
        if lowest is not None:
            seen = set()
            adjacent = None
            for index, (i, _, _, price, _) in enumerate(blocks):
                if price is None or price > lowest + 0.005:
                    break
                if i in seen:
                    continue
                seen.add(i)
                if i in used:
                    pick = index
                    break
                if adjacent is None and (
                    (i - 1 in used and slots[i - 1]["t1"] == slots[i]["t0"])
                    or (i + 1 in used and slots[i]["t1"] == slots[i + 1]["t0"])
                ):
                    adjacent = index
            if adjacent is not None and blocks[pick][0] not in used:
                pick = adjacent
        block = blocks.pop(pick)
        result.append(block)
        used.add(block[0])
        need -= block[2]
    return result


def journey(
    *,
    now: datetime,
    deadline: datetime,
    soc_pct: float,
    target_pct: float,
    capacity_kwh: float,
    efficiency: float,
    max_w: int,
    phases: int | None,
    grid_limit_w: int | None,
    quarters: list[dict],
    immediate: bool = False,
    solar_first: bool = False,
    include_export: bool = False,
    group_nearby: bool = False,
    fixed_power: bool = False,
) -> dict:
    for name, dt in (("now", now), ("deadline", deadline)):
        if not isinstance(dt, datetime) or dt.utcoffset() is None:
            raise ValueError(f"{name} must be a timezone-aware datetime")
    if phases not in (None, 1, 3):
        raise ValueError("phases must be 1, 3 or None")
    if not capacity_kwh > 0 or not 0 < efficiency <= 1:
        raise ValueError("capacity_kwh must be > 0 and 0 < efficiency <= 1")

    tz = deadline.tzinfo
    now_u, end_u = now.astimezone(UTC), deadline.astimezone(UTC)
    soc, target = (min(100.0, max(0.0, float(x))) for x in (soc_pct, target_pct))
    need = max(0.0, (target - soc) / 100 * capacity_kwh / efficiency)  # kWh drawn at the wall

    def pct(kwh: float) -> float:
        return round(min(max(target, soc), soc + kwh * efficiency / capacity_kwh * 100), 1)

    latest = None

    def result(
        status, windows=(), grid=0.0, solar=0.0, cost=0.0, delivered=0.0, finish=None
    ) -> dict:
        return {
            "status": status,
            "ready_by": deadline.isoformat(),
            "finish_at": finish,
            "latest_start": latest,
            "target_pct": round(target, 1),
            "end_pct": pct(delivered),
            "grid_kwh": round(grid, 3),
            "solar_kwh": round(solar, 3),
            "cost_eur": None if cost is None else round(cost, 3),
            "windows": list(windows),
        }

    if need <= EPS:
        return result("met")

    lo = MIN_KW_PER_PHASE * phases if phases else 0.0
    if fixed_power:
        lo = max(lo, (max_w or 0) / 1000)
    limit = None if grid_limit_w is None else float(grid_limit_w) / 1000
    slots = _slots(quarters, now_u, end_u, max(0.0, float(max_w or 0)) / 1000, lo, limit)

    # Work backwards at the available cap. This is a feasibility boundary,
    # not permission to delay or override a local current limit.
    remaining = need
    for sl in reversed(slots):
        if sl["cap"] <= EPS:
            continue
        if remaining <= sl["cap"] * sl["dur"] + EPS:
            latest = max(sl["t0"], sl["t1"] - timedelta(hours=remaining / sl["cap"])).isoformat()
            break
        remaining -= sl["cap"] * sl["dur"]

    if immediate:

        def key(b):
            return b[0], b[1]
    elif solar_first:

        def key(b):
            return not b[4], b[3] is None, round(b[3] or 0, 9), b[0], b[1]
    else:

        def key(b):
            return b[3] is None, 0.0 if b[3] is None else round(b[3], 9), not b[4], b[0], b[1]

    energy, left = [0.0] * len(slots), need
    blocks = sorted(_blocks(slots), key=key)
    if group_nearby:
        # Shadow only. Keep the two marginal blocks of each slot in order.
        # Prefer continuing an adjacent run within 0.5 ct/kWh of the minimum.
        blocks = _continuous(blocks, slots, need)
    for i, _j, kwh, _p, _pure in blocks:
        if left <= EPS:
            break
        take = min(kwh, left)
        energy[i] += take
        left -= take

    runs: list[dict] = []
    delivered = 0.0
    for sl, e in zip(slots, energy, strict=True):
        if e <= EPS:
            continue
        # Match the surplus unless the driver wants to finish as early as possible.
        favor_grid = sl["buy"] is not None and sl["sell"] is not None and sl["buy"] < sl["sell"]
        p = (
            sl["cap"]
            if immediate or favor_grid or sl["s"] <= EPS
            else max(sl["first"], e / sl["dur"])
        )
        hours = min(sl["dur"], e / p)
        t1 = sl["t1"] if hours >= sl["dur"] - EPS else sl["t0"] + timedelta(hours=hours)
        sol = min(e, min(p, sl["s"]) * hours)
        grid = max(0.0, e - sol)
        cost = 0.0 if grid <= EPS else (None if sl["buy"] is None else grid * sl["buy"])
        # The existing Car page quotes only grid spend. The trial compares net costs.
        if include_export and sol > EPS and cost is not None:
            cost = None if sl["sell"] is None else cost + sol * sl["sell"]
        source = "solar" if grid <= EPS else "grid" if sol <= EPS else "mixed"
        delivered += e
        pw, prev = round(p * 1000), runs[-1] if runs else None
        supply = [v * hours if v is not None else None for v in sl["supply"]]
        if (
            prev
            and prev["source"] == source
            and prev["power_w"] == pw
            and abs((sl["t0"] - prev["end"]).total_seconds()) < 1
        ):
            prev.update(
                duration=prev["duration"] + hours,
                supply=[
                    a + b if a is not None and b is not None else None
                    for a, b in zip(prev["supply"], supply, strict=True)
                ],
                end=t1,
                solar=prev["solar"] + sol,
                grid=prev["grid"] + grid,
                delivered=delivered,
                cost=None if prev["cost"] is None or cost is None else prev["cost"] + cost,
            )
        else:
            runs.append(
                {
                    "start": sl["t0"],
                    "duration": hours,
                    "supply": supply,
                    "end": t1,
                    "source": source,
                    "power_w": pw,
                    "solar": sol,
                    "grid": grid,
                    "cost": cost,
                    "delivered": delivered,
                }
            )

    def iso(t: datetime) -> str:
        return t.astimezone(tz).isoformat()

    windows = [
        {
            "start": iso(r["start"]),
            "end": iso(r["end"]),
            "source": r["source"],
            "power_w": r["power_w"],
            # Average reserved demand during the actual (possibly partial) charging window.
            **{
                name: round(v * 1000 / r["duration"]) if v is not None else None
                for name, v in zip(("pv_w", "house_w", "battery_w"), r["supply"], strict=True)
            },
            "phases": phases,
            "solar_kwh": round(r["solar"], 3),
            "grid_kwh": round(r["grid"], 3),
            "end_pct": pct(r["delivered"]),
            "cost_eur": None if r["cost"] is None else round(r["cost"], 3),
        }
        for r in runs
    ]
    costs = [r["cost"] for r in runs]
    reached = left <= 1e-6
    if reached:
        status = "planned"
    else:
        window_h = max(0.0, (end_u - now_u).total_seconds() / 3600)
        covered_h = sum(sl["dur"] for sl in slots)
        status = "incomplete" if covered_h < window_h - 1 / 3600 else "shortfall"
    return result(
        status,
        windows,
        grid=sum(r["grid"] for r in runs),
        solar=sum(r["solar"] for r in runs),
        cost=None if None in costs else sum(costs),
        delivered=delivered,
        finish=iso(runs[-1]["end"]) if reached else None,
    )
