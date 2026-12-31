"""Prospective household evidence. No settings, raw readings or device identifiers stored."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from math import isfinite

from ems.household_learning import Profile, clean_observations, evaluate_day

STEP = timedelta(minutes=15)


def stamp(text):
    value = datetime.fromisoformat(text)
    if value.tzinfo is None:
        raise ValueError("Missing timezone")
    return value.astimezone(UTC)


def floor(value):
    return value.replace(minute=15 * (value.minute // 15), second=0, microsecond=0)


def valid(value):
    return type(value) in (float, int) and isfinite(value)


def snapshot(projection, observed, issued, zone, solar_slots):
    """Fixed first forecast per future quarter. Never reconstruct a forecast after the fact."""
    model = Profile(observed, zone, cutoff=issued)
    rows = []
    for p in projection["projected"]:
        start = p.start.astimezone(UTC)
        if not issued < start <= issued + timedelta(days=7) or start != floor(start):
            continue
        if start not in solar_slots or not all(map(valid, (p.load_w, p.solar_w, p.battery_w))):
            continue
        rows.append(
            dict(
                target_start=start.isoformat(),
                issued_at=issued.isoformat(),
                load_w=p.load_w,
                solar_w=p.solar_w,
                personal_w=model.predict(start),
                battery_w=p.battery_w,
                intent=p.intent.value,
                end_soc=getattr(p, "soc_pct", None),
            )
        )
    return rows


def trip_snapshot(trial, evidence, issued):
    """One pair of schedules for the same departure. Never splice successive replans."""
    if not evidence or trial["provisional"] or trial["notice"] not in (None, "limited"):
        return None
    original = evidence["existing"]
    option = next((p for p in trial["plans"] if p["mode"] == "economic"), None)
    if not option or original["status"] != "planned" or option["status"] != "planned":
        return None
    inputs = evidence["inputs"]
    slots = {q["start"]: q for q in inputs["quarters"]}
    departure = inputs["deadline"].astimezone(UTC)
    existing = [(w["start"], w["end"], w["power_w"]) for w in original["windows"]]
    shadow = [(e["at"], e["until"], e["car_w"]) for e in option["events"] if e["car_w"]]
    trace = []
    totals = []
    for schedule in (existing, shadow):
        total = 0
        parts = []
        for begin, end, watts in schedule:
            a, b = stamp(begin), stamp(end)
            if not issued < a < b <= departure or not valid(watts) or watts <= 0:
                return None
            while a < b:
                start = floor(a)
                q = slots.get(start)
                # The quarter used in evaluation must itself be entirely prospective.
                if (
                    not q
                    or start <= issued
                    or not valid(q["buy"])
                    or not valid(q["sell"])
                    or not valid(q["battery_w"])
                    or q["battery_w"] < 0
                ):
                    return None
                until = min(b, start + STEP)
                hours = (until - a).total_seconds() / 3600
                total += watts * hours
                parts.append([start.isoformat(), hours, watts, q["battery_w"], q["buy"], q["sell"]])
                a = until
        totals.append(total)
        trace.append(parts)
    if min(totals) <= 0 or abs(totals[0] - totals[1]) > 1:
        return None
    return dict(
        issued_at=issued.isoformat(),
        departure=departure.isoformat(),
        trace=dict(schedules=trace, grid_limit_w=inputs["grid_limit_w"]),
    )


async def archive(store, zone, projection, trial, evidence, issued, solar_slots):
    """Background only. Read at most six weeks and write only the normalized plan."""
    issued = issued.astimezone(UTC)
    observed = await store.observations_between(
        (issued - timedelta(days=43)).isoformat(), floor(issued).isoformat()
    )
    rows = await asyncio.to_thread(snapshot, projection, observed, issued, zone, solar_slots)
    await store.record_household(rows, trip_snapshot(trial, evidence, issued))


def replay(trip, observations):
    """Conditional EV cost on observed home and solar, keeping battery charge reserved."""
    trace = json.loads(trip["trace"])
    scenarios = []
    for parts in trace["schedules"]:
        cost = sun = energy = 0
        for start, hours, watts, battery, buy, sell in parts:
            if not all(map(valid, (hours, watts, battery, buy, sell))):
                return None
            if not 0 < hours <= 0.25 or watts <= 0 or battery < 0:
                return None
            row = observations.get(stamp(start))
            if not row or not stamp(trip["issued_at"]) < stamp(start) < stamp(trip["departure"]):
                return None
            load, solar_w = row
            spare = solar_w - load - battery
            if trace["grid_limit_w"] is not None and watts - spare > trace["grid_limit_w"]:
                return None
            solar = min(watts, max(0, spare))
            cost += hours * (solar * sell + (watts - solar) * buy) / 1000
            sun += hours * solar / 1000
            energy += hours * watts / 1000
        scenarios.append((cost, sun, energy))
    live, shadow = scenarios
    if (
        not all(map(valid, (*live, *shadow)))
        or min(live[2], shadow[2]) <= 0
        or abs(live[2] - shadow[2]) > 0.001
    ):
        return None
    return dict(
        difference_eur=round(live[0] - shadow[0], 2),
        extra_solar_kwh=round(shadow[1] - live[1], 2),
        charge_kwh=round(live[2], 2),
    )


def review(plans, trips, observations, raw, prices, start, end, zone, compare_auto):
    result = evaluate_day(plans, observations, start, end, zone)
    result.update(saved_vs_auto_eur=None, trip=None, planned_charge=None, actual_charge=None)
    good = clean_observations(observations, need_solar=True)
    if len(trips) == 1:
        try:
            result["trip"] = replay(trips[0], good)
        except (ValueError, TypeError, KeyError, OverflowError):
            pass
    # Compare against a simulated AUTO day only for a complete measured and priced day.
    # This figure is ephemeral, just like /api/finance. Never count the trial as savings.
    measured = {t for t in good if start <= t < end}
    power = {}
    for r in raw:
        t = floor(stamp(r["ts"]))
        if t in measured and valid(r.get("battery_power_w")):
            power.setdefault(t, []).append(r["battery_power_w"])
    rates = {p.start.astimezone(UTC): p.eur_per_kwh for p in prices if valid(p.eur_per_kwh)}
    if len(power) != result["slots"]:
        return result
    complete_samples = all(
        all(
            valid(row.get(k))
            for k in ("grid_power_w", "solar_power_w", "battery_power_w", "soc_pct")
        )
        and 0 <= row["soc_pct"] <= 100
        for row in raw
    )
    if complete_samples and all(t in rates for t in measured):
        rates_for_day = [
            {"start_ts": t.isoformat(), "eur_per_kwh": rates[t]} for t in sorted(measured)
        ]
        vs = compare_auto(start.astimezone(zone).date().isoformat(), {}, raw, rates_for_day)
        value = vs.get("saved_vs_auto_eur")
        if valid(value):
            result["saved_vs_auto_eur"] = value
    if result["matched"] == result["slots"] and all(valid(p.get("battery_w")) for p in plans):

        def clock(t):
            return t.astimezone(zone).strftime("%H:%M %Z")

        result["planned_charge"] = next(
            (clock(stamp(p["target_start"])) for p in plans if p["battery_w"] <= -150), None
        )
        result["actual_charge"] = next(
            (clock(t) for t in sorted(power) if sum(power[t]) / len(power[t]) <= -150), None
        )
    return result


async def yesterday(store, start, end, zone, raw, prices, compare_auto):
    a, b = start.isoformat(), end.isoformat()
    plans, trips = await store.household_between(a, b)
    # On upgrade, use the existing day-ahead ledger only for a day with no new
    # snapshots. Never reconstruct personal forecasts or battery intentions.
    if not plans and hasattr(store, "ledger_canonical_between"):
        solar = {
            (r["target_start"], r["issued_at"]): r["expected_w"]
            for r in await store.ledger_canonical_between("solar", a, b)
            if not r["quality"]
        }
        for r in await store.ledger_canonical_between("load", a, b):
            key = (r["target_start"], r["issued_at"])
            if not r["quality"] and key in solar:
                plans.append(
                    dict(
                        target_start=key[0],
                        issued_at=key[1],
                        load_w=r["expected_w"],
                        solar_w=solar[key],
                    )
                )
    since = start - timedelta(days=7) if len(trips) == 1 else start
    obs = await store.observations_between(since.isoformat(), end.isoformat())
    return await asyncio.to_thread(
        review, plans, trips, obs, raw, prices, start, end, zone, compare_auto
    )
