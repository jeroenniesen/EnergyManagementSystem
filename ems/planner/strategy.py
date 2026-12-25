"""Strategy selection + seasonal dispatch (SPEC §8.2).

Two strategies, one `Plan` interface:
  - **summer** 'solar-first': fill from PV, run the night on the battery, grid only the shortfall.
  - **winter** arbitrage: charge the cheap window, discharge the expensive peaks.

`select_strategy` resolves the runtime mode (`auto`|`summer`|`winter`) to one of the two — `auto`
chooses by the local season. `build_plan` is the seasonal dispatcher used by the rule-based
`Planner` adapter (`ems.planner.base.RuleBasedPlanner` / B-47); the control loop selects the
producer via `ems.planner.factory.build_planner` (`planner.mode`), not by calling `build_plan`
directly. Both seasonal planners emit the same `Plan`, so the projection, validator, UI and
controller paths are unchanged.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, replace
from datetime import date as date_cls
from datetime import datetime
from zoneinfo import ZoneInfo

from ems.planner.adaptive import AdaptiveConfig, plan_adaptive
from ems.planner.budgets import ac_grid_kwh_per_slot, clamp_cycle_budget, clamp_grid_charge
from ems.planner.economics import apply_daily_savings_floor
from ems.planner.must_charge import (
    MustChargeConfig,
    apply_must_charge,
    apply_nightly_full,
    apply_resident_overlay,
    nightly_deadline,
)
from ems.planner.rule_based import PlannerConfig, plan_rule_based
from ems.planner.schedule import Plan, PlanSlot
from ems.planner.summer import SummerConfig, plan_summer
from ems.planner.trading import TradingConfig, maybe_apply_trading
from ems.sources.forecast import ForecastSlot
from ems.sources.prices import PriceSlot

# Northern-hemisphere "solar season": April–September. Configurable by the caller.
DEFAULT_SUMMER_MONTHS: frozenset[int] = frozenset({4, 5, 6, 7, 8, 9})
# Energy-condition thresholds for `auto` (energy review P1.1 — don't decide by calendar alone):
# a forecast surplus this large means solar can carry the home (solar-first); otherwise a price
# spread this wide makes arbitrage (price-smart) worthwhile.
AUTO_SURPLUS_KWH = 3.0
AUTO_SPREAD_EUR = 0.10
# Seasonal-transition hysteresis (SPEC §8.4, BACKLOG B-15): a season change must persist this many
# consecutive daily evaluations before it commits, so a borderline shoulder-month day can't flap
# summer↔winter. 0 disables (switch instantly, the pre-B-15 behaviour).
DEFAULT_HYSTERESIS_DAYS = 3


def select_strategy(
    now: datetime,
    mode: str | None,
    tz: ZoneInfo,
    *,
    summer_months: frozenset[int] = DEFAULT_SUMMER_MONTHS,
) -> str:
    """Resolve the runtime mode to 'summer' or 'winter'. An explicit mode is honoured; anything
    else (including 'auto', None or an unknown value) picks by the LOCAL month."""
    m = (mode or "auto").lower()
    if m in ("summer", "winter"):
        return m
    return "summer" if now.astimezone(tz).month in summer_months else "winter"


def select_strategy_with_reason(
    now: datetime,
    mode: str | None,
    tz: ZoneInfo,
    *,
    surplus_kwh: float | None = None,
    price_spread_eur: float | None = None,
    summer_months: frozenset[int] = DEFAULT_SUMMER_MONTHS,
) -> tuple[str, str]:
    """Resolve the strategy AND a deterministic, human-readable reason (emotional review: 'why this
    strategy'). An explicit mode is honoured verbatim. For `auto`, choose by ENERGY CONDITIONS — a
    sunny day in March should run solar-first, a dull day in September price-smart — using the
    forecast surplus (kWh) and the day's price spread (€), falling back to the calendar season only
    when those inputs are absent."""
    m = (mode or "auto").lower()
    if m == "summer":
        return "summer", "You chose Solar-first — running the night on your own solar."
    if m == "winter":
        return "winter", "You chose Price-smart — arbitraging cheap vs. expensive grid windows."
    # auto: energy-condition driven.
    if surplus_kwh is not None and surplus_kwh >= AUTO_SURPLUS_KWH:
        return "summer", (f"Running solar-first — the forecast surplus (~{surplus_kwh:.0f} kWh) "
                          "should carry the home tonight.")
    if (surplus_kwh is not None and price_spread_eur is not None
            and price_spread_eur >= AUTO_SPREAD_EUR):
        return "winter", (f"Running price-smart — low solar (~{surplus_kwh:.0f} kWh) and a "
                          f"€{price_spread_eur:.2f} price spread make arbitrage worthwhile.")
    season = "summer" if now.astimezone(tz).month in summer_months else "winter"
    label = "solar-first" if season == "summer" else "price-smart"
    return season, f"Running {label} by season — not enough forecast/price data to decide yet."


# --------------------------------------------------------------------------------------------------
# Seasonal-transition hysteresis (SPEC §8.4 / BACKLOG B-15)
# --------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class HysteresisState:
    """Cross-cycle memory that dampens summer↔winter flips. Restart-safe: persisted as JSON in the
    KV cache and reloaded on boot, following the digest-dedupe / car-anchor pattern.

    `committed` is the season currently in force (None = fresh install, no memory yet). `pending` is
    the candidate season a run of disagreeing days is counting toward; `count` is how many
    consecutive days it has held; `last_day` is the local date (ISO) of the last day the counter
    moved — so a 5-min control loop advances it at most ONCE per calendar day (§8.4 counts DAYS,
    not cycles)."""

    committed: str | None = None
    pending: str | None = None
    count: int = 0
    last_day: str | None = None

    def to_json(self) -> str:
        return json.dumps({"committed": self.committed, "pending": self.pending,
                           "count": self.count, "last_day": self.last_day})

    @classmethod
    def from_json(cls, raw: str | None) -> HysteresisState:
        """Rehydrate from the KV cache; any absent/corrupt value → a fresh (empty) state, which
        behaves exactly like today (the current pick commits immediately, no switch delay)."""
        if not raw:
            return cls()
        try:
            d = json.loads(raw)
            return cls(committed=d.get("committed"), pending=d.get("pending"),
                       count=int(d.get("count", 0)), last_day=d.get("last_day"))
        except (ValueError, TypeError):
            return cls()


def hysteresis_status(state: HysteresisState, *, days: int) -> dict[str, str | int | None]:
    """Read-only snapshot of the strategy hysteresis memory for GET /api/strategy (F-39).

    `days` is the configured `strategy.hysteresis_days`. This does not call
    `apply_hysteresis` and does not advance `count`."""
    return {
        "committed": state.committed,
        "pending": state.pending,
        "count": state.count,
        "days": int(days),
    }


def apply_hysteresis(
    raw: str,
    state: HysteresisState,
    *,
    hysteresis_days: int,
    day: date_cls | str,
) -> tuple[str, HysteresisState]:
    """Dampen the instantaneous season pick `raw` (SPEC §8.4). Returns (committed_season, state).

    Fresh memory (`state.committed is None`) OR `hysteresis_days <= 0` commits `raw` at once — so a
    fresh install / disabled hysteresis behaves exactly like the pre-B-15 instantaneous pick, with
    NO first-evaluation delay. Hysteresis only ever damps a *change* away from the committed season:
    the opposite-season signal must hold `hysteresis_days` consecutive days (a single agreeing day
    resets the run) before the switch commits. The day counter advances at most once per distinct
    `day`, so the control loop's cadence (every 5 min) can't fast-forward it."""
    day_key = day.isoformat() if isinstance(day, date_cls) else str(day)
    # Fresh memory OR disabled → commit the raw pick straight away.
    if state.committed is None or hysteresis_days <= 0:
        return raw, HysteresisState(committed=raw, last_day=day_key)
    # Signal agrees with the committed season → clear any pending switch (rewrite only if needed).
    if raw == state.committed:
        if state.pending is None and state.count == 0:
            # Keep the persisted day marker current; callers can use it to refresh TTL once/day.
            return state.committed, state
        # A transient agreeing tick must not erase a multi-day run.  Reset only on the first
        # evaluation of a new local day; the control loop runs every few minutes.
        if state.last_day == day_key:
            return state.committed, state
        return state.committed, HysteresisState(committed=state.committed, last_day=day_key)
    # Disagreement: advance the consecutive-day counter at most once per calendar day.
    if state.last_day == day_key:
        return state.committed, state  # already evaluated today — hold, don't double-count
    count = state.count + 1 if state.pending == raw else 1
    if count >= hysteresis_days:  # held long enough — the switch commits
        return raw, HysteresisState(committed=raw, last_day=day_key)
    return state.committed, HysteresisState(committed=state.committed, pending=raw,
                                            count=count, last_day=day_key)


def resolve_strategy_hysteretic(
    now: datetime,
    mode: str | None,
    tz: ZoneInfo,
    state: HysteresisState,
    *,
    surplus_kwh: float | None = None,
    price_spread_eur: float | None = None,
    summer_months: frozenset[int] = DEFAULT_SUMMER_MONTHS,
    hysteresis_days: int = DEFAULT_HYSTERESIS_DAYS,
) -> tuple[str, str, HysteresisState]:
    """`select_strategy_with_reason` + seasonal hysteresis (SPEC §8.4). Returns
    (strategy, reason, new_state); persist `new_state` so the counter survives restarts.

    A forced mode (`summer`/`winter`) is honoured verbatim and bypasses hysteresis — the user's
    explicit choice takes effect now — but re-baselines the memory to that season (clearing any
    stale pending count) so a later return to `auto` starts clean. For `auto`, the instantaneous
    energy-condition pick is dampened: a season change waits `hysteresis_days` steady days."""
    raw, why = select_strategy_with_reason(
        now, mode, tz, surplus_kwh=surplus_kwh, price_spread_eur=price_spread_eur,
        summer_months=summer_months,
    )
    m = (mode or "auto").lower()
    if m in ("summer", "winter"):
        return raw, why, HysteresisState(committed=raw, last_day=state.last_day)
    committed, new_state = apply_hysteresis(
        raw, state, hysteresis_days=hysteresis_days, day=now.astimezone(tz).date(),
    )
    if committed == raw:
        return committed, why, new_state
    # A switch is pending but hasn't held long enough — stay put and SAY why (explainability first:
    # "why it is NOT acting" on the season, CLAUDE.md).
    label = "solar-first" if committed == "summer" else "price-smart"
    other = "solar-first" if raw == "summer" else "price-smart"
    held = (f"Holding {label} — today's signal leans {other}, but a season switch waits for "
            f"{new_state.count}/{hysteresis_days} steady days (avoids shoulder-season flip-flop).")
    return committed, held, new_state


def build_plan(
    strategy: str,
    *,
    prices: list[PriceSlot],
    forecast: list[ForecastSlot] | None,
    now: datetime,
    soc_pct: float,
    winter_cfg: PlannerConfig,
    summer_cfg: SummerConfig,
    load_w_by: dict[datetime, float] | None = None,
    adaptive_cfg: AdaptiveConfig | None = None,
    expected_ev_kwh: float = 0.0,
    trading_cfg: TradingConfig | None = None,
) -> Plan:
    """Dispatch to the chosen strategy's planner. `strategy` is already resolved (not 'auto').

    Summer uses the demand-aware adaptive charger (peak-shaving, near-optimal — validated by the
    backtest) when a load profile + AdaptiveConfig are supplied, else the simpler solar-first
    planner. Winter uses the arbitrage planner, which — when a load profile + battery sizing are
    supplied — sizes the grid top-up to the evening peak load above reserve and carries target SoC +
    deadline (energy review P1.2: no longer price-only), keeping its distinct charge-cheap/
    discharge-peaks character so the season choice still changes the plan.

    `expected_ev_kwh` (#181 / W-B1) is winter-only EV advisory (SPEC §4.5) for slot reasons —
    not buy sizing; summer ignores it. Fail-soft when 0 / missing — never charger control.

    `trading_cfg` (E-11 / B-104): optional year-round T-vs-Z overlay. When enabled and path T beats
    path Z by ≥ min_extra_eur, the returned plan has strategy='trading' with EXPORT_FOR_PROFIT
    slots; otherwise the seasonal plan (path Z) is returned unchanged. Default off.
    """
    if strategy == "summer":
        if adaptive_cfg is not None and load_w_by is not None:
            plan = plan_adaptive(prices, forecast or [], now, soc_pct=soc_pct,
                                 load_w_by=load_w_by, cfg=adaptive_cfg)
        else:
            plan = plan_summer(prices, forecast or [], now, soc_pct=soc_pct, cfg=summer_cfg)
    elif load_w_by is not None and adaptive_cfg is not None:
        plan = plan_rule_based(
            prices, now, winter_cfg, soc_pct=soc_pct, load_w_by=load_w_by,
            usable_kwh=adaptive_cfg.usable_kwh, reserve_soc_pct=adaptive_cfg.reserve_soc_pct,
            max_charge_w=adaptive_cfg.max_charge_w, expected_ev_kwh=expected_ev_kwh,
            # B3: commitments use the pessimistic P10 (SPEC §6.3); ignored unless the
            # opt-in planner.winter_solar_aware is on.
            solar_w_by=(
                _winter_commit_solar(forecast) if getattr(winter_cfg, "solar_aware", False)
                else None
            ),
        )
    else:
        plan = plan_rule_based(prices, now, winter_cfg, expected_ev_kwh=expected_ev_kwh)
    # The resolved strategy is authoritative on the returned plan (whichever planner ran).
    plan = replace(plan, strategy=strategy)
    # Trading overlay (path T vs Z) — may replace strategy with 'trading' when T wins.
    plan = maybe_apply_trading(
        plan, prices, now, trading_cfg, soc_pct=soc_pct, load_w_by=load_w_by,
    )
    # Second clamp: trading can add grid-charge after the seasonal planner already clamped.
    bought, cap, per_slot, site_tz = _daily_cap_inputs(
        strategy, winter_cfg, summer_cfg, adaptive_cfg, load_w_by,
    )
    plan = clamp_grid_charge(plan, bought, cap, per_slot, tz=site_tz)
    # Trading already applied the shared EFC helper to its own charge and export.
    # A second slot walk would count full-power slots, which is stricter than the
    # trade's stored-energy trim and would change a zero-history decision.
    if plan.strategy != "trading":
        plan = _clamp_shared_cycles(
            plan, strategy, winter_cfg, summer_cfg, adaptive_cfg, load_w_by,
        )
    plan = _maybe_apply_must_charge(
        plan, prices, now, soc_pct, adaptive_cfg, load_w_by,
    )
    bought, cap, per_slot, site_tz = _daily_cap_inputs(
        strategy, winter_cfg, summer_cfg, adaptive_cfg, load_w_by,
    )
    plan = clamp_grid_charge(plan, bought, cap, per_slot, tz=site_tz)
    if plan.strategy != "trading" or plan.nightly_full:
        plan = _clamp_shared_cycles(
            plan, strategy, winter_cfg, summer_cfg, adaptive_cfg, load_w_by,
        )
    # #319: after the plan (and the cycle clamp) exist, drop grid charge that
    # does not clear planner.daily_min_savings_eur. Threshold 0 is off.
    return _apply_savings_floor(
        plan, prices, load_w_by, winter_cfg, adaptive_cfg,
    )


# Without a provider-stamped P10 (#330), count at most this share of P50 — the same ratio
# Forecast.Solar / mock synthesise, and stricter than a Solcast P10 that fell back to P50.
_UNSTAMPED_P10_SHARE = 0.6


def _winter_commit_solar(forecast: list[ForecastSlot] | None) -> dict[datetime, float]:
    """Pessimistic solar per slot for winter commitments (B3): real P10, else ≤ 0.6 × P50."""
    out: dict[datetime, float] = {}
    for f in forecast or []:
        p10 = max(0.0, float(f.p10_w))
        if not getattr(f, "real_p10", False):
            p10 = min(p10, _UNSTAMPED_P10_SHARE * max(0.0, float(f.p50_w)))
        out[f.start] = p10
    return out


def own_power_plan(plan: Plan, mode: str, *, start: datetime, due: datetime | None) -> Plan:
    """Only native self-consumption. Never force export to create headroom."""
    from ems.domain import BatteryIntent
    from ems.planner.schedule import SLOT

    reasons = {"self": "Eigen stroom eerst", "room": "Ruimte voor zon", "trip": "Vakantie"}
    slots = tuple(
        PlanSlot(s.start, BatteryIntent.ALLOW_SELF_CONSUMPTION, reasons[mode],
                 floor_soc=s.floor_soc, end=s.end)
        if due is None or (s.start + SLOT > start and s.start < due) else s
        for s in plan.slots
    )
    return replace(plan, slots=slots, target_soc=None, deadline=None, buy_pool=None)


def _maybe_apply_must_charge(
    plan: Plan,
    prices: list[PriceSlot],
    now: datetime,
    soc_pct: float,
    adaptive_cfg: AdaptiveConfig | None,
    load_w_by: dict[datetime, float] | None,
) -> Plan:
    if adaptive_cfg is None or load_w_by is None:
        return plan
    cfg = MustChargeConfig(
        enabled=adaptive_cfg.must_charge_enabled,
        target_soc_pct=adaptive_cfg.must_charge_target_soc,
        max_price_eur_per_kwh=adaptive_cfg.must_charge_max_price_eur_per_kwh,
        buffer_pp=adaptive_cfg.must_charge_buffer_pp,
        usable_kwh=adaptive_cfg.usable_kwh,
        effective_floor_soc_pct=adaptive_cfg.reserve_soc_pct,
        max_charge_w=adaptive_cfg.max_charge_w,
        round_trip_efficiency=adaptive_cfg.round_trip_efficiency,
        capability_ready=adaptive_cfg.must_charge_capability_ready,
        device_min_target_soc_pct=adaptive_cfg.must_charge_device_min_target_soc,
        site_tz=adaptive_cfg.site_tz,
    )
    if adaptive_cfg.resident_must_charge_target_soc is None:
        mode = adaptive_cfg.resident_mode
        due = nightly_deadline(now, adaptive_cfg.site_tz)
        if mode in ("self", "trip") or (mode == "room" and due):
            return own_power_plan(plan, mode, start=now, due=due if mode == "room" else None)
    if adaptive_cfg.nightly_full and adaptive_cfg.resident_must_charge_target_soc is None:
        night = apply_nightly_full(plan, prices, now, soc_pct=soc_pct, adaptive_cfg=adaptive_cfg)
        if night.nightly_full:
            return night
    plan = apply_must_charge(plan, prices, now, soc_pct=soc_pct, cfg=cfg)
    return apply_resident_overlay(
        plan, prices, now, soc_pct=soc_pct, adaptive_cfg=adaptive_cfg,
    )


def _apply_savings_floor(
    plan: Plan,
    prices: list[PriceSlot],
    load_w_by: dict[datetime, float] | None,
    winter_cfg: PlannerConfig,
    adaptive_cfg: AdaptiveConfig | None,
) -> Plan:
    """Shared daily-min gate for winter and adaptive (and any plan build_plan returns)."""
    minimum = float(getattr(winter_cfg, "daily_min_savings_eur", 0.0) or 0.0)
    if adaptive_cfg is not None and load_w_by is not None:
        rte = adaptive_cfg.round_trip_efficiency
        deg = adaptive_cfg.degradation_eur_per_kwh
        risk = adaptive_cfg.risk_margin_eur_per_kwh
        # Winter plan_rule_based uses max_charge_w as discharge when max_discharge_w
        # is omitted; AdaptiveConfig has no separate discharge field.
        max_discharge_w = float(adaptive_cfg.max_charge_w)
    else:
        rte = winter_cfg.round_trip_efficiency
        deg = winter_cfg.degradation_eur_per_kwh
        risk = winter_cfg.risk_margin_eur_per_kwh
        max_discharge_w = None
    return apply_daily_savings_floor(
        plan, prices, load_w_by, minimum, rte, deg, risk,
        float(getattr(winter_cfg, "import_fee_eur_per_kwh", 0.0) or 0.0),
        max_discharge_w=max_discharge_w,
    )


def _clamp_shared_cycles(
    plan: Plan,
    strategy: str,
    winter_cfg: PlannerConfig,
    summer_cfg: SummerConfig,
    adaptive_cfg: AdaptiveConfig | None,
    load_w_by: dict[datetime, float] | None,
) -> Plan:
    """Apply the one daily EFC budget on the seasonal plan that just ran."""
    if strategy == "summer" and adaptive_cfg is not None and load_w_by is not None:
        src: AdaptiveConfig | PlannerConfig = adaptive_cfg
        usable, watts, rte, zone = (
            adaptive_cfg.usable_kwh, adaptive_cfg.max_charge_w,
            adaptive_cfg.round_trip_efficiency, adaptive_cfg.site_tz,
        )
    elif strategy == "summer":
        src = winter_cfg
        usable, watts, rte, zone = (
            summer_cfg.usable_kwh, summer_cfg.max_charge_w,
            summer_cfg.round_trip_efficiency, summer_cfg.site_tz,
        )
    elif adaptive_cfg is not None and load_w_by is not None:
        src = winter_cfg
        usable, watts, rte, zone = (
            adaptive_cfg.usable_kwh, adaptive_cfg.max_charge_w,
            winter_cfg.round_trip_efficiency, winter_cfg.site_tz,
        )
    else:
        # B6: no load profile — size from the battery settings summer_cfg carries.
        src = winter_cfg
        usable, watts, rte, zone = (
            summer_cfg.usable_kwh, summer_cfg.max_charge_w,
            winter_cfg.round_trip_efficiency, winter_cfg.site_tz,
        )
    return clamp_cycle_budget(
        plan,
        getattr(src, "charged_today_kwh", 0.0),
        getattr(src, "discharged_today_kwh", 0.0),
        getattr(src, "max_cycles_per_day", 1.5),
        usable,
        round_trip_efficiency=rte,
        charge_fallback_w=watts,
        tz=zone,
    )


def _daily_cap_inputs(
    strategy: str,
    winter_cfg: PlannerConfig,
    summer_cfg: SummerConfig,
    adaptive_cfg: AdaptiveConfig | None,
    load_w_by: dict[datetime, float] | None,
) -> tuple[float | None, float, float, ZoneInfo]:
    """Cap, already-bought, AC kWh per slot and site tz for the planner that just ran."""
    if strategy == "summer" and adaptive_cfg is not None and load_w_by is not None:
        cfg: AdaptiveConfig | SummerConfig | PlannerConfig = adaptive_cfg
        watts = adaptive_cfg.max_charge_w
    elif strategy == "summer":
        cfg = summer_cfg
        watts = summer_cfg.max_charge_w
    elif adaptive_cfg is not None and load_w_by is not None:
        cfg = winter_cfg
        watts = adaptive_cfg.max_charge_w
    else:
        cfg = winter_cfg
        watts = summer_cfg.max_charge_w  # B6: configured power, not a fixed 4 kW
    return (
        cfg.already_bought_today_kwh,
        cfg.max_daily_grid_charge_kwh,
        ac_grid_kwh_per_slot(watts),
        cfg.site_tz,
    )
