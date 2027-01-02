"""Forecast-driven notification detectors (BACKLOG B-75): notify only for predicted MEANINGFUL
events, sparse and confidence-backed, through the Notifier rails (`ems/notify.py`, B-20) that
`_run_backup` already proved end-to-end (`ems/web/api.py`).

Each detector below is PURE — plain data in, no clock reads, no I/O — and returns either `None`
("nothing to say right now") or a dict shaped exactly like `Notifier.send()`'s keyword arguments::

    {"key": str, "title": str, "body": str, "confidence": str, "dedupe_key": str}

so the caller can always do ``if (r := detector(...)) is not None: await notifier.send(**r)``.
Bodies follow the B-37 calm style (what happened + what EMS does + what you can do), kept to
one short sentence (well under the 200-char budget) — see each function's literal template.

`now` is always supplied by the caller and is assumed to be a LOCAL, tz-aware datetime (site
timezone) — the evening-window gate and the "tomorrow" calendar date both need local wall time,
and a pure function must not read the clock or a timezone itself.

None of these functions guess at missing data: an empty/absent forecast, plan, or baseline reads
as "nothing to say", never as a worst-case assumption — a false "grey day" or "cheap window"
notification born from missing data would be worse than staying quiet (CLAUDE.md fail-safe).

`typical_daily_solar_kwh` is NOT a detector — it is the caller-side helper that prepares
`low_solar_tomorrow`'s baseline argument (median of the last 14 days' actual solar from raw
history rows), kept here because it is pure and most naturally tested alongside its consumer.

`device_unreachable` (issue #128) is also pure aside from mutating a caller-owned
`DeviceUnreachableState`; it never writes to the battery. Open incidents survive EMS restart via
`open_incidents_from_notifications` over the existing `notifications` table.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from ems.retrospect import _floor, _mean, _parse

SLOT = timedelta(minutes=15)
_SLOT_HOURS = 0.25

# Shared once-a-day evening heads-up window for the two "look ahead to tomorrow" detectors
# (low_solar_tomorrow, price_opportunity): early evening is when a "tomorrow" heads-up is both
# fresh news (day-ahead prices/forecasts have just settled) and still actionable (time to plan
# the dishwasher, or simply not be surprised by a grey day) — before it, and long after it,
# repeating the same message would just be noise. Half-open so a cycle landing exactly on
# the boundary behaves deterministically.
_EVENING_START = time(17, 0)
_EVENING_END = time(21, 0)


def _nl(value: float) -> str:
    """One decimal with a Dutch decimal comma (notification copy is Dutch, #82)."""
    return f"{value:.1f}".replace(".", ",")


def _eur(value: float) -> str:
    """Euro amount with a Dutch decimal comma; three decimals below one cent so a small negative
    price never reads as €0,00 (review #82)."""
    digits = 3 if abs(value) < 0.01 else 2
    return f"€{value:.{digits}f}".replace(".", ",")


def _in_evening_window(now: datetime) -> bool:
    t = now.time()
    return _EVENING_START <= t < _EVENING_END


def low_solar_tomorrow(
    p50_by_slot_tomorrow: dict[datetime, float],
    typical_daily_kwh: float | None,
    *,
    now: datetime,
) -> dict[str, Any] | None:
    """"Grey day tomorrow" heads-up: tomorrow's forecast solar (P50, summed to kWh) is under 40%
    of the recent typical daily yield. `typical_daily_kwh` is computed by the CALLER (see
    `typical_daily_solar_kwh` below) — this function never estimates a baseline itself. Fires
    only in the 17:00-21:00 local evening window (once a day, not a running nag); never on an
    empty forecast or a missing/non-positive baseline (nothing to compare against yet)."""
    if not p50_by_slot_tomorrow:
        return None
    if typical_daily_kwh is None or typical_daily_kwh <= 0:
        return None
    if not _in_evening_window(now):
        return None

    tomorrow_kwh = sum(w * _SLOT_HOURS / 1000.0 for w in p50_by_slot_tomorrow.values())
    if tomorrow_kwh >= 0.4 * typical_daily_kwh:
        return None

    tomorrow = now.date() + timedelta(days=1)
    return {
        "key": "low_solar_tomorrow",
        "title": "Morgen weinig zon",
        "body": (
            f"Voor morgen is ongeveer {_nl(tomorrow_kwh)} kWh zon verwacht, normaal is dat "
            f"{_nl(typical_daily_kwh)} kWh. EMS laadt daarom vooral 's nachts bij als stroom "
            "goedkoop is. Je hoeft niets te doen."
        ),
        "confidence": "medium",
        "dedupe_key": f"low_solar:{tomorrow.isoformat()}",
    }


def plug_in_plan(response, charger):
    """Match the current car plan to fresh physical plug evidence when available."""
    from ems.charger_monitor import MAX_AGE

    plan = response.get("plan")
    if (
        not plan
        or response.get("paused_for_away")
        or (response.get("soc") or {}).get("stale")
        or response.get("skip_today", {}).get("active")
    ):
        return None
    if charger is not None:
        age = charger.get("age_s")
        if (
            charger.get("state") != "unplugged"
            or type(age) not in (int, float)
            or not 0 <= age < MAX_AGE
            or charger.get("warning")
        ):
            return None
    trip = (response.get("journey") or {}).get("recommended")
    if trip:
        if trip["status"] == "met" or not trip["windows"]:
            return None
        first = trip["windows"][0]
        plan = {
            "windows": [{
                "start": first["start"], "battery_kwh": first["grid_kwh"] + first["solar_kwh"]
            }],
            "deadlines": [{"ready_by": trip["ready_by"], "min_pct": int(trip["target_pct"])}],
            "active_until": first["end"],
        }
    return {
        **plan, "plug_confirmed_empty": charger is not None,
        "car_id": (response.get("car") or {}).get("id", ""),
        "trip_revision": response.get("trip_revision") or 0,
    }


def ev_plug_in_reminder(
    car_plan: dict[str, Any] | None,
    car_charging_now: bool,
    *,
    now: datetime,
) -> dict[str, Any] | None:
    """Reminder to plug the car in: the cheapest planned charge window (the earliest entry of
    `car_plan["windows"]`, from `ems.ev_planner.plan_car_charging` — its windows are chronological
    and never start in the past) starts within the next 3 hours, and the car isn't already
    charging. `car_plan` is the PLAN sub-dict, not the full `/api/car/plan` response envelope;
    `None`/no windows (EV advice off, no anchor/schedule, or nothing left to charge for) is
    silently "nothing to remind about"."""
    if car_charging_now or not car_plan:
        return None
    windows = car_plan.get("windows") or []
    if not windows:
        return None

    w = windows[0]
    start = datetime.fromisoformat(w["start"]).astimezone(now.tzinfo)
    delta = start.astimezone(UTC) - now.astimezone(UTC)
    if car_plan.get("active_until") and now.astimezone(UTC) < datetime.fromisoformat(
        car_plan["active_until"]
    ).astimezone(UTC):
        delta = max(delta, timedelta(0))
    if delta < timedelta(0) or delta > timedelta(hours=3):
        return None

    kwh = float(w.get("battery_kwh", 0.0))
    if "plug_confirmed_empty" in car_plan:
        # A previous departure can still have a shortfall even when this slot was
        # allocated to another trip. Use the planner's actual assignment.
        slots = car_plan.get("slots") or []
        assigned = next(
            (s["for_deadline"] for s in slots if s["start"] == w["start"]), None
        )
        if slots and not assigned:
            return None
        goal = next(
            (
                d
                for d in car_plan.get("deadlines", [])
                if not d.get("already_met")
                and (not assigned or d["ready_by"] == assigned)
                and datetime.fromisoformat(d["ready_by"]).astimezone(UTC) > start.astimezone(UTC)
            ),
            None,
        )
        if not goal or kwh <= 0:
            return None
        end = datetime.fromisoformat(goal["ready_by"]).astimezone(now.tzinfo)
        import hashlib

        empty = car_plan["plug_confirmed_empty"]
        context = f"{car_plan.get('car_id', '')}|{car_plan.get('trip_revision', 0)}"
        identity = f"car|{int(end.timestamp())}|{int(goal['min_pct'])}|{context}"
        title = "Sluit de auto aan" if empty else "Controleer de laadkabel"
        day = "morgen " if start.date() != now.date() else ""
        when = f"{day}om {start:%H:%M}" if delta > timedelta(0) else "nu"
        return {
            "key": "ev_plug_in",
            "title": title,
            "body": f"Het laadadvies geldt {when}. "
            f"Doel {goal['min_pct']}% voor vertrek op {end:%d-%m om %H:%M}.",
            "confidence": "high" if empty else "medium",
            "goal_ref": hashlib.sha256(identity.encode()).hexdigest(),
            "dedupe_key": f"ev_plug_in:{goal['ready_by']}",
        }
    return {
        "key": "ev_plug_in",
        "title": f"Steek de auto vóór {start:%H:%M} in",
        "body": (
            f"Het goedkoopste laadmoment begint om {start:%H:%M} ({_nl(kwh)} kWh gepland). "
            "Steek de auto voor die tijd in."
        ),
        "confidence": "high",
        "dedupe_key": f"ev_plug_in:{w['start']}",
    }


def projected_level_at(projection: dict, deadline: datetime) -> float | None:
    """Estimate at the deadline from the adjacent boundary levels, including partial slots."""
    deadline = deadline.astimezone(UTC)
    cursor = projection["now"].astimezone(UTC)
    level = projection.get("current_soc")
    for slot in projection["projected"]:
        start = slot.start.astimezone(UTC)
        end = start + SLOT
        if end <= cursor:
            continue
        if start > cursor or deadline < cursor:
            return None
        if deadline == end:
            return slot.soc_pct
        if deadline < end:
            if level is None or slot.soc_pct is None:
                return None
            return level + (slot.soc_pct - level) * ((deadline - cursor) / (end - cursor))
        cursor, level = end, slot.soc_pct
    return None


def evening_peak_risk(
    projected_soc_at_peak: float | None,
    needed_soc: float | None,
    confidence_level: str | None,
    peak_at: datetime | None = None,
    *,
    now: datetime,
) -> dict[str, Any] | None:
    """Heads-up that the CURRENT plan's projected SoC at tonight's peak/deadline is more than 5
    percentage points under what's needed to cover it — a forward risk, not yet a fact. Gated on
    `confidence_level` (the same "high"/"medium"/"low" from `ems.confidence.plan_confidence`)
    NOT being "low": a low-confidence projection is already unreliable, so alarming on top of it
    would just be noise on noise (CLAUDE.md fail-safe — stay quiet when uncertain)."""
    if projected_soc_at_peak is None or needed_soc is None or confidence_level is None:
        return None
    if confidence_level == "low":
        return None
    if projected_soc_at_peak >= needed_soc - 5.0:
        return None

    when = peak_at.astimezone(now.tzinfo) if peak_at else None
    if when and when <= now:
        return None
    label = when.strftime("Op %d-%m om %H:%M") if when else "Bij de volgende piek"
    return {
        "key": "peak_risk",
        "title": "Thuisaccu komt mogelijk tekort",
        "body": (
            f"{label} is de thuisaccu naar verwachting {projected_soc_at_peak:.0f}% vol, "
            f"terwijl {needed_soc:.0f}% nodig is. Bekijk het reserve-advies op Vandaag."
        ),
        "confidence": confidence_level,
        "dedupe_key": f"peak_risk:{(when or now).date().isoformat()}",
    }


def _is_cheap(price: float, avg: float) -> bool:
    """A slot counts as "unusually cheap" if it is negative, or under 30% of the day's average
    (guarded — the 30% test is meaningless once the average itself isn't positive)."""
    return price < 0 or (avg > 0 and price < 0.3 * avg)


def price_opportunity(
    price_slots_tomorrow: list[Any],
    *,
    now: datetime,
) -> dict[str, Any] | None:
    """Heads-up when tomorrow's day-ahead prices show a genuinely cheap window: any negative-price
    slot, OR a minimum price under 30% of tomorrow's average (equivalent to "any slot is
    `_is_cheap`" — if the cheapest slot doesn't qualify, none do). Reports the cheapest CONTIGUOUS
    run of qualifying slots (ties broken by earliest start). `price_slots_tomorrow` items need
    only `.start`/`.eur_per_kwh` (duck-typed like `ems.sources.prices.PriceSlot`). Evening
    evaluation window like `low_solar_tomorrow` — a look-ahead-to-tomorrow heads-up, not a
    running nag."""
    if not price_slots_tomorrow:
        return None
    if not _in_evening_window(now):
        return None

    slots = sorted(price_slots_tomorrow, key=lambda s: s.start)
    avg = _mean([s.eur_per_kwh for s in slots])
    if not any(_is_cheap(s.eur_per_kwh, avg) for s in slots):
        return None

    runs: list[list[Any]] = []
    for s in slots:
        if not _is_cheap(s.eur_per_kwh, avg):
            continue
        if runs and s.start - runs[-1][-1].start == SLOT:
            runs[-1].append(s)
        else:
            runs.append([s])
    runs.sort(key=lambda run: _mean([s.eur_per_kwh for s in run]))  # cheapest run first

    run = runs[0]
    start, end = run[0].start, run[-1].start + SLOT
    price = _mean([s.eur_per_kwh for s in run])
    tomorrow = now.date() + timedelta(days=1)
    return {
        "key": "price_opportunity",
        "title": "Morgen uitzonderlijk goedkope stroom",
        "body": (
            (f"Morgen tussen {start:%H:%M} en {end:%H:%M} krijg je geld toe voor stroom "
             f"(gemiddeld {_eur(-price)}/kWh)." if price < 0 else
             f"Morgen tussen {start:%H:%M} en {end:%H:%M} kost stroom gemiddeld "
             f"{_eur(price)}/kWh.")
            + " Goed moment voor de was- of vaatwasser; EMS regelt de batterij."
        ),
        "confidence": "high",
        "dedupe_key": f"price_opp:{tomorrow.isoformat()}",
    }


# Morning appliance tip: one washing-machine run + one dishwasher run (the start-advice catalogue's
# own estimates, 1.0 + 1.2 kWh) over a 2 h window.
APPLIANCE_TIP_KWH = 2.2
APPLIANCE_TIP_SLOTS = 8
APPLIANCE_TIP_SEND_WINDOW = timedelta(hours=3)


def appliance_tip_today(
    price_slots_today: list[Any],
    *,
    now: datetime,
    scoring: Any = None,
    send_hour: int = 7,
    min_saving_eur: float = 0.10,
) -> dict[str, Any] | None:
    """Morning push: the cheapest 2 h window left TODAY for the washing machine or dishwasher.

    Same scoring as the appliance start advice (`ems.consumers.start_advice`): day-ahead prices,
    own solar surplus valued at the export price, quiet hours, planned grid charges avoided. Sent
    once per local day, from `send_hour` (a 3 h window, so a restart at 07:05 still sends; the
    dedupe key keeps it to one). Only when it is worth it: a run of both appliances in this window
    costs at least `min_saving_eur` less than at today's average remaining price. Never on the
    fixed backup tariff (no real prices = no tip). `now` is local time."""
    midnight = datetime.combine(now.date(), time(), tzinfo=now.tzinfo)
    start_at = midnight + timedelta(hours=max(0, min(23, int(send_hour))))
    if not start_at <= now < start_at + APPLIANCE_TIP_SEND_WINDOW:
        return None
    tip = appliance_advice(price_slots_today, now=now, scoring=scoring,
                           min_saving_eur=min_saving_eur)
    if tip is None:
        return None
    return {
        "key": "appliance_tip", "title": tip["title"], "body": tip["body"],
        "confidence": "high" if scoring is not None else "medium",
        "dedupe_key": f"appliance_tip:{now.date().isoformat()}",
    }


def ev_charging_expensive(
    car_charging_now: bool,
    price_slots: list[Any],
    *,
    now: datetime,
    import_fee_eur_per_kwh: float = 0.0,
    kwh: float = 20.0,
    charger_kw: float = 11.0,
    min_saving_eur: float = 1.0,
) -> dict[str, Any] | None:
    """Push when the car starts charging in an expensive quarter (the dearest quarter of the local
    day, `ems.price_tiers`) while charging later within 24 hours would save at least
    `min_saving_eur` for the typical session (`kwh` at `charger_kw`). Owner decision 2026-12-13:
    on by default, from €1. One per local day. Advice only: EMS never stops the charger.

    `price_slots` = today's and the next day's raw price slots (``start``, ``eur_per_kwh``);
    `import_fee_eur_per_kwh` is added to each (0 when the provider price includes all fees).
    Never on the fixed backup tariff, never without a priced current quarter."""
    from ems.price_tiers import EXPENSIVE, tier_by_start

    if not car_charging_now or kwh <= 0 or charger_kw <= 0:
        return None
    live = [p for p in price_slots if getattr(p, "origin", "live") != "fixed_backup"]
    if not live:
        return None
    cur = _floor(now)
    price_by = {p.start: float(p.eur_per_kwh) + import_fee_eur_per_kwh for p in live}
    by_floor = {_floor(k): v for k, v in price_by.items()}
    now_price = by_floor.get(cur)
    tiers = {_floor(k): v for k, v in tier_by_start(live, now.tzinfo).items()}
    if now_price is None or tiers.get(cur) != EXPENSIVE:
        return None
    n = max(1, min(96, int(-(-kwh // (charger_kw * _SLOT_HOURS)))))  # ceil(kWh / kWh per slot)
    best: tuple[float, datetime] | None = None
    for i in range(1, 96 - n + 1):
        start = cur + SLOT * i
        block = [by_floor.get(start + SLOT * j) for j in range(n)]
        if any(p is None for p in block):
            continue
        mean = sum(block) / n  # type: ignore[arg-type]
        if best is None or mean < best[0]:
            best = (mean, start)
    if best is None:
        return None
    saving = kwh * (now_price - best[0])
    if saving < min_saving_eur:
        return None
    later = best[1].astimezone(now.tzinfo)
    return {
        "key": "ev_charging_expensive",
        "title": "Je auto laadt in een duur uur",
        "body": (
            f"Stroom kost nu {_eur(now_price)} per kWh. Vanaf {later:%H:%M} is het "
            f"{_eur(best[0])}. Later laden scheelt ongeveer {_eur(saving)}."
        ),
        "confidence": "high",
        "dedupe_key": f"ev_charging_expensive:{now.date().isoformat()}",
    }


def appliance_advice(
    price_slots_today: list[Any],
    *,
    now: datetime,
    scoring: Any = None,
    min_saving_eur: float = 0.10,
) -> dict[str, Any] | None:
    """The remaining advice for the home screen and morning notification."""
    from ems.consumers.start_advice import (
        _slot_economics,
        instant_in_quiet_hours,
        propose_start_window,
    )

    if not price_slots_today:
        return None
    if any(getattr(s, "origin", "live") == "fixed_backup" for s in price_slots_today):
        return None
    midnight = datetime.combine(now.date() + timedelta(days=1), time(0), tzinfo=now.tzinfo)
    # From the next quarter-hour when the current one is under way: never a start in the past.
    first = _floor(now) if now == _floor(now) else _floor(now) + SLOT
    remaining = [s for s in price_slots_today if first <= s.start < midnight]
    if len(remaining) < APPLIANCE_TIP_SLOTS:
        return None
    window = propose_start_window(
        remaining, duration_slots=APPLIANCE_TIP_SLOTS, now=first, horizon_end=midnight,
        assumed_kwh=APPLIANCE_TIP_KWH, scoring=scoring,
    )
    if window is None:
        return None
    best = float(window["avg_eur_per_kwh"])  # effective: import price minus own-solar value
    # Baseline on the same footing as `best`: effective €/kWh (own solar credited the same way)
    # of every allowed quarter-hour left today, so solar alone is never sold as a saving.
    use_solar = bool(scoring is not None and scoring.p50_w_by_slot is not None
                     and scoring.load_w_by_slot)
    quiet = str(getattr(scoring, "quiet_hours", "") or "").strip()
    tz = getattr(scoring, "site_tz", None) or now.tzinfo
    allowed = [s for s in remaining
               if not (quiet and instant_in_quiet_hours(s.start, quiet, tz))]
    typical = _mean([
        _slot_economics(s, APPLIANCE_TIP_KWH / APPLIANCE_TIP_SLOTS, scoring,
                        use_solar=use_solar)[0]
        for s in allowed
    ])
    saving = (typical - best) * APPLIANCE_TIP_KWH
    if saving < max(0.0, float(min_saving_eur)):
        return None
    start = datetime.fromisoformat(window["start"]).astimezone(now.tzinfo)
    end = datetime.fromisoformat(window["end"]).astimezone(now.tzinfo)
    solar = "use solar export value" in str(window.get("reason", ""))  # start_advice's phrasing
    price_txt = (f"je krijgt {_eur(-best)}/kWh toe" if best < 0
                 else f"gemiddeld {_eur(best)}/kWh")
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "saving_eur": saving,
        "assumed_kwh": APPLIANCE_TIP_KWH,
        "uses_solar": solar,
        "title": f"Vandaag goedkoop: {start:%H:%M}–{end:%H:%M}",
        "body": (
            f"Zet de was- of vaatwasser aan tussen {start:%H:%M} en {end:%H:%M} "
            f"({price_txt}{', deels op eigen zonnestroom' if solar else ''}). "
            f"Beide samen scheelt dat zo'n {_eur(saving)} vergeleken met een gemiddeld moment "
            "vandaag."
        ),
    }


APPLIANCE_AHEAD_HORIZON = timedelta(hours=24)


def appliance_advice_ahead(
    price_slots: list[Any],
    *,
    now: datetime,
    scoring: Any = None,
    min_saving_eur: float = 0.10,
    horizon: timedelta = APPLIANCE_AHEAD_HORIZON,
) -> dict[str, Any] | None:
    """Home-screen wash advice for web AND app: the cheapest 2 h window in the next 24 hours.

    Same scoring as the morning push (`appliance_advice`): one washing-machine + one dishwasher
    run (2.2 kWh over 2 h), own solar valued at the export price, quiet hours respected, planned
    grid charges avoided. Unlike the push it looks past midnight, and it always answers:

      - ``kind == "now"``   — the cheapest allowed window starts this quarter-hour;
      - ``kind == "shift"`` — a later window saves at least ``min_saving_eur`` against an
        average allowed moment in the horizon;
      - ``kind == "flat"``  — it hardly matters when (saving below the minimum).

    ``None`` only when there are no real prices (fixed backup, too few slots) or every window
    falls in quiet hours. `now` is local time."""
    from ems.consumers.start_advice import (
        _slot_economics,
        instant_in_quiet_hours,
        propose_start_window,
    )

    if not price_slots:
        return None
    if any(getattr(s, "origin", "live") == "fixed_backup" for s in price_slots):
        return None
    first = _floor(now)
    end = now + horizon
    remaining = sorted((s for s in price_slots if first <= s.start < end), key=lambda s: s.start)
    if len(remaining) < APPLIANCE_TIP_SLOTS:
        return None
    window = propose_start_window(
        remaining, duration_slots=APPLIANCE_TIP_SLOTS, now=first, horizon_end=end,
        assumed_kwh=APPLIANCE_TIP_KWH, scoring=scoring,
    )
    if window is None:
        return None
    best = float(window["avg_eur_per_kwh"])
    use_solar = bool(scoring is not None and scoring.p50_w_by_slot is not None
                     and scoring.load_w_by_slot)
    quiet = str(getattr(scoring, "quiet_hours", "") or "").strip()
    tz = getattr(scoring, "site_tz", None) or now.tzinfo
    allowed = [s for s in remaining
               if not (quiet and instant_in_quiet_hours(s.start, quiet, tz))]
    typical = _mean([
        _slot_economics(s, APPLIANCE_TIP_KWH / APPLIANCE_TIP_SLOTS, scoring,
                        use_solar=use_solar)[0]
        for s in allowed
    ])
    saving = max(0.0, (typical - best) * APPLIANCE_TIP_KWH)
    start = datetime.fromisoformat(window["start"]).astimezone(now.tzinfo)
    stop = datetime.fromisoformat(window["end"]).astimezone(now.tzinfo)
    if start <= first:
        kind = "now"
    elif saving >= max(0.0, float(min_saving_eur)):
        kind = "shift"
    else:
        kind = "flat"
    return {
        "kind": kind,
        "start": start.isoformat(),
        "end": stop.isoformat(),
        "saving_eur": round(saving, 2),
        "avg_eur_per_kwh": round(best, 4),
        "assumed_kwh": APPLIANCE_TIP_KWH,
        # "Mostly on your own solar" only when at least half the run is covered by solar.
        "uses_solar": int(window.get("solar_slots", 0)) * 2 >= APPLIANCE_TIP_SLOTS,
        "solar_slots": int(window.get("solar_slots", 0)),
        "quiet_hours": quiet,
        "horizon_hours": round(horizon.total_seconds() / 3600),
    }


def typical_daily_solar_kwh(
    raw_rows: list[dict],
    tz: ZoneInfo,
    today: date,
    *,
    days: int = 14,
) -> float | None:
    """Median daily solar production (kWh) over the `days` most recently COMPLETED local calendar
    days — from `today - days` through YESTERDAY; `today` itself is always excluded, since a
    partial day would understate it. `raw_rows` are plain dicts with `ts` (UTC-ISO) and
    `solar_power_w`, e.g. straight from `HistoryStore.raw_between`.

    Each row is bucketed into its 15-minute slot (mean W per slot) before integrating to kWh —
    mirroring `ems.reporting.build_series` — so an irregular sampling cadence can't double- or
    under-count. Returns `None` when no day in the window has any data at all; callers must treat
    that as "not enough history yet", never silently as zero."""
    watts_by_slot: dict[datetime, list[float]] = defaultdict(list)
    for r in raw_rows:
        dt = _parse(r.get("ts"))
        if dt is None:
            continue
        watts_by_slot[_floor(dt)].append(float(r.get("solar_power_w", 0.0)))

    earliest = today - timedelta(days=days)
    kwh_by_day: dict[date, float] = defaultdict(float)
    for slot, watts in watts_by_slot.items():
        local_day = slot.astimezone(tz).date()
        if earliest <= local_day < today:
            kwh_by_day[local_day] += _mean(watts) * _SLOT_HOURS / 1000.0

    if not kwh_by_day:
        return None
    values = sorted(kwh_by_day.values())
    n = len(values)
    mid = n // 2
    return values[mid] if n % 2 else (values[mid - 1] + values[mid]) / 2.0


# ---------------------------------------------------------------------------------------------
# Device unreachable (issue #128) — P1 meter / battery silence → sparse push; notify only.
# ---------------------------------------------------------------------------------------------

# Default: alert after 15 min without a fresh reading; clear the incident only after 10 min of
# unbroken contact so short flaps don't open a new outage or spam recovery pushes.
DEFAULT_UNREACHABLE_THRESHOLD = timedelta(minutes=15)
STABLE_RECOVER_AFTER = timedelta(minutes=10)

OTHER_DOWN, OTHER_UP = "device_down", "device_up"  # the dedupe key names the device
_DEVICE_LABEL = {
    "battery": "Batterij",
    "p1": "P1-meter",
}


@dataclass
class DeviceUnreachableState:
    """Per-device outage tracker. `incident_since` is the wall-clock moment we first declared the
    device down for THIS outage — deliberately NOT derived from `last_fresh_at` (a short flap
    would shift that timestamp and look like a new incident). Cleared only after
    `STABLE_RECOVER_AFTER` of continuous contact. `down_push_sent` gates the recovery push."""

    incident_since: datetime | None = None
    down_push_sent: bool = False
    contact_since: datetime | None = None  # set while recovering; cleared on re-drop


def _hhmm(ts: datetime) -> str:
    return f"{ts.hour:02d}:{ts.minute:02d}"


def _down_key(device: str) -> str:
    return f"{device}_down"


def _up_key(device: str) -> str:
    return f"{device}_up"


def _dedupe(device: str, kind: str, incident_since: datetime) -> str:
    return f"{device}_{kind}:{incident_since.isoformat()}"


def device_unreachable(
    device: str,
    last_fresh_at: datetime | None,
    *,
    now: datetime,
    state: DeviceUnreachableState,
    threshold: timedelta = DEFAULT_UNREACHABLE_THRESHOLD,
    stable_recover: timedelta = STABLE_RECOVER_AFTER,
    last_known_stand: str | None = None,
    stand_confirmed: bool = True,
    dry_run: bool = True,
    name: str | None = None,
) -> dict[str, Any] | None:
    """With `name`, `device` is any other device the resident wants to hear about.

    Push when P1 or battery has had no fresh reading for `threshold` (default 15 min).

    Pure except for mutating `state` (caller owns the per-device dict across cycles). Returns a
    `Notifier.send` kwargs dict or None. Never opens a battery write path.

    Rules (issue #128):
    - Never-seen (`last_fresh_at is None`) stays quiet until an incident is already open
      (e.g. restored after restart) — avoids a boot-time false alarm before the first sample.
    - `incident_since` sticks across short flaps; only clears after `stable_recover` of contact.
    - At most one down push per incident (`dedupe_key` embeds `incident_since`); recovery push
      only when that down push was actually sent (`state.down_push_sent`).
    - Unconfirmed last write → "Laatst bekende stand: onbekend" with no mode name.
    """
    if name is None and device not in _DEVICE_LABEL:
        return None

    is_down = (
        last_fresh_at is not None
        and (now - last_fresh_at) >= threshold
    )
    # Restored open incident with still-missing data also counts as down.
    if last_fresh_at is None and state.incident_since is not None:
        is_down = True

    label = name or _DEVICE_LABEL[device]
    threshold_min = max(1, int(threshold.total_seconds() // 60))

    if is_down:
        state.contact_since = None
        if state.incident_since is None:
            state.incident_since = now
        # Always re-emit the same down payload; Notifier dedupe suppresses repeats.
        sinds = _hhmm(last_fresh_at) if last_fresh_at is not None else _hhmm(state.incident_since)
        if stand_confirmed and last_known_stand:
            stand_txt = last_known_stand
        else:
            stand_txt = "onbekend"
        if name is not None:
            state.down_push_sent = True
            return {
                "key": OTHER_DOWN,
                "title": f"{name} reageert niet",
                "body": f"Geen contact sinds {sinds}. Kijk of het apparaat stroom en wifi heeft.",
                "confidence": "high",
                "dedupe_key": f"{OTHER_DOWN}:{device}:{state.incident_since.isoformat()}",
            }
        result = {
            "key": _down_key(device),
            "title": f"{label} reageert niet",
            "body": (
                f"Al {threshold_min} minuten geen contact (sinds {sinds}). "
                f"Laatst bekende stand: {stand_txt}. "
                "Kijk of het apparaat stroom en netwerk heeft."
            ),
            "confidence": "high",
            "dedupe_key": _dedupe(device, "down", state.incident_since),
        }
        # Mark intent to notify; wiring may clear this if send() fails before store.
        state.down_push_sent = True
        return result

    # Contact is back (or never lost).
    if state.incident_since is None:
        return None

    if state.contact_since is None:
        state.contact_since = now

    if (now - state.contact_since) < stable_recover:
        return None  # flap window — keep the incident open, no recovery yet

    # Stable recovery.
    incident = state.incident_since
    sent = state.down_push_sent
    state.incident_since = None
    state.down_push_sent = False
    state.contact_since = None
    if not sent:
        return None  # never pushed the down alert → no recovery noise

    if name is not None:
        return {
            "key": OTHER_UP,
            "title": f"{name} weer bereikbaar",
            "body": "EMS krijgt weer metingen.",
            "confidence": "high",
            "dedupe_key": f"{OTHER_UP}:{device}:{incident.isoformat()}",
        }
    verb = "kijkt weer mee" if dry_run else "stuurt weer"
    return {
        "key": _up_key(device),
        "title": f"{label} weer bereikbaar",
        "body": f"{label} weer bereikbaar, EMS {verb}.",
        "confidence": "high",
        "dedupe_key": _dedupe(device, "up", incident),
    }


def open_incidents_from_notifications(
    rows: list[dict[str, Any]],
) -> dict[str, DeviceUnreachableState]:
    """Rebuild open per-device incidents from the notifications table (restart survival).

    An incident is open when a `*_down:<iso>` has no matching `*_up:<iso>` with the same
    incident timestamp. No new table — HistoryStore only.
    """
    downs: dict[str, set[datetime]] = defaultdict(set)
    ups: dict[str, set[datetime]] = defaultdict(set)
    for row in rows:
        key = str(row.get("key") or "")
        dk = row.get("dedupe_key")
        if key.endswith("_down"):
            device, kind = key[: -len("_down")], "down"
        elif key.endswith("_up"):
            device, kind = key[: -len("_up")], "up"
        else:
            continue
        iso = None
        if key in (OTHER_DOWN, OTHER_UP):
            device, _, iso = str(dk or "").partition(":")[2].partition(":")
        elif device not in _DEVICE_LABEL:
            continue
        elif isinstance(dk, str) and ":" in dk:
            iso = dk.split(":", 1)[1]
        if not iso:
            continue
        try:
            ts = datetime.fromisoformat(iso)
        except ValueError:
            continue
        (downs if kind == "down" else ups)[device].add(ts)

    out: dict[str, DeviceUnreachableState] = {}
    for device, since_set in downs.items():
        open_set = since_set - ups.get(device, set())
        if not open_set:
            continue
        since = max(open_set)
        out[device] = DeviceUnreachableState(
            incident_since=since, down_push_sent=True, contact_since=None,
        )
    return out


def charge_blocked_by_cap_notice(blocked: bool, *, now: datetime) -> dict[str, Any] | None:
    """Push when the daily switch cap blocks a planned grid charge (#316, audit F-01b).

    At most one push per local day: the caller passes site-local `now` and the dedupe key
    is `charge_blocked_by_cap:{that date}`. Returns None when the charge is not blocked, so
    the alert can disappear on the next cycle without a clearing push. Notify-only.
    """
    if not blocked:
        return None
    day = now.date().isoformat()
    return {
        "key": "charge_blocked_by_cap",
        "title": "Geplande lading geblokkeerd door de schakellimiet",
        "body": (
            "De dagelijkse schakellimiet blokkeert een geplande lading. "
            "De batterij blijft op de laatste stand; EMS hervat vanzelf als de limiet het toelaat. "
            "Je hoeft niets te doen."
        ),
        "confidence": "high",
        "dedupe_key": f"charge_blocked_by_cap:{day}",
    }


# --- #82: battery does not follow the commanded mode -------------------------------------------

_TOWER_MODE_NL = {
    "self-consumption": "zelfverbruik", "charging": "laden", "discharging": "ontladen",
    "standby": "stilstand",
}
_COMMANDED_NL = {"auto": "zelfverbruik", "charge": "laden", "discharge": "ontladen",
                 "idle": "stilstand"}
NOT_FOLLOWING_AFTER = timedelta(minutes=15)


@dataclass
class NotFollowingState:
    """Per-episode memory for `battery_not_following` (owned by the caller, in-memory)."""

    since: datetime | None = None
    alerted: bool = False


def battery_not_following(
    commanded: str | None,
    laggards: list[tuple[str | None, str]] | None,
    *,
    now: datetime,
    state: NotFollowingState,
    threshold: timedelta = NOT_FOLLOWING_AFTER,
) -> dict[str, Any] | None:
    """One notification when a tower stays out of the commanded mode family for `threshold`, and
    one "volgt weer" when it recovers after that alert. Notify-only: never writes the battery.

    `commanded` is the mode EMS last confirmed ("auto"/"charge"/…), None when EMS commands nothing
    (watch-only, no controller) — that ends any episode silently. `laggards` is a list of
    (role, tower-mode label) for the towers out of family (see `cluster_laggards`); None = no
    tower read this cycle, which changes nothing (a read gap is device_unreachable's job)."""
    if laggards is None:
        return None
    if commanded is None or not laggards:
        was_alerted = state.alerted and commanded is not None
        since = state.since
        state.since, state.alerted = None, False
        if not was_alerted or since is None:
            return None
        return {
            "key": "battery_following_again",
            "title": "Batterij volgt EMS weer",
            "body": (f"Alle torens staan weer in de stand die EMS gaf. Het probleem begon om "
                     f"{_hhmm(since)}. Je hoeft niets te doen."),
            "confidence": "high",
            "dedupe_key": f"battery_following_again:{since.isoformat()}",
        }
    if state.since is None:
        state.since = now
    if state.alerted or now - state.since < threshold:
        return None
    state.alerted = True
    want = _COMMANDED_NL.get(commanded, commanded)
    parts = []
    for role, mode in laggards:
        who = {"master": "de hoofdtoren", "slave": "een tweede toren"}.get(role or "", "een toren")
        parts.append(f"{who} staat op {_TOWER_MODE_NL.get(mode, mode)}")
    return {
        "key": "battery_not_following",
        "title": "Batterij volgt EMS niet",
        "body": (f"EMS zette de batterij op {want}, maar {' en '.join(parts)} — al sinds "
                 f"{_hhmm(state.since)}. Kijk in de Indevolt-app of alle torens dezelfde stand "
                 "hebben."),
        "confidence": "high",
        "dedupe_key": f"battery_not_following:{state.since.isoformat()}",
    }
