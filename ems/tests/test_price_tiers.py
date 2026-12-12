"""Cheap / normal / expensive labels shared by the web dashboard and the iOS app."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from ems.price_tiers import (
    CHEAP,
    EXPENSIVE,
    NORMAL,
    price_bands,
    price_now,
    tier_by_start,
)
from ems.sources.prices import PriceSlot

TZ = ZoneInfo("Europe/Amsterdam")
Q = timedelta(minutes=15)


def _day(prices_by_hour, *, day=11, origin="live"):
    start = datetime(2026, 12, day, tzinfo=TZ)
    return [
        PriceSlot(start + Q * i, prices_by_hour(i // 4), origin)
        for i in range(96)
    ]


def _profile(hour):
    if hour < 6:
        return 0.08
    if 17 <= hour < 21:
        return 0.45
    if 7 <= hour < 9:
        return 0.32
    return 0.18


def test_cheapest_and_dearest_quarter_of_the_day():
    slots = _day(_profile)
    tiers = tier_by_start(slots, TZ)
    assert tiers[slots[0].start] == CHEAP            # 00:00
    assert tiers[slots[4 * 18].start] == EXPENSIVE   # 18:00
    assert tiers[slots[4 * 7].start] == EXPENSIVE    # 07:00
    assert tiers[slots[4 * 12].start] == NORMAL      # 12:00
    assert sum(t == CHEAP for t in tiers.values()) == 24
    assert sum(t == EXPENSIVE for t in tiers.values()) == 24


def test_flat_day_is_normal_throughout():
    slots = _day(lambda h: 0.25 + (0.01 if h == 18 else 0.0))
    assert set(tier_by_start(slots, TZ).values()) == {NORMAL}


def test_short_day_is_normal():
    slots = _day(_profile)[:8]
    assert set(tier_by_start(slots, TZ).values()) == {NORMAL}


def test_fixed_backup_gets_no_tier():
    slots = _day(_profile, origin="fixed_backup")
    assert set(tier_by_start(slots, TZ).values()) == {None}


def test_each_day_is_judged_on_its_own():
    # Tomorrow is cheaper across the board but still has its own cheap and expensive hours.
    today = _day(_profile)
    tomorrow = _day(lambda h: _profile(h) / 2, day=12)
    tiers = tier_by_start(today + tomorrow, TZ)
    assert tiers[tomorrow[4 * 18].start] == EXPENSIVE
    assert tiers[today[0].start] == CHEAP


def test_bands_merge_runs_and_break_on_gaps():
    slots = _day(_profile)
    tiers = tier_by_start(slots, TZ)
    bands = price_bands(slots, tiers)
    assert [b["tier"] for b in bands] == [CHEAP, NORMAL, EXPENSIVE, NORMAL, EXPENSIVE, NORMAL]
    assert bands[0]["start"].endswith("00:00:00+01:00")
    assert bands[0]["end"].endswith("06:00:00+01:00")
    gapped = slots[:10] + slots[12:]
    assert len(price_bands(gapped, tiers)) == len(bands) + 1


def test_price_now_points_at_next_cheap_window():
    slots = _day(_profile) + _day(_profile, day=12)
    tiers = tier_by_start(slots, TZ)
    now = datetime(2026, 12, 11, 22, 57, tzinfo=TZ)
    block = price_now(slots, tiers, now)
    assert block["eur_per_kwh"] == 0.18
    assert block["tier"] == NORMAL
    assert block["until"] == "2026-12-12T00:00:00+01:00"
    assert block["next_cheap"]["start"] == "2026-12-12T00:00:00+01:00"
    assert block["next_cheap"]["min_eur_per_kwh"] == 0.08
    assert block["next_expensive"]["start"] == "2026-12-12T07:00:00+01:00"


def test_price_now_outside_the_feed_is_none():
    slots = _day(_profile)
    later = datetime(2026, 12, 13, 12, tzinfo=TZ)
    assert price_now(slots, tier_by_start(slots, TZ), later) is None
