"""Exact kWh from HomeWizard cumulative registers (ems.meter_counters + storage + live source)."""
import asyncio
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from ems.domain import MeterCounter, RawSample
from ems.load_model import reconstruct
from ems.meter_counters import (
    counters_from_payload,
    delta,
    overlay_daily_energy,
    value_at,
    window_energy,
)
from ems.sources.live import HomeWizardMeter, LiveSource
from ems.storage.history import HistoryStore, materialize_daily_energy, materialize_observations

_AMS = ZoneInfo("Europe/Amsterdam")

# Real v1 payloads captured from the reference home (see test_live_source.py) + tariff registers.
P1_V1 = {"active_power_w": 3, "total_power_import_kwh": 50664.413,
         "total_power_export_kwh": 11388.854,
         "total_power_import_t1_kwh": 25000.0, "total_power_import_t2_kwh": 25664.413,
         "total_power_export_t1_kwh": 5000.0, "total_power_export_t2_kwh": 6388.854,
         "total_gas_m3": 1234.5}
SOLAR_V1 = {"active_power_w": 0, "total_power_export_kwh": 6384.076}
CAR_V1 = {"active_power_w": 0, "total_power_import_kwh": 9445.629}


def _t(hh, mm=0, day=10):
    return datetime(2026, 7, day, hh, mm, tzinfo=UTC)


# --- parsing --------------------------------------------------------------------------------------


def test_parse_v1_p1_with_tariffs():
    c = counters_from_payload("p1", P1_V1)
    assert c == MeterCounter("p1", 50664.413, 11388.854, 25000.0, 25664.413, 5000.0, 6388.854)


def test_parse_v1_kwh_meters():
    assert counters_from_payload("solar", SOLAR_V1) == MeterCounter("solar", None, 6384.076)
    assert counters_from_payload("car", CAR_V1) == MeterCounter("car", 9445.629, None)


def test_parse_v2_names():
    v2 = {"power_w": -120, "energy_import_kwh": 10.5, "energy_export_kwh": 2.25,
          "energy_import_t1_kwh": 4.0, "energy_import_t2_kwh": 6.5}
    c = counters_from_payload("p1", v2)
    assert c is not None
    assert (c.import_kwh, c.export_kwh, c.import_t1_kwh, c.import_t2_kwh) == (10.5, 2.25, 4.0, 6.5)


def test_parse_sums_tariffs_when_total_missing():
    old_fw = {"active_power_w": 0, "total_power_import_t1_kwh": 100.0,
              "total_power_import_t2_kwh": 50.0, "total_power_export_t1_kwh": 1.0}
    c = counters_from_payload("p1", old_fw)
    assert c is not None and c.import_kwh == 150.0 and c.export_kwh == 1.0


def test_parse_rejects_payload_without_registers():
    assert counters_from_payload("p1", {"active_power_w": 5}) is None
    assert counters_from_payload("p1", None) is None
    assert counters_from_payload("p1", {"total_power_import_kwh": "x"}) is None
    # Negative / NaN registers are dropped rather than trusted.
    assert counters_from_payload("p1", {"total_power_import_kwh": -1.0}) is None


# --- deltas -------------------------------------------------------------------------------------


def _rows(*pairs, field="import_kwh"):
    return [{"ts": ts.isoformat(), field: v} for ts, v in pairs]


def test_value_at_interpolates_between_bracketing_readings():
    series = [(_t(10, 0), 100.0), (_t(10, 10), 101.0)]
    assert value_at(series, _t(10, 5)) == 100.5
    assert value_at(series, _t(10, 0)) == 100.0
    assert value_at(series, _t(9, 59)) is None  # before the first reading
    assert value_at(series, _t(10, 11)) is None  # after the last reading


def test_delta_is_exact_where_power_snapshots_would_miss_a_short_load():
    # A 3 kW kettle for 3 minutes between two 5-minute snapshots adds 0.15 kWh the power path
    # never sees; the register does.
    rows = _rows((_t(9, 55), 1000.00), (_t(10, 0), 1000.00), (_t(10, 5), 1000.15),
                 (_t(10, 10), 1000.15))
    assert round(delta(rows, "import_kwh", _t(10, 0), _t(10, 10)), 6) == 0.15


def test_delta_none_when_gap_too_long():
    rows = _rows((_t(6), 10.0), (_t(9), 12.0), (_t(12), 14.0))
    assert delta(rows, "import_kwh", _t(7), _t(11)) is None  # 3 h gaps around both ends


def test_delta_none_on_reset_or_implausible_jump():
    reset = _rows((_t(10, 0), 500.0), (_t(10, 5), 501.0), (_t(10, 10), 3.0), (_t(10, 15), 3.1))
    assert delta(reset, "import_kwh", _t(10, 0), _t(10, 15)) is None
    jump = _rows((_t(10, 0), 1.0), (_t(10, 15), 100.0))  # 99 kWh in 15 min ≈ 396 kW
    assert delta(jump, "import_kwh", _t(10, 0), _t(10, 15)) is None


def test_delta_none_when_register_jumps_up_mid_day():
    # A solar meter swapped at noon for one whose register is 400 kWh higher: the window average
    # stays under MAX_KW, but the 5-minute step does not.
    start = _t(0)
    pairs = [(start - timedelta(minutes=5) + timedelta(minutes=5 * i),
              1000.0 + 0.01 * i + (400.0 if i > 150 else 0.0)) for i in range(300)]
    assert delta(_rows(*pairs), "import_kwh", start, start + timedelta(days=1)) is None
    # The same jump in the step that brackets a boundary is caught too.
    edge = _rows((_t(9, 55), 10.0), (_t(10, 5), 60.0), (_t(10, 10), 60.1))
    assert delta(edge, "import_kwh", _t(10, 0), _t(10, 10)) is None


def test_delta_accepts_a_real_peak_step():
    # 17 kW (3x25 A flat out) for 5 minutes ≈ 1.42 kWh in one step: plausible.
    rows = _rows((_t(10, 0), 10.0), (_t(10, 5), 11.42), (_t(10, 10), 11.5))
    assert round(delta(rows, "import_kwh", _t(10, 0), _t(10, 10)), 6) == 1.5


def test_window_energy_needs_both_grid_registers():
    p1 = [{"ts": _t(10, 0).isoformat(), "import_kwh": 10.0, "export_kwh": 5.0},
          {"ts": _t(11, 0).isoformat(), "import_kwh": 11.0, "export_kwh": None}]
    assert "grid_import_kwh" not in window_energy({"p1": p1}, _t(10), _t(11))


def test_window_energy_maps_roles():
    p1 = [{"ts": _t(10).isoformat(), "import_kwh": 10.0, "export_kwh": 5.0,
           "import_t1_kwh": 4.0, "import_t2_kwh": 6.0},
          {"ts": _t(11).isoformat(), "import_kwh": 11.5, "export_kwh": 5.25,
           "import_t1_kwh": 4.0, "import_t2_kwh": 7.5}]
    solar = [{"ts": _t(10).isoformat(), "export_kwh": 100.0},
             {"ts": _t(11).isoformat(), "export_kwh": 101.0}]
    car = [{"ts": _t(10).isoformat(), "import_kwh": 50.0},
           {"ts": _t(11).isoformat(), "import_kwh": 50.5}]
    got = window_energy({"p1": p1, "solar": solar, "car": car}, _t(10), _t(11))
    assert got == {"grid_import_kwh": 1.5, "grid_export_kwh": 0.25, "grid_import_t1_kwh": 0.0,
                   "grid_import_t2_kwh": 1.5, "solar_kwh": 1.0, "ev_kwh": 0.5}


def test_overlay_rebalances_load_and_marks_source():
    power = {"date": "2026-07-10", "solar_kwh": 9.0, "load_kwh": 10.0, "non_ev_load_kwh": 8.0,
             "ev_kwh": 2.0, "grid_import_kwh": 6.0, "grid_export_kwh": 3.0,
             "battery_charge_kwh": 4.0, "battery_discharge_kwh": 3.0, "coverage": 1.0}
    counters = {"grid_import_kwh": 6.4, "grid_export_kwh": 3.1, "solar_kwh": 9.2, "ev_kwh": 2.5}
    d = overlay_daily_energy(power, counters)
    assert d["energy_source"] == "counters"
    assert d["grid_import_kwh"] == 6.4 and d["solar_kwh"] == 9.2 and d["ev_kwh"] == 2.5
    assert d["load_kwh"] == 11.5  # 6.4 − 3.1 + 9.2 + 3.0 − 4.0
    assert d["non_ev_load_kwh"] == 9.0
    assert d["battery_charge_kwh"] == 4.0  # battery stays power-based


def test_overlay_without_grid_registers_keeps_power_numbers():
    power = {"solar_kwh": 9.0, "load_kwh": 10.0, "non_ev_load_kwh": 8.0, "ev_kwh": 2.0,
             "grid_import_kwh": 6.0, "grid_export_kwh": 3.0}
    d = overlay_daily_energy(power, {"solar_kwh": 9.5, "ev_kwh": 2.5})
    assert d["energy_source"] == "power"
    assert d["solar_kwh"] == 9.0 and d["ev_kwh"] == 2.0


# --- live source --------------------------------------------------------------------------------


def test_live_source_carries_counters_of_meters_read_this_cycle():
    def getter(payload):
        return lambda url: payload

    def broken(url):
        raise OSError("down")

    src = LiveSource(
        p1=HomeWizardMeter("192.0.2.10", http_get=getter(P1_V1)),
        solar=HomeWizardMeter("192.0.2.11", http_get=getter(SOLAR_V1)),
        car=HomeWizardMeter("192.0.2.12", http_get=broken),
    )
    raw, fresh = src.read_sample()
    assert {c.meter for c in raw.meter_counters} == {"p1", "solar"}  # car read failed → none
    assert "ev" not in fresh


def test_live_source_without_registers_reports_no_counters():
    src = LiveSource(p1=HomeWizardMeter("192.0.2.10", http_get=lambda url: {"active_power_w": 1}))
    raw, _ = src.read_sample()
    assert raw.meter_counters == ()


# --- storage + daily rollup ---------------------------------------------------------------------


def _raw(grid=0.0, counters=()):
    return RawSample(grid_power_w=grid, solar_power_w=0.0, battery_power_w=0.0, ev_power_w=0.0,
                     soc_pct=50.0, meter_counters=counters)


def test_daily_energy_uses_counters_when_they_bracket_the_day(tmp_path):
    store = HistoryStore(str(tmp_path / "ems.sqlite"))
    day_start = datetime(2026, 7, 10, tzinfo=_AMS)
    day_end = day_start + timedelta(days=1)

    async def run():
        await store.init()
        # Power snapshots say 400 W import at three instants; the registers say the day really
        # imported 12.0 kWh (most of it between snapshots).
        t = day_start.astimezone(UTC) - timedelta(minutes=10)
        imp = 1000.0
        while t <= day_end.astimezone(UTC) + timedelta(minutes=40):
            c = (MeterCounter("p1", import_kwh=imp, export_kwh=200.0),)
            await store.record_meter_counters(t.isoformat(), c)
            t += timedelta(minutes=30)
            imp += 0.25  # 0.25 kWh per 30 min = 12 kWh per day
        for m in (0, 5, 10):
            raw = _raw(grid=400.0)
            await store.record(f"2026-07-10T10:{m:02d}:00+00:00", raw, reconstruct(raw))
        await materialize_observations(store, day_start, day_end)
        await materialize_daily_energy(store, day_start, day_end)
        return await store.daily_energy_between("2026-07-10", "2026-07-11")

    d = asyncio.run(run())[0]
    assert d["energy_source"] == "counters"
    assert d["grid_import_kwh"] == 12.0
    assert d["grid_export_kwh"] == 0.0
    assert d["load_kwh"] == 12.0


def test_daily_energy_falls_back_to_power_without_counters(tmp_path):
    store = HistoryStore(str(tmp_path / "ems.sqlite"))
    day_start = datetime(2026, 7, 10, tzinfo=_AMS)
    day_end = day_start + timedelta(days=1)

    async def run():
        await store.init()
        for m in (0, 5, 10):
            raw = _raw(grid=400.0)
            await store.record(f"2026-07-10T10:{m:02d}:00+00:00", raw, reconstruct(raw))
        await materialize_observations(store, day_start, day_end)
        await materialize_daily_energy(store, day_start, day_end)
        return await store.daily_energy_between("2026-07-10", "2026-07-11")

    d = asyncio.run(run())[0]
    assert d["energy_source"] == "power"
    assert d["grid_import_kwh"] == 0.1  # 400 W × 0.25 h


def test_meter_counters_purged_with_samples(tmp_path):
    store = HistoryStore(str(tmp_path / "ems.sqlite"))

    async def run():
        await store.init()
        await store.record_meter_counters(_t(1).isoformat(), (MeterCounter("p1", 1.0, 0.0),))
        await store.record_meter_counters(_t(1, day=20).isoformat(),
                                          (MeterCounter("p1", 2.0, 0.0),))
        await store.purge_older_than(_t(0, day=15).isoformat())
        return await store.meter_counters_between("2026-01-01", "2027-01-01")

    rows = asyncio.run(run())
    assert [r["import_kwh"] for r in rows] == [2.0]
