"""Daily grid-charge budget (#317) and shared EFC cycle budget (#318, audit F-05).

`clamp_grid_charge` runs after a plan is built. It only removes grid-buying slots:
slots that would push the local day over `max_daily_grid_charge_kwh` stop buying.
When a later ``DISCHARGE_FOR_LOAD`` (or ``EXPORT_FOR_PROFIT``) still remains, those
slots become ``HOLD_RESERVE`` so already-bought cheap energy is not spent on
cheap/shoulder house load before the peak; otherwise they become
``ALLOW_SELF_CONSUMPTION``. It never adds a charge slot and never writes to the battery.

Energy is grid energy (AC kWh bought), not DC energy stored in the pack. The "already
bought today" figure is recomputed from history for the site-local calendar day
(Europe/Amsterdam in production). It is not an in-memory counter, so a restart cannot
reset it early and local midnight — including 23 h and 25 h DST days — starts a new day.
A missing counter (`None`) means today's cap is already reached: no further grid charging.

The shared cycle budget is also restrict-only. `clamp_cycle_budget` drops new
grid-charge and export slots once today's equivalent full cycles would pass
`max_cycles_per_day` (same hold-vs-self-use rule for dropped grid-charge slots).
Unknown cycle history counts in-plan energy only and logs a warning; it does not by
itself block the day.
"""
from __future__ import annotations

import logging
import math
import sqlite3
from collections import defaultdict
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from ems.domain import BatteryIntent
from ems.planner.schedule import Plan, PlanSlot
from ems.storage.history import read_charged_discharged_kwh
from ems.timeutil import require_aware, slot_start

_log = logging.getLogger("ems.planner.budgets")

_SITE_TZ = ZoneInfo("Europe/Amsterdam")
_SLOT_HOURS = 0.25
_SLOT = timedelta(minutes=15)
_EPS = 1e-6
# PO #317: unknown counter (DB error) → no grid charging. Discharge / self-use stay.
UNKNOWN_COUNTER_REASON = "Dagteller onbekend: niet laden van het net"
_GRID_CHARGE_INTENTS = frozenset({"grid_charge_to_target", "GRID_CHARGE_TO_TARGET"})


def cap_reason(cap_kwh: float) -> str:
    """Homeowner-facing reason on every slot the daily cap drops."""
    shown = float(cap_kwh)
    text = str(int(shown)) if abs(shown - round(shown)) < 1e-9 else f"{shown:g}"
    return f"Dagplafond {text} kWh bereikt"


def local_day_bounds(now: datetime, tz: ZoneInfo) -> tuple[datetime, datetime]:
    """`[local midnight, next local midnight)` in `tz`.

    Next midnight is built from the calendar date, not by adding 24 h. Subtracting two
    aware datetimes that share a tzinfo is wall-clock arithmetic and would hide the 23 h
    spring day and the 25 h autumn day. Compare the bounds in UTC for the true span.
    """
    require_aware(now, "now")
    local = now.astimezone(tz)
    start = datetime(local.year, local.month, local.day, tzinfo=tz)
    nxt = local.date() + timedelta(days=1)
    end = datetime(nxt.year, nxt.month, nxt.day, tzinfo=tz)
    return start, end


def ac_grid_kwh_per_slot(max_charge_w: float) -> float:
    """AC kWh a full-power charge slot buys from the grid.

    `max_charge_w * 0.25 h`, without the charge-side efficiency. `target_kwh` on a slot is
    DC energy stored in the pack (`power * time * √η`) and is about 5% smaller — the cap is
    a grid-purchase ceiling, so it must not be accounted in that smaller unit.
    """
    return max(0.0, float(max_charge_w)) * _SLOT_HOURS / 1000.0


def _remaining_fraction(start: datetime, now: datetime) -> float:
    """Share of a 15-minute slot that is still ahead of `now` (1 = not started, 0 = finished).

    The elapsed part is already in the history counter. Counting the whole slot again in the
    plan would buy the same minutes twice. Arithmetic is on UTC instants so a DST fold does
    not shrink or stretch the quarter-hour.
    """
    start_utc = start.astimezone(UTC)
    now_utc = now.astimezone(UTC)
    end_utc = start_utc + _SLOT
    span = (end_utc - start_utc).total_seconds()
    if span <= 0 or now_utc <= start_utc:
        return 1.0
    if now_utc >= end_utc:
        return 0.0
    return max(0.0, min(1.0, (end_utc - now_utc).total_seconds() / span))


def slot_grid_kwh(
    slot: PlanSlot,
    per_slot_kwh: float,
    *,
    now: datetime | None = None,
) -> float:
    """AC grid-charge kWh this slot contributes to the daily cap.

    `power_w` over a quarter-hour is the grid purchase. `per_slot_kwh` is the same AC quantum
    when the slot has no power (callers pass `ac_grid_kwh_per_slot`). `target_kwh` is DC stored
    energy and is not the cap unit. Negative-price soak slots are ordinary
    `GRID_CHARGE_TO_TARGET` slots, so they count — a cap is a cap.

    When `now` falls inside the slot, only the remaining fraction counts. The elapsed fraction
    is the history counter's share of that same slot.
    """
    if slot.power_w is not None and slot.power_w > 0:
        full = float(slot.power_w) * _SLOT_HOURS / 1000.0
    elif per_slot_kwh > 0:
        full = float(per_slot_kwh)
    else:
        return 0.0
    if now is None:
        return full
    return full * _remaining_fraction(slot.start, now)


def planned_grid_charge_kwh(
    plan: Plan,
    per_slot_kwh: float = 0.0,
    *,
    tz: ZoneInfo | None = None,
    day: date | None = None,
) -> float:
    """Sum of grid-charge kWh on `day` (default: the plan's local created-at day)."""
    zone = tz or _SITE_TZ
    if day is None:
        day = _plan_day(plan, zone)
    total = 0.0
    for slot in plan.slots:
        if slot.intent is not BatteryIntent.GRID_CHARGE_TO_TARGET:
            continue
        if slot.start.astimezone(zone).date() != day:
            continue
        total += slot_grid_kwh(slot, per_slot_kwh, now=plan.created_at)
    return total


def clamp_grid_charge(
    plan: Plan,
    already_bought_today_kwh: float | None,
    cap_kwh: float,
    per_slot_kwh: float,
    *,
    tz: ZoneInfo | None = None,
) -> Plan:
    """Drop grid-charge slots that would exceed the local-day cap.

    ``already_bought_today_kwh is None`` means the counter could not be read. Today's cap is
    treated as already reached: every grid-charge slot today stops buying with
    `UNKNOWN_COUNTER_REASON`. Later local days still get a fresh cap (the counter is today's).
    Discharge and self-consumption slots are left as they are.

    Slots are walked in plan order, per local calendar day. Today's budget is
    `cap − already bought`. Any other local day in the horizon gets a fresh `cap`
    (already-bought is today's counter only). Once a day is full, later charge slots
    that day stop buying (``HOLD_RESERVE`` when a later peak discharge/export remains,
    else ``ALLOW_SELF_CONSUMPTION``) with `cap_reason`. The running slot counts only its
    remaining fraction, so the elapsed part (already in the counter) is not bought again.
    When clamping removes buying and the plan already carries a buy-pool, its state
    becomes ``cap``.
    """
    zone = tz or _SITE_TZ
    cap = float(cap_kwh)
    if cap <= 0 or not plan.slots:
        return plan
    unknown = already_bought_today_kwh is None
    if already_bought_today_kwh is None:
        _log.warning(
            "daily grid-charge counter unknown — not charging from the grid (cap %.3g kWh "
            "treated as reached)",
            cap,
        )
        bought = cap
    else:
        bought = max(0.0, float(already_bought_today_kwh))

    today = _plan_day(plan, zone)
    reason = cap_reason(cap)
    now = plan.created_at
    used: dict[date, float] = defaultdict(float)
    capped: set[date] = set()
    blocked = False
    peak_after = _peak_starts_after(plan)
    new_slots: list[PlanSlot] = []
    for slot in plan.slots:
        if slot.intent is not BatteryIntent.GRID_CHARGE_TO_TARGET:
            new_slots.append(slot)
            continue
        day = slot.start.astimezone(zone).date()
        slot_reason = UNKNOWN_COUNTER_REASON if unknown and day == today else reason
        budget = cap - (bought if day == today else 0.0)
        if day in capped or (unknown and day == today):
            blocked = True
            new_slots.append(_drop_grid_charge(slot, slot_reason, peak_after=peak_after))
            continue
        quantum = slot_grid_kwh(slot, per_slot_kwh, now=now)
        if used[day] + quantum <= budget + _EPS:
            used[day] += quantum
            new_slots.append(slot)
            continue
        capped.add(day)
        blocked = True
        new_slots.append(_drop_grid_charge(slot, slot_reason, peak_after=peak_after))

    if not blocked:
        return plan
    buy_pool = plan.buy_pool
    if buy_pool is not None and buy_pool.state != "cap":
        buy_pool = replace(buy_pool, state="cap")
    return replace(plan, slots=tuple(new_slots), buy_pool=buy_pool)


def grid_charge_kwh_from_samples(
    samples: list[dict] | None,
    *,
    day_start: datetime,
    day_end: datetime,
    tz: ZoneInfo,
    now: datetime | None = None,
    planned_charge_w_by_slot: dict[datetime, float] | None = None,
) -> float | None:
    """Integrate grid energy that charged the battery in `[day_start, day_end)`.

    `None` samples means history is unknown (the caller treats the cap as reached).
    An empty list is a known zero. Sign convention matches history rollups: grid `+` is
    import, battery `−` is charge. A measured slot counts `min(charge, import)` so
    solar-only charging does not spend the grid cap, and a negative-price grid soak does.

    A finished 15-minute bucket with samples contributes mean power × 0.25 h. The bucket
    that contains `now` contributes mean power × elapsed hours only (pro rata): the rest
    of that slot is still in the plan, and counting both in full would buy it twice.
    Buckets that have not started yet are not "already bought".

    A bucket with no samples is a measurement gap. If `planned_charge_w_by_slot` marks it
    as a GRID_CHARGE slot, it counts as that planned power for the whole slot (or the
    elapsed fraction, when it is the running slot). A gap that is not a charge slot
    counts as 0. Keys are UTC slot starts, the same key as the sample buckets.
    """
    if samples is None:
        return None
    batt: dict[datetime, list[float]] = defaultdict(list)
    grid: dict[datetime, list[float]] = defaultdict(list)
    for row in samples:
        ts = _parse_ts(row.get("ts"))
        if ts is None or not (day_start <= ts < day_end):
            continue
        # Key in UTC so the repeated autumn hour (fold=0 and fold=1, equal as wall
        # time) stays two buckets. Aware subtraction that shares a tzinfo ignores DST.
        bucket = slot_start(ts, tz).astimezone(UTC)
        batt[bucket].append(float(row.get("battery_power_w") or 0.0))
        grid[bucket].append(float(row.get("grid_power_w") or 0.0))
    planned = planned_charge_w_by_slot or {}
    start_utc = day_start.astimezone(UTC)
    end_utc = day_end.astimezone(UTC)
    now_utc = now.astimezone(UTC) if now is not None else None
    keys = set(batt) | {b for b in planned if start_utc <= b < end_utc}
    kwh = 0.0
    for bucket in keys:
        if not (start_utc <= bucket < end_utc):
            continue
        end_bucket = bucket + _SLOT
        if now_utc is not None and bucket >= now_utc:
            continue  # slot has not started; the plan still owns it
        if now_utc is not None and bucket <= now_utc < end_bucket:
            hours = (now_utc - bucket).total_seconds() / 3600.0
        else:
            hours = _SLOT_HOURS
        if bucket in batt:
            b = sum(batt[bucket]) / len(batt[bucket])
            g = sum(grid[bucket]) / len(grid[bucket])
            watts = min(max(0.0, -b), max(0.0, g))
        else:
            watts = planned.get(bucket) or 0.0
            if watts <= 0:
                continue
        kwh += max(0.0, watts) * hours / 1000.0
    return kwh


def read_already_bought_today(
    db_path: str | None,
    now: datetime,
    tz: ZoneInfo,
    *,
    planned_charge_w: float | None = None,
) -> float | None:
    """Read-only grid-charge kWh for the local day containing `now`.

    Returns `None` when the database cannot be read (unknown counter → no grid charging).
    Returns `0.0` when the table exists and nothing was grid-charged in the window.
    No process memory: every call re-reads SQLite, so a restart reproduces the same total.

    `planned_charge_w` (the battery's charge power) fills measurement gaps: a
    `plan_history` row whose intent was grid-charge counts as a full slot at that power
    when the slot has no samples, and as 0 elapsed power when the slot is still running.
    A missing `plan_history` table does not make the counter unknown — gaps then count
    as 0. The window is `[local midnight, next local midnight)`, so a sample timestamped
    exactly 00:00:00 is today's and the next midnight is not.
    """
    if not db_path:
        return None
    require_aware(now, "now")
    start, end = local_day_bounds(now, tz)
    start_iso = start.astimezone(UTC).isoformat()
    end_iso = end.astimezone(UTC).isoformat()
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
    except sqlite3.Error:
        return None
    try:
        try:
            cur = conn.execute(
                "SELECT ts, grid_power_w, battery_power_w FROM raw_samples "
                "WHERE ts >= ? AND ts < ?",
                (start_iso, end_iso),
            )
            fetched = cur.fetchall()
        except sqlite3.Error:
            return None
        planned: dict[datetime, float] = {}
        if planned_charge_w is not None and planned_charge_w > 0:
            try:
                intent_rows = conn.execute(
                    "SELECT ts, intent FROM plan_history WHERE ts >= ? AND ts < ?",
                    (start_iso, end_iso),
                ).fetchall()
            except sqlite3.Error:
                intent_rows = []
            for ts, intent in intent_rows:
                if str(intent) not in _GRID_CHARGE_INTENTS:
                    continue
                parsed = _parse_ts(ts)
                if parsed is None or not (start <= parsed < end):
                    continue
                planned[slot_start(parsed, tz).astimezone(UTC)] = float(planned_charge_w)
    finally:
        conn.close()
    rows = [
        {"ts": ts, "grid_power_w": grid_w, "battery_power_w": batt_w}
        for ts, grid_w, batt_w in fetched
    ]
    return grid_charge_kwh_from_samples(
        rows, day_start=start, day_end=end, tz=tz, now=now,
        planned_charge_w_by_slot=planned,
    )


def _plan_day(plan: Plan, tz: ZoneInfo) -> date:
    created = plan.created_at
    require_aware(created, "plan.created_at")
    return created.astimezone(tz).date()


_PEAK_INTENTS = frozenset({
    BatteryIntent.DISCHARGE_FOR_LOAD,
    BatteryIntent.EXPORT_FOR_PROFIT,
})


def _peak_starts_after(plan: Plan) -> frozenset[datetime]:
    """Starts of peak-serving slots (house discharge or armed export)."""
    return frozenset(s.start for s in plan.slots if s.intent in _PEAK_INTENTS)


def hold_or_allow_after_buy(plan: Plan, *, after: datetime) -> BatteryIntent:
    """Post-buy / charge-complete intent: HOLD when a peak remains after `after`, else ALLOW.

    Matches the daily-cap / cycle-budget drop rule (SPEC §8.12 charge completion + #435 spirit):
    keep already-bought energy for the evening peak; otherwise release to self-consumption.
    """
    if any(start > after for start in _peak_starts_after(plan)):
        return BatteryIntent.HOLD_RESERVE
    return BatteryIntent.ALLOW_SELF_CONSUMPTION


def _as_self_consumption(slot: PlanSlot, reason: str) -> PlanSlot:
    return replace(
        slot,
        intent=BatteryIntent.ALLOW_SELF_CONSUMPTION,
        reason=reason,
        target_kwh=None,
        power_w=None,
    )


def _as_hold_reserve(slot: PlanSlot, reason: str) -> PlanSlot:
    return replace(
        slot,
        intent=BatteryIntent.HOLD_RESERVE,
        reason=reason,
        target_kwh=None,
        power_w=None,
    )


def _drop_grid_charge(
    slot: PlanSlot,
    reason: str,
    *,
    peak_after: frozenset[datetime],
) -> PlanSlot:
    """Stop buying on this slot; hold for a later peak when one remains.

    The daily / cycle caps must not rewrite leftover charge slots into
    ``ALLOW_SELF_CONSUMPTION`` while a profitable peak is still ahead — that spends
    already-bought valley energy on cheap overnight/shoulder load (live 2026-12-04).
    """
    if any(start > slot.start for start in peak_after):
        return _as_hold_reserve(slot, reason)
    return _as_self_consumption(slot, reason)  # same rule as hold_or_allow_after_buy


def _parse_ts(value: object) -> datetime | None:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed


_RESTRICTED = frozenset({
    BatteryIntent.GRID_CHARGE_TO_TARGET,
    BatteryIntent.EXPORT_FOR_PROFIT,
})
_CYCLE_EPS = 1e-9


def cycle_budget_reason(max_cycles: float) -> str:
    """Homeowner-facing reason when a new grid-charge or export slot is dropped."""
    shown = float(max_cycles)
    if abs(shown - round(shown)) < 1e-9:
        body = str(int(round(shown)))
    else:
        body = f"{shown:.10g}".replace(".", ",")
    return f"Cycle-budget op ({body} EFC)"


def equivalent_full_cycles(
    charged_kwh: float, discharged_kwh: float, usable_kwh: float,
) -> float:
    """(kWh charged + kWh discharged) / (2 × usable_kwh). Zero when usable is unknown."""
    denom = 2.0 * float(usable_kwh)
    if denom <= 1e-12:
        return 0.0
    return (max(0.0, charged_kwh) + max(0.0, discharged_kwh)) / denom


def resolved_cycle_history(
    charged_kwh: float | None,
    discharged_kwh: float | None,
    max_cycles: float,
) -> tuple[float, float]:
    """History kWh for the cycle counter.

    ``None`` on either side means the read failed: count in-plan energy only and warn.
    That miss does not by itself block grid charge or export.
    """
    if charged_kwh is None or discharged_kwh is None:
        _log.warning(
            "cycle-budget history unknown — counting in-plan EFC only (limit %.3g EFC)",
            max_cycles,
        )
        return 0.0, 0.0
    return max(0.0, float(charged_kwh)), max(0.0, float(discharged_kwh))


def _eta(round_trip_efficiency: float) -> float:
    return math.sqrt(max(1e-6, min(1.0, float(round_trip_efficiency))))


def _slot_cycle_kwh(
    slot: PlanSlot,
    *,
    now: datetime | None,
    eta: float,
    charge_fallback_w: float,
) -> tuple[float, float]:
    """DC kWh ``(charged, discharged)`` this slot still adds at ``now``."""
    frac = 1.0 if now is None else _remaining_fraction(slot.start, now)
    if frac <= 0.0:
        return 0.0, 0.0
    intent = slot.intent
    if intent is BatteryIntent.GRID_CHARGE_TO_TARGET:
        if slot.power_w is not None and slot.power_w > 0:
            dc = float(slot.power_w) * _SLOT_HOURS / 1000.0 * eta
        elif slot.target_kwh is not None and slot.target_kwh > 0:
            dc = float(slot.target_kwh)
        elif charge_fallback_w > 0:
            dc = float(charge_fallback_w) * _SLOT_HOURS / 1000.0 * eta
        else:
            dc = 0.0
        return dc * frac, 0.0
    if intent is BatteryIntent.EXPORT_FOR_PROFIT:
        if slot.power_w is not None and slot.power_w > 0:
            dc = float(slot.power_w) * _SLOT_HOURS / 1000.0 / eta
        elif slot.target_kwh is not None and slot.target_kwh > 0:
            dc = float(slot.target_kwh) / eta
        else:
            dc = 0.0
        return 0.0, dc * frac
    if intent is BatteryIntent.DISCHARGE_FOR_LOAD:
        if slot.power_w is not None and slot.power_w > 0:
            dc = float(slot.power_w) * _SLOT_HOURS / 1000.0 / eta
        elif slot.target_kwh is not None and slot.target_kwh > 0:
            dc = float(slot.target_kwh) / eta
        else:
            return 0.0, 0.0
        return 0.0, dc * frac
    return 0.0, 0.0


def clamp_cycle_budget(
    plan: Plan,
    charged_today_kwh: float | None,
    discharged_today_kwh: float | None,
    max_cycles_per_day: float,
    usable_kwh: float,
    *,
    round_trip_efficiency: float = 1.0,
    charge_fallback_w: float = 0.0,
    tz: ZoneInfo | None = None,
) -> Plan:
    """Drop grid-charge and export slots that would pass the local-day EFC budget.

    Discharge-for-load and self-consumption slots stay. Their declared energy is
    reserved first, so a later grid-charge or export cannot spend a budget the
    discharge will already use. Other local days in the horizon get a fresh budget.
    Unknown history (``None``) counts in-plan energy only.
    """
    if not plan.slots or float(usable_kwh) <= 0.0:
        return plan
    limit = max(0.0, float(max_cycles_per_day))
    zone = tz or _SITE_TZ
    eta = _eta(round_trip_efficiency)
    hist_c, hist_d = resolved_cycle_history(
        charged_today_kwh, discharged_today_kwh, limit,
    )
    today = _plan_day(plan, zone)
    now = plan.created_at
    free_c: dict[date, float] = defaultdict(float)
    free_d: dict[date, float] = defaultdict(float)
    for slot in plan.slots:
        if slot.intent in _RESTRICTED:
            continue
        charged, discharged = _slot_cycle_kwh(
            slot, now=now, eta=eta, charge_fallback_w=charge_fallback_w,
        )
        day = slot.start.astimezone(zone).date()
        free_c[day] += charged
        free_d[day] += discharged

    used_c: dict[date, float] = defaultdict(float)
    used_d: dict[date, float] = defaultdict(float)
    reason = cycle_budget_reason(limit)
    blocked = False
    peak_after = _peak_starts_after(plan)
    new_slots: list[PlanSlot] = []
    for slot in plan.slots:
        if slot.intent not in _RESTRICTED:
            new_slots.append(slot)
            continue
        day = slot.start.astimezone(zone).date()
        charged, discharged = _slot_cycle_kwh(
            slot, now=now, eta=eta, charge_fallback_w=charge_fallback_w,
        )
        base_c = free_c[day] + used_c[day] + (hist_c if day == today else 0.0)
        base_d = free_d[day] + used_d[day] + (hist_d if day == today else 0.0)
        efc = equivalent_full_cycles(base_c + charged, base_d + discharged, usable_kwh)
        if efc <= limit + _CYCLE_EPS:
            used_c[day] += charged
            used_d[day] += discharged
            new_slots.append(slot)
            continue
        blocked = True
        if slot.intent is BatteryIntent.GRID_CHARGE_TO_TARGET:
            new_slots.append(_drop_grid_charge(slot, reason, peak_after=peak_after))
        else:
            new_slots.append(_as_self_consumption(slot, reason))
    if not blocked:
        return plan
    return replace(plan, slots=tuple(new_slots))


def plan_day_efc(
    plan: Plan,
    usable_kwh: float,
    *,
    round_trip_efficiency: float = 1.0,
    charge_fallback_w: float = 0.0,
    tz: ZoneInfo | None = None,
    charged_today_kwh: float = 0.0,
    discharged_today_kwh: float = 0.0,
) -> dict[date, float]:
    """Local-day EFC of history (on the plan's created-at day) plus in-plan throughput."""
    zone = tz or _SITE_TZ
    eta = _eta(round_trip_efficiency)
    today = _plan_day(plan, zone)
    now = plan.created_at
    charged: dict[date, float] = defaultdict(float)
    discharged: dict[date, float] = defaultdict(float)
    charged[today] += max(0.0, charged_today_kwh)
    discharged[today] += max(0.0, discharged_today_kwh)
    for slot in plan.slots:
        c, d = _slot_cycle_kwh(
            slot, now=now, eta=eta, charge_fallback_w=charge_fallback_w,
        )
        day = slot.start.astimezone(zone).date()
        charged[day] += c
        discharged[day] += d
    return {
        day: equivalent_full_cycles(charged[day], discharged[day], usable_kwh)
        for day in charged
    }


def read_cycle_throughput_today(
    db_path: str | None,
    now: datetime,
    tz: ZoneInfo,
) -> tuple[float, float] | None:
    """Read-only battery kWh ``(charged, discharged)`` for the local day of ``now``.

    ``None`` when the database cannot be read. ``(0.0, 0.0)`` when nothing was
    recorded in the window. No process memory: every call re-reads SQLite.
    """
    if not db_path:
        return None
    require_aware(now, "now")
    start, end = local_day_bounds(now, tz)
    return read_charged_discharged_kwh(
        db_path,
        start.astimezone(UTC).isoformat(),
        end.astimezone(UTC).isoformat(),
        now_iso=now.astimezone(UTC).isoformat(),
    )
