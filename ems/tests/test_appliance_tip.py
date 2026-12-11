"""Morning push: today's cheapest window for the washing machine / dishwasher."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from ems.consumers.start_advice import scoring_from_settings
from ems.detectors import (
    APPLIANCE_TIP_KWH,
    appliance_advice,
    appliance_advice_ahead,
    appliance_tip_today,
)
from ems.notify import PUSH_KEYS

TZ = ZoneInfo("Europe/Amsterdam")
DAY = datetime(2026, 12, 9, tzinfo=TZ)


@dataclass
class Slot:
    start: datetime
    eur_per_kwh: float
    origin: str = "live"


def _day(price_at, *, origin="live"):
    return [Slot(DAY + timedelta(minutes=15 * i), price_at(i), origin) for i in range(96)]


def _cheap_afternoon(i):  # 14:00-16:00 at €0.10, otherwise €0.30
    return 0.10 if 56 <= i < 64 else 0.30


def test_morning_tip_names_the_cheapest_window_and_the_saving():
    tip = appliance_tip_today(_day(_cheap_afternoon), now=DAY.replace(hour=7, minute=3))
    assert tip is not None and tip["key"] == "appliance_tip" and tip["key"] in PUSH_KEYS
    assert tip["title"] == "Vandaag goedkoop: 14:00–16:00"
    assert "was- of vaatwasser" in tip["body"] and "€0,10/kWh" in tip["body"]
    assert tip["dedupe_key"] == "appliance_tip:2026-12-09"  # once per day
    remaining_avg = (8 * 0.10 + 60 * 0.30) / 68  # 07:00-24:00, no solar → plain prices
    assert f"€{(remaining_avg - 0.10) * APPLIANCE_TIP_KWH:.2f}".replace(".", ",") in tip["body"]


def test_only_in_the_morning_send_window():
    slots = _day(_cheap_afternoon)
    assert appliance_tip_today(slots, now=DAY.replace(hour=6, minute=55)) is None
    assert appliance_tip_today(slots, now=DAY.replace(hour=9, minute=55)) is not None
    assert appliance_tip_today(slots, now=DAY.replace(hour=10, minute=0)) is None
    assert appliance_tip_today(slots, now=DAY.replace(hour=8), send_hour=8) is not None
    assert appliance_tip_today(slots, now=DAY.replace(hour=7), send_hour=8) is None


def test_no_tip_on_a_flat_day_or_without_real_prices():
    now = DAY.replace(hour=7)
    assert appliance_tip_today(_day(lambda i: 0.25 + (i % 2) * 0.001), now=now) is None
    assert appliance_tip_today(_day(_cheap_afternoon, origin="fixed_backup"), now=now) is None
    assert appliance_tip_today([], now=now) is None
    # A higher bar suppresses a real but small saving.
    assert appliance_tip_today(_day(_cheap_afternoon), now=now, min_saving_eur=5.0) is None


def test_negative_prices_read_as_money_back():
    tip = appliance_tip_today(_day(lambda i: -0.05 if 48 <= i < 56 else 0.25),
                              now=DAY.replace(hour=7))
    assert tip is not None and "je krijgt €0,05/kWh toe" in tip["body"]


def test_own_solar_moves_the_tip_to_midday():
    # Prices: night-ish cheapest at 20:00-22:00 (€0.20) vs midday €0.24. Solar surplus at
    # 12:00-14:00 makes midday effectively cheaper.
    slots = _day(lambda i: 0.20 if 80 <= i < 88 else 0.24)
    p50 = {s.start: (3000.0 if 48 <= i < 56 else 0.0) for i, s in enumerate(slots)}
    load = {s.start: 300.0 for s in slots}
    scoring = scoring_from_settings({}, p50_w_by_slot=p50, load_w_by_slot=load, site_tz=TZ)
    tip = appliance_tip_today(slots, now=DAY.replace(hour=7), scoring=scoring)
    assert tip is not None and tip["title"] == "Vandaag goedkoop: 12:00–14:00"
    assert "eigen zonnestroom" in tip["body"]


def test_respects_quiet_hours():
    slots = _day(lambda i: 0.05 if i >= 88 else 0.30)  # cheapest 22:00-24:00
    scoring = scoring_from_settings({"consumers.quiet_hours": "22:00-07:00"}, site_tz=TZ)
    tip = appliance_tip_today(slots, now=DAY.replace(hour=7), scoring=scoring)
    assert tip is None or "22:00" not in tip["title"]


def test_detector_runner_sends_it_and_a_disabled_tip_sends_nothing(tmp_path):
    from ems.notify import Notifier
    from ems.storage.history import HistoryStore
    from ems.web.api import _run_detectors

    store = HistoryStore(str(tmp_path / "ems.sqlite"))
    asyncio.run(store.init())
    sent = []

    class Rec(Notifier):
        async def send(self, key, title, body, **kw):
            sent.append(key)
            return await super().send(key, title, body, **kw)

    n = Rec(store, {})
    now = DAY.replace(hour=7, minute=5)
    asyncio.run(_run_detectors(store, n, now, appliance_tip=None))
    assert "appliance_tip" not in sent
    asyncio.run(_run_detectors(store, n, now, appliance_tip={
        "price_slots_today": _day(_cheap_afternoon), "scoring": None,
        "send_hour": 7, "min_saving_eur": 0.10}))
    asyncio.run(_run_detectors(store, n, now + timedelta(minutes=5), appliance_tip={
        "price_slots_today": _day(_cheap_afternoon), "scoring": None,
        "send_hour": 7, "min_saving_eur": 0.10}))
    rows = asyncio.run(store.notifications_between("2020-01-01T00:00:00+00:00",
                                                   "2030-01-01T00:00:00+00:00"))
    assert [r["key"] for r in rows if r["key"] == "appliance_tip"] == ["appliance_tip"]  # deduped


def test_solar_alone_is_not_sold_as_a_saving():
    # Flat prices, a sunny midday: a run at any midday moment gets the same solar credit, so the
    # baseline must count it too — only the real edge over an average moment is claimed.
    slots = _day(lambda i: 0.25)
    p50 = {s.start: (3000.0 if 40 <= i < 64 else 0.0) for i, s in enumerate(slots)}
    load = {s.start: 300.0 for s in slots}
    scoring = scoring_from_settings({}, p50_w_by_slot=p50, load_w_by_slot=load, site_tz=TZ)
    tip = appliance_tip_today(slots, now=DAY.replace(hour=7), scoring=scoring,
                              min_saving_eur=0.0)
    assert tip is not None
    import re
    saving = float(re.search(r"zo'n €([0-9,]+)", tip["body"]).group(1).replace(",", "."))
    remaining = 68  # 07:00-24:00
    credit_slots = 24  # 10:00-16:00
    # Best window is fully solar; the baseline averages solar over the day — far below the
    # naive "flat price minus solar" claim.
    naive = 2.2 * 0.25
    assert saving < naive * credit_slots / remaining + 0.05


def test_never_proposes_a_start_in_the_past():
    tip = appliance_tip_today(_day(lambda i: 0.10 if 28 <= i < 36 else 0.30),  # 07:00-09:00
                              now=DAY.replace(hour=7, minute=10))
    assert tip is None or not tip["title"].startswith("Vandaag goedkoop: 07:00")

def test_dashboard_and_morning_push_share_the_advice():
    slots = _day(_cheap_afternoon)
    now = DAY.replace(hour=8)
    advice = appliance_advice(slots, now=now)
    notification = appliance_tip_today(slots, now=now)
    assert advice is not None and notification is not None
    assert advice["title"] == notification["title"]
    assert advice["body"] == notification["body"]
    assert advice["assumed_kwh"] == APPLIANCE_TIP_KWH
    assert appliance_advice(slots, now=DAY.replace(hour=11)) is not None
    assert appliance_tip_today(slots, now=DAY.replace(hour=11)) is None
    assert appliance_advice(slots, now=DAY.replace(hour=16)) is None


# --- Dashboard alignment: one advice for web Home + app, next 24 h (past midnight) ---

def _two_days(price_at):
    return [Slot(DAY + timedelta(minutes=15 * i), price_at(i % 96)) for i in range(192)]


def test_ahead_advice_looks_past_midnight():
    # Evening now (21:00), cheapest at 02:00-04:00 tomorrow.
    slots = _two_days(lambda i: 0.08 if 8 <= i < 16 else 0.30)
    advice = appliance_advice_ahead(slots, now=DAY.replace(hour=21))
    assert advice is not None and advice["kind"] == "shift"
    assert advice["start"] == (DAY + timedelta(days=1, hours=2)).isoformat()
    assert advice["saving_eur"] > 0.10 and advice["horizon_hours"] == 24
    # The push keeps its today-only contract: nothing cheap is left today.
    assert appliance_advice(slots, now=DAY.replace(hour=21)) is None


def test_ahead_advice_says_now_when_the_cheapest_window_starts_now():
    slots = _two_days(_cheap_afternoon)
    advice = appliance_advice_ahead(slots, now=DAY.replace(hour=14, minute=5))
    assert advice is not None and advice["kind"] == "now"


def test_ahead_advice_is_flat_when_it_hardly_matters():
    slots = _two_days(lambda i: 0.25 + (i % 2) * 0.001)
    advice = appliance_advice_ahead(slots, now=DAY.replace(hour=9, minute=5))
    assert advice is not None and advice["kind"] in ("flat", "now")
    assert advice["saving_eur"] < 0.10


def test_ahead_advice_respects_quiet_hours_and_fixed_backup():
    slots = _two_days(lambda i: 0.08 if 8 <= i < 16 else 0.30)
    scoring = scoring_from_settings({"consumers.quiet_hours": "22:00-07:00"}, site_tz=TZ)
    advice = appliance_advice_ahead(slots, now=DAY.replace(hour=21), scoring=scoring)
    assert advice is not None
    start = datetime.fromisoformat(advice["start"])
    assert start.hour >= 7 and start.hour < 22
    backup = [Slot(s.start, s.eur_per_kwh, "fixed_backup") for s in slots]
    assert appliance_advice_ahead(backup, now=DAY.replace(hour=21)) is None


def test_ahead_advice_says_solar_only_when_half_the_run_is_on_solar():
    from ems.consumers.start_advice import StartAdviceScoring

    slots = _two_days(lambda i: 0.25)

    def scoring(solar_quarters: range) -> StartAdviceScoring:
        noon = DAY.replace(hour=12)
        p50 = {noon + timedelta(minutes=15 * q): 4000.0 for q in solar_quarters}
        load = {s.start: 0.0 for s in slots}
        return StartAdviceScoring(p50_w_by_slot=p50, load_w_by_slot=load, site_tz=TZ)

    now = DAY.replace(hour=9, minute=5)
    one = appliance_advice_ahead(slots, now=now, scoring=scoring(range(1)))
    assert one is not None and one["solar_slots"] == 1 and one["uses_solar"] is False
    six = appliance_advice_ahead(slots, now=now, scoring=scoring(range(6)))
    assert six is not None and six["solar_slots"] == 6 and six["uses_solar"] is True
    plain = appliance_advice_ahead(slots, now=now)
    assert plain is not None and plain["solar_slots"] == 0 and plain["uses_solar"] is False
