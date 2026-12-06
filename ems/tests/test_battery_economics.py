"""Measured RTE + wear-cost calculator (review V3/V4) — pure, advice only."""
from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

import pytest

from ems.battery_economics import (
    degradation_eur_per_kwh,
    estimate_round_trip_efficiency,
    estimate_rte_from_raw,
    throughput_from_raw,
)


def test_rte_equals_out_over_in_when_soc_unchanged():
    est = estimate_round_trip_efficiency(
        charged_ac_kwh=20.0, discharged_ac_kwh=17.0, soc_start_pct=50, soc_end_pct=50,
        usable_kwh=10.0,
    )
    assert est.rte == pytest.approx(0.85)
    assert est.one_way_eta == pytest.approx(math.sqrt(0.85))


def test_rte_accounts_for_energy_still_in_the_pack():
    # True η = 0.95 (RTE 0.9025). Charge 20 AC → 19 DC; discharge 14.25 AC → 15 DC; ΔE = +4.
    est = estimate_round_trip_efficiency(
        charged_ac_kwh=20.0, discharged_ac_kwh=14.25, soc_start_pct=30, soc_end_pct=70,
        usable_kwh=10.0,
    )
    assert est.rte == pytest.approx(0.9025, abs=1e-6)


@pytest.mark.parametrize(
    ("charged", "discharged", "start", "end", "fragment"),
    [
        (3.0, 2.5, 50, 50, "not enough"),         # < 1 cycle of throughput
        (12.0, 2.0, 10, 90, "SoC changed"),       # ΔE 8 kWh > 50 % of charged
        (12.0, 13.0, 50, 50, "implausible"),      # more out than in
        (12.0, 0.0, 50, 50, "not enough"),
    ],
)
def test_rte_refuses_untrustworthy_windows(charged, discharged, start, end, fragment):
    est = estimate_round_trip_efficiency(
        charged_ac_kwh=charged, discharged_ac_kwh=discharged, soc_start_pct=start,
        soc_end_pct=end, usable_kwh=10.0,
    )
    assert est.rte is None
    assert fragment in est.reason


def test_throughput_from_raw_buckets_per_quarter_and_signs():
    t0 = datetime(2026, 12, 1, tzinfo=UTC)
    rows = []
    # 4 slots charging at −2000 W, 4 slots discharging at +1700 W (two samples per slot).
    for k in range(8):
        w = -2000.0 if k < 4 else 1700.0
        for sec in (0, 450):
            rows.append({"ts": (t0 + timedelta(minutes=15 * k, seconds=sec)).isoformat(),
                         "battery_power_w": w, "soc_pct": 50.0})
    charged, discharged, first, last = throughput_from_raw(rows)
    assert charged == pytest.approx(2.0)
    assert discharged == pytest.approx(1.7)
    assert first == 50.0 and last == 50.0


def test_estimate_from_raw_without_soc_is_none():
    rows = [{"ts": "2026-12-01T00:00:00+00:00", "battery_power_w": -2000.0}]
    assert estimate_rte_from_raw(rows, usable_kwh=10.0).rte is None


def test_degradation_without_calendar_attributes_everything_to_cycling():
    est = degradation_eur_per_kwh(6000.0, 10.0, 6000, 70)
    # 6000 cycles × 10 kWh × 0.85 average capacity = 51 000 kWh.
    assert est.lifetime_throughput_kwh == pytest.approx(51_000)
    assert est.eur_per_kwh == pytest.approx(6000 / 51_000)
    assert est.cycling_share == 1.0


def test_degradation_subtracts_calendar_ageing_share():
    # 6000 cycles at 300/yr = 20 y; calendar life 40 y → calendar takes half the fade.
    est = degradation_eur_per_kwh(6000.0, 10.0, 6000, 70, calendar_life_years=40,
                                  cycles_per_year=300)
    assert est.cycling_share == pytest.approx(0.5)
    assert est.eur_per_kwh == pytest.approx(0.5 * 6000 / 51_000)


def test_degradation_calendar_dominated_is_zero_marginal():
    est = degradation_eur_per_kwh(6000.0, 10.0, 6000, 70, calendar_life_years=10,
                                  cycles_per_year=200)
    assert est.eur_per_kwh == 0.0


@pytest.mark.parametrize("args", [(0, 10, 6000, 70), (6000, 0, 6000, 70), (6000, 10, 0, 70),
                                  (6000, 10, 6000, 0), (6000, 10, 6000, 120)])
def test_degradation_invalid_inputs(args):
    assert degradation_eur_per_kwh(*args).eur_per_kwh is None
