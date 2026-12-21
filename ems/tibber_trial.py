"""One-way EV trial. Compare an ex-ante schedule to actual charging under a
resident-declared controller. No vehicle, battery or EVSE commands.
"""

from datetime import UTC, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from ems.charger_monitor import MAX_AGE
from ems.household_review import STEP, floor, stamp, valid

KEY = "car.tibber.comparisons.v1"
GAP = timedelta(minutes=7)


class Result(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    departure: str
    target: float
    reason: Literal["gap", "goal", "energy", "limit", "changed", "price", "battery"] | None = None
    measured_kwh: float | None = None
    planned_kwh: float | None = None
    measured_eur: float | None = None
    planned_eur: float | None = None
    measured_solar: float | None = None
    planned_solar: float | None = None
    measured_start: str | None = None
    planned_start: str | None = None


def result(run, reason=None, **values):
    return Result(
        departure=run["departure"], target=run["target"], reason=reason, **values
    ).model_dump()


def freeze(trial, inputs, start, meter, identity):
    """Only capture a complete, prospective plan before any charge in this window."""
    plan = next((p for p in trial["plans"] if p["mode"] == "economic"), None)
    if (
        trial["provisional"]
        or trial["notice"] not in (None, "limited")
        or not plan
        or plan["status"] != "planned"
        or not inputs.get("grid_limit_w")
    ):
        return None
    windows = [
        (stamp(x["at"]), stamp(x["until"]), x["car_w"]) for x in plan["events"] if x["car_w"]
    ]
    rates = {q["start"]: (q["buy"], q["sell"]) for q in inputs["quarters"]}
    end = inputs["deadline"].astimezone(UTC)
    if (
        not windows
        or not start < end <= start + timedelta(days=7)
        or any(not start <= a < b <= end or watts <= 0 for a, b, watts in windows)
        or not all(valid(x) for pair in rates.values() for x in pair)
    ):
        return None
    return dict(
        start=start,
        departure=end.isoformat(),
        target=inputs["target_pct"],
        rates=rates,
        windows=windows,
        limit=inputs["grid_limit_w"],
        meter=meter,
        last=start,
        identity=identity,
    )


def cents(value):
    return float(Decimal(str(round(value, 9))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def score(run, rows, delivered_wh):
    """Integrate both schedules on the same UTC intervals. Hold measured
    non-EV net demand (including the home battery) fixed. No hindsight fill.
    """
    start, end = run["start"], stamp(run["departure"])
    points = [(stamp(r["ts"]), r) for r in rows]
    if not points or not start <= points[0][0] <= start + GAP:
        return result(run, "gap")
    points[0] = (start, points[0][1])
    points.append((end, None))
    windows = run["windows"]
    intervals = []
    energy = [0.0, 0.0]
    solar = [0.0, 0.0]
    cost = [0.0, 0.0]
    first = None
    cursor = 0
    for (a, row), (b, _) in zip(points, points[1:], strict=False):
        if (
            not timedelta(0) < b - a <= GAP
            or b > end
            or not all(
                valid(row.get(k))
                for k in ("ev_power_w", "grid_power_w", "battery_power_w", "solar_power_w")
            )
        ):
            return result(run, "gap")
        car = row["ev_power_w"]
        if car < 0:
            return result(run, "gap")
        base = row["grid_power_w"] - car
        if car > 150 and first is None:
            first = a.isoformat()
        while a < b:
            slot = floor(a)
            if slot not in run["rates"]:
                return result(run, "price")
            buy, sell = run["rates"][slot]
            until = min(b, slot + STEP)
            while cursor < len(windows) and windows[cursor][1] <= a:
                cursor += 1
            planned = 0
            if cursor < len(windows):
                begin, stop, watts = windows[cursor]
                if a < begin:
                    until = min(until, begin)
                else:
                    until, planned = min(until, stop), watts
            if planned and base + planned > run["limit"]:
                return result(run, "limit")
            if max(car, planned) > 150 and row["battery_power_w"] > 150:
                return result(run, "battery")
            factor = (until - a).total_seconds() / 3600000
            intervals.append((factor, base, car, planned, buy, sell, row["solar_power_w"]))
            energy[0] += factor * car
            energy[1] += factor * planned
            a = until
    actual, forecast = energy
    # The independent counter checks the meter. Never add them together.
    if min(energy) < 0.5 or abs(actual - delivered_wh / 1000) > max(0.1, 0.05 * actual):
        return result(run, "gap")
    if abs(actual - forecast) > 0.05 * forecast + 1e-8:
        return result(run, "energy", measured_kwh=actual, planned_kwh=forecast)
    # Compare timing on the smaller common volume. No extra power, no
    # hindsight rescheduling. Reprice each net interval after normalization
    # since a change from export to import also changes the tariff.
    common = min(energy)
    for factor, base, car, planned, buy, sell, sun in intervals:
        for i, watts in enumerate((car, planned)):
            power = watts * common / energy[i]
            net = base + power
            cost[i] += factor * net * (buy if net >= 0 else sell)
            solar[i] += factor * min(power, max(0, -base), max(0, sun))
    return result(
        run,
        measured_kwh=actual,
        planned_kwh=forecast,
        measured_eur=cents(cost[0]),
        planned_eur=cents(cost[1]),
        measured_solar=solar[0],
        planned_solar=solar[1],
        measured_start=first,
        planned_start=windows[0][0].isoformat(),
    )


class ParallelTrial:
    """Only the household worker advances a trial. Restart drops unfinished evidence."""

    def __init__(self, saved=None):
        self.active = None
        self.recent = []
        if isinstance(saved, list):
            for item in saved[:4]:
                try:
                    record = Result.model_validate(item)
                    stamp(record.departure)
                    self.recent.append(record.model_dump())
                except (ValidationError, ValueError):
                    continue

    def summary(self):
        return {"tracking": self.active is not None, "sessions": self.recent}

    async def tick(self, ctx, monitor, storage, now, trial, evidence):
        settings = ctx.settings_cache
        run = self.active
        if (
            not settings.get("ev.tibber_smart_charging")
            or not settings.get("ev.advice_enabled")
            or not monitor
            or not ctx.vehicle
            or not storage
        ):
            self.active = None
            return
        snap = monitor.snapshot(now, settings)
        meter = monitor.latest.total_wh
        ready = (
            snap["state"] in ("charging", "connected")
            and not snap.get("warning")
            and snap.get("age_s") is not None
            and 0 <= snap["age_s"] < MAX_AGE
            and meter is not None
        )
        level, _ = ctx.vehicle.snapshot(now, None)
        inputs = evidence.get("inputs")
        identity = (
            monitor.connection_epoch,
            settings.get("ev.car_id"),
            settings.get("ev.schedule"),
            settings.get("ev.soc_source"),
            settings.get("ev.charger_kw"),
            settings.get("ev.circuit_a"),
            settings.get("control.hold_battery_when_car_charging"),
            settings.get("control.car_charging_battery_mode"),
            settings.get("ev.battery_kwh"),
            settings.get("ev.charge_efficiency"),
            settings.get("meters.car_ip"),
            settings.get("control.grid_fuse"),
            settings.get("control.grid_limit_w"),
            (await ctx.store.car_trip_state())[1],
        )
        if not run:
            if (
                not ready
                or not trial
                or not inputs
                or not level
                or snap["state"] != "connected"
                or not settings.get("meters.car_ip")
                or level["soc_pct"] != inputs["soc_pct"]
                or evidence.get("source") != level["source"]
                or any(r["departure"] == trial["departure"] for r in self.recent)
            ):
                return
            self.active = freeze(trial, inputs, stamp(trial["as_of"]), meter, identity)
            return
        end = stamp(run["departure"])
        if level and stamp(level["anchor_ts"]) <= end:
            run["level"] = level
        level = run.get("level")
        if not ready or now - run["last"] > GAP or meter < run["meter"]:
            record = result(run, "gap")
        elif identity != run["identity"]:
            record = result(run, "changed")
        elif now < end:
            run["last"] = now
            return
        elif (
            not level
            or not end - timedelta(minutes=15) <= stamp(level["anchor_ts"]) <= end
            or level["soc_pct"] < run["target"]
            or snap["state"] != "connected"
        ):
            record = result(run, "goal")
        else:
            import asyncio

            rows = await ctx.store.raw_between(
                run["start"].isoformat(), end.isoformat(), limit=130000
            )
            record = await asyncio.to_thread(score, run, rows, meter - run["meter"])
        recent = [record, *self.recent[:3]]
        await storage.set_many({KEY: recent})
        self.recent = recent
        self.active = None
