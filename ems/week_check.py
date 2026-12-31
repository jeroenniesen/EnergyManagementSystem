"""Week in review. Only prospective forecasts and completed local intervals count."""

import asyncio
from datetime import UTC, datetime, timedelta

from ems.household_learning import clean_observations, evaluate_day
from ems.household_review import STEP, floor, stamp, valid


def compare(plans, observations, readings, start, end, zone):
    score = evaluate_day(plans, observations, start, end, zone)
    clean = clean_observations(observations, need_solar=True)
    by_slot = {datetime.fromtimestamp(row["slot"], UTC): row for row in readings}
    soc_errors = []
    sun = used = 0.0
    covered = 0
    for t, (_, solar) in clean.items():
        raw = by_slot.get(t)
        if not raw or not start <= t < end or not valid(solar):
            continue
        if not valid(raw["used"]) or not valid(raw["pv"]) or raw["uncertain"]:
            continue
        covered += 1
        sun += raw["pv"]
        used += raw["used"]
    for row in plans:
        t = stamp(row["target_start"])
        raw = by_slot.get(t)
        predicted = row.get("end_soc")
        if not (
            raw
            and t in clean
            and start <= t < end
            and stamp(row["issued_at"]) < t
            and valid(predicted)
            and 0 <= predicted <= 100
        ):
            continue
        # The projection denotes the end of the quarter. Never pair with a later sample.
        actual = raw["last_soc"]
        if (
            valid(actual)
            and 0 <= actual <= 100
            and timedelta(0) < t + STEP - stamp(raw["last_at"]) <= timedelta(minutes=5)
        ):
            soc_errors.append(abs(actual - predicted))
    # No share from a small subset, no fabricated 0% on a sunless week.
    share = round(100 * used / sun) if sun > 0 and covered == score["slots"] else None
    return dict(
        slots=score["slots"],
        matched=score["matched"],
        share=share,
        solar=score["solar_kwh"],
        expected_solar=score["expected_solar_kwh"],
        home=score["load_kwh"],
        expected_home=score["expected_load_kwh"],
        solar_error=score["solar_mae_w"],
        home_error=score["load_mae_w"],
        battery_samples=len(soc_errors),
        battery_error=round(sum(soc_errors) / len(soc_errors), 1) if soc_errors else None,
    )


def summarize(plans, obs, readings, start, end, zone):
    result = compare(plans, obs, readings, start, end, zone)
    earlier = (start.astimezone(zone) - timedelta(days=7)).astimezone(UTC)
    stop = min(start, (end.astimezone(zone) - timedelta(days=7)).astimezone(UTC))
    prev = evaluate_day(plans, obs, earlier, stop, zone) if stop > earlier else None
    # Compare mean absolute error only at high coverage in both periods.
    adequate = result["matched"] >= max(96, result["slots"] * 0.9)
    if adequate and prev and prev["matched"] >= max(96, prev["slots"] * 0.9):
        result.update(prior_home_error=prev["load_mae_w"], prior_solar_error=prev["solar_mae_w"])
    if not adequate:
        result["tip"] = "coverage" if result["slots"] >= 96 else "early"
    elif result["share"] is not None and result["share"] < 75:
        result["tip"] = "solar"
    elif result["home"] > result["expected_home"] * 1.15 + 1:
        result["tip"] = "usage"
    elif result["expected_solar"] > result["solar"] * 1.2 + 1:
        result["tip"] = "clouds"
    else:
        result["tip"] = "routine"
    return result


async def week_check(store, start, end, now, zone):
    start = start.astimezone(UTC)
    end = min(end.astimezone(UTC), floor(now.astimezone(UTC)))
    if end <= start:
        return None
    past = (start.astimezone(zone) - timedelta(days=7)).astimezone(UTC)
    plans, _ = await store.household_between(past.isoformat(), end.isoformat())
    observations = await store.observations_between(past.isoformat(), end.isoformat())
    readings = await store.week_readings(start.isoformat(), end.isoformat())
    return await asyncio.to_thread(summarize, plans, observations, readings, start, end, zone)
