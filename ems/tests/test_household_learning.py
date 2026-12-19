"""Tests for ems.household_learning (day review phases 33-34): personal estimate + day scoring.

All pure: canned observation/plan dicts, Europe/Amsterdam local days, no I/O or hardware."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from ems.household_learning import Profile, evaluate_day, personal_w

AMS = ZoneInfo("Europe/Amsterdam")


def at(y: int, m: int, d: int, h: int = 0, mi: int = 0, fold: int = 0) -> datetime:
    """Aware Amsterdam local datetime."""
    return datetime(y, m, d, h, mi, tzinfo=AMS, fold=fold)


def iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat()


def obs(dt: datetime, load: object, solar: object = 0.0, **kw) -> dict:
    row = {
        "slot_start": iso(dt),
        "mean_non_ev_load_w": load,
        "mean_solar_w": solar,
        "samples": 90,
        "coverage": 1.0,
        "flags": "[]",
    }
    row.update(kw)
    return row


def plan(
    target: datetime,
    load: object,
    solar: object = 0.0,
    personal: object = None,
    issued: datetime | None = None,
) -> dict:
    issued = issued if issued is not None else target - timedelta(hours=12)
    return {
        "issued_at": iso(issued),
        "target_start": iso(target),
        "load_w": load,
        "solar_w": solar,
        "personal_w": personal,
    }


def noon_rows(days: list[int], load: float = 500.0, month: int = 12) -> list[dict]:
    return [obs(at(2026, month, d, 12, 0), load) for d in days]


# Dec 2026: Mon 7 .. Fri 11, Sat 12, Sun 13, Mon 14, Sat 19.
MON_14_NOON = at(2026, 12, 14, 12, 0)
MON_14_MIDNIGHT = at(2026, 12, 14)


# ---------------------------------------------------------------------------------------------
# Profile / personal_w
# ---------------------------------------------------------------------------------------------


class TestProfile:
    def test_learns_comparable_weekday_quarter(self):
        rows = noon_rows([4, 7, 8, 9, 10, 11])
        assert Profile(rows, AMS, cutoff=MON_14_MIDNIGHT).predict(MON_14_NOON) == 500.0

    def test_target_inside_slot_uses_that_slot(self):
        rows = noon_rows([7, 8, 9, 10])
        p = Profile(rows, AMS, cutoff=MON_14_MIDNIGHT)
        assert p.predict(MON_14_NOON + timedelta(minutes=7)) == 500.0
        assert p.predict(MON_14_NOON + timedelta(minutes=15)) is None  # other quarter, no data

    def test_requires_four_distinct_dates(self):
        assert personal_w(noon_rows([9, 10, 11]), MON_14_NOON, AMS, cutoff=MON_14_MIDNIGHT) is None
        assert (
            personal_w(noon_rows([8, 9, 10, 11]), MON_14_NOON, AMS, cutoff=MON_14_MIDNIGHT) == 500.0
        )

    def test_robust_to_outlier(self):
        rows = [
            obs(at(2026, 12, d, 12), w)
            for d, w in zip([4, 7, 8, 9, 10, 11], [480, 500, 520, 510, 490, 5000], strict=True)
        ]
        assert personal_w(rows, MON_14_NOON, AMS, cutoff=MON_14_MIDNIGHT) == 500.0

    def test_weekday_and_weekend_are_separate(self):
        rows = noon_rows([7, 8, 9, 10, 11], 500.0) + noon_rows([5, 6, 12, 13], 2000.0)
        p = Profile(rows, AMS, cutoff=at(2026, 12, 19))
        assert p.predict(at(2026, 12, 19, 12)) == 2000.0  # Saturday
        assert p.predict(MON_14_NOON) == 500.0

    def test_no_data_after_cutoff(self):
        rows = noon_rows([9, 10, 11, 15])
        target = at(2026, 12, 16, 12)
        assert personal_w(rows, target, AMS, cutoff=at(2026, 12, 14, 13)) is None
        assert personal_w(rows, target, AMS, cutoff=at(2026, 12, 16)) == 500.0

    def test_no_same_target_day_leakage(self):
        rows = noon_rows([9, 10, 11, 14])  # Dec 14 noon is complete before the cutoff
        assert personal_w(rows, MON_14_NOON, AMS, cutoff=at(2026, 12, 14, 18)) is None

    def test_incomplete_interval_at_cutoff_is_ignored(self):
        rows = noon_rows([8, 9, 10, 11])
        assert personal_w(rows, MON_14_NOON, AMS, cutoff=at(2026, 12, 11, 12, 10)) is None
        assert personal_w(rows, MON_14_NOON, AMS, cutoff=at(2026, 12, 11, 12, 15)) == 500.0

    def test_lookback_is_42_days(self):
        old = [obs(at(2026, 10, d, 12), 500.0) for d in (27, 28, 29, 30)]
        assert personal_w(old, MON_14_NOON, AMS, cutoff=MON_14_MIDNIGHT) is None
        edge = [obs(at(2026, 11, d, 12), 500.0) for d in (2, 3, 4, 5)]  # Nov 2 = D-42
        assert personal_w(edge, MON_14_NOON, AMS, cutoff=MON_14_MIDNIGHT) == 500.0

    @pytest.mark.parametrize(
        "bad",
        [
            {"flags": '["low_coverage"]'},
            {"flags": ["manual_override"]},
            {"flags": "not json"},
            {"flags": 7},
            {"coverage": 0.79},
            {"coverage": None},
            {"samples": 0},
            {"mean_non_ev_load_w": float("nan")},
            {"mean_non_ev_load_w": float("inf")},
            {"mean_non_ev_load_w": -500.0},
            {"mean_non_ev_load_w": 40_000.0},
            {"mean_non_ev_load_w": None},
            {"mean_non_ev_load_w": "500"},
            {"mean_non_ev_load_w": True},
            {"slot_start": "2026-12-11T12:00:00"},  # naive
            {"slot_start": "garbage"},
        ],
    )
    def test_invalid_rows_are_ignored(self, bad):
        row = obs(at(2026, 12, 11, 12), 500.0)
        row.update(bad)
        rows = noon_rows([8, 9, 10]) + [row]
        assert personal_w(rows, MON_14_NOON, AMS, cutoff=MON_14_MIDNIGHT) is None

    def test_small_negative_noise_is_clamped_not_rejected(self):
        rows = noon_rows([8, 9, 10]) + [obs(at(2026, 12, 11, 12), -30.0)]
        assert personal_w(rows, MON_14_NOON, AMS, cutoff=MON_14_MIDNIGHT) == 500.0

    def test_profile_ignores_solar_validity(self):
        rows = noon_rows([8, 9, 10]) + [obs(at(2026, 12, 11, 12), 500.0, solar=None)]
        assert personal_w(rows, MON_14_NOON, AMS, cutoff=MON_14_MIDNIGHT) == 500.0

    def test_duplicate_utc_slot_rejects_all_copies(self):
        dup = obs(at(2026, 12, 11, 12), 500.0)
        rows = noon_rows([8, 9, 10]) + [dup, dict(dup)]
        assert personal_w(rows, MON_14_NOON, AMS, cutoff=MON_14_MIDNIGHT) is None

    def test_dst_fallback_duplicate_counts_as_one_date(self):
        # Sun 2026-10-25: local 02:15 occurs twice (00:15Z and 01:15Z).
        fold0 = obs(at(2026, 10, 25, 2, 15, fold=0), 400.0)
        fold1 = obs(at(2026, 10, 25, 2, 15, fold=1), 600.0)
        assert fold0["slot_start"] != fold1["slot_start"]
        target = at(2026, 10, 31, 2, 15)  # Saturday
        cutoff = at(2026, 10, 31)
        others = [obs(at(2026, 10, d, 2, 15), 500.0) for d in (17, 18, 24)]
        assert personal_w(others + [fold0, fold1], target, AMS, cutoff=cutoff) == 500.0
        # Two other dates + the doubled date = 3 distinct dates -> not enough.
        assert personal_w(others[1:] + [fold0, fold1], target, AMS, cutoff=cutoff) is None

    def test_zone_name_and_wrapper_agree(self):
        rows = noon_rows([4, 7, 8, 9, 10, 11])
        p = Profile(rows, "Europe/Amsterdam", cutoff=MON_14_MIDNIGHT)
        assert p.predict(MON_14_NOON) == personal_w(rows, MON_14_NOON, AMS, cutoff=MON_14_MIDNIGHT)
        assert p.cutoff == MON_14_MIDNIGHT.astimezone(UTC)

    def test_naive_arguments_raise(self):
        with pytest.raises(ValueError):
            Profile([], AMS, cutoff=datetime(2026, 12, 14))
        with pytest.raises(ValueError):
            Profile([], AMS, cutoff=MON_14_MIDNIGHT).predict(datetime(2026, 12, 14, 12))

    def test_empty_and_junk_input(self):
        assert personal_w(None, MON_14_NOON, AMS, cutoff=MON_14_MIDNIGHT) is None
        assert personal_w([None, 3, "x"], MON_14_NOON, AMS, cutoff=MON_14_MIDNIGHT) is None


# ---------------------------------------------------------------------------------------------
# evaluate_day
# ---------------------------------------------------------------------------------------------

DAY_START = at(2026, 12, 14)
DAY_END = at(2026, 12, 15)


class TestEvaluateDay:
    @pytest.mark.parametrize(
        ("start", "end", "slots"),
        [
            (at(2026, 12, 14), at(2026, 12, 15), 96),
            (at(2026, 3, 29), at(2026, 3, 30), 92),  # spring forward
            (at(2026, 10, 25), at(2026, 10, 26), 100),  # fall back
        ],
    )
    def test_slot_count_accounts_for_dst(self, start, end, slots):
        assert evaluate_day([], [], start, end, AMS)["slots"] == slots

    def test_no_data(self):
        r = evaluate_day(None, None, DAY_START, DAY_END, AMS)
        assert r == {
            "slots": 96,
            "matched": 0,
            "load_kwh": None,
            "expected_load_kwh": None,
            "solar_kwh": None,
            "expected_solar_kwh": None,
            "load_mae_w": None,
            "solar_mae_w": None,
            "personal_matched": 0,
            "personal_mae_w": None,
            "baseline_mae_w": None,
            "peak_time": None,
            "peak_delta_w": None,
        }

    def test_basic_scoring_and_shared_personal_mask(self):
        a, b = at(2026, 12, 14, 12), at(2026, 12, 14, 12, 15)
        planned = [plan(a, 500, 100, personal=450), plan(b, 500, 100, personal=None)]
        observed = [obs(a, 600, 200), obs(b, 300, 100)]
        r = evaluate_day(planned, observed, DAY_START, DAY_END, AMS)
        assert r["matched"] == 2
        assert r["load_kwh"] == 0.225
        assert r["expected_load_kwh"] == 0.25
        assert r["solar_kwh"] == 0.075
        assert r["expected_solar_kwh"] == 0.05
        assert r["load_mae_w"] == 150.0
        assert r["solar_mae_w"] == 50.0
        # Personal vs baseline only on slot a (the only one with a personal estimate).
        assert r["personal_matched"] == 1
        assert r["personal_mae_w"] == 150.0
        assert r["baseline_mae_w"] == 100.0
        assert r["peak_time"] == "12:15"
        assert r["peak_delta_w"] == -200.0

    def test_baseline_equals_load_mae_when_personal_everywhere(self):
        slots = [at(2026, 12, 14, 8, 15 * i) for i in range(4)]
        planned = [plan(s, 400, personal=500) for s in slots]
        observed = [obs(s, 500 + 10 * i) for i, s in enumerate(slots)]
        r = evaluate_day(planned, observed, DAY_START, DAY_END, AMS)
        assert r["personal_matched"] == 4
        assert r["baseline_mae_w"] == r["load_mae_w"] == 115.0
        assert r["personal_mae_w"] == 15.0

    def test_no_hindsight_and_earliest_issue_wins(self):
        t = at(2026, 12, 14, 12)
        late_only = at(2026, 12, 14, 13)
        planned = [
            plan(t, 500, issued=at(2026, 12, 13, 20)),
            plan(t, 700, issued=at(2026, 12, 13, 10)),  # earliest valid issue -> chosen
            plan(t, 100, issued=t),  # issued at target: hindsight
            plan(t, 600, issued=t + timedelta(minutes=5)),  # after target: hindsight
            plan(late_only, 900, issued=late_only + timedelta(minutes=1)),
        ]
        observed = [obs(t, 700), obs(late_only, 900)]
        r = evaluate_day(planned, observed, DAY_START, DAY_END, AMS)
        assert r["matched"] == 1
        assert r["expected_load_kwh"] == 0.175
        assert r["load_mae_w"] == 0.0

    def test_earliest_issue_personal_is_used_even_if_none(self):
        t = at(2026, 12, 14, 12)
        planned = [
            plan(t, 500, personal=None, issued=at(2026, 12, 13, 8)),
            plan(t, 500, personal=480, issued=at(2026, 12, 13, 9)),
        ]
        r = evaluate_day(planned, [obs(t, 500)], DAY_START, DAY_END, AMS)
        assert r["personal_matched"] == 0
        assert r["personal_mae_w"] is None and r["baseline_mae_w"] is None

    def test_invalid_plan_rows_rejected(self):
        t = at(2026, 12, 14, 12)
        planned = [
            {**plan(t, 500), "issued_at": "2026-12-13T12:00:00"},  # naive
            {**plan(t, 500), "target_start": iso(t + timedelta(minutes=5))},  # misaligned
            plan(t, float("nan")),
            plan(t, 500, solar=None),
            plan(t, -400),
        ]
        r = evaluate_day(planned, [obs(t, 500)], DAY_START, DAY_END, AMS)
        assert r["matched"] == 0

    def test_invalid_personal_is_treated_as_unlearned(self):
        t = at(2026, 12, 14, 12)
        r = evaluate_day(
            [plan(t, 500, personal=float("nan"))], [obs(t, 600)], DAY_START, DAY_END, AMS
        )
        assert r["matched"] == 1 and r["personal_matched"] == 0

    def test_observation_quarantine(self):
        times = [at(2026, 12, 14, 10, 0) + timedelta(minutes=15 * i) for i in range(9)]
        planned = [plan(t, 500, 0) for t in times] + [plan(DAY_END, 500, 0)]
        dup = obs(times[3], 500)
        observed = [
            obs(times[0], 500),  # valid
            obs(times[1], 500, coverage=0.79),  # under 80%
            obs(times[2], 500, flags='["low_coverage"]'),  # flagged
            dup,
            dict(dup),  # duplicate slot
            obs(times[4], float("nan")),  # invalid load
            obs(times[5], 500, flags="{oops"),  # malformed flags
            {**obs(times[6], 500), "slot_start": "2026-12-14T11:30:00"},  # naive
            obs(times[7], 500, solar=None),  # invalid solar: shared mask
            obs(times[8], 500, coverage=0.8),  # exactly 80%: accepted
            obs(DAY_END, 500),  # outside [start, end)
        ]
        r = evaluate_day(planned, observed, DAY_START, DAY_END, AMS)
        assert r["matched"] == 2

    def test_sparse_day(self):
        slots = [DAY_START + timedelta(minutes=15 * i) for i in range(96)]
        planned = [plan(s, 300, 0) for s in slots]
        r = evaluate_day(planned, [obs(slots[40], 400, 0)], DAY_START, DAY_END, AMS)
        assert r["slots"] == 96 and r["matched"] == 1
        assert r["load_kwh"] == 0.1 and r["expected_load_kwh"] == 0.075
        assert r["peak_time"] == "10:00" and r["peak_delta_w"] == 100.0

    def test_observations_without_plan_are_not_scored(self):
        t = at(2026, 12, 14, 12)
        r = evaluate_day([], [obs(t, 500)], DAY_START, DAY_END, AMS)
        assert r["matched"] == 0 and r["load_kwh"] is None

    def test_peak_on_fallback_day_and_tie_prefers_earliest(self):
        start, end = at(2026, 10, 25), at(2026, 10, 26)
        first = at(2026, 10, 25, 2, 15, fold=0)
        second = at(2026, 10, 25, 2, 15, fold=1)
        later = at(2026, 10, 25, 9)
        planned = [plan(first, 500), plan(second, 500), plan(later, 500)]
        observed = [obs(first, 600), obs(second, 1500), obs(later, 1500)]
        r = evaluate_day(planned, observed, start, end, AMS)
        assert r["slots"] == 100 and r["matched"] == 3
        assert r["peak_time"] == "02:15"  # second 02:15 (01:15Z) wins the tie with 09:00
        assert r["peak_delta_w"] == 1000.0

    def test_argument_validation(self):
        with pytest.raises(ValueError):
            evaluate_day([], [], datetime(2026, 12, 14), DAY_END, AMS)
        with pytest.raises(ValueError):
            evaluate_day([], [], DAY_END, DAY_START, AMS)
