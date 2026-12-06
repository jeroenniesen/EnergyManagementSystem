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
    profitable = {
        p.start for p in by_price_desc[: cfg.discharge_slots]
        if _effective_import_price(p, cfg) > breakeven
    }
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
        # Today first so tomorrow cannot IDLE / skip tonight's peak (EMS-47).
        merged = set(today_cluster)
        for p in by_price_desc:
            if len(merged) >= cfg.discharge_slots:
                break
            if _effective_import_price(p, cfg) > breakeven:
                merged.add(p.start)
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

    by_price = sorted(horizon, key=lambda p: _effective_import_price(p, cfg))
    charge_candidates = by_price[: cfg.charge_slots]
    charge_price = max((_effective_import_price(p, cfg) for p in charge_candidates), default=0.0)
    # A discharge slot only pays if it beats the cost of the energy we'd store to serve it.
    breakeven = economics.breakeven(
        charge_price,
        round_trip_efficiency=cfg.round_trip_efficiency,
        degradation_eur_per_kwh=cfg.degradation_eur_per_kwh,
        risk_margin_eur_per_kwh=cfg.risk_margin_eur_per_kwh,
    )

    by_price_desc = sorted(horizon, key=lambda p: -_effective_import_price(p, cfg))
    # Prefer today's remaining peak so a dearer tomorrow cannot consume the whole
    # discharge_slots budget and HOLD through tonight (EMS-47 / Mini 2026-12-06).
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
    eta = math.sqrt(max(1e-6, min(1.0, cfg.round_trip_efficiency)))
    target_soc: float | None = None
    floor = reserve_soc_pct if load_w_by is not None else None
    slot_stored_kwh = stored_kwh_per_slot(max_charge_w, cfg.round_trip_efficiency)
    per_slot_kwh = round(slot_stored_kwh, 3) if load_w_by is not None else None
    buy_pool = None
    # Exogenous EV (#181 / W-B1): advisory only — surface in slot reasons when known. Clamped ≥ 0;
    # never folded into shortfall / n_charge / target_soc (pack cannot feed the car, SPEC §4.5).
    # Ignored for reasons when there is no load profile (fixed-count path has no EV UI hook here).
    ev_kwh = max(0.0, float(expected_ev_kwh or 0.0)) if load_w_by is not None else 0.0
    ev_reason = format_ev_load_reason(ev_kwh) if ev_kwh > 1e-9 else ""
    if load_w_by is not None:
        # Demand-sized: the energy the expensive window needs from the battery, above what's already
        # stored over reserve. Size the cheap-window charge (pre-peak) to exactly that shortfall.
        # House peak load only — EV import is exogenous and must not inflate the buy target (W-B1).
        reserve_kwh = reserve_soc_pct / 100.0 * usable_kwh
        avail_now_kwh = max(0.0, soc_pct / 100.0 * usable_kwh - reserve_kwh)
        # All discharge slots must have *some* house load (else price-only export shave).
        total_peak_load_kwh = (
            sum(load_w_by.get(d, 0.0) for d in discharge_set) * _DH / 1000.0
        )
        if total_peak_load_kwh <= 1e-9:
            return _all_auto(horizon, now, "no-trade: no house load in the expensive window")
        # Commit target_soc to *today's* peak need only when today_cluster is seated — tomorrow's
        # load must not inflate the buy target while deadline is still tonight (Mini afternoon
        # GRID_CHARGE via recover_if_needed). Later peaks still get valley buys packed *after*
        # today's last peak (B-30).
        today_load_kwh = (
            sum(load_w_by.get(d, 0.0) for d in sizing_peaks) * _DH / 1000.0
        )
        later_peaks = discharge_set - sizing_peaks
        later_load_kwh = (
            sum(load_w_by.get(d, 0.0) for d in later_peaks) * _DH / 1000.0
        )
        today_shortfall_dc = max(0.0, today_load_kwh / eta - avail_now_kwh)
        remain_after_today = max(
            0.0, avail_now_kwh + today_shortfall_dc - today_load_kwh / eta,
        )
        later_shortfall_dc = max(0.0, later_load_kwh / eta - remain_after_today)
        slot_kwh = slot_stored_kwh
        n_today = (
            math.ceil(today_shortfall_dc / slot_kwh)
            if slot_kwh > 0 and today_shortfall_dc > 1e-9 else 0
        )
        n_later = (
            math.ceil(later_shortfall_dc / slot_kwh)
            if slot_kwh > 0 and later_shortfall_dc > 1e-9 else 0
        )
        shortfall_dc = today_shortfall_dc + later_shortfall_dc
        n_charge = n_today + n_later
        # Pool / max_buy: every slot before the LAST peak (today and later) — B-30 valley
        # between peaks must stay shoppable. late-pack then splits today vs post-today windows.
        last_need = max(discharge_set)
        last_today = max(sizing_peaks) if sizing_peaks else None
        peak_price = min(
            _effective_import_price(p, cfg) for p in horizon if p.start in discharge_set
        )
        max_buy = economics.max_buy_for_planner_config(peak_price, cfg)
        auto_max_buy = max_buy
        max_buy = economics.apply_max_buy_cap(max_buy, cfg.max_buy_eur_per_kwh)
        pre_peak = [p for p in horizon if p.start < last_need]
        pool = [p for p in pre_peak if _effective_import_price(p, cfg) <= max_buy]
        if last_today is not None and later_peaks:
            pre_today = [p for p in pre_peak if p.start < last_today]
            # Valley / overnight for later peaks: only after today's last peak so afternoon
            # catch-up cannot buy for tomorrow while tonight's deadline is still open.
            pre_later = [p for p in pre_peak if p.start > last_today]
            charge_set = late_pack_charge_starts(
                pre_today, n_today,
                price_of=lambda p: _effective_import_price(p, cfg),
                max_buy=max_buy,
            ) | late_pack_charge_starts(
                pre_later, n_later,
                price_of=lambda p: _effective_import_price(p, cfg),
                max_buy=max_buy,
            )
        else:
            charge_set = late_pack_charge_starts(
                pre_peak, n_charge,
                price_of=lambda p: _effective_import_price(p, cfg),
                max_buy=max_buy,
            )
        buy_pool = build_buy_pool_info(
            pre_peak=pre_peak,
            pool=pool,
            n_charge=n_charge,
            shortfall_kwh=shortfall_dc,
            max_buy_eur_per_kwh=max_buy,
            auto_max_buy_eur_per_kwh=auto_max_buy,
            resident_cap_eur_per_kwh=cfg.max_buy_eur_per_kwh,
            price_of=lambda p: _effective_import_price(p, cfg),
        )
        # Honest partial (#162): commit only to the DC the chosen cheap slots can actually store.
        # Plan-level target_soc follows *today's* reachable buy only — later valley slots may
        # still appear in charge_set (B-30) without raising the recovery commitment (Grok #449).
        today_charge = (
            {s for s in charge_set if last_today is None or s < last_today}
            if last_today is not None else charge_set
        )
        stored_dc = min(today_shortfall_dc, len(today_charge) * slot_kwh)
        if len(pool) < n_charge:  # not enough cheap room before the last peak → under-charge
            _log.warning("winter planner under-charge: need %d cheap pre-peak slots, only %d "
                         "available (shortfall %.2f kWh) — targeting reachable %.2f kWh "
                         "(honest partial, not the full shortfall)",
                         n_charge, len(pool), shortfall_dc, stored_dc)
        target_soc = min(100.0, (reserve_kwh + avail_now_kwh + stored_dc) / usable_kwh * 100.0)
    else:
        charge_set = {p.start for p in charge_candidates}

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
                charge_reason, target_soc=target_soc,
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
