"""Read-only, bounded household trial. No references to drivers, controls or stores."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from ems.charger_monitor import MAX_AGE
from ems.departure_outlook import guarded, history
from ems.planner.energy_budget import car_energy
from ems.planner.household_shadow import evaluate_reserved
from ems.planner.joint import STEP

_log = logging.getLogger(__name__)


def _action(battery, car, solar, house):
    if car:
        surplus = max(0, solar - house - max(0, battery))
        return "car_solar" if surplus >= car else "car_mixed" if surplus else "car_grid"
    if battery > 50:
        return "home_solar" if solar >= house + battery else "home_charge"
    if battery < -50:
        return "home_supply"
    return "export" if solar > house else "hold"


def _add_charge(event, q, power_w, duration):
    """Value each partial quarter before merging timeline events. AC, before EV losses."""
    if not q or q["buy"] is None or q["sell"] is None or event.get("charge", {}) is None:
        event["charge"] = None
        return
    surplus = q["solar_w"] - q["house_w"] - q["battery_w"]
    values = car_energy(surplus, power_w, duration.total_seconds() / 3600, q["buy"], q["sell"])
    charge = event.setdefault("charge", {})
    for key, value in values.items():
        charge[key] = charge.get(key, 0.0) + value


def _events(now, zone, projection, inputs, plan, *, priced=False):
    """Split at local midnight and partial EV windows, keeping instants unique on DST days."""
    home = {p.start.astimezone(UTC): p for p in projection["projected"]}
    quarters = {q["start"]: q for q in inputs.get("quarters", ())}
    windows = (plan or {}).get("windows", ())
    ranges = [
        (datetime.fromisoformat(w["start"]), datetime.fromisoformat(w["end"]), w) for w in windows
    ]
    starts = sorted(set(home) | set(quarters))
    if not starts:
        return []
    last = now + timedelta(days=7)
    cursor = 0
    soc = projection["current_soc"]
    car_pct = inputs.get("soc_pct")
    events = []
    previous = None
    for start in starts:
        if start + STEP <= now or start >= last:
            continue
        p = home.get(start)
        q = quarters.get(start)
        # A hole in the home forecast is not zero charge or a known battery level.
        if previous is not None and start != previous:
            soc = None
        a, b = max(now, start), min(start + STEP, last)
        previous = b
        watts = -round(p.battery_w) if p else None
        house = round(p.load_w if p else q["house_w"])
        sun = round(p.solar_w if p else q["solar_w"])
        while a < b:
            if inputs and a >= inputs["deadline"]:
                car_pct = None
            while cursor < len(ranges) and ranges[cursor][1] <= a:
                cursor += 1
            end, car = b, 0
            if inputs and a < inputs["deadline"] < b:
                end = inputs["deadline"]
            if cursor < len(ranges):
                begin, stop, window = ranges[cursor]
                if begin <= a:
                    end, car = min(stop, end), window["power_w"]
                else:
                    end = min(begin, end)
            local = a.astimezone(zone)
            action = _action(watts or 0, car, sun, house)
            if not p and not car:
                action = "unknown"
            level = soc
            if p and soc is not None:
                level = soc + (p.soc_pct - soc) * ((a - max(now, start)) / (b - max(now, start)))
            end_pct = car_pct
            if car:
                kwh = car * (end - a).total_seconds() / 3600000
                end_pct = min(
                    inputs["target_pct"],
                    car_pct + 100 * kwh * inputs["efficiency"] / inputs["capacity_kwh"],
                )
                if end == stop:
                    end_pct = window["end_pct"]
            date = local.date().isoformat()
            price = q["buy"] if q else projection["price_by"].get(start)
            if (
                not events
                or events[-1]["date"] != date
                or events[-1]["action"] != action
                or events[-1]["until"] != a.isoformat()
                or events[-1]["car_w"] != car
                or (events[-1]["car_pct"] is None) != (car_pct is None)
                or (events[-1]["battery_w"] is None) != (watts is None)
                or local.utcoffset()
                != datetime.fromisoformat(events[-1]["at"]).astimezone(zone).utcoffset()
                or abs((events[-1]["battery_w"] or 0) - (watts or 0)) > 300
            ):
                events.append(
                    {
                        "date": date,
                        "at": a.isoformat(),
                        "action": action,
                        "house_w": house,
                        "solar_w": sun,
                        "battery_w": watts,
                        "car_w": car,
                        "home_pct": round(level, 1) if level is not None and p else None,
                        "car_pct": car_pct,
                        "price": price,
                    }
                )
            else:
                # Retain exact projected quarter boundaries behind a compact display row.
                events[-1].setdefault("levels", {})[a.isoformat()] = {
                    "home": round(level, 1) if level is not None and p else None,
                    "car": car_pct,
                }
                # Show time-weighted averages over the whole selected interval.
                event = events[-1]
                share = (end - a) / (end - datetime.fromisoformat(event["at"]))
                for key, value in (
                    ("price", price),
                    ("house_w", house),
                    ("solar_w", sun),
                    ("battery_w", watts),
                ):
                    prev = event[key]
                    event[key] = (
                        None if prev is None or value is None else prev + (value - prev) * share
                    )
            if car and priced:
                _add_charge(events[-1], q, car, end - a)
            events[-1].update(
                until=end.isoformat(),
                car_end=end_pct,
                home_end=round(
                    soc
                    + (p.soc_pct - soc)
                    * ((end - max(now, start)) / (start + STEP - max(now, start))),
                    1,
                )
                if p and soc is not None
                else None,
            )
            a, car_pct = end, end_pct
        soc = p.soc_pct if p else None
    for event in events:
        for key in ("solar_w", "house_w", "battery_w"):
            if event[key] is not None:
                event[key] = round(event[key])
    return events


def reserved(inputs, projection):
    home = {p.start.astimezone(UTC): p for p in projection["projected"]}
    if inputs:
        # Keep the existing home plan, including fixed discharge to the house.
        # The trial cannot use the battery to charge the car.
        inputs = inputs | {
            "quarters": [
                q | {"blocked": True} if not (p := home.get(q["start"])) or p.battery_w > 0 else q
                for q in inputs["quarters"]
            ]
        }
    return inputs


def forecast(now, zone, projection, car_state, inputs, charger, learned=None):
    """Return only resident-facing forecast values, never credentials, IPs or raw readings."""
    if not projection or not projection["projected"] or projection["current_soc"] is None:
        return None
    now = now.astimezone(UTC)
    journey = car_state.get("journey")
    soc = car_state.get("soc") or {}
    notice = None
    if not car_state.get("enabled"):
        notice = None
    elif soc.get("stale") or car_state.get("needs_anchor"):
        notice = "soc"
    elif car_state.get("paused_for_away") or car_state.get("skip_today", {}).get("active"):
        notice = "paused"
    elif car_state.get("needs_schedule"):
        notice = "departure"
    elif not journey or not inputs:
        notice = "unknown"
    elif not charger:
        notice = "unverified"
    elif (
        charger["state"] not in ("connected", "charging", "unplugged")
        or charger.get("warning")
        or charger.get("age_s") is None
        or not 0 <= charger["age_s"] < MAX_AGE
    ):
        notice = "charger"
    elif charger["state"] == "unplugged":
        notice = "plug"
    elif journey["limited"]:
        notice = "limited"
    if (
        not car_state.get("enabled")
        or not journey
        or notice in {"soc", "paused", "unknown", "charger", "departure"}
    ):
        inputs = {}
    inputs = reserved(inputs, projection)
    stress, changes, rte = guarded(inputs, zone, learned) if inputs else (None, 0, None)
    modes = evaluate_reserved(inputs, stress=stress) if inputs else {"home": None}
    complete = bool(
        inputs
        and journey["home_complete"]
        and journey["prices_complete"]
        and journey["solar_complete"]
        and not journey["battery_may_supply_car"]
    )
    plans = []
    for mode, plan in modes.items():
        priced = complete and plan["status"] in {"met", "planned"}
        events = _events(now, zone, projection, inputs, plan, priced=priced)
        if not events:
            continue
        plans.append(
            {
                "mode": mode,
                "outlook": dict(
                    latest=plan["low_latest"],
                    grid=plan["low_grid"] if plan["low_pv_status"] == "planned" else None,
                    fallback=any(q.get("p10_w") is None for q in inputs["quarters"]),
                    adjusted=changes,
                    rte_pct=round(rte * 100, 1) if rte else None,
                    learned=bool(journey.get("personal")),
                    efficiency_pct=round(inputs["efficiency"] * 100, 1),
                    max_w=inputs["max_w"],
                )
                if priced
                and plan["status"] == "planned"
                and inputs.get("grid_limit_w")
                and inputs.get("phases") in (1, 3)
                else None,
                "events": events,
                "status": (
                    "incomplete"
                    if plan and plan["status"] == "shortfall" and not journey["home_complete"]
                    else plan["status"]
                    if plan
                    else "independent"
                ),
                "finish": plan and plan["finish_at"],
                "cost": plan["cost_eur"] if priced else None,
                "low_cost": plan["low_pv_cost"]
                if priced and plan["low_pv_status"] in {"met", "planned"}
                else None,
                "low_risk": bool(
                    plan
                    and plan["status"] == "planned"
                    and plan["low_pv_status"] not in {"met", "planned"}
                ),
                "solar_kwh": plan and plan["solar_kwh"],
                "grid_kwh": plan and plan["grid_kwh"],
            }
        )
    if not plans:
        return None
    if inputs and not modes["economic"]["windows"] and notice == "plug":
        notice = None
    target = projection.get("plan_target_soc")
    deadline = projection.get("deadline")
    return {
        "as_of": now.isoformat(),
        "zone": str(zone),
        "estimated_car": bool(
            inputs and soc.get("estimated", soc.get("source") in (None, "manual"))
        ),
        "plans": plans,
        "notice": notice,
        "provisional": bool(inputs and not complete),
        "uncertain_supply": bool(inputs and journey["battery_may_supply_car"]),
        "target": inputs.get("target_pct"),
        "departure": inputs["deadline"].isoformat() if inputs else None,
        "home_target": target,
        "home_due": deadline.isoformat() if deadline and target is not None else None,
    }


class HouseholdTrial:
    """One writer on the application loop. A failed trial cannot block the active plan."""

    def __init__(self):
        self.latest = None
        self._lock = asyncio.Lock()
        self._snapshot = None
        self._running = None
        self._history = None
        self.calibration = None
        self.validation = {}
        self.reserve_report = None
        self._history_key = None

    async def learn(self, ctx, now):
        # Background only. Refresh once per UTC hour. Keep sensor addresses out of responses.
        s = ctx.settings_cache
        key = (
            now.astimezone(UTC).replace(minute=0, second=0, microsecond=0),
            str(ctx.site_tz),
            s.get("battery.usable_kwh"),
            s.get("battery.min_reserve_soc"),
            s.get("meters.p1_ip"),
            s.get("meters.solar_ip"),
        )
        if self._history_key != key:
            self._history_key, self._history = key, None
            self.calibration = None
            self.validation = {}
            try:
                self._history, self.calibration = await history(ctx.store, ctx.site_tz, now, key[2])
            except Exception:
                _log.warning("No calibration history available")
            self.reserve_report = None
            if key[3] is not None and hasattr(ctx.store, "reserve_summary"):
                try:
                    self.reserve_report = await ctx.store.reserve_summary(
                        (now - timedelta(days=14)).isoformat(), now.isoformat(), key[3]
                    )
                except Exception:
                    _log.warning("Reserve observations unavailable")
            if hasattr(ctx.store, "replay_points"):
                try:
                    from ems.planner.personal_trial import validation
                    self.validation, _ = await validation(ctx.store, now)
                except Exception:
                    _log.warning("No paired forecast history available")

    def remember(self, result):
        """Only compare two recent forecasts for the same trip, never an old command."""
        old, self.latest = self.latest, result
        if not old or not result or not result["departure"]:
            return
        if any(old[key] != result[key] for key in ("departure", "target")):
            return
        elapsed = datetime.fromisoformat(result["as_of"]) - datetime.fromisoformat(old["as_of"])
        if not timedelta(0) <= elapsed <= timedelta(minutes=10):
            return
        before, after = old["plans"][0], result["plans"][0]
        if before["finish"] and after["finish"]:
            diff = datetime.fromisoformat(after["finish"]) - datetime.fromisoformat(
                before["finish"]
            )
            if abs(diff) >= STEP:
                after["previous_finish"] = before["finish"]
                after["changed_at"] = result["as_of"]
                if not old.get("provisional") and not result.get("provisional"):
                    if result.get("notice") == "limited" and old.get("notice") != "limited":
                        after["shift"] = "limit"
                    elif old.get("notice") == "limited" and result.get("notice") is None:
                        after["shift"] = "restored"
                    elif before.get("solar_kwh") is not None and after.get("solar_kwh") is not None:
                        delta = round(after["solar_kwh"] - before["solar_kwh"], 1)
                        if abs(delta) >= 0.5:
                            after["shift"] = "solar"
                            after["solar_change"] = delta
            elif before.get("changed_at") and datetime.fromisoformat(
                result["as_of"]
            ) - datetime.fromisoformat(before["changed_at"]) < timedelta(minutes=30):
                after["previous_finish"] = before["previous_finish"]
                after["changed_at"] = before["changed_at"]
                if result.get("provisional") or old.get("notice") != result.get("notice"):
                    return
                for key in ("shift", "solar_change"):
                    if key in before:
                        after[key] = before[key]

    async def refresh(self, ctx, now, projection, *, evidence=None):
        from ems.web.routes.car import gather_car_plan

        try:
            if not projection:
                self.latest = None
                return None
            inputs = {"projection": projection}
            settings = dict(ctx.settings_cache)
            car = await gather_car_plan(ctx, now, trial_inputs=inputs)
            inputs.pop("projection")
            charger = inputs.pop("charger", None)
            p10 = inputs.pop("p10", {})
            if inputs:
                inputs["quarters"] = [
                    q | {"p10_w": p10.get(q["start"])} for q in inputs["quarters"]
                ]
            # Share a background calculation only for the same home plan, trip and
            # charger state. A new cap, stale reading or an edit bypasses it.
            snapshot = (
                self._history_key,
                settings.get("ev.tibber_smart_charging"),
                projection,
                car.get("trip_revision"),
                car.get("soc"),
                car.get("enabled"),
                car.get("paused_for_away"),
                car.get("skip_today"),
                charger,
                {k: v for k, v in inputs.items() if k != "now"},
            )
            async with self._lock:
                if settings != ctx.settings_cache:
                    self.latest = None
                    return None
                if (
                    evidence is None
                    and self.latest
                    and self._snapshot == snapshot
                    and timedelta(0)
                    <= now - datetime.fromisoformat(self.latest["as_of"])
                    < timedelta(seconds=30)
                ):
                    return self.latest
                # Timing out a day request cannot stop its worker thread. Keep one
                # in-flight calculation and skip further work until it has exited.
                if self._running is not None and not self._running.done():
                    return None
                self._running = asyncio.create_task(
                    asyncio.to_thread(
                        forecast, now, ctx.site_tz, projection, car, inputs, charger, self._history
                    )
                )
                try:
                    result = await asyncio.shield(self._running)
                except asyncio.CancelledError:
                    self._running.add_done_callback(
                        lambda t: None if t.cancelled() else t.exception()
                    )
                    raise
                if settings != ctx.settings_cache:
                    result = None
                if result and result["departure"]:
                    result["tibber"] = bool(settings.get("ev.tibber_smart_charging"))
                self.remember(result)
                self._snapshot = snapshot
                if evidence is not None and result and inputs and car.get("journey"):
                    assigned = reserved(inputs, projection)
                    evidence.update(
                        inputs=inputs,
                        reserved=assigned,
                        calibration=self.calibration,
                        personal=car["journey"].get("personal", False),
                        revision=car.get("trip_revision"),
                        existing=car["journey"]["recommended"],
                        source=(car.get("soc") or {}).get("source"),
                    )
                return result
        except Exception:
            self.latest = None
            _log.warning("Household trial unavailable", exc_info=True)
            return None
