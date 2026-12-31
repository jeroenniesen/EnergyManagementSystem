"""Backtest KPI: how much money does the planner leave on the table? (review V2)

For each recorded local day this replays FIVE scenarios on the SAME reconstructed load, solar and
stored prices, all priced with ONE continuous battery/cost model
(`planner.optimizer.simulate_plan_cost`):

  no_battery   grid = load − solar, no storage.
  auto         vendor self-consumption only (every slot ALLOW → AUTO): the "no EMS" floor.
  rule_based   the app's own plan (`strategy.build_plan`, built once at day start exactly like
               `ems.replay` does) applied slot by slot.
  optimizer    the advisory DP optimiser on the same inputs the rule-based planner saw
               (day-ahead P50 solar forecast, the day's load as profile proxy).
  hindsight    the DP optimiser with the day's ACTUAL solar (load is already actual): the best
               any planner could have done on this day with this battery model.

KPI: ``money_left_on_table = rule_based − hindsight`` (per day and summed), together with
``rule_based − optimizer`` (what switching planners would have saved with the same knowledge).
Hindsight is an *approximate* bound, not a strict lower bound: the DP optimises with a switch
penalty and a horizon that runs past day end, while the evaluation truncates at day end — a
day can show a small negative figure.

Costs are ``bill + wear − value of energy left above reserve at day end`` so a plan that simply
ends the day emptier does not look cheaper; the end-of-day energy is valued with the optimiser's
terminal price (median day price × η − degradation). These numbers therefore differ slightly from
`/api/counterfactual` (which reports the plain bill).

Simplifications (documented, deliberate): one plan per day at day start (the live loop replans
every cycle); HOLD is idle (live HOLD_RESERVE → IDLE); the DP's daily grid-charge cap is a post-hoc
clamp. The DB is opened READ-ONLY.

Run: ``python -m ems.backtest --db ems/data/ems.sqlite --days 14``
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from ems.domain import BatteryIntent
from ems.planner.optimizer import (
    OptimizerConfig,
    PlanCost,
    _export_credit,
    _import_price,
    plan_optimal,
    simulate_plan_cost,
    terminal_value,
)
from ems.planner.schedule import Plan, PlanSlot
from ems.planner.strategy import HysteresisState, build_plan
from ems.replay import (
    _COVERAGE_MIN,
    ReplayConfig,
    _adaptive_cfg,
    _day_ahead_forecast,
    _day_window,
    _forecast_band_w,
    _forecast_slot_start,
    _parse_overrides,
    _query,
    _resolve_strategy,
    _ro_conn,
    _summer_cfg,
    _winter_cfg,
)
from ems.retrospect import _floor, _mean, _parse
from ems.sources.forecast import ForecastSlot
from ems.sources.prices import PriceSlot
from ems.timeutil import day_slot_count

SCENARIOS = ("no_battery", "auto", "rule_based", "optimizer", "hindsight")


def optimizer_cfg_from_replay(cfg: ReplayConfig, switch_penalty_eur: float = 0.02
                              ) -> OptimizerConfig:
    return OptimizerConfig(
        usable_kwh=cfg.usable_kwh,
        max_charge_w=cfg.max_charge_w,
        max_discharge_w=cfg.max_discharge_w,
        reserve_soc_pct=cfg.min_reserve_soc,
        round_trip_efficiency=cfg.round_trip_efficiency,
        degradation_eur_per_kwh=cfg.degradation_eur_per_kwh,
        risk_margin_eur_per_kwh=cfg.risk_margin_eur_per_kwh,
        switch_penalty_eur=switch_penalty_eur,
        feed_in=cfg.feed_in,
        import_fee_eur_per_kwh=cfg.extra_import,
        export_price_model=cfg.export_price_model,
        energy_tax_eur_per_kwh=cfg.energy_tax_eur_per_kwh,
        fixed_feed_in_eur_per_kwh=cfg.fixed_feed_in_eur_per_kwh,
        max_daily_grid_charge_kwh=cfg.max_daily_grid_charge_kwh,
        site_tz=cfg.tz,
    )


@dataclass(frozen=True)
class DaySeries:
    date: str
    slots: list[datetime]
    load_by: dict[datetime, float]
    solar_by: dict[datetime, float]
    prices: list[PriceSlot]  # this day + whatever of the next day is stored (planner horizon)
    forecast: list[ForecastSlot]
    start_soc: float


@dataclass(frozen=True)
class BacktestDay:
    date: str
    data_ok: bool
    skip_reason: str | None
    strategy: str | None
    scenarios: dict[str, dict]
    money_left_on_table_eur: float | None
    optimizer_vs_rule_eur: float | None

    def to_dict(self) -> dict:
        return {
            "date": self.date,
            "data_ok": self.data_ok,
            "skip_reason": self.skip_reason,
            "strategy": self.strategy,
            "scenarios": self.scenarios,
            "money_left_on_table_eur": self.money_left_on_table_eur,
            "optimizer_vs_rule_eur": self.optimizer_vs_rule_eur,
        }


def day_series(
    raw_rows: list[dict], price_rows: list[dict], forecast_rows: list[dict], *, tz: ZoneInfo,
) -> DaySeries | str:
    """Per-slot load/solar/prices for one day, or a skip reason (same ≥80 % coverage rule and
    the same load reconstruction ``load = grid + solar + battery`` as `ems.replay`)."""
    grid_by: dict[datetime, list[float]] = defaultdict(list)
    solar_l: dict[datetime, list[float]] = defaultdict(list)
    batt_by: dict[datetime, list[float]] = defaultdict(list)
    soc_by: dict[datetime, list[float]] = defaultdict(list)
    for r in raw_rows:
        dt = _parse(r.get("ts"))
        if dt is None:
            continue
        s = _floor(dt)
        grid_by[s].append(float(r.get("grid_power_w") or 0.0))
        solar_l[s].append(float(r.get("solar_power_w") or 0.0))
        batt_by[s].append(float(r.get("battery_power_w") or 0.0))
        if r.get("soc_pct") is not None:
            soc_by[s].append(float(r["soc_pct"]))
    load_by: dict[datetime, float] = {}
    solar_by: dict[datetime, float] = {}
    for s in grid_by:
        solar = _mean(solar_l[s])
        load_by[s] = max(0.0, _mean(grid_by[s]) + solar + _mean(batt_by[s]))
        solar_by[s] = solar
    price_by: dict[datetime, float] = {}
    market_by = {}
    for p in price_rows:
        dt = _parse(p.get("start_ts"))
        if dt is not None:
            market_by[_floor(dt)] = p.get("market_eur_per_kwh")
            price_by[_floor(dt)] = float(p.get("eur_per_kwh") or 0.0)
    fc: list[ForecastSlot] = []
    seen: set[datetime] = set()
    for f in forecast_rows:
        dt = _forecast_slot_start(f)
        if dt is None or dt in seen:
            continue
        seen.add(dt)
        p10, p50, p90 = _forecast_band_w(f)
        fc.append(ForecastSlot(start=dt, p10_w=p10, p50_w=p50, p90_w=p90))
    fc.sort(key=lambda f: f.start)
    if not load_by:
        return "no load data"
    first = min(load_by)
    day = first.astimezone(tz).date()
    expected = day_slot_count(day, tz) or 96
    day_end = datetime(day.year, day.month, day.day, tzinfo=tz) + timedelta(days=1)
    today_prices = sum(1 for s in price_by if s < day_end.astimezone(UTC))
    if len(load_by) / expected < _COVERAGE_MIN:
        return f"load coverage {len(load_by) / expected:.0%} < {_COVERAGE_MIN:.0%}"
    if today_prices / expected < _COVERAGE_MIN:
        return f"price coverage {today_prices / expected:.0%} < {_COVERAGE_MIN:.0%}"
    start_soc = _mean(soc_by[min(soc_by)]) if soc_by else 0.0
    return DaySeries(
        date=day.isoformat(),
        slots=sorted(load_by),
        load_by=load_by,
        solar_by=solar_by,
        prices=[PriceSlot(start=s, eur_per_kwh=price_by[s],
                          market_eur_per_kwh=market_by.get(s)) for s in sorted(price_by)],
        forecast=fc,
        start_soc=start_soc,
    )


def _adjusted(cost: PlanCost, cfg: OptimizerConfig, term: float) -> float:
    reserve = cfg.reserve_soc_pct / 100.0 * cfg.usable_kwh
    stored = cost.end_soc_pct / 100.0 * cfg.usable_kwh
    return cost.bill_eur + cost.wear_eur - term * max(0.0, stored - reserve)


def _no_battery_bill(series: DaySeries, cfg: OptimizerConfig) -> dict:
    price_by = {p.start: p for p in series.prices}
    bill = imp = exp = 0.0
    for s in series.slots:
        grid = (series.load_by.get(s, 0.0) - series.solar_by.get(s, 0.0)) * 0.25 / 1000.0
        p = price_by.get(s)
        if grid > 0:
            imp += grid
        else:
            exp -= grid
        if p is not None:
            bill += grid * _import_price(p, cfg) if grid > 0 else grid * _export_credit(p, cfg)
    return {"bill_eur": round(bill, 3), "wear_eur": 0.0, "net_eur": round(bill, 3),
            "adjusted_eur": round(bill, 3), "import_kwh": round(imp, 3),
            "export_kwh": round(exp, 3), "discharge_kwh": 0.0, "grid_charge_kwh": 0.0,
            "switches": 0, "end_soc_pct": None}


def backtest_day(
    series: DaySeries,
    *,
    cfg: ReplayConfig,
    ocfg: OptimizerConfig | None = None,
    hysteresis_box: dict[str, HysteresisState] | None = None,
) -> BacktestDay:
    cfg = cfg.for_day(series.date)
    ocfg = ocfg or optimizer_cfg_from_replay(cfg)
    now = series.slots[0]
    day_end = series.slots[-1] + timedelta(minutes=15)
    day_prices = [p for p in series.prices if now <= p.start < day_end]
    term = terminal_value(day_prices, ocfg)

    def run(plan: Plan, solar_by: dict[datetime, float]) -> dict:
        cost = simulate_plan_cost(plan, series.prices, soc_pct=series.start_soc,
                                  load_w_by=series.load_by, solar_w_by=solar_by,
                                  cfg=ocfg, until=day_end)
        return {**cost.to_dict(), "adjusted_eur": round(_adjusted(cost, ocfg, term), 3)}

    # auto: ALLOW every slot (vendor self-consumption).
    auto_plan = Plan(created_at=now, slots=tuple(
        PlanSlot(s, BatteryIntent.ALLOW_SELF_CONSUMPTION, "auto") for s in series.slots))

    hyst_in = hysteresis_box["state"] if hysteresis_box is not None else None
    strategy, hyst_out = _resolve_strategy(
        cfg, now, series.prices, series.forecast, series.load_by, hyst_in)
    if hysteresis_box is not None:
        hysteresis_box["state"] = hyst_out
    rule_plan = build_plan(
        strategy, prices=series.prices, forecast=series.forecast, now=now,
        soc_pct=series.start_soc, winter_cfg=_winter_cfg(cfg), summer_cfg=_summer_cfg(cfg),
        load_w_by=series.load_by, adaptive_cfg=_adaptive_cfg(cfg),
    )
    fc_solar = {f.start: max(0.0, f.p50_w) for f in series.forecast}
    opt_plan = plan_optimal(series.prices, now, ocfg, soc_pct=series.start_soc,
                            load_w_by=series.load_by, solar_w_by=fc_solar)
    hind_plan = plan_optimal(series.prices, now, ocfg, soc_pct=series.start_soc,
                             load_w_by=series.load_by, solar_w_by=series.solar_by)

    actual = series.solar_by
    scen = {
        "no_battery": _no_battery_bill(series, ocfg),
        "auto": run(auto_plan, actual),
        "rule_based": run(rule_plan, actual),
        "optimizer": run(opt_plan, actual),
        "hindsight": run(hind_plan, actual),
    }
    left = round(scen["rule_based"]["adjusted_eur"] - scen["hindsight"]["adjusted_eur"], 3)
    vs = round(scen["rule_based"]["adjusted_eur"] - scen["optimizer"]["adjusted_eur"], 3)
    return BacktestDay(series.date, True, None, strategy, scen, left, vs)


def aggregate(days: list[BacktestDay]) -> dict:
    ok = [d for d in days if d.data_ok]
    totals = {
        k: round(sum(d.scenarios[k]["adjusted_eur"] for d in ok), 2) for k in SCENARIOS
    }
    return {
        "days_backtested": len(ok),
        "days_skipped": len(days) - len(ok),
        "adjusted_eur": totals,
        "money_left_on_table_eur": round(sum(d.money_left_on_table_eur or 0.0 for d in ok), 2),
        "optimizer_vs_rule_eur": round(sum(d.optimizer_vs_rule_eur or 0.0 for d in ok), 2),
        "rule_vs_auto_eur": round(totals["auto"] - totals["rule_based"], 2),
    }


def backtest_range(db_path: str, days: int, cfg: ReplayConfig) -> dict:
    conn = _ro_conn(db_path)
    try:
        row = conn.execute("SELECT max(ts) FROM raw_samples").fetchone()
        latest = _parse(row[0]) if row and row[0] else None
        if latest is None:
            return {"days": [], "aggregate": aggregate([])}
        last_date = latest.astimezone(cfg.tz).date()
        dates = [last_date - timedelta(days=i) for i in range(max(1, days))][::-1]
        out: list[BacktestDay] = []
        hyst: dict[str, HysteresisState] = {"state": HysteresisState()}
        for d in dates:
            start_iso, end_iso = _day_window(d, cfg.tz)
            raw = _query(
                conn,
                "SELECT ts, grid_power_w, solar_power_w, battery_power_w, soc_pct "
                "FROM raw_samples WHERE ts >= ? AND ts < ? ORDER BY rowid ASC",
                (start_iso, end_iso),
            )
            prices = _query(
                conn,
                "SELECT * FROM price_slots "
                "WHERE start_ts >= ? AND start_ts < ? ORDER BY start_ts ASC",
                (start_iso, _day_window(d + timedelta(days=1), cfg.tz)[1]),
            )
            forecast = _day_ahead_forecast(conn, start_iso, end_iso)
            series = day_series(raw, prices, forecast, tz=cfg.tz)
            if isinstance(series, str):
                out.append(BacktestDay(d.isoformat(), False, series, None, {}, None, None))
                continue
            out.append(backtest_day(series, cfg=cfg, hysteresis_box=hyst))
    finally:
        conn.close()
    return {"days": [d.to_dict() for d in out], "aggregate": aggregate(out)}


def format_table(result: dict) -> str:
    head = f"{'date':<11}" + "".join(f"{k:>12}" for k in SCENARIOS) + f"{'left €':>9}"
    lines = [head, "-" * len(head)]
    for d in result["days"]:
        if not d["data_ok"]:
            lines.append(f"{d['date']:<11}  skipped: {d['skip_reason']}")
            continue
        cells = "".join(f"{d['scenarios'][k]['adjusted_eur']:>12.2f}" for k in SCENARIOS)
        lines.append(f"{d['date']:<11}{cells}{d['money_left_on_table_eur']:>9.2f}")
    agg = result["aggregate"]
    lines.append("-" * len(head))
    lines.append(
        f"{agg['days_backtested']} days · money left on table (rule − hindsight) "
        f"€{agg['money_left_on_table_eur']:.2f} · optimizer would save €"
        f"{agg['optimizer_vs_rule_eur']:.2f} · rule-based vs auto €{agg['rule_vs_auto_eur']:.2f}"
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m ems.backtest",
        description="Backtest rule-based vs DP optimiser vs hindsight on recorded days "
        "(read-only).",
    )
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--db", default="ems/data/ems.sqlite")
    ap.add_argument("--tz", default="Europe/Amsterdam")
    ap.add_argument("--set", action="append", default=[], metavar="key=value",
                    help="override a setting (repeatable), e.g. --set battery.usable_kwh=10.8")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    cfg = ReplayConfig.from_settings(_parse_overrides(args.set), tz=ZoneInfo(args.tz))
    if not Path(args.db).is_file():
        print(f"backtest: database not found: {args.db}", file=sys.stderr)
        return 2
    try:
        result = backtest_range(args.db, args.days, cfg)
    except sqlite3.Error as exc:
        print(f"backtest: cannot read history from {args.db}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2) if args.json else format_table(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
