"""One-way EV trial. Compare an ex-ante schedule to actual charging under a
resident-declared controller. No vehicle, battery or EVSE commands.
"""

import asyncio
import logging
from datetime import UTC, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from ems.charge_profile import MAX_RECORDS, active_median, installation, profile
from ems.charger_monitor import MAX_AGE
from ems.charging_review import assessment
from ems.household_review import STEP, floor, stamp, valid
from ems.rolling_trial import Outcome, revise
from ems.trial_capture import price_horizon_short
from ems.trial_evidence import (
    Assumptions,
    Checkpoint,
    Span,
    checkpoint,
    fingerprint,
    receipt,
    scenarios,
)
from ems.trial_learning import CaptureHistory

ACTIVE_KEY = "car.tibber.active.v1"
KEY = "car.tibber.comparisons.v1"
GAP = timedelta(minutes=7)
# A seven-day plan may begin partway into a quarter. Two such spans cover
# a rolling review week even if its first departure started a week earlier.
MAX_QUARTERS = 7 * 96 + 1


class Quarter(BaseModel):
    """Aggregated evidence from the original scoring pass, never reconstructed."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    start: AwareDatetime
    end: AwareDatetime
    buy: float
    sell: float
    home_net_kwh: float
    measured_kwh: float
    planned_kwh: float
    measured_priced_kwh: float
    planned_priced_kwh: float
    measured_eur: float
    planned_eur: float


class Candidate(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    reason: Literal["gap", "energy", "limit", "price", "battery"] | None
    cost_eur: float | None = None
    solar_kwh: float | None = None
    starts: int | None = None
    windows: list[tuple[AwareDatetime, AwareDatetime, float]] | None = Field(
        default=None, max_length=700)


class Result(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    rolling: Outcome | None = None
    candidate: Candidate | None = None
    charge_estimate: float | None = None
    charge_actual: float | None = None
    installation: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    assumptions: Assumptions | None = None
    active_w: int | None = Field(default=None, gt=150)
    start_pct: float | None = Field(default=None, ge=0, le=100)
    departure: str
    target: float
    reason: Literal["gap", "goal", "energy", "limit", "changed", "price", "battery"] | None = None
    efficiency_pct: float | None = Field(default=None, ge=0, le=100)
    measured_kwh: float | None = None
    planned_kwh: float | None = None
    measured_eur: float | None = None
    planned_eur: float | None = None
    measured_solar: float | None = None
    planned_solar: float | None = None
    measured_start: str | None = None
    planned_start: str | None = None
    start: str | None = None
    reached: str | None = None
    level_at: str | None = None
    level_pct: float | None = None
    charger_kwh: float | None = None
    plug_start: str | None = None
    restored: bool = False
    measured_windows: list[Span] | None = None
    planned_windows: list[Span] | None = None
    quarters: list[Quarter] | None = Field(default=None, max_length=MAX_QUARTERS)


def result(run, reason=None, **values):
    return Result(
        installation=run.get("installation"),
        assumptions=run.get("assumptions"),
        start_pct=run.get("soc"),
        departure=run["departure"],
        target=run["target"],
        reason=reason,
        start=run["start"].isoformat(),
        restored=run.get("restored", False),
        reached=run["reached"].isoformat() if run.get("reached") else None,
        level_at=run["level_at"].isoformat() if run.get("level_at") else None,
        level_pct=run.get("level_pct"),
        **values,
    ).model_dump(mode="json")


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
        charge_estimate=plan.get("cost"),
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


def estimated_efficiency(start_pct, end_pct, capacity_kwh, delivered_wh):
    """Indicative wall-to-pack efficiency. Small top-ups amplify rounding error."""
    if not all(valid(v) for v in (start_pct, end_pct, capacity_kwh, delivered_wh)):
        return None
    if end_pct - start_pct < 10 or capacity_kwh <= 0 or delivered_wh <= 0:
        return None
    pct = (end_pct - start_pct) * capacity_kwh * 1000 / delivered_wh
    return round(pct, 1) if 0 < pct <= 100 else None


def score(run, rows, delivered_wh):
    """Integrate both schedules on the same UTC intervals. Hold measured
    non-EV net demand (including the home battery) fixed. No hindsight fill.
    """
    start, end = run["start"], stamp(run["departure"])
    points = [(stamp(r["ts"]), r) for r in rows]
    # Use the same forward-held samples at the boundary as in the rest of
    # the session. A later reading must never be projected back to plug-in.
    if not points or points[0][0] > start:
        return result(run, "gap")
    points.append((end, None))
    windows = run["windows"]
    intervals = []
    powers = []
    charged_after_reading = False
    energy = [0.0, 0.0]
    solar = [0.0, 0.0]
    cost = [0.0, 0.0]
    first = None
    cursor = 0
    for (a, row), (b, _) in zip(points, points[1:], strict=False):
        if a >= b:
            return result(run, "gap")
        if b <= start:
            continue
        if (
            b - a > GAP
            or b > end
            or not all(
                valid(row.get(k))
                for k in ("ev_power_w", "grid_power_w", "battery_power_w", "solar_power_w")
            )
        ):
            return result(run, "gap")
        car = row["ev_power_w"]
        if car < 0 or (a < start and car > 150):
            return result(run, "gap")
        if a < start:
            # At capture the charger was waiting. Keep any earlier idle draw
            # in household demand, never in the car's delivered energy.
            a, car = start, 0
        powers.append((car, (b - a).total_seconds()))
        if car > 150 and run.get("level_at") and b > run["level_at"]:
            charged_after_reading = True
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
            intervals.append(
                (a, until, factor, base, car, planned, buy, sell, row["solar_power_w"])
            )
            energy[0] += factor * car
            energy[1] += factor * planned
            a = until
    actual, forecast = energy
    # The independent counter checks the meter. Never add them together.
    if min(energy) < 0.5 or abs(actual - delivered_wh / 1000) > max(0.1, 0.05 * actual):
        return result(run, "gap", measured_kwh=actual, planned_kwh=forecast)
    if abs(actual - forecast) > 0.05 * forecast + 1e-8:
        return result(run, "energy", measured_kwh=actual, planned_kwh=forecast)
    # Compare timing on the smaller common volume. No extra power, no
    # hindsight rescheduling. Reprice each net interval after normalization
    # since a change from export to import also changes the tariff.
    common = min(energy)
    lanes = [[], []]
    buckets = {}
    car_cost = 0.0
    for a, until, factor, base, car, planned, buy, sell, sun in intervals:
        key = floor(a)
        if key not in buckets:
            buckets[key] = dict(start=a, buy=buy, sell=sell, home_net_kwh=0.0)
        bucket = buckets[key]
        bucket["home_net_kwh"] += base * factor
        # Incremental cost of the real charging pattern, including forgone exports.
        car_cost += factor * ((base + car) * (buy if base + car >= 0 else sell)
                              - base * (buy if base >= 0 else sell))
        bucket["end"] = until
        for i, watts in enumerate((car, planned)):
            power = watts * common / energy[i]
            net = base + power
            amount = factor * net * (buy if net >= 0 else sell)
            cost[i] += amount
            lane = "planned" if i else "measured"
            bucket[lane + "_eur"] = bucket.get(lane + "_eur", 0) + amount
            bucket[lane + "_kwh"] = bucket.get(lane + "_kwh", 0) + factor * watts
            priced = lane + "_priced_kwh"
            bucket[priced] = bucket.get(priced, 0) + factor * power
            direct = min(power, max(0, -base), max(0, sun))
            solar[i] += factor * direct
            if watts > 150 and len(lanes[i]) <= 96:
                sunny = direct >= power
                if lanes[i] and lanes[i][-1].end == a and lanes[i][-1].solar == sunny:
                    lanes[i][-1].end = until
                else:
                    lanes[i].append(Span(start=a, end=until, solar=sunny))
    return result(
        run,
        charge_estimate=run.get("charge_estimate"),
        charge_actual=cents(car_cost) if run.get("charge_estimate") is not None else None,
        active_w=active_median(powers),
        # Only pair the final counter with a reading covering all active charge.
        efficiency_pct=None
        if charged_after_reading
        else estimated_efficiency(
            run.get("soc"), run.get("level_pct"), run.get("capacity_kwh"), delivered_wh
        ),
        measured_kwh=actual,
        planned_kwh=forecast,
        measured_eur=cents(cost[0]),
        planned_eur=cents(cost[1]),
        quarters=list(buckets.values()) if len(buckets) <= MAX_QUARTERS else None,
        measured_solar=solar[0],
        planned_solar=solar[1],
        measured_windows=lanes[0] if len(lanes[0]) <= 96 else None,
        planned_windows=lanes[1] if len(lanes[1]) <= 96 else None,
        measured_start=first,
        planned_start=windows[0][0].isoformat(),
    )


def freeze_candidate(run, inputs, settings, zone, model):
    """Same start, target, tariffs, EV limits and battery reservations as the frozen run."""
    from ems.planner.parallel import car_trial
    from ems.rolling_trial import energy

    if not inputs.get("phases") or inputs["now"] != run["start"]:
        return None
    _, plan, provisional = car_trial(inputs, settings, zone, model)
    if provisional or plan["status"] != "planned":
        return None
    windows = [(stamp(x["start"]), stamp(x["end"]), x["power_w"]) for x in plan["windows"]]
    if not windows or len(windows) > 700 or abs(energy(windows)-energy(run["windows"])) > 1e-6:
        return None
    cursor = run["start"]
    cap = min(inputs["max_w"], run["limit"])
    for a, b, power in windows:
        if not cursor <= a < b <= inputs["deadline"] or not 0 < power <= cap:
            return None
        cursor = b
    return windows


def compare_rolling(run, rows, delivered):
    """Reprice both alternatives with the same original tariffs, volume and home trace."""
    original = score(run, rows, delivered)
    if not original["reason"] and (windows := run.get("candidate")):
        try:
            candidate = score(run | {"windows":windows}, rows, delivered)
            reason = candidate["reason"]
            if not reason and (
                abs(candidate["planned_kwh"] - original["planned_kwh"]) > 1e-6
                or candidate["measured_eur"] != original["measured_eur"]
            ):
                reason = "energy"
            original["candidate"] = Candidate(
                reason=reason, windows=windows,
                starts=1+sum(a[1]<b[0] for a,b in zip(windows,windows[1:],strict=False)),
                cost_eur=None if reason else candidate["planned_eur"],
                solar_kwh=None if reason else candidate["planned_solar"],
            ).model_dump(mode="json")
        except (ValueError, KeyError, TypeError, ArithmeticError):
            original["candidate"] = Candidate(reason="gap").model_dump(mode="json")
    track = run.get("rolling")
    if not track or original["reason"]:
        return original
    try:
        original["rolling"] = _revised_outcome(run, rows, delivered, track)
    except (ValueError, KeyError, TypeError, IndexError, ArithmeticError):
        # A bad optional comparison must never prevent archiving the frozen plan.
        original["rolling"] = Outcome(
            changes=[], pauses=0, phases=track["phases"], reason="gap"
        ).model_dump(mode="json")
    return original


def _revised_outcome(run, rows, delivered, track):
    windows = track["windows"]
    reason = track["failed"]
    second = {}
    if not reason and windows[-1][1] > track["checked"] + timedelta(minutes=11):
        reason = "gap"
    if not reason:
        second = score(run | {"windows": windows}, rows, delivered)
        reason = second["reason"]
    pauses = sum(a[1] < b[0] for a, b in zip(windows, windows[1:], strict=False))
    pct = rows[-1].get("soc_pct") if rows else None
    return Outcome(
        changes=track["changes"],
        pauses=pauses,
        phases=track["phases"],
        reason=reason,
        windows=windows,
        cost_eur=None if reason else second["planned_eur"],
        solar_kwh=None if reason else second["planned_solar"],
        home_pct=pct if valid(pct) and 0 <= pct <= 100 else None,
    ).model_dump(mode="json")


class ParallelTrial:
    """The household worker owns the checkpoint. GETs only read observations."""

    def __init__(self, saved=None, active=None, history=None):
        self.history = CaptureHistory(history)
        self.lock = asyncio.Lock()
        self.wake = asyncio.Event()
        self.skipped = self.missed = None
        self.active = None
        self.recent = []
        if isinstance(saved, list):
            for item in saved[:MAX_RECORDS]:
                try:
                    try:
                        record = Result.model_validate(item)
                    except ValidationError:
                        if not isinstance(item, dict) or "candidate" not in item:
                            raise
                        record = Result.model_validate(item | {"candidate": None})
                    if self.known(stamp(record.departure)):
                        continue
                    self.recent.append(record.model_dump(mode="json"))
                except (ValidationError, ValueError):
                    continue
        if active is not None:
            try:
                try:
                    run = Checkpoint.model_validate(active).resume()
                except (ValueError, OverflowError):
                    # An invalid optional schedule cannot invalidate the primary evidence.
                    if not isinstance(active, dict) or "candidate" not in active:
                        raise
                    run = Checkpoint.model_validate(active | {"candidate": None}).resume()
                if not self.known(stamp(run["departure"])):
                    self.active = run
            except (ValueError, OverflowError):
                logging.getLogger(__name__).warning("Invalid car trial checkpoint ignored")

    def request_capture(self, settings, monitor):
        if (
            not self.active
            and monitor
            and monitor.awaiting_charge
            and settings.get("ev.tibber_smart_charging")
            and settings.get("ev.advice_enabled")
        ):
            self.wake.set()

    def observe_start(self, monitor, now, unknown):
        # Keep a reason, never an invented departure or a price.
        if self.active:
            if not self.active.get("candidate"):
                code = self.active.get("candidate_skip") or "single"
                self.history.start(now, code)
            else:
                self.history.start(now, None)
        elif not monitor.trial_recorded:
            reason = "unseen" if unknown else self.last_skip(monitor, now) or "started"
            self.missed = (monitor, reason, now)
            self.history.start(now, reason)

    def missed_reason(self, monitor, now):
        if self.missed:
            source, reason, at = self.missed
            if source is monitor and timedelta(0) <= now - at < timedelta(hours=24):
                return reason
        return None

    def skip(self, reason, monitor, now):
        if not self.active and monitor and getattr(monitor, "awaiting_charge", False):
            self.skipped = (reason, monitor, monitor.connection_epoch, now)

    def last_skip(self, monitor, now):
        if self.skipped:
            reason, source, epoch, at = self.skipped
            if (
                source is monitor
                and epoch == monitor.connection_epoch
                and timedelta(0) <= now - at <= GAP
            ):
                return reason
        return None

    @property
    def restoring(self):
        return self.active is not None and self.active["epoch"] is None

    def known(self, end):
        return any(stamp(r["departure"]) == end for r in self.recent)

    def learning(self, ctx, monitor, now):
        return profile(
            self.recent, now, installation(ctx, monitor), getattr(monitor, "archive", ())
        )

    def summary(self, report=None, *, now=None, scope=None, archive=True, review=False):
        run = self.active
        active = None
        if run and run["epoch"] is not None:
            active = {k: run[k] for k in ("departure", "soc", "target", "scenarios", "restored")}
            active.update(
                start=run["start"].isoformat(),
                reached=run["reached"].isoformat() if run.get("reached") else None,
            )
        sessions = []
        for r in self.recent if archive else self.recent[:4]:
            row = r.copy()
            origin = row.pop("installation", None)
            if now is not None:
                deadline = stamp(row["departure"])
                row["age_days"] = (now - deadline).days
                # Revalidate historical rows on a copy so all clients, including
                # older ones using only reason, exclude unconfirmed comparisons.
                status, row["reason"] = assessment(row, deadline)
                row["departure_status"] = status
                row["matched"] = bool(origin and origin == scope)
            details = review and archive and row.get("matched")
            if row.get("reason") or not row.get("matched"):
                row.pop("rolling", None)
                row.pop("charge_actual", None)
                row.pop("charge_estimate", None)
            elif row.get("rolling") and not details:
                row["rolling"] = {
                    k: v for k, v in row["rolling"].items() if k not in ("windows", "changes")
                }
            if not archive or not row.get("matched") or row.get("reason"):
                row.pop("candidate", None)
            elif not details and row.get("candidate"):
                row["candidate"] = {k:v for k,v in row["candidate"].items() if k != "windows"}
            if not details:
                row.pop("quarters", None)
            if len(sessions) >= 4 and not details:
                row.pop("measured_windows", None)
                row.pop("planned_windows", None)
            elif report and len(sessions) < 4:
                row["receipt"] = receipt(row, report)
            row.pop("plug_start", None)
            sessions.append(row)
        return {"tracking": active is not None, "sessions": sessions, "active": active}

    async def cancel(self, storage):
        async with self.lock:
            if storage:
                await storage.delete(ACTIVE_KEY)
            self.active = None
            self.skipped = self.missed = None

    @staticmethod
    def _still_waiting(monitor, run, meter):
        return (
            getattr(monitor, "awaiting_charge", True)
            and monitor.connection_epoch == run["epoch"]
            and getattr(monitor.latest, "total_wh", None) == meter
        )

    async def tick(self, ctx, monitor, storage, now, trial, evidence):
        async with self.lock:
            await self._tick(ctx, monitor, storage, now, trial, evidence)

    async def _tick(self, ctx, monitor, storage, now, trial, evidence):
        settings = ctx.settings_cache
        run = self.active
        if not storage:
            return
        if not settings.get("ev.tibber_smart_charging") or not settings.get("ev.advice_enabled"):
            if run:
                await storage.delete(ACTIVE_KEY)
                self.active = None
            return
        if self.restoring and not evidence.get("interrupted"):
            if not timedelta(0) <= now - run["last"] <= GAP:
                await self.finish(storage, result(run, "gap"))
                return
            # Boot may still be loading the grant or waiting for the first poll.
            reader = getattr(ctx.vehicle, "reader", None)
            if (
                not monitor
                or not ctx.vehicle
                or getattr(monitor, "at", now) is None
                or (
                    settings.get("ev.soc_source") == "tibber"
                    and not getattr(reader, "trial_identity", None)
                )
            ):
                return
        if not monitor or not ctx.vehicle or evidence.get("interrupted"):
            if run:
                await self.finish(storage, result(run, "gap"))
            return
        if not run and (not trial or not evidence.get("inputs")):
            notice = (trial or {}).get("notice")
            self.skip(
                notice if notice in ("soc", "paused", "departure") else "forecast", monitor, now
            )
            return
        revision = (await ctx.store.car_trip_state())[1]
        layout = getattr(ctx, "house_layout", None)
        wiring = (
            [
                (n.id, n.parent, n.phase, n.limits, n.source, n.balancing)
                for n in layout.nodes
                if n.kind in ("grid", "charger", "meter")
            ]
            if layout
            else None
        )
        identity = fingerprint(settings, monitor, ctx.vehicle, (revision, wiring))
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
        if getattr(ctx.vehicle, "error", None):
            level = None
        if not run:
            inputs = evidence["inputs"]
            if (
                not ready
                or evidence.get("revision") not in (None, revision)
                or not level
                or snap["state"] != "connected"
                or snap.get("session_wh")
                or not getattr(monitor, "awaiting_charge", True)
                or not (settings.get("meters.car_ip") or "").strip()
                or level["soc_pct"] != inputs["soc_pct"]
                or evidence.get("source") != level["source"]
            ):
                self.skip("soc" if not level else "changed", monitor, now)
                return
            if self.known(inputs["deadline"]):
                self.skip("known", monitor, now)
                return
            run = freeze(trial, inputs, stamp(trial["as_of"]), meter, identity)
            if not run or not timedelta(0) <= now - run["start"] <= GAP:
                reason = "provisional" if trial["provisional"] else "plan"
                if any(q.get("buy") is None for q in inputs["quarters"]):
                    reason = "horizon" if price_horizon_short(inputs["quarters"]) else "prices"
                elif any(p.get("mode") == "economic" and p.get("status") == "met"
                         for p in trial["plans"]):
                    reason = "met"
                if not inputs.get("grid_limit_w"):
                    reason = "fuse"
                elif trial.get("uncertain_supply"):
                    reason = "battery"
                self.skip(reason, monitor, now)
                return
            run.update(
                installation=installation(ctx, monitor),
                assumptions=(
                    dict(
                        personal=evidence.get("personal", False),
                        assumed_w=inputs["max_w"],
                        efficiency=inputs["efficiency"],
                    )
                    if "max_w" in inputs and "efficiency" in inputs
                    else None
                ),
                epoch=monitor.connection_epoch,
                soc=level["soc_pct"],
                latest=meter,
                restored=False,
            )
            if run["assumptions"] and inputs.get("phases") in (1, 3):
                run["rolling"] = dict(
                    windows=run["windows"],
                    phases=inputs["phases"],
                    checked=now,
                    changes=[],
                    failed=None,
                )
            if inputs.get("phases") not in (1, 3):
                run["candidate_skip"] = "phases"
            if evidence.get("reserved") and run["assumptions"]:
                try:
                    run["candidate"] = await asyncio.to_thread(
                        freeze_candidate, run, evidence["reserved"], dict(settings),
                        ctx.site_tz, evidence.get("calibration"))
                except Exception:
                    logging.getLogger(__name__).warning("Optional car simulation unavailable")
            frozen = next(p for p in trial["plans"] if p["mode"] == "economic")
            run["scenarios"] = await asyncio.to_thread(
                scenarios, evidence.get("reserved", inputs), frozen
            )
        else:
            run = run.copy()
        end = stamp(run["departure"])
        restoring = run["epoch"] is None
        if restoring and not ready and snap["state"] in ("unknown", "offline"):
            return
        if not ready or not timedelta(0) <= now - run["last"] <= GAP or meter < run["latest"]:
            await self.finish(storage, result(run, "gap"))
            return
        delivered = meter - run["meter"]
        # A session counter can refer to an earlier plug until the charger confirms it.
        session = snap.get("session_wh")
        if (
            identity != run["identity"]
            or (run.get("installation") and run["installation"] != installation(ctx, monitor))
            or (not restoring and run["epoch"] != monitor.connection_epoch)
            or (restoring and monitor.connection_epoch > 1)
            or (session is not None and abs(delivered - session) > 1)
            or (restoring and delivered > 1 and session is None)
        ):
            await self.finish(storage, result(run, "changed"))
            return
        if level and run["start"] <= (observed := stamp(level["anchor_ts"])) <= min(end, now):
            if not run.get("level_at") or observed > run["level_at"]:
                run.update(level_at=observed, level_pct=level["soc_pct"])
                if level["soc_pct"] >= run["target"] and not run.get("reached"):
                    run["reached"] = observed
        if now < end:
            if (
                run.get("rolling")
                and level
                and trial
                and not trial["provisional"]
                and trial.get("notice") in (None, "limited")
                and evidence.get("reserved")
                and evidence.get("revision") in (None, revision)
                and timedelta(0) <= now - stamp(trial["as_of"]) <= GAP
            ):
                try:
                    run["rolling"] = await asyncio.to_thread(revise, run, now, evidence["reserved"])
                except (ValueError, TypeError, KeyError, ArithmeticError):
                    run["rolling"] = run["rolling"] | {"failed": "gap"}
            # Planning yields to the charger poll. Never backdate a plan if
            # charging started or the connection changed while computing it.
            if self.active is None and not self._still_waiting(monitor, run, meter):
                return
            run.update(last=now, latest=meter, epoch=monitor.connection_epoch)
            saved = checkpoint(run)
            if self.active is None:
                # Stage the complete plan in a deliberately non-resumable envelope.
                # Even a crash or failed cleanup during this write must not turn a
                # late start into valid evidence on the next boot.
                await storage.set_many({ACTIVE_KEY: {"pending": saved}})
                if not self._still_waiting(monitor, run, meter):
                    await storage.delete(ACTIVE_KEY)
                    return
                # The full plan was durable before the observed start. Publish
                # in memory before yielding so a start during confirmation counts.
                self.active = run
                monitor.trial_recorded = True
                self.skipped = self.missed = None
                await storage.set_many({ACTIVE_KEY: saved})
                return
            await storage.set_many({ACTIVE_KEY: saved})
            self.active = run
            monitor.trial_recorded = True
            self.skipped = self.missed = None
            return
        # A restored checkpoint can reach departure on its first validated tick.
        monitor.trial_recorded = True
        if (
            not run.get("level_at")
            or end - run["level_at"] > timedelta(minutes=15)
            or run["level_pct"] < run["target"]
            or snap["state"] != "connected"
        ):
            record = result(run, "goal")
        else:
            plug_start = getattr(getattr(monitor, "log", None), "start", None)
            rows = await ctx.store.raw_between(
                (run["start"] - GAP).isoformat(), end.isoformat(), limit=130000
            )
            # Capacity is covered by the run fingerprint, including after a restart.
            run["capacity_kwh"] = settings.get("ev.battery_kwh")
            record = await asyncio.to_thread(compare_rolling, run, rows, delivered)
            record = Result.model_validate(
                record
                | {
                    "charger_kwh": delivered / 1000,
                    "plug_start": plug_start if isinstance(plug_start, str) else None,
                }
            ).model_dump(mode="json")
        await self.finish(storage, record)

    async def finish(self, storage, record):
        # Bound local storage and response size, including older detailed timelines.
        recent = [
            record,
            *(r for r in self.recent if stamp(r["departure"]) != stamp(record["departure"])),
        ][:MAX_RECORDS]
        # Older sessions keep their original totals. Do not retain an unbounded
        # second time series or include it in regular dashboard polling.
        remaining = 2 * MAX_QUARTERS
        for index, row in enumerate(recent):
            remaining -= len(row.get("quarters") or ())
            if remaining < 0 and row.get("quarters"):
                recent[index] = dict(row, quarters=None)
        await storage.set_many({KEY: recent}, remove=(ACTIVE_KEY,))
        self.recent = recent
        self.active = None
