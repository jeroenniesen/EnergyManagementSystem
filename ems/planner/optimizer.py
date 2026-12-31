"""Advisory dynamic-programming battery planner (review V1 — shadow only, never applied).

The rule-based winter planner approximates an energy balance with heuristics (top-N peaks, the
cheapest discharge slot as buy ceiling, a fixed charge-slot count). This module solves the same
question exactly on a discretised state space: **which sequence of grid-charge / hold /
self-consumption slots minimises the electricity bill over the price horizon?**

State
    ``(SoC level, last action)`` per 15-min slot. SoC is discretised between 0 and ``usable_kwh``
    in steps chosen so that one full-power charge slot is an exact multiple of the step
    (≈0.05 kWh by default). The last action is carried so a **switch penalty** can be charged
    per physical mode change — the Indevolt API wants few writes (CLAUDE.md: < 10/day).

Actions (physical meaning identical to the live mapping in ``sources/battery.py``)
    ``CHARGE`` — grid-charge at ``max_charge_w`` (bounded by headroom). ``HOLD`` — idle; the house
    imports from the grid (solar surplus is exported unless ``hold_allows_solar_charge``).
    ``SELF`` — vendor self-consumption (AUTO): the battery serves the net deficit up to
    ``max_discharge_w`` above the reserve floor and soaks solar surplus.

Objective
    Σ import × price − export × export_value(price) + (degradation + risk) × AC kWh discharged
    + switch_penalty × mode changes − terminal value of energy left above the reserve.
    The terminal value (median of the last day's prices × η − degradation, floored at 0) stops the
    optimiser from dumping or under-valuing stored energy at the horizon end.

Rounding is conservative: SoC gains are floored and losses ceiled onto the grid, so the DP never
assumes energy it does not have. The plan's € figures shown to the user are recomputed with the
continuous ``simulate_plan_cost`` model (the same for the rule-based plan), not the DP objective.

Guardrails: the reserve floor is a hard state constraint; the daily grid-charge cap is applied
afterwards with the shared ``budgets.clamp_grid_charge`` helper (a post-hoc clamp, not an
in-DP constraint — documented limitation). The output is the ordinary ``Plan`` shape so the
§8.11 validator could judge it, but **nothing in the runtime applies this plan**: it is surfaced
read-only via ``/api/advisor/optimizer`` for comparison against the rule-based plan.

Pure + no I/O. Pure Python (no numpy): ~200 levels × 3 actions × 192 slots.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from statistics import median
from zoneinfo import ZoneInfo

from ems.domain import BatteryIntent
from ems.feed_in import FeedIn
from ems.planner import economics
from ems.planner.budgets import ac_grid_kwh_per_slot, clamp_grid_charge
from ems.planner.horizon import slice_price_horizon
from ems.planner.schedule import SLOT, Plan, PlanSlot
from ems.saldering import ENERGY_TAX_2027_EUR_PER_KWH as ETAX_2027
from ems.sources.prices import PriceSlot

_DH = 0.25  # hours per 15-min slot
CHARGE, HOLD, SELF = 0, 1, 2
_ACTIONS = (CHARGE, HOLD, SELF)
_INF = float("inf")


@dataclass(frozen=True)
class OptimizerConfig:
    usable_kwh: float = 10.0
    max_charge_w: float = 4000.0
    max_discharge_w: float = 4000.0
    reserve_soc_pct: float = 10.0
    round_trip_efficiency: float = 0.90
    degradation_eur_per_kwh: float = 0.05
    risk_margin_eur_per_kwh: float = 0.02
    switch_penalty_eur: float = 0.02
    target_step_kwh: float = 0.05  # approximate SoC resolution; snapped to the charge quantum
    import_fee_eur_per_kwh: float = 0.0
    price_includes_all_fees: bool = False
    export_price_model: str = "spot_minus_tax"
    energy_tax_eur_per_kwh: float = ETAX_2027
    fixed_feed_in_eur_per_kwh: float = 0.01
    hold_allows_solar_charge: bool = False  # live HOLD_RESERVE → IDLE blocks solar today
    max_daily_grid_charge_kwh: float = 12.0
    already_bought_today_kwh: float | None = 0.0
    horizon_slots: int = 96
    terminal_value_eur_per_kwh: float | None = None  # None → median(last day) × η − degradation
    feed_in: FeedIn | None = None
    site_tz: ZoneInfo = field(default_factory=lambda: ZoneInfo("Europe/Amsterdam"))


@dataclass(frozen=True)
class _Step:
    action: int
    grid_kwh: float  # + import / − export (AC)
    discharge_ac_kwh: float
    soc_kwh_end: float


def _import_price(p: PriceSlot, cfg: OptimizerConfig) -> float:
    if cfg.price_includes_all_fees:
        return float(p.eur_per_kwh)
    return float(p.eur_per_kwh) + float(cfg.import_fee_eur_per_kwh)


def _export_credit(p: PriceSlot, cfg: OptimizerConfig) -> float:
    if cfg.feed_in:
        return cfg.feed_in.credit(p.eur_per_kwh, p.start, p)
    return economics.export_value(
        float(p.eur_per_kwh),
        model=cfg.export_price_model,
        energy_tax_eur_per_kwh=cfg.energy_tax_eur_per_kwh,
        fixed_feed_in_eur_per_kwh=cfg.fixed_feed_in_eur_per_kwh,
    )


def _eta(cfg: OptimizerConfig) -> float:
    return math.sqrt(max(1e-6, min(1.0, cfg.round_trip_efficiency)))


def terminal_value(prices: list[PriceSlot], cfg: OptimizerConfig) -> float:
    """€ per DC kWh left above the reserve at the horizon end (conservative)."""
    if cfg.terminal_value_eur_per_kwh is not None:
        return max(0.0, float(cfg.terminal_value_eur_per_kwh))
    tail = [_import_price(p, cfg) for p in prices[-96:]]
    if not tail:
        return 0.0
    return max(0.0, median(tail) * _eta(cfg) - cfg.degradation_eur_per_kwh)


def _physics(
    action: int, soc_kwh: float, net_w: float, *, cfg: OptimizerConfig, eta: float,
    reserve_kwh: float,
) -> tuple[float, float, float]:
    """Continuous slot physics → (grid_kwh, discharge_ac_kwh, delta_soc_dc_kwh)."""
    usable = cfg.usable_kwh
    net_kwh = net_w * _DH / 1000.0
    headroom = max(0.0, usable - soc_kwh)
    avail = max(0.0, soc_kwh - reserve_kwh)
    ch_ac_max = min(cfg.max_charge_w * _DH / 1000.0, headroom / eta)
    if action == CHARGE:
        return net_kwh + ch_ac_max, 0.0, ch_ac_max * eta
    soak = action == SELF or (action == HOLD and cfg.hold_allows_solar_charge)
    if net_kwh < 0.0:
        if not soak:
            return net_kwh, 0.0, 0.0
        ch = min(-net_kwh, ch_ac_max)
        return net_kwh + ch, 0.0, ch * eta
    if action == HOLD:
        return net_kwh, 0.0, 0.0
    dis = min(net_kwh, cfg.max_discharge_w * _DH / 1000.0, avail * eta)
    return net_kwh - dis, dis, -dis / eta


def _quantum_step(cfg: OptimizerConfig, eta: float) -> float:
    quantum = cfg.max_charge_w * _DH / 1000.0 * eta
    target = max(0.005, float(cfg.target_step_kwh))
    if quantum <= 0:
        return target
    k = max(1, round(quantum / target))
    return quantum / k


def plan_optimal(
    prices: list[PriceSlot],
    now: datetime,
    cfg: OptimizerConfig | None = None,
    *,
    soc_pct: float,
    load_w_by: dict[datetime, float],
    solar_w_by: dict[datetime, float] | None = None,
    current_action: int | None = None,
) -> Plan:
    """Cost-minimal intent sequence over the horizon (advisory). See module docstring."""
    cfg = cfg or OptimizerConfig()
    horizon = slice_price_horizon(prices, now, cfg.site_tz, fallback_slots=cfg.horizon_slots)
    if not horizon or cfg.usable_kwh <= 0:
        return Plan(created_at=now, slots=(), strategy="winter", planner_mode="advisory")
    solar_w_by = solar_w_by or {}
    eta = _eta(cfg)
    usable = float(cfg.usable_kwh)
    step = _quantum_step(cfg, eta)
    n_levels = int(math.floor(usable / step + 1e-9)) + 1
    top = n_levels - 1
    reserve_kwh = max(0.0, min(100.0, cfg.reserve_soc_pct)) / 100.0 * usable
    floor_idx = min(top, int(math.ceil(reserve_kwh / step - 1e-9)))
    # Inside the DP the floor IS the grid level, so a state at the floor has exactly zero energy
    # available — otherwise a sub-step sliver above the true reserve would be "discharged" every
    # slot and snapped back to the floor (free phantom energy).
    dp_reserve_kwh = floor_idx * step
    wear = cfg.degradation_eur_per_kwh + cfg.risk_margin_eur_per_kwh
    pen = max(0.0, float(cfg.switch_penalty_eur))
    term = terminal_value(horizon, cfg)

    levels_kwh = [i * step for i in range(n_levels)]
    n_slots = len(horizon)
    nets = [load_w_by.get(p.start, 0.0) - solar_w_by.get(p.start, 0.0) for p in horizon]

    # Value at the horizon end: stored energy above the floor is worth `term` per DC kWh.
    v_end = [-term * max(0, i - floor_idx) * step for i in range(n_levels)]
    v_next = [v_end, v_end, v_end]
    # Per-slot Q tables for forward reconstruction: q[t][a][i], nxt[t][a][i].
    q_hist: list[tuple[list[float], list[float], list[float]]] = [None] * n_slots  # type: ignore[list-item]
    nxt_hist: list[tuple[list[int], list[int], list[int]]] = [None] * n_slots  # type: ignore[list-item]

    for t in range(n_slots - 1, -1, -1):
        p_imp = _import_price(horizon[t], cfg)
        p_exp = _export_credit(horizon[t], cfg)
        net = nets[t]
        q_t: list[list[float]] = []
        n_t: list[list[int]] = []
        for a in _ACTIONS:
            qa = [0.0] * n_levels
            na = [0] * n_levels
            va = v_next[a]
            for i in range(n_levels):
                soc = levels_kwh[i]
                grid, dis, dsoc = _physics(
                    a, soc, net, cfg=cfg, eta=eta, reserve_kwh=dp_reserve_kwh,
                )
                if dsoc > 0:
                    j = min(top, i + int(math.floor(dsoc / step + 1e-9)))
                elif dsoc < 0:
                    j = i - int(math.ceil(-dsoc / step - 1e-9))
                    if i >= floor_idx:
                        j = max(floor_idx, j)
                    j = max(0, j)
                else:
                    j = i
                cost = (grid * p_imp if grid > 0 else grid * p_exp) + wear * dis
                qa[i] = cost + va[j]
                na[i] = j
            q_t.append(qa)
            n_t.append(na)
        q_hist[t] = (q_t[0], q_t[1], q_t[2])
        nxt_hist[t] = (n_t[0], n_t[1], n_t[2])
        q0, q1, q2 = q_t
        v_cur = [[0.0] * n_levels for _ in _ACTIONS]
        for i in range(n_levels):
            m = min(q0[i], q1[i], q2[i]) + pen
            v_cur[0][i] = q0[i] if q0[i] < m else m
            v_cur[1][i] = q1[i] if q1[i] < m else m
            v_cur[2][i] = q2[i] if q2[i] < m else m
        v_next = v_cur

    # Forward pass: follow the policy from the measured SoC.
    soc0 = max(0.0, min(100.0, soc_pct)) / 100.0 * usable
    i = min(top, int(math.floor(soc0 / step + 1e-9)))
    prev = current_action
    actions: list[int] = []
    for t in range(n_slots):
        q = q_hist[t]
        # Ties prefer self-consumption (AUTO — the fail-safe mode), then holding, then buying.
        best = min((SELF, HOLD, CHARGE), key=lambda a: q[a][i] + (0.0 if a == SELF else 1e-9))
        if prev is not None and q[prev][i] <= q[best][i] + pen + 1e-12:
            a = prev
        else:
            a = best
        actions.append(a)
        i = nxt_hist[t][a][i]
        prev = a

    plan = _build_plan(horizon, now, actions, cfg=cfg, soc0_kwh=soc0, nets=nets, eta=eta,
                       reserve_kwh=reserve_kwh)
    return clamp_grid_charge(
        plan, cfg.already_bought_today_kwh, cfg.max_daily_grid_charge_kwh,
        ac_grid_kwh_per_slot(cfg.max_charge_w), tz=cfg.site_tz,
    )


def _build_plan(
    horizon: list[PriceSlot], now: datetime, actions: list[int], *, cfg: OptimizerConfig,
    soc0_kwh: float, nets: list[float], eta: float, reserve_kwh: float,
) -> Plan:
    usable = cfg.usable_kwh
    # Continuous replay of the chosen actions (labels + per-run targets + reasons).
    steps: list[_Step] = []
    soc = soc0_kwh
    for a, net in zip(actions, nets, strict=True):
        grid, dis, dsoc = _physics(a, soc, net, cfg=cfg, eta=eta, reserve_kwh=reserve_kwh)
        soc = max(0.0, min(usable, soc + dsoc))
        steps.append(_Step(a, grid, dis, soc))

    n = len(horizon)
    discharging = [s.action == SELF and s.discharge_ac_kwh > 1e-6 for s in steps]
    any_charge = any(s.action == CHARGE for s in steps)
    floor_pct = cfg.reserve_soc_pct
    per_slot_dc = round(cfg.max_charge_w * _DH / 1000.0 * eta, 3)

    def next_discharge(t: int) -> int | None:
        return next((k for k in range(t + 1, n) if discharging[k]), None)

    out: list[PlanSlot] = []
    t = 0
    while t < n:
        p = horizon[t]
        st = steps[t]
        price = p.eur_per_kwh
        if st.action == CHARGE:
            end = t
            while end + 1 < n and steps[end + 1].action == CHARGE:
                end += 1
            run_target = steps[end].soc_kwh_end / usable * 100.0
            nd = next_discharge(end)
            deadline = horizon[nd].start if nd is not None else None
            use = (f" for €{horizon[nd].eur_per_kwh:.2f}/kWh at "
                   f"{horizon[nd].start.astimezone(cfg.site_tz):%H:%M}") if nd is not None else ""
            for k in range(t, end + 1):
                out.append(PlanSlot(
                    horizon[k].start, BatteryIntent.GRID_CHARGE_TO_TARGET,
                    f"charge: cheapest route €{horizon[k].eur_per_kwh:.2f}/kWh{use} (optimizer)",
                    target_soc=round(run_target, 2), target_kwh=per_slot_dc,
                    power_w=cfg.max_charge_w, floor_soc=floor_pct, deadline=deadline,
                ))
            t = end + 1
            continue
        if st.action == HOLD:
            nd = next_discharge(t)
            if nd is not None:
                reason = (f"hold stored energy for €{horizon[nd].eur_per_kwh:.2f}/kWh at "
                          f"{horizon[nd].start.astimezone(cfg.site_tz):%H:%M} "
                          f"(now €{price:.2f}/kWh)")
            else:
                reason = f"hold: stored energy is worth more later (now €{price:.2f}/kWh)"
            out.append(PlanSlot(p.start, BatteryIntent.HOLD_RESERVE, reason, floor_soc=floor_pct))
        elif discharging[t]:
            out.append(PlanSlot(
                p.start, BatteryIntent.DISCHARGE_FOR_LOAD,
                f"self-consumption: battery serves load at €{price:.2f}/kWh (optimizer)",
                floor_soc=floor_pct,
            ))
        else:
            if not any_charge and not any(discharging):
                reason = (f"no-trade: no cycle beats losses + wear "
                          f"(€{price:.2f}/kWh)")
            elif st.soc_kwh_end <= reserve_kwh + 1e-6 and nets[t] > 0:
                reason = f"self-consumption: pack at reserve (€{price:.2f}/kWh)"
            else:
                reason = f"self-consumption (€{price:.2f}/kWh)"
            out.append(PlanSlot(
                p.start, BatteryIntent.ALLOW_SELF_CONSUMPTION, reason, floor_soc=floor_pct,
            ))
        t += 1

    first_dis = next((k for k in range(n) if discharging[k]), None)
    first_charge = next((k for k in range(n) if steps[k].action == CHARGE), None)
    target_soc: float | None = None
    deadline = None
    if first_charge is not None:
        stop = next_discharge(first_charge)
        upto = stop if stop is not None else n
        target_soc = round(max(s.soc_kwh_end for s in steps[:upto]) / usable * 100.0, 2)
        deadline = horizon[stop].start if stop is not None else None
    elif first_dis is not None:
        deadline = horizon[first_dis].start
    return Plan(
        created_at=now, slots=tuple(out), strategy="winter", target_soc=target_soc,
        deadline=deadline, planner_mode="advisory",
    )


# --------------------------------------------------------------------------------------------------
# Shared continuous cost model (used to compare ANY two plans fairly).
# --------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class PlanCost:
    bill_eur: float  # Σ import × price − export × credit over the simulated slots
    wear_eur: float  # degradation × AC kWh discharged
    import_kwh: float
    export_kwh: float
    discharge_kwh: float
    grid_charge_kwh: float
    switches: int  # physical mode changes (DFL and ALLOW are both AUTO)
    end_soc_pct: float

    def to_dict(self) -> dict:
        return {
            "bill_eur": round(self.bill_eur, 3),
            "wear_eur": round(self.wear_eur, 3),
            "net_eur": round(self.bill_eur + self.wear_eur, 3),
            "import_kwh": round(self.import_kwh, 3),
            "export_kwh": round(self.export_kwh, 3),
            "discharge_kwh": round(self.discharge_kwh, 3),
            "grid_charge_kwh": round(self.grid_charge_kwh, 3),
            "switches": self.switches,
            "end_soc_pct": round(self.end_soc_pct, 1),
        }


_PHYS = {
    BatteryIntent.GRID_CHARGE_TO_TARGET: CHARGE,
    BatteryIntent.HOLD_RESERVE: HOLD,
}


def simulate_plan_cost(
    plan: Plan,
    prices: list[PriceSlot],
    *,
    soc_pct: float,
    load_w_by: dict[datetime, float],
    solar_w_by: dict[datetime, float] | None = None,
    cfg: OptimizerConfig | None = None,
    until: datetime | None = None,
) -> PlanCost:
    """Simulate `plan` slot by slot with continuous physics and price it.

    GRID_CHARGE stops at the slot's own ``target_soc`` (fallback: plan target, else full).
    HOLD is idle (solar soak only with ``hold_allows_solar_charge``); everything else is
    AUTO self-consumption. EXPORT_FOR_PROFIT is treated as AUTO (winter comparison only).
    The terminal stored energy is reported (``end_soc_pct``) but not monetised here, so compare
    plans over the same window and read the end SoC alongside the bill.
    """
    cfg = cfg or OptimizerConfig()
    solar_w_by = solar_w_by or {}
    price_by = {p.start: p for p in prices}
    eta = _eta(cfg)
    usable = cfg.usable_kwh
    reserve_kwh = cfg.reserve_soc_pct / 100.0 * usable
    soc = max(0.0, min(100.0, soc_pct)) / 100.0 * usable
    bill = wear = imp = exp = dis_tot = gc = 0.0
    switches = 0
    prev: int | None = None
    for slot in plan.slots:
        if until is not None and slot.start >= until:
            break
        p = price_by.get(slot.start)
        a = _PHYS.get(slot.intent, SELF)
        if prev is not None and a != prev:
            switches += 1
        prev = a
        net = load_w_by.get(slot.start, 0.0) - solar_w_by.get(slot.start, 0.0)
        if a == CHARGE:
            tgt = slot.target_soc if slot.target_soc is not None else plan.target_soc
            tgt_kwh = usable if tgt is None else max(0.0, min(100.0, tgt)) / 100.0 * usable
            room_ac = max(0.0, tgt_kwh - soc) / eta
            ch = min(cfg.max_charge_w * _DH / 1000.0, max(0.0, usable - soc) / eta, room_ac)
            grid, dis, dsoc = net * _DH / 1000.0 + ch, 0.0, ch * eta
            gc += ch
        else:
            grid, dis, dsoc = _physics(a, soc, net, cfg=cfg, eta=eta, reserve_kwh=reserve_kwh)
        soc = max(0.0, min(usable, soc + dsoc))
        dis_tot += dis
        wear += cfg.degradation_eur_per_kwh * dis
        if grid > 0:
            imp += grid
        else:
            exp -= grid
        if p is not None:
            bill += grid * _import_price(p, cfg) if grid > 0 else grid * _export_credit(p, cfg)
    return PlanCost(
        bill_eur=bill, wear_eur=wear, import_kwh=imp, export_kwh=exp, discharge_kwh=dis_tot,
        grid_charge_kwh=gc, switches=switches,
        end_soc_pct=(soc / usable * 100.0) if usable > 0 else 0.0,
    )


def compare_plans(
    rule_plan: Plan,
    optimizer_plan: Plan,
    prices: list[PriceSlot],
    *,
    soc_pct: float,
    load_w_by: dict[datetime, float],
    solar_w_by: dict[datetime, float] | None = None,
    cfg: OptimizerConfig | None = None,
) -> dict:
    """Projected € of both plans over the same window, with stored energy at the end valued at
    the optimiser's terminal price so a plan that simply ends emptier does not look cheaper."""
    cfg = cfg or OptimizerConfig()
    starts = {s.start for s in optimizer_plan.slots}
    end = max(starts) + SLOT if starts else None
    rule = simulate_plan_cost(rule_plan, prices, soc_pct=soc_pct, load_w_by=load_w_by,
                              solar_w_by=solar_w_by, cfg=cfg, until=end)
    opt = simulate_plan_cost(optimizer_plan, prices, soc_pct=soc_pct, load_w_by=load_w_by,
                             solar_w_by=solar_w_by, cfg=cfg, until=end)
    horizon = [p for p in prices if p.start in starts]
    term = terminal_value(sorted(horizon, key=lambda p: p.start), cfg)
    usable = cfg.usable_kwh

    def adjusted(c: PlanCost) -> float:
        stored = c.end_soc_pct / 100.0 * usable
        reserve = cfg.reserve_soc_pct / 100.0 * usable
        return c.bill_eur + c.wear_eur - term * max(0.0, stored - reserve)

    rule_eur = adjusted(rule)
    opt_eur = adjusted(opt)
    return {
        "window_slots": len(starts),
        "terminal_value_eur_per_kwh": round(term, 4),
        "rule_based": {**rule.to_dict(), "adjusted_eur": round(rule_eur, 3)},
        "optimizer": {**opt.to_dict(), "adjusted_eur": round(opt_eur, 3)},
        "optimizer_saves_eur": round(rule_eur - opt_eur, 3),
    }


def optimizer_config_from(
    *,
    usable_kwh: float,
    max_charge_w: float,
    max_discharge_w: float | None,
    reserve_soc_pct: float,
    winter_cfg,
    export_price_model: str = "spot_minus_tax",
    energy_tax_eur_per_kwh: float = ETAX_2027,
    fixed_feed_in_eur_per_kwh: float = 0.01,
    switch_penalty_eur: float = 0.02,
) -> OptimizerConfig:
    """Map the live winter `PlannerConfig` + battery sizing onto an `OptimizerConfig`."""
    return OptimizerConfig(
        usable_kwh=float(usable_kwh),
        max_charge_w=float(max_charge_w),
        max_discharge_w=float(max_discharge_w if max_discharge_w else max_charge_w),
        reserve_soc_pct=float(reserve_soc_pct),
        round_trip_efficiency=float(winter_cfg.round_trip_efficiency),
        degradation_eur_per_kwh=float(winter_cfg.degradation_eur_per_kwh),
        risk_margin_eur_per_kwh=float(winter_cfg.risk_margin_eur_per_kwh),
        switch_penalty_eur=float(switch_penalty_eur),
        import_fee_eur_per_kwh=float(winter_cfg.import_fee_eur_per_kwh),
        price_includes_all_fees=bool(winter_cfg.price_includes_all_fees),
        export_price_model=str(export_price_model),
        energy_tax_eur_per_kwh=float(energy_tax_eur_per_kwh),
        fixed_feed_in_eur_per_kwh=float(fixed_feed_in_eur_per_kwh),
        max_daily_grid_charge_kwh=float(winter_cfg.max_daily_grid_charge_kwh),
        already_bought_today_kwh=winter_cfg.already_bought_today_kwh,
        horizon_slots=int(winter_cfg.horizon_slots),
        site_tz=winter_cfg.site_tz,
    )

