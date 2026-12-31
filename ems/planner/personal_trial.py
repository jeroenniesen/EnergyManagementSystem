"""Private, read-only calibration for the candidate. Never feed this back into control."""

from collections import defaultdict
from datetime import UTC, timedelta
from statistics import median

from ems.household_learning import clean_observations
from ems.household_review import STEP, floor, stamp, valid


class Calibration:
    """One vote per local date. Use the same weekday and wall quarter, including across DST."""

    def __init__(self, observed, zone, cutoff, solar, rte):
        self.zone = zone
        self.cutoff = cutoff.astimezone(UTC)
        self.solar = solar
        self.rte = rte
        self.samples: dict = defaultdict(dict)
        for t, (load, _) in clean_observations(observed, need_solar=False).items():
            if t + STEP > self.cutoff:
                continue
            local = t.astimezone(zone)
            key = local.weekday(), local.hour, local.minute
            self.samples[key].setdefault(local.date(), []).append(load)

    def estimate(self, t, load, pv):
        local = t.astimezone(self.zone)
        key = local.weekday(), local.hour, local.minute
        days = [
            median(v)
            for day, v in self.samples.get(key, {}).items()
            if 0 < (local.date() - day).days <= 42
        ]
        if len(days) >= 4:
            center = median(days)
            spread = median(abs(x - center) for x in days)
            # Shrink unstable quarters towards the original forecast. Never create
            # extra electrical headroom on the strength of a predicted reduction.
            weight = 0.5 if spread <= max(100, center * 0.25) else 0.2
            personal = load + weight * (center - load)
        else:
            personal = load
        ratio = self.solar.get(local.hour // 6, 1)
        return personal, pv * ratio, len(days) >= 4, local.hour // 6 in self.solar

    def adjust(self, inputs):
        quarters = []
        for q in inputs["quarters"]:
            load, solar, _, _ = self.estimate(q["start"], q["house_w"], q["solar_w"])
            quarters.append(q | dict(house_w=max(load, q["house_w"]), solar_w=solar))
        return inputs | {"quarters": quarters}


def prediction(now, fp, model):
    """Freeze a forecast 15–30 minutes ahead. Score first issue only, after the quarter."""
    target = floor(now.astimezone(UTC)) + 2 * STEP
    if not model or model.cutoff > now or target not in fp["solar_slots"]:
        return None
    for p in fp["projected"]:
        if p.start == target:
            load, pv, house_known, sun_known = model.estimate(target, p.load_w, p.solar_w)
            return dict(
                target=target.isoformat(),
                base_load=p.load_w,
                trial_load=round(load),
                base_solar=p.solar_w,
                trial_solar=round(pv),
                house_known=house_known,
                sun_known=sun_known,
            )
    return None


def verify(points, observations, end):
    """Evaluate the same valid intervals for both forecasts. Missing values are not zero."""
    actual = clean_observations(observations, need_solar=True)
    matched = {}
    for issued, point in sorted(points, key=lambda x: x[0]):
        try:
            t = stamp(point["target"])
            if (
                t in matched
                or t not in actual
                or t + STEP > end
                or not end - timedelta(days=14) <= t
                or not STEP < t - stamp(issued) <= 2 * STEP
            ):
                continue
            powers = {
                key: point[key] for key in ("base_load", "trial_load", "base_solar", "trial_solar")
            }
            if not all(valid(w) and 0 <= w <= 30000 for w in powers.values()):
                continue
            matched[t] = dict(
                issued_at=stamp(issued).isoformat(),
                target=t.isoformat(),
                **powers,
                load=actual[t][0],
                solar=actual[t][1],
                house_known=point["house_known"] is True,
                sun_known=point["sun_known"] is True,
            )
        except (ValueError, KeyError, TypeError, OverflowError):
            continue
    summary = {}
    for signal, flag in (("load", "house_known"), ("solar", "sun_known")):
        rows = [
            r for r in matched.values() if r[flag] and (signal == "load" or r["base_solar"] >= 100)
        ]
        if rows:
            summary[signal] = dict(
                count=len(rows),
                errors=[
                    round(sum(abs(r[k + signal] - r[signal]) for r in rows) / len(rows))
                    for k in ("base_", "trial_")
                ],
            )
    return summary, list(matched.values())


async def validation(store, end):
    import asyncio

    end = floor(end.astimezone(UTC))
    start = end - timedelta(days=14)
    points = await store.replay_points((start - 2 * STEP).isoformat(), end.isoformat())
    observed = await store.observations_between(start.isoformat(), end.isoformat())
    return await asyncio.to_thread(verify, points, observed, end)
