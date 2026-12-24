"""Phase 55/57 personal day: wash windows from real prices and the read-only usage check."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from ems import personal_day as pd
from ems.sources.prices import PriceSlot

AMS = ZoneInfo("Europe/Amsterdam")
TODAY = date(2026, 12, 24)  # Thursday
TOMORROW = date(2026, 12, 25)


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=AMS)


def day_slots(day: date, price, origin: str = "live") -> list[PriceSlot]:
    """96 quarter slots for a local day; `price(local_dt)` returns €/kWh or None (gap)."""
    out = []
    start = at(day, 0).astimezone(UTC)
    for i in range(96):
        local = (start + i * pd.QUARTER).astimezone(AMS)
        p = price(local)
        if p is not None:
            out.append(PriceSlot(start=local, eur_per_kwh=p, origin=origin))
    return out


def run(slots, now=None, backup=False, db_path=None):
    return pd.personal_day(
        db_path=db_path, slots=slots, now=now or at(TODAY, 7), zone=AMS, backup=backup)


def brute_costs(slots, day, not_before, lo_h=7, hi_h=22):
    """Independent reference: cost of every 2 h window fully inside [lo_h, hi_h]."""
    by = {s.start.astimezone(UTC): s.eur_per_kwh for s in slots}
    out = {}
    t = at(day, lo_h).astimezone(UTC)
    while t + timedelta(hours=2) <= at(day, hi_h).astimezone(UTC):
        q = [by.get(t + timedelta(minutes=15 * i)) for i in range(8)]
        if t >= not_before and None not in q:
            out[t] = sum(q) / 8
        t += timedelta(minutes=15)
    return out


# ---------------------------------------------------------------------------------------------
# wash windows
# ---------------------------------------------------------------------------------------------


def test_free_window_is_cheapest_with_mean_baseline():
    slots = day_slots(TODAY, lambda t: 0.10 if 13 <= t.hour < 15 else 0.30)
    out = run(slots)
    free = out["windows"]["free"]
    assert free["start"] == at(TODAY, 13).isoformat()
    assert free["end"] == at(TODAY, 15).isoformat()
    assert free["cost"] == pytest.approx(0.10)
    costs = brute_costs(slots, TODAY, at(TODAY, 7).astimezone(UTC))
    assert len(costs) == 53  # 07:00 … 20:00
    assert free["baseline"] == pytest.approx(round(sum(costs.values()) / len(costs), 4))
    assert free["saving"] == pytest.approx(free["baseline"] - free["cost"])
    assert free["saving"] > 0
    assert out["day"] == "2026-12-24"
    assert out["generated_at"] == at(TODAY, 7).astimezone(UTC).isoformat()


def test_all_keys_share_baseline_and_late_saving_is_signed():
    # Cheap afternoon, expensive evening: the late option costs more than the day average.
    slots = day_slots(TODAY, lambda t: 0.50 if t.hour >= 18 else 0.20)
    w = run(slots)["windows"]
    assert {w["free"]["baseline"], w["late"]["baseline"], w["comfort"]["baseline"]} == {
        w["free"]["baseline"]}
    assert w["late"]["start"] == at(TODAY, 18).isoformat()
    assert w["late"]["cost"] == pytest.approx(0.50)
    assert w["late"]["saving"] < 0
    assert w["late"]["saving"] == pytest.approx(w["late"]["baseline"] - w["late"]["cost"])


def test_late_starts_at_or_after_18_and_ends_by_22():
    # Cheapest overall at 16:00, so `late` must not borrow it; cheapest evening is the last slot.
    def price(t):
        if 16 <= t.hour < 18:
            return 0.01
        if t.hour >= 20:
            return 0.05
        return 0.40

    w = run(day_slots(TODAY, price))["windows"]
    assert w["free"]["start"] == at(TODAY, 16).isoformat()
    assert w["late"]["start"] == at(TODAY, 20).isoformat()
    assert w["late"]["end"] == at(TODAY, 22).isoformat()


def test_comfort_stays_inside_daytime():
    def price(t):
        if 7 <= t.hour < 9 or 17 <= t.hour < 19:
            return 0.01  # cheap but outside 09:00–17:00
        if 10 <= t.hour < 12:
            return 0.15
        return 0.30

    w = run(day_slots(TODAY, price))["windows"]
    assert w["comfort"]["start"] == at(TODAY, 10).isoformat()
    assert w["comfort"]["end"] == at(TODAY, 12).isoformat()
    assert w["free"]["start"] == at(TODAY, 7).isoformat()


def test_comfort_window_ending_exactly_17_is_allowed():
    slots = day_slots(TODAY, lambda t: 0.05 if 15 <= t.hour < 17 else 0.30)
    w = run(slots)["windows"]
    assert w["comfort"]["start"] == at(TODAY, 15).isoformat()
    assert w["comfort"]["end"] == at(TODAY, 17).isoformat()


def test_negative_prices_give_negative_cost_and_honest_saving():
    slots = day_slots(TODAY, lambda t: -0.20 if 12 <= t.hour < 14 else 0.25)
    free = run(slots)["windows"]["free"]
    assert free["cost"] == pytest.approx(-0.20)
    assert free["saving"] == pytest.approx(free["baseline"] - free["cost"])
    assert free["saving"] > free["baseline"]


def test_starts_no_earlier_than_now():
    slots = day_slots(TODAY, lambda t: 0.01 if t.hour < 12 else 0.30)
    now = at(TODAY, 12, 10)
    out = run(slots, now=now)
    free = out["windows"]["free"]
    assert datetime.fromisoformat(free["start"]) >= now
    assert free["start"] == at(TODAY, 12, 15).isoformat()
    # Baseline only covers starts still available: 12:15 … 20:00.
    costs = brute_costs(slots, TODAY, now.astimezone(UTC))
    assert len(costs) == 32
    assert free["baseline"] == pytest.approx(round(sum(costs.values()) / len(costs), 4))
    assert "comfort" in out["windows"]  # 12:15–14:15 still fits before 17:00


def test_earliest_start_is_07_and_latest_end_is_22():
    slots = day_slots(TODAY, lambda t: 0.01 if t.hour < 7 or t.hour >= 22 else 0.30)
    out = run(slots, now=at(TODAY, 0))
    costs = brute_costs(slots, TODAY, at(TODAY, 0).astimezone(UTC))
    assert min(costs) == at(TODAY, 7).astimezone(UTC)
    assert max(costs) == at(TODAY, 20).astimezone(UTC)
    free = out["windows"]["free"]
    assert free["cost"] == pytest.approx(0.30)  # night prices are never used
    assert free["start"] == at(TODAY, 7).isoformat()  # earliest of equal costs


def test_no_window_left_after_20():
    slots = day_slots(TODAY, lambda t: 0.20)
    out = run(slots, now=at(TODAY, 20, 1))
    assert out["windows"] == {}


def test_gap_breaks_windows_without_interpolation():
    # The cheapest block has one missing quarter: no window may span it.
    def price(t):
        if t.hour == 13 and t.minute == 30:
            return None
        if 13 <= t.hour < 15:
            return 0.05
        if 16 <= t.hour < 18:
            return 0.10
        return 0.30

    free = run(day_slots(TODAY, price))["windows"]["free"]
    start = datetime.fromisoformat(free["start"])
    gap = at(TODAY, 13, 30)
    assert not start <= gap < start + timedelta(hours=2)
    assert free["start"] == at(TODAY, 16).isoformat()


def test_flat_prices_give_zero_saving():
    w = run(day_slots(TODAY, lambda t: 0.27))["windows"]
    for key in ("free", "late", "comfort"):
        assert w[key]["saving"] == 0.0
        assert w[key]["cost"] == w[key]["baseline"] == pytest.approx(0.27)


def test_backup_flag_suppresses_all_windows():
    slots = day_slots(TODAY, lambda t: 0.20) + day_slots(TOMORROW, lambda t: 0.20)
    out = run(slots, backup=True)
    assert out["windows"] == {}
    assert out["tomorrow"] == {"day": "2026-12-25", "windows": {}}


def test_fixed_backup_slots_are_never_priced():
    real = day_slots(TODAY, lambda t: 0.30 if t.hour < 12 else None)
    fixed = day_slots(TODAY, lambda t: 0.01, origin="fixed_backup")
    free = run(real + fixed)["windows"]["free"]
    assert free["cost"] == pytest.approx(0.30)
    assert datetime.fromisoformat(free["end"]) <= at(TODAY, 12)


def test_conflicting_duplicate_slot_is_dropped():
    slots = day_slots(TODAY, lambda t: 0.30)
    slots.append(PriceSlot(start=at(TODAY, 7), eur_per_kwh=0.01))  # same start, other price
    free = run(slots)["windows"]["free"]
    assert free["start"] == at(TODAY, 7, 15).isoformat()  # no window may use the 07:00 price
    assert free["cost"] == pytest.approx(0.30)


def test_non_finite_and_misaligned_slots_are_ignored():
    slots = day_slots(TODAY, lambda t: 0.30)
    slots = [s for s in slots if s.start != at(TODAY, 10)]
    slots.append(PriceSlot(start=at(TODAY, 10), eur_per_kwh=float("nan")))
    slots.append(PriceSlot(start=at(TODAY, 10, 5), eur_per_kwh=0.01))
    w = run(slots, now=at(TODAY, 9, 1))["windows"]
    start = datetime.fromisoformat(w["free"]["start"])
    assert start >= at(TODAY, 10, 15)


def test_tomorrow_uses_tomorrows_prices_and_ignores_now():
    slots = day_slots(TODAY, lambda t: 0.30) + day_slots(
        TOMORROW, lambda t: 0.02 if 7 <= t.hour < 9 else 0.25)
    out = run(slots, now=at(TODAY, 21))
    assert out["windows"] == {}
    tw = out["tomorrow"]
    assert tw["day"] == "2026-12-25"
    assert tw["windows"]["free"]["start"] == at(TOMORROW, 7).isoformat()
    assert tw["windows"]["free"]["cost"] == pytest.approx(0.02)


def test_tomorrow_without_prices_has_empty_windows():
    out = run(day_slots(TODAY, lambda t: 0.30))
    assert out["tomorrow"] == {"day": "2026-12-25", "windows": {}}


def test_no_slots_and_naive_now():
    out = run([])
    assert out["windows"] == {} and out["usage"] is None
    with pytest.raises(ValueError):
        pd.personal_day(db_path=None, slots=[], now=datetime(2026, 12, 24, 7), zone=AMS,
                        backup=False)


def test_payload_is_json_serialisable():
    out = run(day_slots(TODAY, lambda t: 0.2))
    assert json.loads(json.dumps(out)) == out


# ---------------------------------------------------------------------------------------------
# usage versus routine
# ---------------------------------------------------------------------------------------------

HOUR = 10  # interval 10:00–11:00 local, evaluated at 11:07


@pytest.fixture(autouse=True)
def _fresh_cache():
    pd.clear_cache()
    yield
    pd.clear_cache()


def make_db(path, history_days, history_w=500.0, coverage=1.0, flags="[]"):
    con = sqlite3.connect(path)
    con.execute(
        "CREATE TABLE observations (slot_start TEXT PRIMARY KEY, mean_load_w REAL, "
        "mean_non_ev_load_w REAL, mean_solar_w REAL, samples INTEGER, coverage REAL, "
        "flags TEXT NOT NULL DEFAULT '[]')")
    con.execute(
        "CREATE TABLE derived_samples (ts TEXT NOT NULL, house_load_w REAL NOT NULL, "
        "non_ev_load_w REAL NOT NULL)")
    for d in history_days:
        start = at(d, HOUR).astimezone(UTC)
        for i in range(4):
            con.execute(
                "INSERT INTO observations VALUES (?, ?, ?, ?, ?, ?, ?)",
                ((start + i * pd.QUARTER).isoformat(), history_w + 3000, history_w, 0.0, 3,
                 coverage, flags))
    con.commit()
    con.close()


def add_today(path, non_ev_w, house_w=None, minutes=60, cadence_s=300, offset_s=10):
    con = sqlite3.connect(path)
    start = at(TODAY, HOUR).astimezone(UTC)
    t = start + timedelta(seconds=offset_s)
    while t < start + timedelta(minutes=minutes):
        con.execute("INSERT INTO derived_samples VALUES (?, ?, ?)",
                    (t.isoformat(), house_w if house_w is not None else non_ev_w, non_ev_w))
        t += timedelta(seconds=cadence_s)
    con.commit()
    con.close()


def weekdays_before(n):
    out, d = [], TODAY
    while len(out) < n:
        d -= timedelta(days=1)
        if d.weekday() < 5:
            out.append(d)
    return out


def weekends_before(n):
    out, d = [], TODAY
    while len(out) < n:
        d -= timedelta(days=1)
        if d.weekday() >= 5:
            out.append(d)
    return out


NOW = at(TODAY, HOUR + 1, 7)


def usage(path, now=NOW):
    return pd.personal_day(db_path=str(path), slots=[], now=now, zone=AMS, backup=False)["usage"]


def test_usage_normal_hour(tmp_path):
    db = tmp_path / "h.db"
    make_db(db, weekdays_before(10), history_w=500.0)
    add_today(db, non_ev_w=520.0)
    u = usage(db)
    assert u == {
        "actual": 0.52, "typical": 0.5, "samples": 10,
        "start": at(TODAY, HOUR).isoformat(), "end": at(TODAY, HOUR + 1).isoformat(),
        "unusual": False,
    }


def test_usage_unusual_hour(tmp_path):
    db = tmp_path / "h.db"
    make_db(db, weekdays_before(10), history_w=500.0)
    add_today(db, non_ev_w=2000.0)
    u = usage(db)
    assert u["actual"] == pytest.approx(2.0)
    assert u["typical"] == pytest.approx(0.5)
    assert u["unusual"] is True


def test_usage_excludes_the_car(tmp_path):
    db = tmp_path / "h.db"
    make_db(db, weekdays_before(10), history_w=500.0)
    add_today(db, non_ev_w=500.0, house_w=11_500.0)  # car charging at 11 kW
    u = usage(db)
    assert u["actual"] == pytest.approx(0.5)
    assert u["unusual"] is False


def test_usage_uses_same_day_class_only(tmp_path):
    db = tmp_path / "h.db"
    make_db(db, weekends_before(8), history_w=500.0)  # today is a Thursday
    add_today(db, non_ev_w=500.0)
    assert usage(db) is None


def test_usage_suppressed_on_sparse_history(tmp_path):
    db = tmp_path / "h.db"
    make_db(db, weekdays_before(3))
    add_today(db, non_ev_w=500.0)
    assert usage(db) is None


def test_usage_ignores_low_coverage_and_flagged_history(tmp_path):
    db = tmp_path / "low.db"
    make_db(db, weekdays_before(10), coverage=0.5)
    add_today(db, non_ev_w=500.0)
    assert usage(db) is None
    db2 = tmp_path / "flag.db"
    make_db(db2, weekdays_before(10), flags='["low_coverage"]')
    add_today(db2, non_ev_w=500.0)
    assert usage(db2) is None


def test_usage_needs_every_quarter_of_a_history_hour(tmp_path):
    db = tmp_path / "h.db"
    days = weekdays_before(5)
    make_db(db, days)
    con = sqlite3.connect(db)
    for d in days[:2]:  # drop the 10:45 quarter on two days → only 3 usable days
        con.execute("DELETE FROM observations WHERE slot_start = ?",
                    (at(d, HOUR, 45).astimezone(UTC).isoformat(),))
    con.commit()
    con.close()
    add_today(db, non_ev_w=500.0)
    assert usage(db) is None


def test_usage_suppressed_when_today_is_stale(tmp_path):
    db = tmp_path / "h.db"
    make_db(db, weekdays_before(10))
    add_today(db, non_ev_w=500.0, minutes=30)  # recorder stopped half way
    assert usage(db) is None


def test_usage_suppressed_when_today_is_sparse(tmp_path):
    db = tmp_path / "h.db"
    make_db(db, weekdays_before(10))
    add_today(db, non_ev_w=500.0, cadence_s=300)
    con = sqlite3.connect(db)
    rows = con.execute("SELECT rowid FROM derived_samples ORDER BY ts").fetchall()
    for (rowid,) in rows[1::2][:4]:  # lose 4 of 12 samples, every quarter still touched
        con.execute("DELETE FROM derived_samples WHERE rowid = ?", (rowid,))
    con.commit()
    assert usage(db) is None
    con.execute("INSERT INTO derived_samples SELECT * FROM derived_samples")
    con.commit()
    con.close()
    assert usage(db) is None


def test_usage_rejects_implausible_samples(tmp_path):
    db = tmp_path / "h.db"
    make_db(db, weekdays_before(10))
    add_today(db, non_ev_w=99_999.0)
    assert usage(db) is None


def test_usage_none_before_first_complete_hour_of_today(tmp_path):
    db = tmp_path / "h.db"
    make_db(db, weekdays_before(10))
    assert usage(db, now=at(TODAY, 0, 40)) is None


def test_usage_none_without_db_and_missing_file_is_not_created(tmp_path):
    assert run([], db_path=None)["usage"] is None
    missing = tmp_path / "missing.db"
    assert usage(missing) is None
    assert not missing.exists()


def test_usage_none_when_schema_missing(tmp_path):
    db = tmp_path / "empty.db"
    sqlite3.connect(db).close()
    assert usage(db) is None


def test_usage_never_writes(tmp_path):
    db = tmp_path / "h.db"
    make_db(db, weekdays_before(10))
    add_today(db, non_ev_w=500.0)
    before = db.read_bytes()
    assert usage(db) is not None
    assert db.read_bytes() == before
    assert not (tmp_path / "h.db-wal").exists()


def test_baseline_is_cached_within_ttl(tmp_path, monkeypatch):
    db = tmp_path / "h.db"
    make_db(db, weekdays_before(10), history_w=500.0)
    add_today(db, non_ev_w=500.0)
    assert usage(db)["typical"] == pytest.approx(0.5)
    con = sqlite3.connect(db)
    con.execute("UPDATE observations SET mean_non_ev_load_w = 1000")
    con.commit()
    con.close()
    assert usage(db)["typical"] == pytest.approx(0.5)  # cached
    later = pd._clock() + pd.CACHE_TTL_S + 1
    monkeypatch.setattr(pd, "_clock", lambda: later)
    assert usage(db)["typical"] == pytest.approx(1.0)  # expired → re-read


def test_usage_independent_of_backup_prices(tmp_path):
    db = tmp_path / "h.db"
    make_db(db, weekdays_before(10))
    add_today(db, non_ev_w=500.0)
    out = pd.personal_day(db_path=str(db), slots=[], now=NOW, zone=AMS, backup=True)
    assert out["windows"] == {} and out["usage"]["samples"] == 10
