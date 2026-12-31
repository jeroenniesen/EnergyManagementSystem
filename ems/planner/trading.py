"""Trading-mode planner — path T vs path Z (SPEC §8.3a / E-11 / B-104).

When `TradingConfig.enabled` is on, compare a buy-to-sell / forced-export plan (path **T**)
against the seasonal house-first plan (path **Z**). Emit T only when projected extra €
(T − Z) ≥ `min_extra_eur` (default €0.50). Year-round; mode-switching only; no watt-tracking.

Path Z values **self-consumption / house-serve** for the already-stored kWh that T would export
(avoided import at peak), so summer AUTO is not treated as €0 under `spot_minus_tax`. Incremental
buy-to-sell kWh has no Z opportunity cost (Z would not buy to sell).

Dry-run / arming floors live outside this module — the planner only emits a `Plan`. Live forced
`DISCHARGE` still needs `control.allow_export_discharge` + the existing Watch-only floors (B-108).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

from ems.domain import BatteryIntent
from ems.feed_in import FeedIn
from ems.planner import economics
from ems.planner.budgets import cycle_budget_reason, equivalent_full_cycles, resolved_cycle_history
from ems.planner.charge_need import stored_kwh_per_slot
from ems.planner.horizon import slice_price_horizon
from ems.planner.schedule import SLOT, Plan, PlanSlot
from ems.saldering import ENERGY_TAX_2027_EUR_PER_KWH as ETAX_2027
from ems.sources.prices import PriceSlot
from ems.tariffs import setting_price_includes_all_fees

_DH = 0.25  # hours per 15-min slot
_EXPORT_MODES = frozenset({"peak_slice", "full_dump"})
_EXPORT_PRICE_MODELS = frozenset(economics.EXPORT_MODELS)
# When no load profile is supplied, assume the house can absorb exported energy at peak
# (conservative Z opportunity — T must still clear the €0.50 bar under spot_minus_tax).
_ASSUMED_HOUSE_LOAD_W = 800.0


@dataclass(frozen=True)
class TradingConfig:
    """Runtime trading overlay (settings `planner.trading_*` + economics). Default OFF."""

    enabled: bool = False
    min_extra_eur: float = 0.50
    max_export_kwh_per_day: float = 0.0  # 0 = uncapped within reserve
    min_export_kwh: float = 0.5
    export_mode: str = "peak_slice"  # peak_slice | full_dump
    max_cycles_per_day: float = 1.5
    charged_today_kwh: float | None = 0.0
    discharged_today_kwh: float | None = 0.0
    daily_min_savings_eur: float = 0.20
    export_price_model: str = "spot_minus_tax"
    energy_tax_eur_per_kwh: float = ETAX_2027
    fixed_feed_in_eur_per_kwh: float = 0.01
    # 2027: supplier refunds energy tax on grid kWh that were only stored and fed back
    # (Rijksoverheid 7 Dec 2026). Off = assume the double tax (conservative).
    battery_tax_refund: bool = False
    round_trip_efficiency: float = 0.90
    degradation_eur_per_kwh: float = 0.05
    risk_margin_eur_per_kwh: float = 0.02
    charge_slots: int = 12
    discharge_slots: int = 24  # peak_slice window size; full_dump ignores this ceiling
    horizon_slots: int = 96
    max_charge_w: float = 4000.0
    max_discharge_w: float = 4000.0
    usable_kwh: float = 10.0
    reserve_soc_pct: float = 10.0
    import_fee_eur_per_kwh: float = 0.0
    price_includes_all_fees: bool = False
    assumed_house_load_w: float = _ASSUMED_HOUSE_LOAD_W
    feed_in: FeedIn | None = None


def trading_config_from_settings(
    s: dict,
    *,
    reserve_soc_pct: float | None = None,
) -> TradingConfig:
    """Build TradingConfig from the runtime settings store (canonical planner.* keys).

    ``reserve_soc_pct`` is the plan floor (#310) — pass the effective floor from the caller
    (:func:`ems.battery_limits.effective_floor_from_settings`); never load the user reserve
    setting from the settings dict inside this module.
    """
    mode = str(s.get("planner.export_mode", "peak_slice") or "peak_slice")
    if mode not in _EXPORT_MODES:
        mode = "peak_slice"
    export_model = str(s.get("prices.export_price_model", "spot_minus_tax") or "spot_minus_tax")
    if export_model not in _EXPORT_PRICE_MODELS:
        export_model = "spot_minus_tax"
    return TradingConfig(
        enabled=bool(s.get("planner.trading_enabled", False)),
        min_extra_eur=float(s.get("planner.trading_min_extra_eur", 0.50)),
        max_export_kwh_per_day=float(s.get("planner.max_export_kwh_per_day", 0.0)),
        min_export_kwh=float(s.get("planner.min_export_kwh", 0.5)),
        export_mode=mode,
        max_cycles_per_day=float(s.get("planner.max_cycles_per_day", 1.5)),
        daily_min_savings_eur=float(s.get("planner.daily_min_savings_eur", 0.20)),
        feed_in=FeedIn.from_settings(s, export_model),
        export_price_model=export_model,
        energy_tax_eur_per_kwh=float(s.get("prices.energy_tax_eur_per_kwh", ETAX_2027)),
        fixed_feed_in_eur_per_kwh=float(s.get("prices.fixed_feed_in_eur_per_kwh", 0.01)),
        battery_tax_refund=bool(s.get("prices.battery_tax_refund", False)),
        round_trip_efficiency=float(s.get("planner.round_trip_efficiency", 0.90)),
        degradation_eur_per_kwh=float(s.get("planner.degradation_eur_per_kwh", 0.05)),
        risk_margin_eur_per_kwh=float(s.get("planner.risk_margin_eur_per_kwh", 0.02)),
        charge_slots=int(s.get("planner.charge_slots", 12)),
        discharge_slots=int(s.get("planner.discharge_slots", 24)),
        max_charge_w=float(s.get("battery.max_charge_w", 4000.0)),
        max_discharge_w=float(s.get("battery.max_discharge_w", 4000.0)),
        usable_kwh=float(s.get("battery.usable_kwh", 10.0)),
        reserve_soc_pct=float(reserve_soc_pct if reserve_soc_pct is not None else 10.0),
        import_fee_eur_per_kwh=(
            float(s.get("grid_fees.import_fee_eur_per_kwh", 0.0))
            if not setting_price_includes_all_fees(s) else 0.0
        ),
        price_includes_all_fees=setting_price_includes_all_fees(s),
    )


def _import_price(p: PriceSlot, cfg: TradingConfig) -> float:
    if cfg.price_includes_all_fees:
        return p.eur_per_kwh
    return p.eur_per_kwh + cfg.import_fee_eur_per_kwh


def _export_credit(spot: float | PriceSlot, cfg: TradingConfig) -> float:
    """Feed-in credit from the raw spot (never import-adjusted)."""
    if isinstance(spot, PriceSlot):
        if cfg.feed_in:
            return cfg.feed_in.credit(spot.eur_per_kwh, spot.start, spot)
        spot = spot.eur_per_kwh
    return economics.export_value(
        spot,
        model=cfg.export_price_model,
        energy_tax_eur_per_kwh=cfg.energy_tax_eur_per_kwh,
        fixed_feed_in_eur_per_kwh=cfg.fixed_feed_in_eur_per_kwh,
    )


def _slot_export_ac_kwh(cfg: TradingConfig) -> float:
    return max(0.0, cfg.max_discharge_w) * _DH / 1000.0


def _slot_charge_dc_kwh(cfg: TradingConfig) -> float:
    return stored_kwh_per_slot(cfg.max_charge_w, cfg.round_trip_efficiency)


def _eta_discharge(cfg: TradingConfig) -> float:
    return math.sqrt(max(1e-6, min(1.0, cfg.round_trip_efficiency)))


def _house_kwh_at(
    start: datetime,
    cfg: TradingConfig,
    load_w_by: dict[datetime, float] | None,
) -> float:
    if load_w_by is not None and start in load_w_by:
        return max(0.0, float(load_w_by[start])) * _DH / 1000.0
    if load_w_by is not None:
        # Profile present but this slot missing — no house demand assumed.
        return 0.0
    return max(0.0, cfg.assumed_house_load_w) * _DH / 1000.0


def score_z_house_opportunity(
    prices: list[PriceSlot],
    cfg: TradingConfig,
    *,
    existing_ac_kwh: float,
    load_w_by: dict[datetime, float] | None,
    exclude_starts: set | None = None,
) -> float:
    """€ value of serving the house with already-stored energy (path Z opportunity cost).

    Ranks slots by import price and serves up to `existing_ac_kwh` into house load. Wear is
    subtracted so T/Z compare on the same delivered-energy basis. Buy-to-sell kWh is NOT included —
    Z would not buy that energy.
    """
    if existing_ac_kwh <= 1e-9:
        return 0.0
    exclude = exclude_starts or set()
    slot_ac = _slot_export_ac_kwh(cfg)
    ranked = sorted(
        (p for p in prices if p.start not in exclude),
        key=lambda p: (-_import_price(p, cfg), p.start),
    )
    remaining = existing_ac_kwh
    total = 0.0
    wear = cfg.degradation_eur_per_kwh
    for p in ranked:
        if remaining <= 1e-9:
            break
        house = _house_kwh_at(p.start, cfg, load_w_by)
        if house <= 1e-9:
            continue
        take = min(remaining, house, slot_ac)
        if take <= 1e-9:
            continue
        # Avoided import minus wear (charge cost is sunk for already-stored energy).
        total += (_import_price(p, cfg) - wear) * take
        remaining -= take
    return total


def score_z_plan(
    z_plan: Plan,
    prices: list[PriceSlot],
    cfg: TradingConfig,
    *,
    existing_ac_kwh: float = 0.0,
    load_w_by: dict[datetime, float] | None = None,
) -> float:
    """Path Z €: max of seasonal load-arb intents and house-serve on stored kWh."""
    price_by = {p.start: _import_price(p, cfg) for p in prices}
    charge = [s for s in z_plan.slots if s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET]
    discharge = [s for s in z_plan.slots if s.intent is BatteryIntent.DISCHARGE_FOR_LOAD]
    arb = 0.0
    if discharge:
        if charge:
            charge_price = max(price_by.get(s.start, 0.0) for s in charge)
        else:
            charge_price = min(price_by.values(), default=0.0)
        be = economics.breakeven(
            charge_price,
            round_trip_efficiency=cfg.round_trip_efficiency,
            degradation_eur_per_kwh=cfg.degradation_eur_per_kwh,
            risk_margin_eur_per_kwh=cfg.risk_margin_eur_per_kwh,
        )
        slot_ac = _slot_export_ac_kwh(cfg)
        for s in discharge:
            kwh = float(s.target_kwh) if s.target_kwh is not None else slot_ac
            benefit = price_by.get(s.start, 0.0) - be
            if benefit > 0:
                arb += benefit * kwh
    house = score_z_house_opportunity(
        prices, cfg, existing_ac_kwh=existing_ac_kwh, load_w_by=load_w_by,
    )
    return max(arb, house)


def score_t_plan(
    charge_starts: set,
    export_starts: set,
    spot_by: dict,
    import_by: dict,
    cfg: TradingConfig,
    *,
    export_ac_kwh: float,
    charge_dc_kwh: float,
) -> float:
    """Projected net € for path T (buy-to-sell + export) after wear.

    Export credits use raw spot; charge cost uses import-adjusted prices.
    """
    if not export_starts or export_ac_kwh <= 1e-9:
        return 0.0
    if charge_starts:
        avg_charge = sum(import_by[t] for t in charge_starts) / len(charge_starts)
    else:
        avg_charge = min(import_by.values(), default=0.0)
    be = economics.breakeven(
        avg_charge,
        round_trip_efficiency=cfg.round_trip_efficiency,
        degradation_eur_per_kwh=cfg.degradation_eur_per_kwh,
        risk_margin_eur_per_kwh=cfg.risk_margin_eur_per_kwh,
    )
    per_slot = export_ac_kwh / len(export_starts)
    revenue = sum(_export_credit(spot_by[t], cfg) * per_slot for t in export_starts)
    # Bought portion priced at breakeven; already-stored portion only pays wear (sunk charge).
    eta = _eta_discharge(cfg)
    bought_ac = min(export_ac_kwh, charge_dc_kwh * eta)
    from_store_ac = max(0.0, export_ac_kwh - bought_ac)
    cost = be * bought_ac + cfg.degradation_eur_per_kwh * from_store_ac
    # Without saldering, a bought kWh that is exported paid energy tax on the way in and earns
    # spot-minus-tax on the way out (double tax). A supplier using the 2027 refund method gives
    # that tax back for the bought share only; solar/stored energy is unaffected.
    if cfg.battery_tax_refund and cfg.export_price_model != "net_metering":
        revenue += cfg.energy_tax_eur_per_kwh * bought_ac
    return revenue - cost


def _price_horizon(prices: list[PriceSlot], now: datetime, cfg: TradingConfig) -> list[PriceSlot]:
    """Same next-day horizon as the seasonal planners (#329). Price tz is the site tz."""
    tz = next((p.start.tzinfo for p in prices if p.start.tzinfo is not None), None)
    if tz is None:
        return [p for p in prices if p.start + SLOT > now][: cfg.horizon_slots]
    return slice_price_horizon(prices, now, tz, fallback_slots=cfg.horizon_slots)


def _build_path_t(
    prices: list[PriceSlot],
    now,
    cfg: TradingConfig,
    *,
    soc_pct: float,
) -> tuple[Plan | None, float, float, str]:
    """Build a candidate trading plan.

    Returns (plan|None, projected_T_eur, existing_ac_exported, skip_reason).
    `existing_ac_exported` is the portion of export from already-stored energy (Z opportunity).
    """
    horizon = _price_horizon(prices, now, cfg)
    if not horizon:
        return None, 0.0, 0.0, "Geen handel: geen prijsvensters over."

    if cfg.feed_in and any(
        cfg.feed_in.quote(p.eur_per_kwh, p.start, p.market_eur_per_kwh)[1] == "estimate"
        for p in horizon
    ):
        return None, 0.0, 0.0, "Geen handel: beursprijs ontbreekt."
    spot_by = {p.start: p for p in horizon}
    import_by = {p.start: _import_price(p, cfg) for p in horizon}
    eta = _eta_discharge(cfg)
    reserve_kwh = cfg.reserve_soc_pct / 100.0 * cfg.usable_kwh
    avail_now = max(0.0, soc_pct / 100.0 * cfg.usable_kwh - reserve_kwh)
    headroom = max(0.0, cfg.usable_kwh - reserve_kwh - avail_now)

    slot_export_ac = _slot_export_ac_kwh(cfg)
    slot_charge_dc = _slot_charge_dc_kwh(cfg)
    if slot_export_ac <= 1e-9 or cfg.max_discharge_w <= 0:
        return None, 0.0, 0.0, "Geen handel: geen ontlaadvermogen (probe)."

    by_cheap = sorted(horizon, key=lambda p: (import_by[p.start], p.start))
    charge_pool = by_cheap[: cfg.charge_slots]
    charge_price = max((import_by[p.start] for p in charge_pool), default=0.0)
    be = economics.breakeven(
        charge_price,
        round_trip_efficiency=cfg.round_trip_efficiency,
        degradation_eur_per_kwh=cfg.degradation_eur_per_kwh,
        risk_margin_eur_per_kwh=cfg.risk_margin_eur_per_kwh,
    )

    # Supplier refund (2027): a bought kWh that is exported gets its energy tax back, so a slot
    # can pay off for buy-to-sell even when the double-taxed credit sits under break-even.
    # score_t_plan still credits the refund on the bought share only.
    refund = (
        cfg.energy_tax_eur_per_kwh
        if cfg.battery_tax_refund and cfg.export_price_model != "net_metering" else 0.0
    )

    def export_net(p: PriceSlot) -> float:
        return _export_credit(p, cfg) + refund - be

    by_export = sorted(horizon, key=lambda p: (-export_net(p), p.start))
    profitable = [
        p for p in by_export
        if export_net(p) > 1e-9 and _export_credit(p, cfg) + refund > 0
    ]
    if not profitable:
        return None, 0.0, 0.0, (
            f"Geen handel: feed-in na model ({cfg.export_price_model}) ≤ break-even "
            f"€{be:.2f}/kWh."
        )

    if cfg.export_mode == "full_dump":
        export_candidates = profitable
    else:
        export_candidates = profitable[: cfg.discharge_slots]

    hist_c, hist_d = resolved_cycle_history(
        cfg.charged_today_kwh, cfg.discharged_today_kwh, cfg.max_cycles_per_day,
    )
    used_efc = equivalent_full_cycles(hist_c, hist_d, cfg.usable_kwh)
    if (hist_c > 0.0 or hist_d > 0.0) and used_efc >= cfg.max_cycles_per_day - 1e-9:
        return None, 0.0, 0.0, f"Geen handel: {cycle_budget_reason(cfg.max_cycles_per_day)}"
    remaining_cycles = max(0.0, cfg.max_cycles_per_day - used_efc)
    cycle_kwh_budget = remaining_cycles * 2.0 * cfg.usable_kwh
    max_export_from_cycles = cycle_kwh_budget / 2.0
    day_cap = (
        cfg.max_export_kwh_per_day
        if cfg.max_export_kwh_per_day and cfg.max_export_kwh_per_day > 0
        else float("inf")
    )

    export_starts: list = []
    export_ac = 0.0
    for p in export_candidates:
        if export_ac + slot_export_ac > day_cap + 1e-9:
            break
        if export_ac + slot_export_ac > max_export_from_cycles + 1e-9:
            break
        needed_dc = (export_ac + slot_export_ac) / eta
        if needed_dc > avail_now + headroom + 1e-9:
            break
        export_starts.append(p.start)
        export_ac += slot_export_ac

    if export_ac < cfg.min_export_kwh - 1e-9:
        return None, 0.0, 0.0, (
            f"Geen handel: exportbare surplus {export_ac:.1f} kWh < drempel "
            f"{cfg.min_export_kwh:.1f} kWh."
        )

    needed_dc = export_ac / eta
    buy_dc = max(0.0, min(needed_dc - avail_now, headroom))
    n_charge = math.ceil(buy_dc / slot_charge_dc) if slot_charge_dc > 1e-9 and buy_dc > 1e-9 else 0
    first_export = min(export_starts)
    charge_pool_pre = [p for p in charge_pool if p.start < first_export]
    charge_starts = {p.start for p in charge_pool_pre[:n_charge]}
    stored_dc = min(buy_dc, len(charge_starts) * slot_charge_dc) if charge_starts else 0.0
    total_dc = avail_now + stored_dc
    deliverable_ac = total_dc * eta
    if deliverable_ac < cfg.min_export_kwh - 1e-9:
        return None, 0.0, 0.0, (
            f"Geen handel: onvoldoende energie boven reserve "
            f"(~{deliverable_ac:.1f} kWh leverbaar)."
        )
    while export_starts and len(export_starts) * slot_export_ac > deliverable_ac + 1e-9:
        export_starts.pop()
    if not export_starts:
        return None, 0.0, 0.0, "Geen handel: geen exportslots na energiebudget."
    export_ac = len(export_starts) * slot_export_ac
    export_set = set(export_starts)

    # Trim to cycle budget instead of abandoning (Grok nit).
    while export_starts and cfg.usable_kwh > 0:
        efc = equivalent_full_cycles(
            hist_c + stored_dc, hist_d + export_ac / eta, cfg.usable_kwh,
        )
        if efc <= cfg.max_cycles_per_day + 1e-9:
            break
        export_starts.pop()
        export_ac = len(export_starts) * slot_export_ac
        export_set = set(export_starts)
    if not export_starts or export_ac < cfg.min_export_kwh - 1e-9:
        return None, 0.0, 0.0, (
            f"Geen handel: cycle-budget op (>{cfg.max_cycles_per_day:.1f} EFC) "
            f"na trim onder min export."
        )

    # Re-size buy after trim.
    needed_dc = export_ac / eta
    buy_dc = max(0.0, min(needed_dc - avail_now, headroom))
    n_charge = math.ceil(buy_dc / slot_charge_dc) if slot_charge_dc > 1e-9 and buy_dc > 1e-9 else 0
    charge_starts = {p.start for p in charge_pool_pre[:n_charge]}
    stored_dc = min(buy_dc, len(charge_starts) * slot_charge_dc) if charge_starts else 0.0

    t_eur = score_t_plan(
        charge_starts, export_set, spot_by, import_by, cfg,
        export_ac_kwh=export_ac, charge_dc_kwh=stored_dc,
    )
    existing_ac = min(export_ac, avail_now * eta)

    if t_eur < cfg.daily_min_savings_eur - 1e-9:
        return None, t_eur, existing_ac, (
            f"Geen handel: geprojecteerde besparing €{t_eur:.2f} < "
            f"daily_min €{cfg.daily_min_savings_eur:.2f} — seizoensplan behouden."
        )

    target_soc = min(
        100.0,
        (reserve_kwh + avail_now + stored_dc) / cfg.usable_kwh * 100.0,
    ) if cfg.usable_kwh > 0 else None
    floor = cfg.reserve_soc_pct
    per_charge = round(slot_charge_dc, 3)
    per_export = round(slot_export_ac, 3)

    out: list[PlanSlot] = []
    for p in horizon:
        if p.start in charge_starts:
            out.append(PlanSlot(
                p.start, BatteryIntent.GRID_CHARGE_TO_TARGET,
                f"handelen: laden goedkoop €{p.eur_per_kwh:.2f}/kWh (buy-to-sell)",
                target_soc=target_soc, target_kwh=per_charge,
                power_w=cfg.max_charge_w, floor_soc=floor, deadline=first_export,
            ))
        elif p.start in export_set:
            credit = _export_credit(p, cfg)
            out.append(PlanSlot(
                p.start, BatteryIntent.EXPORT_FOR_PROFIT,
                f"handelen: exporteren feed-in €{credit:.2f}/kWh > break-even €{be:.2f} "
                f"(model: {cfg.export_price_model})",
                target_kwh=per_export, power_w=cfg.max_discharge_w,
                floor_soc=floor, deadline=None,
            ))
        elif any(c < p.start for c in charge_starts) and any(e > p.start for e in export_set):
            out.append(PlanSlot(
                p.start, BatteryIntent.HOLD_RESERVE,
                f"handelen: vasthouden voor exportpiek (nu €{p.eur_per_kwh:.2f}/kWh)",
                floor_soc=floor,
            ))
        else:
            out.append(PlanSlot(
                p.start, BatteryIntent.ALLOW_SELF_CONSUMPTION,
                f"zelfconsumptie (€{p.eur_per_kwh:.2f}/kWh)",
                floor_soc=floor,
            ))

    plan = Plan(
        created_at=now, slots=tuple(out), strategy="trading",
        target_soc=target_soc, deadline=first_export,
    )
    return plan, t_eur, existing_ac, ""


def _shared_savings_block(
    plan: Plan,
    prices: list[PriceSlot],
    load_w_by: dict[datetime, float] | None,
    cfg: TradingConfig,
) -> str | None:
    """Skip trading (keep seasonal Z) when the shared helper is known and under daily_min.

    Path T's own `t_eur` gate still runs inside `_build_path_t`. This extra check
    only fires when that gate already passed and `estimate_plan_savings` returns
    a lower known figure — never when the estimate is unknown (None). Threshold
    0 turns the floor off. A known lower figure only blocks path T; it must not
    wipe the seasonal plan to whole-day AUTO.
    """
    if cfg.daily_min_savings_eur <= 1e-12:
        return None
    shared = economics.estimate_plan_savings(
        plan, prices, load_w_by,
        cfg.round_trip_efficiency, cfg.degradation_eur_per_kwh,
        cfg.risk_margin_eur_per_kwh, cfg.import_fee_eur_per_kwh,
        max_discharge_w=cfg.max_discharge_w,
    )
    if shared is None or shared + 1e-9 >= cfg.daily_min_savings_eur:
        return None
    return (
        f"Geen handel: geprojecteerde besparing €{shared:.2f} < "
        f"daily_min €{cfg.daily_min_savings_eur:.2f} — seizoensplan behouden."
    )


def maybe_apply_trading(
    z_plan: Plan,
    prices: list[PriceSlot],
    now,
    cfg: TradingConfig | None,
    *,
    soc_pct: float,
    load_w_by: dict[datetime, float] | None = None,
) -> Plan:
    """Overlay trading when enabled and path T beats path Z by ≥ min_extra_eur.

    On `daily_min` failure (decision 9) → skip trading and keep seasonal Z unchanged
    (do not wipe HOLD/DISCHARGE to whole-day AUTO). On T-vs-Z loss / unbuildable T →
    keep seasonal Z unchanged.
    """
    if cfg is None or not cfg.enabled:
        return z_plan
    t_plan, t_eur, existing_ac, _skip = _build_path_t(prices, now, cfg, soc_pct=soc_pct)
    if t_plan is None:
        return z_plan
    shared_block = _shared_savings_block(t_plan, prices, load_w_by, cfg)
    if shared_block:
        return z_plan
    z_eur = score_z_plan(
        z_plan, prices, cfg, existing_ac_kwh=existing_ac, load_w_by=load_w_by,
    )
    extra = t_eur - z_eur
    if extra < cfg.min_extra_eur - 1e-9:
        return z_plan
    if t_plan.slots:
        head = t_plan.slots[0]
        win = (
            f"Handelen: pad T levert €{extra:.2f} meer op dan pad Z "
            f"(T €{t_eur:.2f} − Z €{z_eur:.2f} ≥ drempel €{cfg.min_extra_eur:.2f}). "
            f"{head.reason}"
        )
        slots = (PlanSlot(
            head.start, head.intent, win,
            target_soc=head.target_soc, target_kwh=head.target_kwh,
            power_w=head.power_w, floor_soc=head.floor_soc, deadline=head.deadline,
            end=head.end,
        ),) + t_plan.slots[1:]
        return Plan(
            created_at=t_plan.created_at, slots=slots, strategy="trading",
            target_soc=t_plan.target_soc, deadline=t_plan.deadline,
            id=t_plan.id, version=t_plan.version, input_snapshot=t_plan.input_snapshot,
            planner_mode=t_plan.planner_mode,
        )
    return t_plan


def evaluate_trading(
    z_plan: Plan,
    prices: list[PriceSlot],
    now,
    cfg: TradingConfig,
    *,
    soc_pct: float,
    load_w_by: dict[datetime, float] | None = None,
) -> dict:
    """Diagnostics for tests / UI: whether T would win and why not."""
    if not cfg.enabled:
        return {
            "enabled": False, "would_trade": False,
            "reason": "Geen handel: trading staat uit (alleen huis/zelfconsumptie).",
            "t_eur": 0.0, "z_eur": 0.0, "extra_eur": 0.0,
        }
    t_plan, t_eur, existing_ac, skip = _build_path_t(prices, now, cfg, soc_pct=soc_pct)
    z_eur = score_z_plan(
        z_plan, prices, cfg, existing_ac_kwh=existing_ac, load_w_by=load_w_by,
    )
    if t_plan is not None:
        shared_block = _shared_savings_block(t_plan, prices, load_w_by, cfg)
        if shared_block:
            return {
                "enabled": True, "would_trade": False, "reason": shared_block,
                "t_eur": t_eur, "z_eur": z_eur, "extra_eur": t_eur - z_eur,
                "keeps_seasonal_z": True,
            }
    if t_plan is None:
        return {
            "enabled": True, "would_trade": False, "reason": skip,
            "t_eur": t_eur, "z_eur": z_eur, "extra_eur": t_eur - z_eur,
            "keeps_seasonal_z": "daily_min" in skip or "seizoensplan behouden" in skip,
        }
    extra = t_eur - z_eur
    if extra < cfg.min_extra_eur - 1e-9:
        return {
            "enabled": True, "would_trade": False,
            "reason": (
                f"Geen handel: T−Z €{extra:.2f} < drempel €{cfg.min_extra_eur:.2f} "
                f"(T €{t_eur:.2f}, Z €{z_eur:.2f})."
            ),
            "t_eur": t_eur, "z_eur": z_eur, "extra_eur": extra,
        }
    return {
        "enabled": True, "would_trade": True,
        "reason": (
            f"Handelen: pad T levert €{extra:.2f} meer op dan pad Z "
            f"(≥ €{cfg.min_extra_eur:.2f})."
        ),
        "t_eur": t_eur, "z_eur": z_eur, "extra_eur": extra,
        "export_slots": sum(
            1 for s in t_plan.slots if s.intent is BatteryIntent.EXPORT_FOR_PROFIT
        ),
        "charge_slots": sum(
            1 for s in t_plan.slots if s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET
        ),
    }
