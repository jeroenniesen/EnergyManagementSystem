"""Backtest KPI (review V2): canned day, five scenarios, read-only DB range."""
from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from ems.backtest import SCENARIOS, backtest_day, backtest_range, day_series, format_table, main
from ems.replay import ReplayConfig

AMS = ZoneInfo("Europe/Amsterdam")
DAY_A = [0.24, 0.23, 0.22, 0.21, 0.21, 0.22, 0.26, 0.33, 0.35, 0.30, 0.27, 0.25, 0.23, 0.22,
         0.24, 0.27, 0.31, 0.38, 0.40, 0.36, 0.31, 0.28, 0.26, 0.25]
LOAD_W = [350] * 6 + [500, 900, 900, 600, 500, 500, 600, 500, 500, 600, 800, 1600, 1800, 1400,
                      1000, 800, 600, 450]


def _rows(day: datetime) -> tuple[list[dict], list[dict]]:
    raw, prices = [], []
    for q in range(96):
        t = (day + timedelta(minutes=15 * q)).astimezone(UTC)
        h = q // 4
        raw.append({"ts": t.isoformat(), "grid_power_w": float(LOAD_W[h]),
                    "solar_power_w": 0.0, "battery_power_w": 0.0, "soc_pct": 15.0})
        prices.append({"start_ts": t.isoformat(), "eur_per_kwh": DAY_A[h]})
    return raw, prices


CFG = ReplayConfig.from_settings({"strategy.mode": "winter", "battery.usable_kwh": 10.8},
                                 tz=AMS)


def test_day_series_skips_low_coverage():
    raw, prices = _rows(datetime(2026, 12, 7, tzinfo=AMS))
    assert isinstance(day_series(raw[:40], prices, [], tz=AMS), str)
    assert isinstance(day_series(raw, prices[:40], [], tz=AMS), str)


def test_backtest_day_orders_scenarios_sensibly():
    raw, prices = _rows(datetime(2026, 12, 7, tzinfo=AMS))
    series = day_series(raw, prices, [], tz=AMS)
    assert not isinstance(series, str)
    day = backtest_day(series, cfg=CFG)
    assert day.data_ok and set(day.scenarios) == set(SCENARIOS)
    cost = {k: v["adjusted_eur"] for k, v in day.scenarios.items()}
    # No solar → optimizer == hindsight. Hindsight beats (or ties) vendor AUTO / no-battery.
    # Rule-based can land a few cents *under* hindsight on adjusted_eur: the DP plans past
    # day-end with a switch penalty while evaluation truncates at midnight (module docstring).
    assert abs(cost["optimizer"] - cost["hindsight"]) < 1e-6
    assert cost["hindsight"] <= cost["auto"] + 1e-6
    assert cost["hindsight"] <= cost["no_battery"] + 1e-6
    assert cost["rule_based"] < cost["no_battery"]
    assert day.money_left_on_table_eur >= -0.05


def _make_db(path: str) -> None:
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE raw_samples (ts TEXT, grid_power_w REAL, solar_power_w REAL, "
                 "battery_power_w REAL, ev_power_w REAL, soc_pct REAL)")
    conn.execute("CREATE TABLE price_slots (start_ts TEXT, eur_per_kwh REAL)")
    for d in (6, 7):
        raw, prices = _rows(datetime(2026, 12, d, tzinfo=AMS))
        conn.executemany(
            "INSERT INTO raw_samples VALUES (:ts, :grid_power_w, :solar_power_w, "
            ":battery_power_w, 0, :soc_pct)", raw)
        conn.executemany("INSERT INTO price_slots VALUES (:start_ts, :eur_per_kwh)", prices)
    conn.commit()
    conn.close()


def test_backtest_range_reads_db_read_only(tmp_path):
    db = str(tmp_path / "h.sqlite")
    _make_db(db)
    result = backtest_range(db, 2, CFG)
    assert result["aggregate"]["days_backtested"] == 2
    assert "money left on table" in format_table(result)


def test_cli_runs(tmp_path, capsys):
    db = str(tmp_path / "h.sqlite")
    _make_db(db)
    assert main(["--db", db, "--days", "1", "--set", "strategy.mode=winter"]) == 0
    assert "money left on table" in capsys.readouterr().out


def test_cli_fails_cleanly_on_missing_db_or_table(tmp_path, capsys):
    import sqlite3

    from ems.backtest import main

    assert main(["--db", str(tmp_path / "missing.sqlite")]) == 2
    empty = tmp_path / "empty.sqlite"
    sqlite3.connect(empty).close()
    assert main(["--db", str(empty)]) == 2
    err = capsys.readouterr().err
    assert "database not found" in err and "cannot read history" in err
