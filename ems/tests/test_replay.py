"""Historical replay optimization suite (backlog B-77).

Every scenario's cost/energy is HAND-COMPUTED in the comments so a math drift fails loudly. The
canned days are pure functions of grid/solar/price, so the identities are exact (no floats fuzz
beyond 1e-9). Two synthetic days are used:

  * SUMMER-ish day (`_solar_day`): flat 500 W load, a midday 2 kW solar block (10:00–14:00 =
    16 slots), cheap night / expensive evening prices. Exercises no_battery + auto self-use.
  * WINTER arbitrage day (`_winter_day`): flat 1 kW load, NO solar, cheap night + a 0.50 €/kWh
    evening peak. Auto can't help (nothing to store), so the planner strictly beats it.

Battery model for the exact tests: usable 10 kWh, ±4 kW, reserve 0%, round-trip η = 1.0 (lossless
→ clean arithmetic), start SoC 0%. All timestamps UTC so a local day = a UTC day = 96 slots.
"""

import asyncio
import json
import os
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from ems.domain import BatteryIntent, RawSample
from ems.economics import EconomicSnapshot
from ems.load_model import reconstruct
from ems.planner.load_profile import build_load_profile
from ems.planner.projection import BatteryModel, mark_floor_holds, project_energy
from ems.planner.schedule import SLOT, Plan, PlanSlot
from ems.planner.strategy import HysteresisState
from ems.replay import (
    ReplayConfig,
    _aggregate,
    _resolve_strategy,
    main,
    replay_day,
    replay_range,
)
from ems.sources.forecast import ForecastSlot
from ems.sources.prices import PriceSlot
from ems.storage.history import HistoryStore

UTZ = ZoneInfo("UTC")
DAY = datetime(2026, 1, 15, 0, 0, tzinfo=UTC)  # a winter day (Jan) — season resolves to winter

# Lossless 10 kWh / ±4 kW pack at the device SoC floor (#245: settings min 5%), so the
# kWh/€ arithmetic below stays exact against effective_settings.
_BASE = {
    "battery.usable_kwh": 10.0,
    "battery.max_charge_w": 4000.0,
    "battery.max_discharge_w": 4000.0,
    "battery.min_reserve_soc": 5.0,
    "planner.round_trip_efficiency": 1.0,
    # Hand-computed costs below assume saldering credit; pin so E-11's product default
    # (spot_minus_tax) does not rewrite every identity. Spot-minus-tax has its own tests.
    "prices.export_price_model": "net_metering",
}


def _cfg(**overrides) -> ReplayConfig:
    return ReplayConfig.from_settings({**_BASE, **overrides}, tz=UTZ)


def _hour(i: int) -> int:
    return i // 4  # slot index (0..95) → hour of day


def _raw_day(load_w, solar_of_slot, *, soc=0.0, day=DAY):
    """96 raw rows on a 15-min grid. Setting battery=0 makes the reconstructed load = grid+solar =
    `load_w` exactly (grid = load − solar), and solar is carried straight through."""
    rows = []
    for i in range(96):
        ts = (day + timedelta(minutes=15 * i)).isoformat()
        s = solar_of_slot(i)
        rows.append(
            {
                "ts": ts,
                "grid_power_w": load_w - s,
                "solar_power_w": s,
                "battery_power_w": 0.0,
                "ev_power_w": 0.0,
                "soc_pct": soc,
            }
        )
    return rows


def _price_day(price_of_slot, *, day=DAY):
    return [
        {"start_ts": (day + timedelta(minutes=15 * i)).isoformat(), "eur_per_kwh": price_of_slot(i)}
        for i in range(96)
    ]


# --- day builders ---------------------------------------------------------------------------------
def _solar_of_slot(i):  # 2 kW block over hours 10–13 (10:00–14:00), else dark
    return 2000.0 if 10 <= _hour(i) < 14 else 0.0


def _price_of_slot(i):  # cheap night, day, expensive evening, cheap late
    h = _hour(i)
    if h < 6:
        return 0.10
    if 6 <= h < 18:
        return 0.20
    if 18 <= h < 22:
        return 0.40
    return 0.15


def _solar_day(soc=0.0):
    return _raw_day(500.0, _solar_of_slot, soc=soc), _price_day(_price_of_slot)


def _winter_price(i):  # 0.10 night(0-5) · 0.20 midday(6-16) · 0.50 peak(17-20) · 0.15 late(21-23)
    h = _hour(i)
    if h < 6:
        return 0.10
    if 17 <= h < 21:
        return 0.50
    if 21 <= h:
        return 0.15
    return 0.20


def _winter_day(soc=0.0):
    return _raw_day(1000.0, lambda i: 0.0, soc=soc), _price_day(_winter_price)


def test_load_profile_hour_vs_quarter_replay_mae():
    """Replay a held-out day of 15-minute load after six training days with one short peak."""
    train = []
    for days_before in range(6, 0, -1):
        day = DAY - timedelta(days=days_before)
        raw = _raw_day(200.0, lambda i: 0.0, day=day)
        raw[72]["grid_power_w"] = 1200.0  # 18:00 quarter only
        train.extend({"ts": r["ts"], "non_ev_load_w": r["grid_power_w"]} for r in raw)
    held_out = _raw_day(200.0, lambda i: 0.0)
    held_out[72]["grid_power_w"] = 1200.0
    assert replay_day(held_out, _price_day(_winter_price), [], cfg=_cfg()).data_ok
    profile = build_load_profile(train, UTZ, enhanced=True, as_of=DAY)
    actual = [(datetime.fromisoformat(r["ts"]), r["grid_power_w"]) for r in held_out]
    hour_mae = sum(abs(profile.expected_w(t) - load) for t, load in actual) / len(actual)
    quarter_mae = sum(
        abs(profile.expected_w(t, resolution="quarter") - load) for t, load in actual
    ) / len(actual)
    assert hour_mae == pytest.approx(15.625)
    assert quarter_mae == 0.0


def _fc_day(p50_of_slot, *, day=DAY):
    """96 day-ahead forecast rows (forecast_snapshots shape) with p10=p50=p90=p50_of_slot(i)."""
    out = []
    for i in range(96):
        w = p50_of_slot(i)
        out.append(
            {
                "issued_date": (day - timedelta(days=1)).date().isoformat(),
                "start": (day + timedelta(minutes=15 * i)).isoformat(),
                "p10_w": w,
                "p50_w": w,
                "p90_w": w,
            }
        )
    return out


def _ledger_rows(p50_of_slot, *, day=DAY, canonical: int = 1):
    """96 canonical prediction-ledger solar rows (the live forecast source)."""
    issued_at = (day - timedelta(days=1)).replace(hour=18).isoformat()
    rows = []
    for i in range(96):
        w = float(p50_of_slot(i))
        target = (day + timedelta(minutes=15 * i)).isoformat()
        rows.append((issued_at, "solar", target, w, w, w, "test", None, None, canonical))
    return rows


async def _seed_day(store: HistoryStore, raw, prices, *, forecast_p50=None, day=DAY):
    """Write one synthetic day (raw + prices + optional canonical ledger forecast) into `store`."""
    for r in raw:
        sample = RawSample(
            grid_power_w=r["grid_power_w"],
            solar_power_w=r["solar_power_w"],
            battery_power_w=r["battery_power_w"],
            ev_power_w=r["ev_power_w"],
            soc_pct=r["soc_pct"],
        )
        await store.record(r["ts"], sample, reconstruct(sample))
    await store.upsert_price_slots([(p["start_ts"], p["eur_per_kwh"]) for p in prices])
    if forecast_p50 is not None:
        await store.ledger_append(_ledger_rows(forecast_p50, day=day))


# --- 1. no_battery exact cost ---------------------------------------------------------------------
def test_no_battery_exact_cost():
    raw, prices = _solar_day()
    day = replay_day(raw, prices, [], cfg=_cfg())
    assert day.data_ok and day.slots == 96
    nb = day.scenarios["no_battery"]
    # 80 non-solar slots import 500 W (0.125 kWh each) = 10.0 kWh; 16 solar slots export 1500 W
    # (0.375 kWh each) = 6.0 kWh.
    assert abs(nb.import_kwh - 10.0) < 1e-9
    assert abs(nb.export_kwh - 6.0) < 1e-9
    assert nb.cycles_kwh == 0.0 and nb.reserve_breaches == 0 and nb.switches == 0
    # Import cost: 24 night@0.10 + 32 day@0.20 + 16 eve@0.40 + 8 late@0.15, each 0.125 kWh
    #   = 0.30 + 0.80 + 0.80 + 0.15 = 2.05
    # Export credit (net_metering = full price): 6.0 kWh @0.20 = 1.20  →  cost 2.05 − 1.20 = 0.85
    assert abs(nb.cost_eur - 0.85) < 1e-9


# --- 2. auto self-use stores surplus + cuts evening import ----------------------------------------
def test_auto_selfuse_stores_surplus_and_cuts_evening_import():
    raw, prices = _solar_day()
    auto = replay_day(raw, prices, [], cfg=_cfg()).scenarios["auto_selfuse"]
    # Night (slots 0–39) can't discharge (SoC starts 0) → 40×0.125 = 5.0 kWh imported.
    # Solar (slots 40–55): 1500 W surplus stored → SoC 0 → 6.0 kWh, grid 0 (no export).
    # After solar (slots 56–95): 500 W deficit served from the 6.0 kWh pack → grid 0 (no import).
    assert abs(auto.import_kwh - 5.0) < 1e-9
    assert abs(auto.export_kwh - 0.0) < 1e-9
    assert abs(auto.cycles_kwh - 5.0) < 1e-9  # 40 evening slots × 0.125 kWh discharged
    # Import cost only over slots 0–39: 24@0.10 + 16@0.20, each 0.125 → 0.30 + 0.40 = 0.70
    assert abs(auto.cost_eur - 0.70) < 1e-9
    # It strictly beats no-battery (0.85) by soaking free solar into the evening.
    assert auto.cost_eur < 0.85


# --- 3. planner beats-or-ties auto on an arbitrage-friendly day -----------------------------------
def test_planner_beats_auto_on_winter_arbitrage_day():
    raw, prices = _winter_day()
    day = replay_day(raw, prices, [], cfg=_cfg(**{"strategy.mode": "winter"}))
    assert day.data_ok and day.strategy == "winter"
    auto = day.scenarios["auto_selfuse"]
    planner = day.scenarios["planner"]
    # No solar + SoC 0 → auto never charges, so it ties the no-battery meter (24 kWh × its price).
    assert abs(auto.cost_eur - day.scenarios["no_battery"].cost_eur) < 1e-9
    # The planner grid-charges the cheap night and discharges the 0.50 €/kWh peak → cheaper.
    assert planner.cost_eur <= auto.cost_eur + 1e-9
    assert planner.cost_eur < auto.cost_eur  # genuinely arbitraged, not just tied
    assert planner.switches > 0  # it changed intent across the day (charge / hold / discharge)


# --- 4. reserve-breach detection ------------------------------------------------------------------
def test_reserve_breach_counted_when_soc_forced_below_reserve():
    # Start SoC 20 %, reserve 50 %, no solar: the pack can never rise (no surplus) and can't
    # discharge below reserve (it's already under) → every slot's end-of-slot SoC is a breach.
    raw, prices = _winter_day(soc=20.0)
    day = replay_day(raw, prices, [], cfg=_cfg(**{"battery.min_reserve_soc": 50.0}))
    auto = day.scenarios["auto_selfuse"]
    assert auto.reserve_breaches == day.slots == 96
    # no_battery has no pack → no reserve concept → zero breaches.
    assert day.scenarios["no_battery"].reserve_breaches == 0


# --- 5. low-coverage day is skipped with a reason -------------------------------------------------
def test_low_coverage_day_skipped_with_reason():
    raw, prices = _solar_day()
    # Keep only 10 of 96 slots of load → well below the 80 % floor.
    day = replay_day(raw[:10], prices, [], cfg=_cfg())
    assert day.data_ok is False
    assert day.skip_reason and "coverage" in day.skip_reason
    assert day.scenarios == {}
    assert day.strategy is None


def test_low_price_coverage_day_skipped():
    raw, prices = _solar_day()
    day = replay_day(raw, prices[:10], [], cfg=_cfg())  # full load, sparse prices
    assert day.data_ok is False
    assert "price coverage" in day.skip_reason


# --- 6. export credited via export_value under spot_minus_tax (numeric identity) ------------------
def test_export_credited_under_spot_minus_tax():
    raw, prices = _solar_day()
    cfg = _cfg(
        **{"prices.export_price_model": "spot_minus_tax", "prices.energy_tax_eur_per_kwh": 0.12}
    )
    nb = replay_day(raw, prices, [], cfg=cfg).scenarios["no_battery"]
    # Same 2.05 import cost. Export credit now (price − tax) = 0.20 − 0.12 = 0.08 per kWh:
    #   6.0 kWh × 0.08 = 0.48  →  cost 2.05 − 0.48 = 1.57  (vs 0.85 under net_metering).
    # (0.12, not the old 0.13 default: a stored 0.13 is migrated to the 2027 tax.)
    assert abs(nb.cost_eur - 1.57) < 1e-9
    assert abs(nb.export_kwh - 6.0) < 1e-9
    # It differs deterministically from explicit net_metering credit.
    nb_net = replay_day(
        raw, prices, [], cfg=_cfg(**{"prices.export_price_model": "net_metering"})
    ).scenarios["no_battery"]
    assert nb.cost_eur > nb_net.cost_eur


@pytest.mark.parametrize(
    ("model", "price", "tax", "fixed", "fee"),
    [
        ("net_metering", 0.20, 0.12, 0.01, 0.00),
        ("net_metering", -0.05, 0.12, 0.01, 0.03),
        ("spot_minus_tax", 0.20, 0.12, 0.01, 0.02),
        ("spot_minus_tax", -0.05, 0.1065, 0.01, 0.00),
        ("fixed", 0.20, 0.12, 0.01, 0.03),
        ("fixed", -0.05, 0.12, 0.04, 0.00),
    ],
)
def test_replay_export_valuation_matches_economic_snapshot(model, price, tax, fixed, fee):
    cfg = _cfg(
        **{
            "prices.export_price_model": model,
            "prices.energy_tax_eur_per_kwh": tax,
            "prices.fixed_feed_in_eur_per_kwh": fixed,
            "grid_fees.export_fee_eur_per_kwh": fee,
        }
    )
    expected = EconomicSnapshot.from_replay_config(cfg, raw_price_eur_per_kwh=price).export_credit()
    # The replay's configured valuation and the shared snapshot must remain identical for
    # every supported model, including negative prices and export fees.
    assert expected == pytest.approx(
        EconomicSnapshot(
            import_price_eur_per_kwh=price,
            export_price_eur_per_kwh=price - fee,
            raw_price_eur_per_kwh=price,
            export_model=model,
            energy_tax_eur_per_kwh=tax,
            fixed_feed_in_eur_per_kwh=fixed,
            export_fee_eur_per_kwh=fee,
        ).export_credit()
    )


def test_replay_cost_includes_export_fee_end_to_end():
    raw, prices = _solar_day()
    cfg = _cfg(
        **{
            "prices.export_price_model": "spot_minus_tax",
            "prices.energy_tax_eur_per_kwh": 0.12,
            "grid_fees.export_fee_eur_per_kwh": 0.02,
        }
    )
    result = replay_day(raw, prices, [], cfg=cfg).scenarios["no_battery"]
    # Baseline spot-minus-tax cost is 1.57; six exported kWh incur an additional
    # 0.02 €/kWh export fee, so the replay total must be 1.69.
    assert result.cost_eur == pytest.approx(1.69)


# --- 7. A/B override changes the result deterministically -----------------------------------------
def test_ab_override_changes_planner_cost(tmp_path):
    db = str(tmp_path / "ems.sqlite")

    async def seed():
        store = HistoryStore(db)
        await store.init()
        raw, prices = _winter_day()
        # Zero day-ahead solar (honest winter commitment) — range replay requires forecast coverage.
        await _seed_day(store, raw, prices, forecast_p50=lambda _i: 0.0)

    asyncio.run(seed())

    cfg_a = _cfg(**{"strategy.mode": "winter"})
    # Config B: enormous wear cost → break-even exceeds every price → the planner won't arbitrage,
    # so it ties the auto/no-battery floor. Deterministically dearer than A.
    cfg_b = _cfg(**{"strategy.mode": "winter", "planner.degradation_eur_per_kwh": 0.50})

    result = replay_range(db, 1, cfg_a, cfg_b=cfg_b)
    assert len(result.days) == 1 and result.days[0].data_ok
    a_cost = result.days[0].scenarios["planner"].cost_eur
    b_cost = result.days_b[0].scenarios["planner"].cost_eur
    assert a_cost < b_cost  # A arbitrages, B is throttled off → A is cheaper
    agg = result.aggregate
    assert "cfg_b" in agg
    assert abs(agg["planner_vs_auto_eur"] - (agg["auto_cost_eur"] - agg["planner_cost_eur"])) < 1e-9
    # B ties the vendor-auto floor (no arbitrage).
    assert abs(b_cost - result.days[0].scenarios["auto_selfuse"].cost_eur) < 1e-9
    assert agg["cfg_b"]["delta_vs_a_eur"] < 0  # A cheaper ⇒ B − A > 0 ⇒ (A − B) < 0


# --- 8. CLI end-to-end against a seeded read-only DB ----------------------------------------------
def test_cli_table_and_json_against_seeded_db(tmp_path, capsys):
    db = str(tmp_path / "ems.sqlite")

    async def seed():
        store = HistoryStore(db)
        await store.init()
        raw, prices = _winter_day()
        await _seed_day(store, raw, prices, forecast_p50=lambda _i: 0.0)

    asyncio.run(seed())

    # Table form.
    rc = main(["--days", "1", "--db", db, "--tz", "UTC", "--set", "strategy.mode=winter"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "planner €" in out and "TOTAL" in out and "2026-01-15" in out

    # JSON form parses and carries the aggregate + a planner scenario.
    rc = main(["--days", "1", "--db", db, "--tz", "UTC", "--json", "--set", "strategy.mode=winter"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["aggregate"]["days_replayed"] == 1
    assert "planner_vs_auto_eur" in payload["aggregate"]
    assert payload["days"][0]["scenarios"]["planner"]["cost_eur"] is not None


# --- 9. read-only: a replay never writes the DB ---------------------------------------------------
def test_replay_never_writes_db(tmp_path):
    db = str(tmp_path / "ems.sqlite")

    async def seed():
        store = HistoryStore(db)
        await store.init()
        raw, prices = _winter_day()
        await _seed_day(store, raw, prices, forecast_p50=lambda _i: 0.0)

    asyncio.run(seed())

    before = os.path.getmtime(db)
    replay_range(db, 3, _cfg(**{"strategy.mode": "winter"}))
    # The file is untouched (mode=ro would raise on any write anyway).
    assert os.path.getmtime(db) == before


# --- 10. issue #132: range replay reads forecast_ledger (not deprecated forecast_snapshots) -------
def test_replay_range_planner_uses_forecast_ledger_when_snapshots_empty(tmp_path):
    """AC1/AC3 (#132): the Insights/counterfactual path must feed the planner the canonical
    prediction-ledger forecast. With snapshots empty (the post-deprecation reality) and a
    deliberately WRONG ledger forecast, planner cost must match an in-memory replay that got that
    same forecast — and must DIFFER from a planner that saw no forecast at all."""
    db = str(tmp_path / "ems.sqlite")
    raw, prices = _solar_day()
    # Phantom all-day solar the live day never had — forces the planner off the empty-forecast path.
    phantom = lambda i: 3000.0 if 6 <= _hour(i) < 18 else 0.0  # noqa: E731

    async def seed():
        store = HistoryStore(db)
        await store.init()
        await _seed_day(store, raw, prices, forecast_p50=phantom)
        # Prove the deprecated table stayed empty (recorder no longer writes it).
        assert (
            await store.forecasts_between(DAY.isoformat(), (DAY + timedelta(days=1)).isoformat())
            == []
        )

    asyncio.run(seed())

    ranged = replay_range(db, 1, _cfg())
    assert len(ranged.days) == 1 and ranged.days[0].data_ok
    with_fc = replay_day(raw, prices, _fc_day(phantom), cfg=_cfg())
    without_fc = replay_day(raw, prices, [], cfg=_cfg())
    ranged_cost = ranged.days[0].scenarios["planner"].cost_eur
    assert ranged_cost is not None
    assert abs(ranged_cost - with_fc.scenarios["planner"].cost_eur) < 1e-9
    # The bug this catches: reading empty forecast_snapshots made range == without_fc.
    assert abs(ranged_cost - without_fc.scenarios["planner"].cost_eur) > 1e-6


def test_replay_range_skips_day_when_forecast_missing(tmp_path):
    """AC4 (#132): a day with load+prices but no day-ahead solar forecast is skipped — never a
    silent planner comparison that assumed a blank sky."""
    db = str(tmp_path / "ems.sqlite")

    async def seed():
        store = HistoryStore(db)
        await store.init()
        raw, prices = _winter_day()
        await _seed_day(store, raw, prices, forecast_p50=None)  # deliberately no ledger rows

    asyncio.run(seed())

    result = replay_range(db, 1, _cfg(**{"strategy.mode": "winter"}))
    assert len(result.days) == 1
    day = result.days[0]
    assert day.data_ok is False
    assert day.skip_reason and "forecast coverage" in day.skip_reason
    assert day.scenarios == {}
    assert result.aggregate["days_replayed"] == 0
    assert result.aggregate["days_skipped"] == 1


def test_resolve_strategy_threads_hysteresis_across_days():
    # B-15: replay's _resolve_strategy dampens the season the same way the live app does. Start
    # committed to winter, then feed a strong-surplus (summer-leaning) forecast on three
    # consecutive days: the switch to summer must not land until the 3rd day (hysteresis_days=3).
    cfg = _cfg()  # strategy.mode defaults to auto, hysteresis_days=3
    assert cfg.strategy == "auto" and cfg.hysteresis_days == 3
    state = HysteresisState(committed="winter", last_day="2026-02-28")
    seen = []
    for day_offset in range(3):
        d = datetime(2026, 3, 1 + day_offset, 12, tzinfo=UTC)
        # Sunny forecast (high surplus) + a tiny price spread → the raw pick leans summer.
        fc = [
            ForecastSlot(d + i * timedelta(minutes=15), 3000.0, 3000.0, 3000.0) for i in range(96)
        ]
        prices = [PriceSlot(d + i * timedelta(minutes=15), 0.20) for i in range(96)]
        strat, state = _resolve_strategy(cfg, d, prices, fc, {}, state)
        seen.append(strat)
    assert seen == ["winter", "winter", "summer"]  # held two days, switched on the third


def test_replay_hysteresis_matches_live_same_day_tick_semantics():
    """Replay may evaluate multiple snapshots in a day; transient agreement preserves the run."""
    cfg = _cfg()
    d = datetime(2026, 3, 1, 12, tzinfo=UTC)
    state = HysteresisState(committed="winter", last_day="2026-02-28")
    sunny = [ForecastSlot(d + i * timedelta(minutes=15), 3000.0, 3000.0, 3000.0) for i in range(96)]
    flat = [ForecastSlot(d + i * timedelta(minutes=15), 0.0, 0.0, 0.0) for i in range(96)]
    prices = [PriceSlot(d + i * timedelta(minutes=15), 0.20) for i in range(96)]
    _, state = _resolve_strategy(cfg, d, prices, sunny, {}, state)
    assert state.count == 1
    _, state = _resolve_strategy(cfg, d, prices, flat, {}, state)  # same-day transient agreement
    assert state.pending == "summer" and state.count == 1


# --- oracle scenario (perfect-solar ceiling) ------------------------------------------------------
def test_oracle_matches_planner_when_the_forecast_is_perfect():
    # Feed the planner a forecast that EQUALS the actual solar (p10=p50=p90=actual). The oracle
    # builds with the actual solar too, so both build the identical plan → identical cost. This
    # pins that the oracle reuses the same plan+simulate machinery, only swapping the forecast.
    raw, prices = _solar_day()
    fc = _fc_day(_solar_of_slot)
    day = replay_day(raw, prices, fc, cfg=_cfg())
    assert day.data_ok and "oracle" in day.scenarios
    pl = day.scenarios["planner"].cost_eur
    orc = day.scenarios["oracle"].cost_eur
    assert pl is not None and orc is not None
    assert abs(orc - pl) < 1e-9


def test_oracle_headroom_is_wired_into_the_aggregate():
    # A day whose recorded forecast is WRONG (claims a big all-day solar block that never happens)
    # → the planner counts on solar it won't get; the oracle sees the truth. The aggregate must
    # expose oracle_cost_eur and oracle_headroom_eur == planner_cost − oracle_cost.
    raw, prices = _winter_day()  # 1 kW load, NO actual solar
    fc = _fc_day(lambda i: 3000.0 if 6 <= _hour(i) < 17 else 0.0)  # phantom midday solar
    day = replay_day(raw, prices, fc, cfg=_cfg(**{"strategy.mode": "winter"}))
    agg = _aggregate([day], None)
    assert "oracle_cost_eur" in agg and "oracle_headroom_eur" in agg
    pl = day.scenarios["planner"].cost_eur
    orc = day.scenarios["oracle"].cost_eur
    assert agg["oracle_headroom_eur"] == round(pl - orc, 4)
    # Perfect solar can never make the SAME strategy pay MORE here: oracle ≤ planner (headroom ≥ 0).
    assert orc <= pl + 1e-9


# --- #131: day_vs_auto shares AUTO trajectory with replay; prices via finance fees --------------

def test_day_vs_auto_auto_trajectory_matches_replay_auto_selfuse_energy():
    """AUTO kWh from `day_vs_auto` must match replay `auto_selfuse` (same battery model math).

    Costs may differ: finance prices with EconomicSnapshot + import fee; replay uses raw spot.
    """
    from ems.finance import day_vs_auto

    raw, prices = _solar_day()
    # Lossless η=1.0 in replay cfg; day_vs_auto fixes η=0.90 — use a day that starts with SoC so
    # both can store midday surplus. Compare energy by re-simulating with η=0.90 in replay too.
    cfg = _cfg(**{
        "planner.round_trip_efficiency": 0.90,
        "battery.min_reserve_soc": 5.0,
        "battery.usable_kwh": 10.0,
    })
    # Start SoC 0 — same as _solar_day default.
    auto = replay_day(raw, prices, [], cfg=cfg).scenarios["auto_selfuse"]
    vs = day_vs_auto(
        raw, prices, day="2026-01-15",
        usable_kwh=10.0, max_charge_w=4000.0, max_discharge_w=4000.0,
        min_reserve_soc=5.0, degradation_eur_per_kwh=0.0,
        export_price_model="net_metering",
    )
    assert vs.has_sim and vs.auto_grid_cost_eur is not None
    # Replay cost uses raw spot (no import fee); finance path with fee=0 + net_metering should
    # match auto grid cost when wear=0 (degradation 0) and η matches.
    assert abs(vs.auto_grid_cost_eur - auto.cost_eur) < 1e-6
    # With the 5% device floor both paths share, AUTO still imports ~5 kWh on this solar day.
    assert abs(auto.import_kwh - 5.0) < 0.1


def test_day_vs_auto_includes_import_fee_replay_cost_misses():
    # AC #131: simulation priced via finance EconomicSnapshot — import fee raises AUTO cost;
    # replay's ScenarioResult.cost_eur does not add import_fee.
    from ems.finance import day_vs_auto

    raw, prices = _solar_day()
    cfg = _cfg(**{
        "planner.round_trip_efficiency": 0.90,
        "battery.min_reserve_soc": 5.0,
        "battery.usable_kwh": 10.0,
    })
    auto = replay_day(raw, prices, [], cfg=cfg).scenarios["auto_selfuse"]
    vs = day_vs_auto(
        raw, prices, day="2026-01-15",
        usable_kwh=10.0, max_charge_w=4000.0, max_discharge_w=4000.0,
        min_reserve_soc=5.0, degradation_eur_per_kwh=0.0,
        price_includes_all_fees=False, import_fee_eur_per_kwh=0.10,
    )
    assert vs.auto_grid_cost_eur is not None and auto.cost_eur is not None
    assert vs.auto_grid_cost_eur > auto.cost_eur + 0.01  # fee visibly increases finance-priced cost


def _charge_kwh(plan) -> float:
    from ems.planner.budgets import planned_grid_charge_kwh

    return planned_grid_charge_kwh(plan, 1.0, tz=UTZ)


def test_replay_under_cap_day_spend_unchanged_and_over_cap_day_clamped():
    """AC6 stand-in when ems/data/ems.sqlite is absent: no replayed day above 12 kWh,
    and a day that already buys under 12 kWh keeps the same planner spend."""
    from ems.planner.strategy import build_plan
    from ems.replay import _adaptive_cfg, _summer_cfg, _winter_cfg

    raw, prices = _winter_day()
    capped = replay_day(raw, prices, [], cfg=_cfg())
    loose = replay_day(raw, prices, [], cfg=_cfg(**{"planner.max_daily_grid_charge_kwh": 40}))
    assert capped.data_ok and loose.data_ok
    assert capped.scenarios["planner"].cost_eur == pytest.approx(
        loose.scenarios["planner"].cost_eur,
    )

    # Negative-price soak across a long cheap block would buy well over 12 kWh uncapped.
    soak_prices = _price_day(lambda i: -0.05 if _hour(i) < 20 else 0.80)
    soak_raw = _raw_day(1000.0, lambda _i: 0.0)
    tight = _cfg(**{"planner.negative_price_soak": True, "planner.max_daily_grid_charge_kwh": 12})
    wide = _cfg(**{"planner.negative_price_soak": True, "planner.max_daily_grid_charge_kwh": 40})
    for cfg in (tight, wide):
        day = replay_day(soak_raw, soak_prices, [], cfg=cfg)
        assert day.data_ok
        slots = [
            PriceSlot(
                start=datetime.fromisoformat(p["start_ts"]),
                eur_per_kwh=p["eur_per_kwh"],
            )
            for p in soak_prices
        ]
        plan = build_plan(
            "winter", prices=slots, forecast=[], now=DAY, soc_pct=0.0,
            winter_cfg=_winter_cfg(cfg), summer_cfg=_summer_cfg(cfg),
            load_w_by={s.start: 1000.0 for s in slots}, adaptive_cfg=_adaptive_cfg(cfg),
        )
        assert _charge_kwh(plan) <= cfg.max_daily_grid_charge_kwh + 1e-6
    assert _charge_kwh(build_plan(
        "winter",
        prices=[
            PriceSlot(start=datetime.fromisoformat(p["start_ts"]), eur_per_kwh=p["eur_per_kwh"])
            for p in soak_prices
        ],
        forecast=[], now=DAY, soc_pct=0.0,
        winter_cfg=_winter_cfg(wide), summer_cfg=_summer_cfg(wide),
        load_w_by={
            datetime.fromisoformat(p["start_ts"]): 1000.0 for p in soak_prices
        },
        adaptive_cfg=_adaptive_cfg(wide),
    )) > 12.0


def test_replay_canned_days_stay_within_the_shared_cycle_budget():
    """AC5: 14 canned winter days, no planned local day above planner.max_cycles_per_day.

    A 14-day replay on the production database is a manual post-merge check.
    """
    from ems.planner.budgets import plan_day_efc
    from ems.planner.strategy import build_plan
    from ems.replay import _adaptive_cfg, _summer_cfg, _winter_cfg

    cfg = _cfg()
    limit = 1.5
    for offset in range(14):
        day = DAY + timedelta(days=offset)
        raw = _raw_day(1000.0, lambda _i: 0.0, day=day)
        prices = _price_day(_winter_price, day=day)
        result = replay_day(raw, prices, [], cfg=cfg)
        assert result.data_ok, result.skip_reason
        assert result.scenarios["planner"].cycles_kwh <= limit * cfg.usable_kwh + 1e-6
        slots = [
            PriceSlot(start=datetime.fromisoformat(p["start_ts"]), eur_per_kwh=p["eur_per_kwh"])
            for p in prices
        ]
        plan = build_plan(
            "winter", prices=slots, forecast=[], now=day, soc_pct=0.0,
            winter_cfg=_winter_cfg(cfg), summer_cfg=_summer_cfg(cfg),
            load_w_by={s.start: 1000.0 for s in slots}, adaptive_cfg=_adaptive_cfg(cfg),
        )
        efc = plan_day_efc(
            plan, cfg.usable_kwh,
            round_trip_efficiency=cfg.round_trip_efficiency,
            charge_fallback_w=cfg.max_charge_w, tz=UTZ,
        )
        assert efc
        assert max(efc.values()) <= limit + 1e-6


def test_marked_floor_hold_at_reserve_passes_validator():
    """#312 AC4: floor-hold post-pass on a synthetic at-floor slot stays validator-clean."""
    from ems.planner.validator import validate_plan as vp

    floor = 5.0
    slot = PlanSlot(DAY + 18 * SLOT, BatteryIntent.DISCHARGE_FOR_LOAD, "evening peak")
    plan = Plan(created_at=DAY, slots=(slot,), strategy="winter")
    model = BatteryModel(
        usable_kwh=10.0, max_charge_w=4000.0, max_discharge_w=4000.0,
        round_trip_efficiency=1.0, reserve_soc_pct=floor,
    )
    proj = project_energy(
        plan.slots, start_soc_pct=floor, solar_w_by={}, load_w_by={slot.start: 1000.0},
        model=model,
    )
    marked = mark_floor_holds(plan, proj, floor, start_soc_pct=floor)
    v = vp(
        marked, soc_pct=floor, min_reserve_soc=floor, data_quality="complete",
    )
    assert v.ok
    assert not any(f.severity == "unsafe" for f in v.findings)


def test_replay_14_winter_days_keep_more_energy_for_18():
    """#326 AC4: 14 winter days — fewer evenings under floor+1 kWh, no extra breaches.

    Savings versus the pre-#326 baseline are +50.273855 EUR. Since the
    window-shape choice (V5) the night valley (€0.05) serves the €0.40 morning peak and a
    midday (€0.12) refill tops the pack up for the €0.45 evening, instead of one night fill
    that held the morning on grid power. Buys are capped at pack headroom, so the 12 kWh
    daily cap is no longer spent on slots that cannot store anything; SoC entering 18:00
    is the full 10 kWh.
    Before-figures were measured on this fixture with the pre-#326 planner.
    """
    import json
    from pathlib import Path

    from ems.planner.strategy import build_plan
    from ems.replay import _adaptive_cfg, _summer_cfg, _winter_cfg

    spec = json.loads(Path("ems/tests/fixtures/evening_reserve_14d.json").read_text())
    ams = ZoneInfo(spec["tz"])
    prices_by_hour = {int(h): v for h, v in spec["prices_eur_by_local_hour"].items()}
    load_w = float(spec["load_w"])
    soc = float(spec["start_soc_pct"])
    usable = float(spec["usable_kwh"])
    floor = float(spec["reserve_soc_pct"])
    cfg = ReplayConfig.from_settings({
        "battery.usable_kwh": usable,
        "battery.max_charge_w": spec["max_charge_w"],
        "battery.max_discharge_w": spec["max_discharge_w"],
        "battery.min_reserve_soc": floor,
        "planner.round_trip_efficiency": spec["round_trip_efficiency"],
        "strategy.mode": "winter",
        "prices.export_price_model": "net_metering",
    }, tz=ams)
    first = datetime.fromisoformat(spec["first_date"]).replace(tzinfo=ams)
    below = 0
    breaches = 0
    planner_cost = 0.0
    auto_cost = 0.0
    model = BatteryModel(
        usable_kwh=usable, max_charge_w=spec["max_charge_w"],
        max_discharge_w=spec["max_discharge_w"],
        round_trip_efficiency=spec["round_trip_efficiency"],
        reserve_soc_pct=floor,
    )
    for offset in range(int(spec["days"])):
        day = first + timedelta(days=offset)
        raw, price_rows, price_slots = [], [], []
        for i in range(96):
            start = day + timedelta(minutes=15 * i)
            raw.append({
                "ts": start.isoformat(),
                "grid_power_w": load_w,
                "solar_power_w": 0.0,
                "battery_power_w": 0.0,
                "ev_power_w": 0.0,
                "soc_pct": soc,
            })
            price = prices_by_hour[start.hour]
            price_rows.append({"start_ts": start.isoformat(), "eur_per_kwh": price})
            price_slots.append(PriceSlot(start=start, eur_per_kwh=price))
        result = replay_day(raw, price_rows, [], cfg=cfg)
        assert result.data_ok, result.skip_reason
        breaches += result.scenarios["planner"].reserve_breaches
        planner_cost += result.scenarios["planner"].cost_eur
        auto_cost += result.scenarios["auto_selfuse"].cost_eur
        load_by = {s.start: load_w for s in price_slots}
        plan = build_plan(
            "winter", prices=price_slots, forecast=[], now=day, soc_pct=soc,
            winter_cfg=_winter_cfg(cfg), summer_cfg=_summer_cfg(cfg),
            load_w_by=load_by, adaptive_cfg=_adaptive_cfg(cfg),
        )
        proj = project_energy(
            plan.slots, start_soc_pct=soc, solar_w_by={}, load_w_by=load_by,
            model=model, charge_target_soc_pct=plan.target_soc,
        )
        entering = next(
            p for p in proj
            if p.start.astimezone(ams).hour == 17 and p.start.astimezone(ams).minute == 45
        )
        soc_kwh = entering.soc_pct / 100.0 * usable
        assert soc_kwh == spec["expected_after_326"]["soc_kwh_at_18"]
        if soc_kwh < floor / 100.0 * usable + 1.0:
            below += 1
    before = spec["baseline_before_326"]
    after = spec["expected_after_326"]
    savings = auto_cost - planner_cost
    assert below == after["days_soc_18_below_floor_plus_1kwh"]
    assert below < before["days_soc_18_below_floor_plus_1kwh"]
    assert breaches == after["reserve_breaches"]
    assert breaches <= before["reserve_breaches"]
    assert planner_cost == after["planner_cost_eur"]
    assert auto_cost == after["auto_cost_eur"]
    assert savings == after["savings_eur"]
    assert round(savings - before["savings_eur"], 6) == after["savings_difference_eur"]


def test_fourteen_day_replay_shared_buy_ceiling_keeps_winter_numbers():
    """#327 AC4: winter replay kWh, savings and reserve breaches stay on the pre-helper figures.

    Summer-strategy (adaptive) on the same wide spread must not buy more or add breaches.
    Exact adaptive figures are locked once measured; the inequalities are the acceptance.
    """
    from ems.planner.budgets import planned_grid_charge_kwh
    from ems.planner.strategy import build_plan
    from ems.replay import _adaptive_cfg, _summer_cfg, _winter_cfg

    def totals(cfg):
        cost_p = cost_a = breaches = bought = 0.0
        for offset in range(14):
            day = DAY + timedelta(days=offset)
            raw = _raw_day(1000.0, lambda _i: 0.0, day=day)
            prices = _price_day(_winter_price, day=day)
            result = replay_day(raw, prices, [], cfg=cfg)
            assert result.data_ok, result.skip_reason
            cost_p += result.scenarios["planner"].cost_eur
            cost_a += result.scenarios["auto_selfuse"].cost_eur
            breaches += result.scenarios["planner"].reserve_breaches
            slots = [
                PriceSlot(
                    start=datetime.fromisoformat(p["start_ts"]),
                    eur_per_kwh=p["eur_per_kwh"],
                )
                for p in prices
            ]
            plan = build_plan(
                result.strategy, prices=slots, forecast=[], now=day, soc_pct=0.0,
                winter_cfg=_winter_cfg(cfg), summer_cfg=_summer_cfg(cfg),
                load_w_by={s.start: 1000.0 for s in slots},
                adaptive_cfg=_adaptive_cfg(cfg),
            )
            bought += planned_grid_charge_kwh(plan, 1.0, tz=UTZ)
        return cost_a - cost_p, bought, breaches

    savings, bought, breaches = totals(_cfg())
    # #326: the evening reserve keeps energy for the EUR 0.50 evening peak and discharges there,
    # so winter savings rise from 21.7 to 23.8 while bought energy stays 84.0 kWh and breaches
    # stay 252: the higher saving never comes from buying more.
    assert savings == pytest.approx(23.8)
    assert bought == pytest.approx(84.0)
    assert breaches == 252

    savings_s, bought_s, breaches_s = totals(_cfg(**{"strategy.mode": "summer"}))
    # Wide winter spread: the valleys stay under the new ceiling, so kWh and € do not move.
    assert bought_s == pytest.approx(140.0)
    assert breaches_s == 196
    assert savings_s == pytest.approx(12.6)
