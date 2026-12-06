"""Rule-based winter-arbitrage planner (SPEC §8.3).

Charge a cost-minimal late-packed contiguous window before the peak, discharge the expensive
peaks — but ONLY when the spread beats round-trip losses + degradation + a risk margin (the
profitability test). On a flat/low-spread day it returns no-trade (all ALLOW_SELF_CONSUMPTION).
When SoC is already above reserve and a *new* buy no longer clears, a midday replan still
preserves already-bought energy for the evening peak cluster (HOLD→DISCHARGE) instead of
wiping to whole-horizon ALLOW. Discharge selection **prefers today's** remaining peak cluster
so a dearer tomorrow cannot consume the ``discharge_slots`` budget and HOLD through tonight
(EMS-47). Demand-sized plans carry target SoC + deadline on each charge slot; the fixed-count
path (no load profile) keeps the original count-based behaviour without targets.
"""
from __future__ import annotations

import logging
import math
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

from ems.domain import BatteryIntent
from ems.planner import economics
from ems.planner.budgets import ac_grid_kwh_per_slot, clamp_cycle_budget, clamp_grid_charge
from ems.planner.buy_pool import build_buy_pool_info
from ems.planner.charge_need import stored_kwh_per_slot
from ems.planner.ev_load import format_ev_load_reason
from ems.planner.horizon import slice_price_horizon
from ems.planner.projection import apply_evening_reserve
from ems.planner.schedule import SLOT, Plan, PlanSlot
from ems.sources.prices import PriceSlot

_log = logging.getLogger("ems.planner.rule_based")
_DH = 0.25  # hours per 15-min slot


def stale_discharge_floor_soc(reserve_soc_pct: float, *, buffer_pp: float) -> float:
    """Discharge floor with stale-meter buffer (#332); does not raise charge targets."""
    return min(100.0, max(0.0, float(reserve_soc_pct)) + max(0.0, float(buffer_pp)))


def late_pack_charge_starts(
    pre_peak: list[PriceSlot],
    n_charge: int,
    *,
    price_of: Callable[[PriceSlot], float],
    max_buy: float,
) -> set[datetime]:
    """Pick a contiguous pre-peak charge window of length ``n_charge`` that minimises cost.

    Cheapest-first slot *selection* alone is not enough: the controller starts ``GRID_CHARGE`` at
    the earliest marked slot and pumps at ``max_charge_w`` until the target, so marking an early
    medium-cheap hour plus a later deep valley still fills the early hour first. Late-pack instead
    chooses the **cost-minimal contiguous window** before the peak (tie → later window), so
    charging packs toward the deeper valley / deadline.

    Only slots with ``price_of(p) <= max_buy`` may enter a window (same buy-pool gate as before).
    If no full-length buyable contiguous window exists, falls back to the cheapest ``n_charge``
    buyable slots (honest-partial / sparse-valley cases).
    """
    if n_charge <= 0 or not pre_peak:
        return set()
    # Sliding windows over chronological pre-peak slots; require time-contiguous + buyable.
    best_starts: set[datetime] | None = None
    best_cost = float("inf")
    best_end: datetime | None = None
    limit = len(pre_peak) - n_charge + 1
    for i in range(max(0, limit)):
        window = pre_peak[i : i + n_charge]
        if len(window) < n_charge:
            break
        contiguous = all(
            window[j].start + SLOT == window[j + 1].start for j in range(n_charge - 1)
        )
        if not contiguous:
            continue
        prices = [price_of(p) for p in window]
        if any(pr > max_buy for pr in prices):
            continue
        cost = sum(prices)
        end = window[-1].start
        # Prefer lower cost; on a tie prefer the later window (pack toward the deadline).
        if cost < best_cost - 1e-12 or (
            abs(cost - best_cost) <= 1e-12 and (best_end is None or end > best_end)
        ):
            best_cost = cost
            best_starts = {p.start for p in window}
            best_end = end
    if best_starts is not None:
        return best_starts
    # Fallback: sparse buyable slots (gaps / under-charge) — cheapest-first, unchanged economics.
    pool = sorted(
        (p for p in pre_peak if price_of(p) <= max_buy),
        key=lambda p: (price_of(p), p.start),
    )
    return {p.start for p in pool[:n_charge]}


@dataclass(frozen=True)
class PlannerConfig:
    round_trip_efficiency: float = 0.90
    degradation_eur_per_kwh: float = 0.05
    risk_margin_eur_per_kwh: float = 0.02
    charge_slots: int = 12  # ~3h of the cheapest slots
    discharge_slots: int = 24  # up to ~6h of the most expensive slots
    horizon_slots: int = 96  # next ~24h
    negative_price_soak: bool = False  # opt-in: charge on sub-zero slots (paid to consume)
    import_fee_eur_per_kwh: float = 0.0
    price_includes_all_fees: bool = False
    # #317: hard daily grid-buy cap. already_bought is today's history (None = unknown).
    max_daily_grid_charge_kwh: float = 12.0
    already_bought_today_kwh: float | None = 0.0
    max_cycles_per_day: float = 1.5
    charged_today_kwh: float | None = 0.0
    discharged_today_kwh: float | None = 0.0
    # #319 / F-04. 0 leaves build_plan unchanged. The live service passes
    # planner.daily_min_savings_eur (settings default €0.20).
    daily_min_savings_eur: float = 0.0
    # #324 / F-15: 0 = automatic; when > 0, ``min(auto_max_buy, cap)``.
    max_buy_eur_per_kwh: float = 0.0
    # V5: split today's buy into one window per peak cluster only when that saves at least
    # this much versus one window before the first peak (each extra window costs switches).
    split_window_min_saving_eur: float = 0.10
    site_tz: ZoneInfo = field(default_factory=lambda: ZoneInfo("Europe/Amsterdam"))


def _all_auto(prices: list[PriceSlot], now: datetime, note: str) -> Plan:
    slots = tuple(
        PlanSlot(
            p.start,
            BatteryIntent.ALLOW_SELF_CONSUMPTION,
            f"{note} (€{p.eur_per_kwh:.2f}/kWh)",
        )
        for p in prices
    )
    return Plan(created_at=now, slots=slots, strategy="winter")


def _effective_import_price(p: PriceSlot, cfg: PlannerConfig) -> float:
    if cfg.price_includes_all_fees:
        return p.eur_per_kwh
    return p.eur_per_kwh + cfg.import_fee_eur_per_kwh


def _fill_single_slot_holes(starts: set[datetime]) -> set[datetime]:
    """Include a missing quarter-hour between two kept peaks (avoid 15 min IDLE flaps)."""
    if len(starts) < 2:
        return starts
    ordered = sorted(starts)
    out = set(starts)
    for left, right in zip(ordered, ordered[1:], strict=False):
        if left + 2 * SLOT == right:
            out.add(left + SLOT)
    return out


def _today_loaded_slots(
    by_price_desc: list[PriceSlot],
    *,
    cfg: PlannerConfig,
    now: datetime,
    load_w_by: dict[datetime, float],
) -> list[PriceSlot]:
    """Today's remaining loaded slots, dearest first (EMS-39: tomorrow must not own the day)."""
    today = now.astimezone(cfg.site_tz).date()
    loaded: list[PriceSlot] = []
    for p in by_price_desc:
        if p.start.astimezone(cfg.site_tz).date() != today:
            continue
        if load_w_by.get(p.start, 0.0) <= 1e-9:
            continue
        loaded.append(p)
        if len(loaded) >= cfg.discharge_slots:
            break
    return loaded


def _peak_cluster_starts(
    loaded: list[PriceSlot],
    *,
    cfg: PlannerConfig,
) -> set[datetime]:
    """Slots within risk of the dearest loaded price (one contiguous evening peak)."""
    if not loaded:
        return set()
    risk = max(0.0, float(cfg.risk_margin_eur_per_kwh))
    day_peak = max(_effective_import_price(p, cfg) for p in loaded)
    cluster_floor = day_peak - risk
    out = {
        p.start for p in loaded
        if _effective_import_price(p, cfg) + 1e-9 >= cluster_floor
    }
    return _fill_single_slot_holes(out)


def _all_today_loaded_slots(
    horizon: list[PriceSlot],
    *,
    cfg: PlannerConfig,
    now: datetime,
    load_w_by: dict[datetime, float],
) -> list[PriceSlot]:
    """Every remaining today loaded slot (for spread floor — not truncated to discharge_slots)."""
    today = now.astimezone(cfg.site_tz).date()
    return [
        p for p in horizon
        if p.start.astimezone(cfg.site_tz).date() == today
        and load_w_by.get(p.start, 0.0) > 1e-9
    ]


def _preserve_bought_peak_starts(
    *,
    horizon: list[PriceSlot],
    by_price_desc: list[PriceSlot],
    cfg: PlannerConfig,
    now: datetime,
    soc_pct: float,
    reserve_soc_pct: float,
    load_w_by: dict[datetime, float] | None,
) -> set[datetime]:
    """Peaks to serve from energy already above reserve when a *new* buy no longer clears.

    Midday replans after an overnight fill often see remaining valleys too dear versus the
    evening peak (live Mini 2026-12-06 ~13:00). The buy-arbitrage gate then empties
    ``discharge_set`` and historically collapsed to whole-horizon ALLOW, draining bought
    SoC in vendor AUTO before the peak. When SoC is above reserve, keep **today's**
    local-day peak cluster only when that day still has a meaningful peak *spread*
    (day max beats today's cheapest remaining loaded slot by more than risk). Compare
    against the day's own floor — not *now* — so an already-started €0.53 peak still
    discharges instead of wiping to ALLOW (EMS-47). Never band off tomorrow's global max
    (that IDLEd today's peak), and do not HOLD overnight for tomorrow's uneconomic
    preserve peak alone (EMS-39). Flat days stay no-trade.
    """
    if load_w_by is None or not horizon:
        return set()
    if soc_pct <= reserve_soc_pct + 1e-9:
        return set()
    risk = max(0.0, float(cfg.risk_margin_eur_per_kwh))
    # Spread vs *all* remaining loaded today (not the dearest-N truncation) so a long
    # uneconomic plateau still sees cheaper shoulder load and preserves (Grok #449).
    all_loaded = _all_today_loaded_slots(
        horizon, cfg=cfg, now=now, load_w_by=load_w_by,
    )
    if not all_loaded:
        return set()
    day_peak = max(_effective_import_price(p, cfg) for p in all_loaded)
    day_floor = min(_effective_import_price(p, cfg) for p in all_loaded)
    # Flat remaining day → nothing worth reserving energy for.
    if day_peak <= day_floor + risk + 1e-9:
        return set()
    # Cluster membership still uses the dearest-N loaded band (discharge budget).
    loaded = _today_loaded_slots(
        by_price_desc, cfg=cfg, now=now, load_w_by=load_w_by,
    )
    return _peak_cluster_starts(loaded, cfg=cfg)


def _top_profitable_per_day(
    by_price_desc: list[PriceSlot],
    *,
    cfg: PlannerConfig,
    breakeven: float,
) -> set[datetime]:
    """Dearest ``discharge_slots`` slots above break-even, counted per local day (B1)."""
    used: Counter = Counter()
    out: set[datetime] = set()
    for p in by_price_desc:
        if _effective_import_price(p, cfg) <= breakeven:
            break  # sorted dearest first: nothing cheaper can clear break-even either
        day = p.start.astimezone(cfg.site_tz).date()
        if used[day] >= cfg.discharge_slots:
            continue
        out.add(p.start)
        used[day] += 1
    return out


def _select_winter_discharge_starts(
    *,
    horizon: list[PriceSlot],
    by_price_desc: list[PriceSlot],
    cfg: PlannerConfig,
    now: datetime,
    breakeven: float,
    soc_pct: float,
    reserve_soc_pct: float,
    load_w_by: dict[datetime, float] | None,
) -> tuple[set[datetime], set[datetime], bool]:
    """Pick discharge starts, preferring today's remaining peak over a dearer tomorrow.

    Global top-``discharge_slots`` alone can be entirely tomorrow (live Mini 2026-12-06:
    tomorrow morning €0.56 × 6 h filled the budget and HOLDed through tonight's €0.53).
    Always seat **today's** profitable / preserve cluster first, then fill the budget from
    later profitable slots. Returns ``(discharge_set, today_cluster, preserve_bought)``.
    """
    # B1: ``discharge_slots`` is a budget *per local day*. The horizon can span two days
    # (#329); a single global top-N let tomorrow's and tonight's evening peaks crowd out
    # every morning peak as soon as Tibber published the next day (~13:00).
    profitable = _top_profitable_per_day(by_price_desc, cfg=cfg, breakeven=breakeven)
    today_cluster: set[datetime] = set()
    preserve_bought = False
    if load_w_by is not None:
        today_loaded = _today_loaded_slots(
            by_price_desc, cfg=cfg, now=now, load_w_by=load_w_by,
        )
        today_profitable = [
            p for p in today_loaded
            if _effective_import_price(p, cfg) > breakeven
        ]
        if today_profitable:
            today_cluster = _peak_cluster_starts(today_profitable, cfg=cfg)
        else:
            # New buy uneconomic for tonight, but pack already holds energy for today's peak.
            today_cluster = _preserve_bought_peak_starts(
                horizon=horizon,
                by_price_desc=by_price_desc,
                cfg=cfg,
                now=now,
                soc_pct=soc_pct,
                reserve_soc_pct=reserve_soc_pct,
                load_w_by=load_w_by,
            )
            if today_cluster:
                preserve_bought = True

    if today_cluster:
        # Today first so tomorrow cannot IDLE / skip tonight's peak (EMS-47). The budget is
        # per local day (B1), so today's cluster only spends today's share.
        merged = set(today_cluster)
        used = Counter(s.astimezone(cfg.site_tz).date() for s in merged)
        for p in by_price_desc:
            if p.start in merged or _effective_import_price(p, cfg) <= breakeven:
                continue
            day = p.start.astimezone(cfg.site_tz).date()
            if used[day] >= cfg.discharge_slots:
                continue
            merged.add(p.start)
            used[day] += 1
        return merged, today_cluster, preserve_bought

    if profitable:
        return profitable, set(), False

    # No profitable peak anywhere — last-chance preserve of bought energy for today.
    preserved = _preserve_bought_peak_starts(
        horizon=horizon,
        by_price_desc=by_price_desc,
        cfg=cfg,
        now=now,
        soc_pct=soc_pct,
        reserve_soc_pct=reserve_soc_pct,
        load_w_by=load_w_by,
    )
    return preserved, set(preserved), bool(preserved)


def plan_rule_based(
    prices: list[PriceSlot],
    now: datetime,
    cfg: PlannerConfig | None = None,
    *,
    soc_pct: float = 0.0,
    load_w_by: dict[datetime, float] | None = None,
    usable_kwh: float = 10.0,
    reserve_soc_pct: float = 10.0,
    max_charge_w: float = 4000.0,
    expected_ev_kwh: float = 0.0,
    max_discharge_w: float | None = None,
) -> Plan:
    """Winter arbitrage: charge the cheap window, discharge the profitable peaks. When a load
    profile + battery sizing are supplied it is **demand-sized** (energy review P1.2): the cheap-
    window charge is sized to the energy the expensive (discharge) window will actually need above
    the reserve already in the pack, and the charge slots carry a target SoC + deadline. Without a
    load profile it falls back to the original fixed-count behaviour (no target).

    `expected_ev_kwh` (#181 / SPEC §4.5 / W-B1) is an optional EV-day signal for **slot reasons /
    UI advice only**. It must not raise winter shortfall, `n_charge`, or `target_soc` — the house
    battery cannot feed the car. Missing/0 is fail-soft. Never commands a charger.

    With `cfg.negative_price_soak` (opt-in, default OFF) every sub-zero-priced slot is additionally
    turned into a charge slot afterwards — you are *paid* to consume — even outside a normal cheap
    window and even on a no-trade day (`_soak_negative`)."""
    cfg = cfg or PlannerConfig()
    discharge_w = max_charge_w if max_discharge_w is None else max_discharge_w
    plan = _plan_winter(
        prices, now, cfg, soc_pct=soc_pct, load_w_by=load_w_by, usable_kwh=usable_kwh,
        reserve_soc_pct=reserve_soc_pct, max_charge_w=max_charge_w,
        expected_ev_kwh=expected_ev_kwh, max_discharge_w=discharge_w,
    )
    if cfg.negative_price_soak:
        plan = _soak_negative(plan, prices, cfg, max_charge_w=max_charge_w)
    # After soak so negative-price slots spend the same daily cap (Besluit #317).
    # Cap unit is AC grid kWh, not the DC `stored_kwh_per_slot` the planner sizes with.
    capped = clamp_grid_charge(
        plan, cfg.already_bought_today_kwh, cfg.max_daily_grid_charge_kwh,
        ac_grid_kwh_per_slot(max_charge_w),
        tz=cfg.site_tz,
    )
    return clamp_cycle_budget(
        capped, cfg.charged_today_kwh, cfg.discharged_today_kwh,
        cfg.max_cycles_per_day, usable_kwh,
        round_trip_efficiency=cfg.round_trip_efficiency,
        charge_fallback_w=max_charge_w, tz=cfg.site_tz,
    )


_MIN_PRICED_SLOTS = 4  # B5: price at least a 1 h charge window for the break-even gate
_CLUSTER_GAP = 4 * SLOT  # peaks more than 1 h apart are separate clusters (V5)


def _breakeven(charge_price: float, cfg: PlannerConfig) -> float:
    return economics.breakeven(
        charge_price,
        round_trip_efficiency=cfg.round_trip_efficiency,
        degradation_eur_per_kwh=cfg.degradation_eur_per_kwh,
        risk_margin_eur_per_kwh=cfg.risk_margin_eur_per_kwh,
    )


def _charge_price(horizon: list[PriceSlot], cfg: PlannerConfig, k: int) -> float:
    """Dearest of the ``k`` cheapest effective prices in the horizon."""
    cheapest = sorted(_effective_import_price(p, cfg) for p in horizon)[: max(1, k)]
    return max(cheapest, default=0.0)


def _slot_need_dc(
    load_w_by: dict[datetime, float], start: datetime, *, max_discharge_w: float, eta: float,
) -> float:
    """DC kWh the pack must hold to serve one slot's house load (capped at discharge power)."""
    load = max(0.0, float(load_w_by.get(start, 0.0)))
    if max_discharge_w > 0:
        load = min(load, float(max_discharge_w))
    return load * _DH / 1000.0 / eta


def _ceiling_fn(cfg: PlannerConfig) -> Callable[[float], float]:
    """Automatic buy ceiling for energy delivered at ``peak`` (resident cap applied apart)."""
    def ceiling(peak: float) -> float:
        return economics.max_buy_for_planner_config(peak, cfg)
    return ceiling


def _demand_ceiling(demand: list[tuple[float, float]], cfg: PlannerConfig) -> float:
    """Uncapped ceiling of the dearest demand piece (buy-pool instrumentation only)."""
    peak = max((price for price, _ in demand), default=0.0)
    return economics.max_buy_for_planner_config(peak, cfg)


def _cover_with_stored(
    starts: list[datetime],
    need_by: dict[datetime, float],
    price_at: dict[datetime, float],
    stored_kwh: float,
) -> tuple[list[tuple[datetime, float]], float]:
    """Spend energy already above reserve on the dearest slots first.

    Returns the uncovered ``(start, dc_kwh)`` pieces (chronological) and the leftover energy.
    Dearest-first is the conservative choice for the buy ceiling: new energy is valued
    against the cheaper remainder, and the evening reserve keeps stored energy for the
    dear evening anyway.
    """
    left = max(0.0, stored_kwh)
    remaining = {s: need_by.get(s, 0.0) for s in starts}
    for s in sorted(starts, key=lambda t: (-price_at.get(t, 0.0), t)):
        take = min(left, remaining[s])
        remaining[s] -= take
        left -= take
    return [(s, remaining[s]) for s in starts if remaining[s] > 1e-9], left


def merit_order_buy_count(
    candidate_prices: list[float],
    demand: list[tuple[float, float]],
    *,
    slot_kwh: float,
    ceiling_of: Callable[[float], float],
) -> tuple[int, float | None]:
    """How many full charge slots pay for themselves, matching cheapest buy to dearest use.

    ``demand`` holds ``(delivered_price, dc_kwh)`` pieces. The i-th cheapest candidate
    slot serves the next ``slot_kwh`` of demand in descending price order and is accepted
    only while its price is under the buy ceiling of the *cheapest* demand it touches.
    Returns ``(n_slots, ceiling)`` where ``ceiling`` is the ceiling of the marginal (last
    accepted) slot, or ``None`` when nothing pays (B2 / B4: one cheap or preserve-only peak
    no longer lowers the ceiling for energy meant for a dear peak).
    """
    pieces = sorted((d for d in demand if d[1] > 1e-12), key=lambda d: -d[0])
    total = sum(kwh for _, kwh in pieces)
    if total <= 1e-9 or slot_kwh <= 0:
        return 0, None

    def price_at_energy(pos: float) -> float:
        acc = 0.0
        for price, kwh in pieces:
            acc += kwh
            if pos < acc - 1e-12:
                return price
        return pieces[-1][0]

    n, covered, ceiling = 0, 0.0, None
    for price in sorted(candidate_prices):
        if covered >= total - 1e-9:
            break
        end = min(total, covered + slot_kwh)
        marginal = ceiling_of(price_at_energy(end - 1e-9))
        if price > marginal + 1e-12:
            break
        n += 1
        covered = end
        ceiling = marginal
    return n, ceiling


@dataclass(frozen=True)
class _GroupBuys:
    starts: frozenset[datetime]
    n: int
    ceiling: float | None
    split: bool
    windows: tuple[tuple[frozenset[datetime], float], ...]  # (slots, DC they add)
    clusters: tuple[tuple[datetime, ...], ...]
    targets: dict[datetime, float]  # per-slot SoC setpoint (%)
    energy_after_kwh: float  # energy above reserve left after the group's last cluster

    @property
    def first_window(self) -> frozenset[datetime]:
        return self.windows[0][0] if self.windows else frozenset()


def _clusters(starts: set[datetime]) -> list[list[datetime]]:
    out: list[list[datetime]] = []
    for s in sorted(starts):
        if out and s - out[-1][-1] <= _CLUSTER_GAP:
            out[-1].append(s)
        else:
            out.append([s])
    return out


def _headroom_slots(capacity_kwh: float, energy_kwh: float, slot_kwh: float) -> int:
    """Full-power slots that still fit above ``energy_kwh`` (last one may be partial)."""
    room = max(0.0, capacity_kwh - energy_kwh)
    return math.ceil(room / slot_kwh - 1e-9) if slot_kwh > 0 else 0


def _plan_group_buys(
    *,
    candidates: list[PriceSlot],
    peaks: set[datetime],
    profitable: set[datetime],
    need_by: dict[datetime, float],
    price_at: dict[datetime, float],
    avail_kwh: float,
    capacity_kwh: float,
    reserve_kwh: float,
    usable_kwh: float,
    slot_kwh: float,
    ceiling_of: Callable[[float], float],
    price_of: Callable[[PriceSlot], float],
    min_saving_eur: float,
    ac_kwh_per_slot: float,
    value_of: Callable[[float], float],
    resident_cap_eur: float = 0.0,
) -> _GroupBuys:
    """Grid buys for one day's peaks: per-cluster windows, merged when nearly as cheap (V5).

    *Split*: walking the clusters (morning, evening) in time order, each buys in the cheapest
    slots before it (a later cluster only in the valley after the previous one), sized to its
    own profitable deficit after the energy it inherits, and capped at the pack's headroom.
    *Single*: one window before the first cluster for the whole day's profitable deficit,
    also capped at headroom. Single wins unless split covers more or saves ``min_saving_eur``
    (each extra window costs mode switches). Buys never exceed what fits in the pack — slots
    beyond headroom used to spend the daily grid-charge cap without storing anything.
    """
    clusters = _clusters(peaks)
    usable = max(1e-9, usable_kwh)

    def pct(energy: float) -> float:
        return min(100.0, (reserve_kwh + energy) / usable * 100.0)

    def covered_value(demand: list[tuple[float, float]], added: float) -> float:
        """€ avoided by ``added`` DC kWh spent on the dearest pieces of ``demand``."""
        left, total = added, 0.0
        for price, kwh in sorted(demand, key=lambda d: -d[0]):
            take = min(left, kwh)
            total += value_of(price) * take
            left -= take
            if left <= 1e-12:
                break
        return total

    def buy(cands: list[PriceSlot], demand: list[tuple[float, float]], headroom: int):
        # Resident cap (#324) removes dearer candidates up front; the merit ceiling stays the
        # automatic one so instrumentation can show both.
        if resident_cap_eur > 0:
            cands = [p for p in cands if price_of(p) <= resident_cap_eur + 1e-12]
        n, ceil_ = merit_order_buy_count(
            [price_of(p) for p in cands], demand, slot_kwh=slot_kwh, ceiling_of=ceiling_of,
        )
        n = min(n, headroom)
        if not n or ceil_ is None:
            return set(), ceil_
        max_buy = economics.apply_max_buy_cap(ceil_, resident_cap_eur)
        return late_pack_charge_starts(cands, n, price_of=price_of, max_buy=max_buy), ceil_

    # --- split: chronological, per cluster -------------------------------------------
    energy = max(0.0, avail_kwh)
    chosen: set[datetime] = set()
    windows: list[tuple[frozenset[datetime], float]] = []
    targets: dict[datetime, float] = {}
    min_ceiling: float | None = None
    prev_end: datetime | None = None
    split_value = 0.0
    for cluster in clusters:
        uncovered, _ = _cover_with_stored(cluster, need_by, price_at, energy)
        demand = [(price_at[d], k) for d, k in uncovered if d in profitable]
        cands = [
            p for p in candidates
            if p.start < cluster[0] and (prev_end is None or p.start > prev_end)
        ]
        prev_end = cluster[-1]
        starts, ceil_c = buy(cands, demand, _headroom_slots(capacity_kwh, energy, slot_kwh))
        added = min(
            sum(k for _, k in demand), len(starts) * slot_kwh, max(0.0, capacity_kwh - energy),
        )
        for st in starts:
            targets[st] = pct(energy + added)
        split_value += covered_value(demand, added)
        chosen |= starts
        windows.append((frozenset(starts), added))
        if starts and ceil_c is not None:
            min_ceiling = ceil_c if min_ceiling is None else min(min_ceiling, ceil_c)
        energy = max(0.0, energy + added - sum(need_by.get(d, 0.0) for d in cluster))
    split_energy_after = energy
    split_used = sum(1 for w, _ in windows if w)
    split_cost = sum(price_at[s] for s in chosen) * ac_kwh_per_slot

    # --- single: one window before the first cluster ---------------------------------
    first_start = clusters[0][0] if clusters else None
    single_cands = [p for p in candidates if first_start is not None and p.start < first_start]
    uncovered_all, _ = _cover_with_stored(sorted(peaks), need_by, price_at, avail_kwh)
    single_demand = [(price_at[d], k) for d, k in uncovered_all if d in profitable]
    single, ceil_single = buy(
        single_cands, single_demand, _headroom_slots(capacity_kwh, avail_kwh, slot_kwh),
    )
    single_added = min(
        sum(k for _, k in single_demand), len(single) * slot_kwh,
        max(0.0, capacity_kwh - avail_kwh),
    )
    single_cost = sum(price_at[s] for s in single) * ac_kwh_per_slot
    single_net = covered_value(single_demand, single_added) - single_cost
    split_net = split_value - split_cost
    # Net € (avoided import after losses/wear minus purchase), not cost alone: a split that
    # is cheaper only because it buys less must not win.
    use_single = split_used <= 1 or single_net + min_saving_eur + 1e-9 >= split_net
    shape = tuple(tuple(c) for c in clusters)
    if use_single:
        if split_used == 1 and not single:
            # Only a later cluster has a buy (e.g. midday top-up for the evening).
            return _GroupBuys(
                starts=frozenset(chosen), n=len(chosen), ceiling=min_ceiling, split=False,
                windows=tuple(w for w in windows if w[0]), clusters=shape,
                targets=targets, energy_after_kwh=split_energy_after,
            )
        energy = max(0.0, avail_kwh) + single_added
        for cluster in clusters:
            energy = max(0.0, energy - sum(need_by.get(d, 0.0) for d in cluster))
        target = pct(max(0.0, avail_kwh) + single_added)
        return _GroupBuys(
            starts=frozenset(single), n=len(single), ceiling=ceil_single, split=False,
            windows=((frozenset(single), single_added),), clusters=shape,
            targets={st: target for st in single}, energy_after_kwh=energy,
        )
    return _GroupBuys(
        starts=frozenset(chosen), n=len(chosen), ceiling=min_ceiling, split=True,
        windows=tuple(w for w in windows if w[0]), clusters=shape,
        targets=targets, energy_after_kwh=split_energy_after,
    )


def _plan_winter(
    prices: list[PriceSlot],
    now: datetime,
    cfg: PlannerConfig,
    *,
    soc_pct: float,
    load_w_by: dict[datetime, float] | None,
    usable_kwh: float,
    reserve_soc_pct: float,
    max_charge_w: float,
    expected_ev_kwh: float = 0.0,
    max_discharge_w: float = 4000.0,
) -> Plan:
    """Base winter arbitrage plan (no soak): profitability gate, demand- or fixed-count charge."""
    horizon = slice_price_horizon(
        prices, now, cfg.site_tz, fallback_slots=cfg.horizon_slots,
    )
    if not horizon:
        return Plan(created_at=now, slots=(), strategy="winter")

    by_price_desc = sorted(horizon, key=lambda p: -_effective_import_price(p, cfg))
    # Break-even gate for discharge selection (B5). Pass 1 prices a charge window of
    # ``charge_slots``; with a load profile, pass 2 re-prices it from the slots this plan
    # actually needs (at least 1 h), so a small need is not priced as if it had to buy a
    # full 3 h window. Pass 2 can only lower the gate; whether a buy pays is decided per
    # slot by the merit-order ceiling below, so a lenient gate cannot buy dear energy.
    charge_price = _charge_price(horizon, cfg, cfg.charge_slots)
    breakeven = _breakeven(charge_price, cfg)
    discharge_set, _today_cluster, preserve_bought = _select_winter_discharge_starts(
        horizon=horizon,
        by_price_desc=by_price_desc,
        cfg=cfg,
        now=now,
        breakeven=breakeven,
        soc_pct=soc_pct,
        reserve_soc_pct=reserve_soc_pct,
        load_w_by=load_w_by,
    )
    eta = math.sqrt(max(1e-6, min(1.0, cfg.round_trip_efficiency)))
    slot_stored_kwh = stored_kwh_per_slot(max_charge_w, cfg.round_trip_efficiency)
    if load_w_by is not None and discharge_set:
        avail_now_kwh = max(0.0, (soc_pct - reserve_soc_pct) / 100.0 * usable_kwh)
        need_dc = sum(
            _slot_need_dc(load_w_by, d, max_discharge_w=max_discharge_w, eta=eta)
            for d in discharge_set
        )
        n_est = (
            math.ceil(max(0.0, need_dc - avail_now_kwh) / slot_stored_kwh)
            if slot_stored_kwh > 0 else cfg.charge_slots
        )
        k = max(1, min(cfg.charge_slots, max(n_est, _MIN_PRICED_SLOTS)))
        breakeven_2 = _breakeven(_charge_price(horizon, cfg, k), cfg)
        if breakeven_2 < breakeven - 1e-12:
            breakeven = breakeven_2
            discharge_set, _today_cluster, preserve_bought = _select_winter_discharge_starts(
                horizon=horizon,
                by_price_desc=by_price_desc,
                cfg=cfg,
                now=now,
                breakeven=breakeven,
                soc_pct=soc_pct,
                reserve_soc_pct=reserve_soc_pct,
                load_w_by=load_w_by,
            )
    if not discharge_set:
        # No profitable peak and nothing worth holding → no-trade (SPEC §8.3).
        return _all_auto(horizon, now, "no-trade: spread below break-even")

    # Commitment / recovery deadline tracks *all of today's* peaks in the set (morning +
    # evening), not only the dearest cluster band — same-day dual peaks still size together
    # (#326). Next-day fill stays out of target_soc so recover_if_needed cannot afternoon
    # GRID_CHARGE for tomorrow while tonight's deadline is open (Grok #449 / Mini).
    if load_w_by is not None:
        today = now.astimezone(cfg.site_tz).date()
        today_peaks = {
            s for s in discharge_set
            if s.astimezone(cfg.site_tz).date() == today
        }
    else:
        today_peaks = set()
    sizing_peaks = today_peaks if today_peaks else discharge_set
    first_peak = min(sizing_peaks)
    target_soc: float | None = None
    floor = reserve_soc_pct if load_w_by is not None else None
    per_slot_kwh = round(slot_stored_kwh, 3) if load_w_by is not None else None
    slot_target: dict[datetime, float] = {}
    buy_pool = None
    # Exogenous EV (#181 / W-B1): advisory only — surface in slot reasons when known. Clamped ≥ 0;
    # never folded into shortfall / n_charge / target_soc (pack cannot feed the car, SPEC §4.5).
    # Ignored for reasons when there is no load profile (fixed-count path has no EV UI hook here).
    ev_kwh = max(0.0, float(expected_ev_kwh or 0.0)) if load_w_by is not None else 0.0
    ev_reason = format_ev_load_reason(ev_kwh) if ev_kwh > 1e-9 else ""
    if load_w_by is not None:
        # Demand-sized: the energy the expensive window needs from the battery, above what's
        # already stored over reserve. House peak load only — EV import is exogenous and must not
        # inflate the buy target (W-B1). Per-slot need is capped at max discharge power (B6).
        reserve_kwh = reserve_soc_pct / 100.0 * usable_kwh
        avail_now_kwh = max(0.0, soc_pct / 100.0 * usable_kwh - reserve_kwh)
        # All discharge slots must have *some* house load (else price-only export shave).
        total_peak_load_kwh = (
            sum(load_w_by.get(d, 0.0) for d in discharge_set) * _DH / 1000.0
        )
        if total_peak_load_kwh <= 1e-9:
            return _all_auto(horizon, now, "no-trade: no house load in the expensive window")
        price_of = lambda p: _effective_import_price(p, cfg)  # noqa: E731
        ceiling_of = _ceiling_fn(cfg)
        price_at = {p.start: price_of(p) for p in horizon}
        need_by = {
            d: _slot_need_dc(load_w_by, d, max_discharge_w=max_discharge_w, eta=eta)
            for d in discharge_set
        }
        later_peaks = discharge_set - sizing_peaks
        last_today = max(sizing_peaks) if later_peaks else None
        # Only *profitable* slots justify a new buy. Preserve slots (already-bought energy,
        # below break-even) never set the buy ceiling — that used to drag max_buy under the
        # night valley and skip the whole overnight buy (B2). The ceiling follows the
        # marginal kWh (merit order), not the cheapest slot in the set (B4).
        profitable = {d for d in discharge_set if price_at[d] > breakeven}
        capacity_kwh = max(0.0, usable_kwh - reserve_kwh)
        deg_risk = cfg.degradation_eur_per_kwh + cfg.risk_margin_eur_per_kwh

        def value_of(price: float) -> float:
            # € per DC kWh delivered at ``price``: AC out = DC × η, minus wear + risk.
            return (price - deg_risk) * eta
        ac_per_slot = ac_grid_kwh_per_slot(max_charge_w)

        def group(cands: list[PriceSlot], peaks: set[datetime], avail: float) -> _GroupBuys:
            return _plan_group_buys(
                candidates=cands, peaks=peaks, profitable=profitable, need_by=need_by,
                price_at=price_at, avail_kwh=avail, capacity_kwh=capacity_kwh,
                reserve_kwh=reserve_kwh, usable_kwh=usable_kwh, slot_kwh=slot_stored_kwh,
                ceiling_of=ceiling_of, price_of=price_of,
                min_saving_eur=cfg.split_window_min_saving_eur, ac_kwh_per_slot=ac_per_slot,
                value_of=value_of, resident_cap_eur=cfg.max_buy_eur_per_kwh,
            )

        today_choice = group(
            [p for p in horizon if p.start < max(sizing_peaks)], sizing_peaks, avail_now_kwh,
        )
        charge_set = set(today_choice.starts)
        # Each charge window carries its own setpoint (V5): with a split night + midday buy
        # the night window must not chase the evening's energy as well.
        slot_target = dict(today_choice.targets)
        later_choice: _GroupBuys | None = None
        if later_peaks:
            # Valley / overnight for later peaks: only after today's last peak so afternoon
            # catch-up cannot buy for tomorrow while tonight's deadline is still open (B-30).
            # Tomorrow gets the same per-cluster treatment as today (V5), and its own
            # setpoints: with today's plan-level target (= SoC now when today's need was met)
            # those slots stopped at once and the overnight buy for tomorrow never happened.
            later_choice = group(
                [p for p in horizon if last_today < p.start < max(later_peaks)],
                later_peaks, today_choice.energy_after_kwh,
            )
            charge_set |= set(later_choice.starts)
            slot_target.update(later_choice.targets)
        # Buy-pool instrumentation (#315): the ceiling that drives *today's* commitment when
        # today buys, else the later-day ceiling, else what the dearest deficit could pay.
        unc_today, left = _cover_with_stored(
            sorted(sizing_peaks), need_by, price_at, avail_now_kwh,
        )
        unc_later, _ = _cover_with_stored(sorted(later_peaks), need_by, price_at, left)
        demand_today = [(price_at[d], k) for d, k in unc_today if d in profitable]
        demand_later = [(price_at[d], k) for d, k in unc_later if d in profitable]
        later_ceiling = later_choice.ceiling if later_choice is not None else None
        if today_choice.ceiling is not None and today_choice.starts:
            auto_max_buy = today_choice.ceiling
        elif later_ceiling is not None and later_choice is not None and later_choice.starts:
            auto_max_buy = later_ceiling
        else:
            auto_max_buy = _demand_ceiling(demand_today or demand_later, cfg)
        max_buy = economics.apply_max_buy_cap(auto_max_buy, cfg.max_buy_eur_per_kwh)
        pre_peak = [p for p in horizon if p.start < max(discharge_set)]
        pool = [p for p in pre_peak if price_of(p) <= max_buy]
        shortfall_dc = sum(k for _, k in demand_today) + sum(k for _, k in demand_later)
        # Instrumentation reports the *need* in slots (as before), not how many pay.
        n_need = math.ceil(shortfall_dc / slot_stored_kwh) if shortfall_dc > 1e-9 else 0
        buy_pool = build_buy_pool_info(
            pre_peak=pre_peak,
            pool=pool,
            n_charge=n_need,
            shortfall_kwh=shortfall_dc,
            max_buy_eur_per_kwh=max_buy,
            auto_max_buy_eur_per_kwh=auto_max_buy,
            resident_cap_eur_per_kwh=cfg.max_buy_eur_per_kwh,
            price_of=price_of,
        )
        today_need_dc = sum(k for _, k in demand_today)
        today_added = sum(a for _, a in today_choice.windows)
        if today_added + 1e-9 < min(today_need_dc, capacity_kwh - avail_now_kwh):
            _log.warning("winter planner under-charge: today's profitable need %.2f kWh, only "
                         "%.2f kWh fits the cheap pre-peak slots under the buy ceiling "
                         "(honest partial, not the full shortfall)", today_need_dc, today_added)
        # Honest partial (#162): commit only to the DC the chosen cheap slots can store.
        # Plan-level target / deadline describe the *first* today window and the peak it feeds.
        if today_choice.starts:
            first_buy = min(today_choice.starts)
            target_soc = today_choice.targets[first_buy]
            first_peak = min((d for d in sizing_peaks if d > first_buy), default=first_peak)
        else:
            target_soc = min(100.0, (reserve_kwh + avail_now_kwh) / usable_kwh * 100.0)
    else:
        charge_set = {p.start for p in sorted(horizon, key=lambda p: _effective_import_price(
            p, cfg))[: cfg.charge_slots]}
    out: list[PlanSlot] = []
    for p in horizon:
        has_later_discharge = any(d > p.start for d in discharge_set)
        if p.start in charge_set and has_later_discharge:
            # Deadline = the peak this charge actually feeds (the next discharge after it) — the
            # first peak may already be in the past when replanning mid-peak.
            next_peak = min(d for d in discharge_set if d > p.start)
            charge_reason = f"charge: cheap window €{p.eur_per_kwh:.2f}/kWh"
            if ev_reason:
                charge_reason = f"{charge_reason}; {ev_reason}"
            out.append(PlanSlot(
                p.start, BatteryIntent.GRID_CHARGE_TO_TARGET,
                charge_reason, target_soc=slot_target.get(p.start, target_soc),
                target_kwh=per_slot_kwh,
                power_w=(max_charge_w if load_w_by is not None else None),
                floor_soc=floor, deadline=next_peak,
            ))
            continue
        if p.start in charge_set:
            # Cheap, but no profitable peak remains to discharge into -> don't cycle for nothing.
            intent = BatteryIntent.ALLOW_SELF_CONSUMPTION
            reason = f"self-consumption: cheap but no peak ahead (€{p.eur_per_kwh:.2f}/kWh)"
        elif p.start in discharge_set:
            intent = BatteryIntent.DISCHARGE_FOR_LOAD
            # Homeowner-facing: DISCHARGE_FOR_LOAD is vendor self-consumption, not a dump.
            # Preserve wording only for slots that do not themselves clear a *new* buy
            # (tonight may be preserve-only while tomorrow still beats breakeven).
            slot_price = _effective_import_price(p, cfg)
            if preserve_bought and slot_price <= breakeven + 1e-9 and not charge_set:
                reason = (
                    f"self-consumption: use stored energy at €{p.eur_per_kwh:.2f}/kWh "
                    f"(new buy uneconomic; break-even €{breakeven:.2f})"
                )
            elif preserve_bought and slot_price <= breakeven + 1e-9:
                reason = (
                    f"self-consumption: use stored energy at €{p.eur_per_kwh:.2f}/kWh"
                )
            else:
                reason = (
                    f"self-consumption: €{p.eur_per_kwh:.2f}/kWh > break-even €{breakeven:.2f}"
                )
            if ev_reason:
                reason = f"{reason}; {ev_reason}"
        elif has_later_discharge:
            # HOLD whenever a profitable peak remains — independent of charge_set (#435 spirit /
            # W-A1). After an overnight fill, shortfall→0 → empty charge_set; without this
            # bridge daytime ALLOW would drain bought SoC before the evening cluster.
            intent = BatteryIntent.HOLD_RESERVE
            reason = f"hold cheap energy for the coming peak (now €{p.eur_per_kwh:.2f}/kWh)"
            if ev_reason:
                reason = f"{reason}; {ev_reason}"
        else:
            intent = BatteryIntent.ALLOW_SELF_CONSUMPTION
            reason = f"self-consumption (€{p.eur_per_kwh:.2f}/kWh)"
        out.append(PlanSlot(p.start, intent, reason, floor_soc=floor))
    plan = Plan(created_at=now, slots=tuple(out), strategy="winter", target_soc=target_soc,
                deadline=first_peak, buy_pool=buy_pool)
    # #326: keep the evening cluster's deficit above the floor. Charge sizing above is
    # unchanged — this pass only rewrites morning discharge to a hold.
    return apply_evening_reserve(
        plan, start_soc_pct=soc_pct, load_w_by=load_w_by, usable_kwh=usable_kwh,
        reserve_soc_pct=reserve_soc_pct, max_charge_w=max_charge_w,
        max_discharge_w=max_discharge_w, round_trip_efficiency=cfg.round_trip_efficiency,
        site_tz=cfg.site_tz,
    )


def _soak_negative(
    plan: Plan, prices: list[PriceSlot], cfg: PlannerConfig, *, max_charge_w: float
) -> Plan:
    """Negative-price soak (`negative_price_soak`, opt-in, default OFF). When a slot's price is
    below €0 you are *paid* to consume, so rewrite it to a full grid-charge — up to battery
    headroom, even outside a normal cheap window and even on a no-trade day. A sub-zero slot can
    therefore never be a discharge slot (it's rewritten here regardless of what it was). Every
    other slot is left untouched, so with the flag off (this is never called) the plan is
    byte-identical to before."""
    price_by = {p.start: p.eur_per_kwh for p in prices}
    per_slot_kwh = round(stored_kwh_per_slot(max_charge_w, cfg.round_trip_efficiency), 3)
    out = tuple(
        PlanSlot(
            s.start, BatteryIntent.GRID_CHARGE_TO_TARGET,
            f"charge: price €{price_by[s.start]:.2f}/kWh below €0 — you are paid to charge",
            target_soc=100.0, target_kwh=per_slot_kwh, power_w=max_charge_w,
            floor_soc=s.floor_soc, deadline=s.deadline,
        )
        if price_by.get(s.start, 0.0) < 0.0 else s
        for s in plan.slots
    )
    return Plan(created_at=plan.created_at, slots=out, strategy=plan.strategy,
                target_soc=plan.target_soc, deadline=plan.deadline, buy_pool=plan.buy_pool)
