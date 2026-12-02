from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from ems.sources.prices import (
    SLOTS_PER_DAY,
    MockPriceSource,
    PriceSlot,
    current_price,
    merge_price_window,
    price_for_hour,
)

AMS = ZoneInfo("Europe/Amsterdam")


def _clock_at(dt):
    return lambda: dt


def test_price_curve_night_cheaper_than_evening_peak():
    assert price_for_hour(3) < price_for_hour(18)
    assert price_for_hour(8) > price_for_hour(3)  # morning peak > night


def test_mock_source_returns_two_days_of_quarter_hours():
    src = MockPriceSource(AMS, clock=_clock_at(datetime(2026, 6, 27, 10, 0, tzinfo=UTC)))
    slots = src.slots()
    assert len(slots) == 2 * SLOTS_PER_DAY
    assert all(s.start.tzinfo is not None for s in slots)
    # strictly increasing, 15-min apart
    assert slots[1].start - slots[0].start == timedelta(minutes=15)


def test_current_price_picks_slot_covering_now():
    now = datetime(2026, 6, 27, 18, 7, tzinfo=AMS)  # evening peak
    src = MockPriceSource(AMS, clock=_clock_at(now))
    assert current_price(src.slots(), now) == price_for_hour(18)


def test_current_price_none_outside_horizon():
    now = datetime(2026, 6, 27, 12, 0, tzinfo=AMS)
    src = MockPriceSource(AMS, clock=_clock_at(now))
    far_future = datetime(2030, 1, 1, tzinfo=AMS)
    assert current_price(src.slots(), far_future) is None


def _assert_complete_days_strictly_increasing(slots, expected):
    # Strong DST guard: two complete local days, each instant strictly later than the previous
    # (no duplicates, no backwards jumps across a transition).
    assert len(slots) == expected
    assert all(
        slots[i + 1].start.astimezone(UTC) > slots[i].start.astimezone(UTC)
        for i in range(len(slots) - 1)
    )


def test_slots_spring_forward_day_strictly_increasing():
    # 2026-03-29 (EU spring forward, 23-hour day).
    src = MockPriceSource(AMS, clock=_clock_at(datetime(2026, 3, 29, 0, 30, tzinfo=AMS)))
    _assert_complete_days_strictly_increasing(src.slots(), 92 + 96)


def test_slots_fall_back_day_strictly_increasing():
    # 2026-10-25 (EU fall back, 25-hour day).
    src = MockPriceSource(AMS, clock=_clock_at(datetime(2026, 10, 25, 0, 30, tzinfo=AMS)))
    _assert_complete_days_strictly_increasing(src.slots(), 100 + 96)


def test_merge_price_window_live_wins_on_overlap():
    t = datetime(2026, 11, 26, 10, 0, tzinfo=AMS)
    stored = [PriceSlot(t, 0.40)]  # stale hourly-expansion history
    live = [PriceSlot(t, 0.50)]  # corrected quarter-hour Tibber curve
    merged = merge_price_window(live, stored)
    assert len(merged) == 1
    assert merged[0].eur_per_kwh == 0.50


def test_merge_price_window_keeps_stored_only_slots():
    t_live = datetime(2026, 11, 26, 12, 0, tzinfo=AMS)
    t_hist = datetime(2026, 11, 25, 12, 0, tzinfo=AMS)
    merged = merge_price_window(
        [PriceSlot(t_live, 0.20)],
        [PriceSlot(t_hist, 0.11)],
    )
    assert {s.eur_per_kwh for s in merged} == {0.20, 0.11}
