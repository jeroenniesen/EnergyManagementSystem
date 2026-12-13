"""Battery cycles from history (homeowner review gap 6)."""
from __future__ import annotations

import asyncio
import sqlite3
from datetime import date, timedelta

from fastapi.testclient import TestClient

from ems import cycles
from ems.remote.gate import REMOTE_READ_PATHS
from ems.storage.history import HistoryStore
from ems.tests.test_battery_plan_api import _app

TODAY = date(2026, 12, 13)


def _rows(n: int, kwh: float, start: date) -> list[dict]:
    return [{"date": (start + timedelta(days=i)).isoformat(), "battery_charge_kwh": kwh,
             "battery_discharge_kwh": kwh} for i in range(n)]


def test_counts_efc_like_the_cycle_budget():
    out = cycles.summarise(_rows(10, 10.8, date(2026, 11, 1)), today=TODAY, usable_kwh=10.8,
                           warranty_cycles=6000)
    assert out["total_efc"] == 10.0 and out["avg_per_day"] == 1.0
    assert out["years_to_warranty"] is None  # under a month of data
    assert out["full_days"] == 10


def test_projection_and_bad_rows():
    rows = _rows(60, 5.4, date(2026, 10, 1)) + [
        {"date": "nope"}, {"date": TODAY.isoformat(), "battery_charge_kwh": 99},
        {"date": "2026-09-30", "battery_charge_kwh": None, "battery_discharge_kwh": -3}]
    out = cycles.summarise(rows, today=TODAY, usable_kwh=10.8, warranty_cycles=6000)
    assert out["days_counted"] == 60 and out["total_efc"] == 30.0  # today + empty lead skipped
    assert out["years_to_warranty"] > 30
    assert out["last_30_days_efc"] == 8.5  # 13-29 Nov
    empty = cycles.summarise([], today=TODAY, usable_kwh=10.8, warranty_cycles=6000)
    assert empty["since"] is None and empty["avg_per_day"] is None


def test_route_reads_daily_energy(tmp_path):
    store = HistoryStore(str(tmp_path / "ems.sqlite"))

    asyncio.run(store.init())
    with sqlite3.connect(tmp_path / "ems.sqlite") as db:
        db.executemany(
            "INSERT INTO daily_energy (date, battery_charge_kwh, battery_discharge_kwh) "
            "VALUES (?, ?, ?)",
            [(r["date"], 10.8, 10.8) for r in _rows(5, 10.8, date.today() - timedelta(days=6))])
    with TestClient(_app(tmp_path, store=store)) as c:
        out = c.get("/api/battery/cycles").json()
    assert out["total_efc"] == 5.0 and out["days_counted"] == 5
    assert "/api/battery/cycles" in REMOTE_READ_PATHS


def test_partial_days_and_pre_battery_history():
    rows = [{"date": "2026-08-01", "battery_charge_kwh": 0, "battery_discharge_kwh": 0}]
    rows += _rows(40, 5.4, date(2026, 9, 1))
    rows += [{"date": "2026-10-11", "battery_charge_kwh": 0.5, "battery_discharge_kwh": 0.5,
              "coverage": 0.1}]
    out = cycles.summarise(rows, today=TODAY, usable_kwh=10.8, warranty_cycles=6000)
    assert out["since"] == "2026-09-01"  # zero days before the battery are skipped
    assert out["days_counted"] == 41 and out["full_days"] == 40
    assert out["avg_per_day"] == 0.5  # the partial day does not drag the pace down
