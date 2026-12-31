"""Local forecast calibration. Used only by the household shadow, never by control."""

from datetime import UTC, timedelta
from statistics import median

from ems.battery_economics import estimate_rte_from_raw
from ems.household_learning import Profile, clean_observations
from ems.household_review import floor, stamp, valid


def calibrate(observed, forecasts, raw, usable, zone, cutoff):
    """Match original PV forecasts to completed, clean observations by local day part."""
    actual = clean_observations(observed, need_solar=True)
    daily = {}
    for row in forecasts:
        t = stamp(row["target_start"])
        expected = row["solar_w"]
        if (
            t not in actual
            or not stamp(row["issued_at"]) < t < floor(cutoff)
            or not valid(expected)
            or not 100 <= expected <= 30000
        ):
            continue
        local = t.astimezone(zone)
        key = (local.hour // 6, local.date())
        value = daily.setdefault(key, [0, 0])
        value[0] += actual[t][1]
        value[1] += expected
    solar = {}
    for part in range(4):
        ratios = [a / f for (p, _), (a, f) in daily.items() if p == part and f >= 1000]
        if len(ratios) >= 5:
            solar[part] = min(1.0, max(0.5, median(ratios)))
    rte = None
    if usable and raw:
        times = [stamp(r["ts"]) for r in raw]
        if (
            cutoff - timedelta(days=14)
            <= times[0]
            <= cutoff - timedelta(days=14) + timedelta(minutes=15)
            and cutoff - timedelta(minutes=15) <= times[-1] <= cutoff
            and all(
                a < b <= a + timedelta(minutes=15) for a, b in zip(times, times[1:], strict=False)
            )
        ):
            rte = estimate_rte_from_raw(raw, usable_kwh=usable).rte
    return Profile(observed, zone, cutoff=cutoff), solar, rte


async def history(store, zone, now, usable):
    import asyncio

    end = floor(now.astimezone(UTC))
    start = end - timedelta(days=43)
    observed = await store.observations_between(start.isoformat(), end.isoformat())
    forecasts, _ = await store.household_between(start.isoformat(), end.isoformat())
    raw = await store.raw_between(
        (end - timedelta(days=14)).isoformat(), end.isoformat(), limit=130000
    )
    from ems.planner.personal_trial import Calibration

    original = await asyncio.to_thread(calibrate, observed, forecasts, raw, usable, zone, end)
    model = await asyncio.to_thread(Calibration, observed, zone, end, original[1], original[2])
    return original, model


def guarded(inputs, zone, learned):
    """Only tighten the adverse case. Never create headroom or override battery reservations."""
    model, ratios, rte = learned or (None, {}, None)
    quarters = []
    changes = 0
    for q in inputs["quarters"]:
        t = q["start"]
        load = model.predict(t) if model else None
        house = max(q["house_w"], load or 0)
        ratio = ratios.get(t.astimezone(zone).hour // 6, 1)
        # Apply the lower of the two bounds, never multiply the discounts.
        low = q.get("p10_w")
        low = q["solar_w"] * 0.6 if low is None else min(q["solar_w"], max(0, low))
        solar = min(low, q["solar_w"] * ratio)
        if house > q["house_w"] or solar < low:
            changes += 1
        quarters.append(
            q
            | {
                "house_w": house,
                "p10_w": solar,
                "blocked": q.get("blocked", False)
                or solar < house
                and q["house_w"] <= q["solar_w"],
            }
        )
    return inputs | {"quarters": quarters}, changes, rte
