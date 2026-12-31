"""Experimental household replay. Values are observations and forecasts, never commands."""

from collections import defaultdict
from datetime import UTC, datetime, time, timedelta
from math import isfinite, sqrt
from statistics import median

from ems.domain import BatteryIntent
from ems.feed_in import FeedIn
from ems.planner.car_journey import QUARTER, journey
from ems.planner.strategy import select_strategy_with_reason
from ems.settings import GRID_FUSE_PRESET_W


def _limit(settings):
    fuse = settings.get("control.grid_fuse")
    return (
        settings.get("control.grid_limit_w") if fuse == "custom" else GRID_FUSE_PRESET_W.get(fuse)
    )


def observation(now, reading, settings):
    """P1 already contains the EV. Bound additional battery draw on the busiest line.

    Current magnitudes have no reliable direction. Use the worst line and assume the
    entire increase could land on it. This is diagnostic only, never fuse protection.
    """
    if not reading:
        return {"status": "missing"}
    sample, stamp, fresh = reading
    age = (now - stamp).total_seconds()
    if (
        not 0 <= age < min(300, settings.get("control.sample_max_age_seconds", 300))
        or not {"grid", "battery"} <= fresh
    ):
        return {"status": "stale"}
    if not all(map(isfinite, (sample.grid_power_w, sample.battery_power_w))):
        return {"status": "missing"}
    data = dict(
        at=stamp.isoformat(),
        grid_w=round(sample.grid_power_w),
        battery_w=round(sample.battery_power_w),
    )
    if "ev" in fresh and isfinite(sample.ev_power_w):
        data["car_w"] = round(sample.ev_power_w)
    limit = _limit(settings)
    if not limit:
        return data | {"status": "unknown_limit"}
    extra = limit - sample.grid_power_w
    fuse = settings["control.grid_fuse"]
    lines = sample.phase_current_a
    complete = fuse in GRID_FUSE_PRESET_W and len(lines) == int(fuse[0])
    if complete:
        data["phase_a"] = list(lines)
        extra = min(extra, 230 * (int(fuse.split("x")[1]) - max(lines)))
    room = max(0, extra - sample.battery_power_w)
    return data | dict(
        status="over" if extra < 0 else "measured" if complete else "total_only",
        charge_room_w=int(min(settings["battery.max_charge_w"], room)),
    )


def _sell(price, cfg, at, market=None):
    return FeedIn.from_settings(cfg).quote(price, at, market)[0]


def _starts(plan):
    end = None
    count = 0
    for window in plan["windows"]:
        count += end != window["start"]
        end = window["end"]
    return count


def car_trial(inputs, cfg, zone, model=None):
    # Reprice only the trial. A later unknown tariff uses the median for that local
    # hour + a 2 ct uncertainty margin. Never publish that result as a saving.
    known = defaultdict(list)
    for q in inputs["quarters"]:
        if q["buy"] is not None:
            known[q["start"].astimezone(zone).hour].append(q["buy"])
    quarters = []
    estimated = set()
    for q in inputs["quarters"]:
        t = q["start"]
        if q["buy"] is None and (rates := known.get(t.astimezone(zone).hour)):
            buy = median(rates) + 0.02
            q = q | {"buy": buy, "sell": _sell(buy, cfg, t)}
            estimated.add(t)
        if not q.get("pv_known", True):
            q = q | {"solar_w": 0}
        quarters.append(q)
    # Unknown wiring is provisional. Don't simulate trickle charging below 6 A.
    args = inputs | dict(
        quarters=quarters,
        phases=inputs["phases"] or 1,
        fixed_power=not inputs["phases"],
        include_export=True,
    )
    if model:
        args = model.adjust(args)
    base = journey(**args)
    calm = journey(**args, group_nearby=True)
    candidate = base
    if (
        _starts(calm) < _starts(base)
        and calm["end_pct"] >= base["end_pct"]
        and calm["cost_eur"] is not None
        and base["cost_eur"] is not None
        and calm["cost_eur"] <= base["cost_eur"] + 0.02
    ):
        candidate = calm
    provisional = (
        not inputs["phases"]
        or not inputs["grid_limit_w"]
        or any(
            q["start"] in estimated
            or q["buy"] is None
            or not q.get("pv_known", True)
            or (not q.get("battery_known", True) and not q.get("blocked"))
            for q in quarters
        )
    )
    return base, candidate, provisional


def _draw(plan, start, end):
    """Mean for energy accounting, maximum for the concurrent power check."""
    wh = peak = 0.0
    for w in plan.get("windows", ()):
        a = max(start, datetime.fromisoformat(w["start"]))
        b = min(end, datetime.fromisoformat(w["end"]))
        if b > a:
            wh += w["power_w"] * (b - a).total_seconds() / 3600
            peak = max(peak, w["power_w"])
    return wh * 3600 / (end - start).total_seconds(), peak


def _home(rows, fp, cfg, zone, plan, candidate, strategy, measured):
    capacity = cfg["battery.usable_kwh"]
    floor = capacity * fp["floor_pct"] / 100
    eta = sqrt(cfg["planner.round_trip_efficiency"])
    charge = cfg["battery.max_charge_w"]
    discharge = cfg["battery.max_discharge_w"]
    grid = _limit(cfg)
    # Settings defines zero as automatic. The per-peak break-even check still applies.
    price_cap = cfg["planner.max_buy_eur_per_kwh"] or float("inf")
    if strategy == "summer":
        price_cap = min(price_cap, cfg["strategy.summer_max_topup_price"])
        if not cfg["strategy.summer_grid_topup"]:
            price_cap = float("-inf")
    wear = cfg["planner.degradation_eur_per_kwh"]
    margin = cfg["planner.risk_margin_eur_per_kwh"]
    budget = defaultdict(float)
    budget[fp["now"].astimezone(zone).date()] = (
        fp["bought_today"]
        if fp["bought_today"] is not None
        else cfg["planner.max_daily_grid_charge_kwh"]
    )
    throughput = defaultdict(float)
    today = fp["now"].astimezone(zone).date()
    max_flow = 2 * capacity * cfg["planner.max_cycles_per_day"]
    throughput[today] = sum(fp["throughput"]) if fp.get("throughput") is not None else max_flow
    level = capacity * fp["current_soc"] / 100
    minimum = level
    morning = None
    trace: list[dict] = []
    offers: list[list] = []
    exported = cost = deficit = 0.0
    terms = FeedIn.from_settings(cfg)
    estimated_export = False
    overload = 0
    for p, start, end, price, peak in rows:
        t = p.start.astimezone(UTC)
        hours = (end - start).total_seconds() / 3600
        ev, ev_max = _draw(plan, start, end)
        # load_profile uses non_ev_load_w. Only the simulated EV is added here.
        house = p.load_w - p.solar_w
        net = house + ev
        room = max(0, grid - house - ev_max) if grid else 0
        if not trace:
            # Only constrain the current quarter using the simultaneous meter reading.
            # An already charging EV is included, reserve only its additional demand.
            increase = max(0, ev_max - measured.get("car_w", 0))
            room = min(room, max(0, measured.get("charge_room_w", 0) - increase))
        day = start.astimezone(zone).date()
        if candidate and ("locked_until" not in fp or start >= fp["locked_until"]):
            # PV left after house and car. Never discharge into the simulated car.
            power = min(charge, max(0, -house - ev_max))
            if not trace:
                power = min(power, room)
            if peak and house > 0 and not ev_max:
                need = min(house, discharge) * hours / 1000
                missing = need - max(0, level - floor) * eta
                # Buy only in past eligible quarters of this simulation, before this
                # peak. Never borrow tomorrow's PV or use storage twice.
                for offer in sorted(offers, key=lambda x: (x[0], -x[1])):
                    rate, idx, available, date = offer
                    if missing <= 1e-8 or rate / (eta * eta) + wear + margin >= price:
                        break
                    if available <= 1e-8:
                        continue
                    free = capacity - max(row["level"] for row in trace[idx:])
                    # Leave room for the planned discharge on its own local day.
                    cycle_room = max_flow - throughput[date]
                    if day == date:
                        cycle_room -= need / eta
                    take = min(
                        missing / (eta * eta),
                        free / eta,
                        cycle_room / eta,
                        available,
                        cfg["planner.max_daily_grid_charge_kwh"] - budget[date],
                    )
                    if take <= 1e-8:
                        continue
                    offer[2] -= take
                    budget[date] += take
                    throughput[date] += take * eta
                    cost += rate * take
                    trace[idx]["buy"] += take
                    for row in trace[idx:]:
                        row["level"] += take * eta
                    level += take * eta
                    missing -= take * eta * eta
                power = -min(discharge, house)
            elif not peak and price <= price_cap and net >= 0 and room > 0:
                offers.append([price, len(trace), min(room, charge) * hours / 1000, day])
        else:
            # IDLE is modelled as no flow. Do not silently credit solar in standby.
            power = 0 if p.intent == BatteryIntent.HOLD_RESERVE else -p.battery_w
        buy = min(max(power, 0) * hours / 1000, max(0, capacity - level) / eta)
        use = min(max(-power, 0) * hours / 1000, max(0, level - floor) * eta)
        level += buy * eta - use / eta
        if candidate and start < fp.get("locked_until", start) and buy:
            # Scheduled grid energy before 07:00 consumes the local day's budget too.
            budget[day] += max(0, buy + min(0, net) * hours / 1000)
        if "locked_until" in fp and start < fp["locked_until"] <= end:
            morning = 100 * level / capacity
        throughput[day] += buy * eta + use / eta
        kwh = net * hours / 1000 + buy - use
        credit, basis = terms.quote(price, t, fp.get("market_by", {}).get(t))
        estimated_export |= kwh < 0 and basis == "estimate"
        cost += max(0, kwh) * price + min(0, kwh) * credit + use * wear
        exported += max(0, -kwh)
        if peak:
            deficit += max(0, house * hours / 1000 - use)
        if grid and (
            house + ev_max + max(0, power) > grid
            or (not trace and "charge_room_w" in measured and power > room)
        ):
            overload += 1
        trace.append(
            dict(at=t.isoformat(), level=level, buy=max(0, buy + min(0, net) * hours / 1000))
        )
    minimum = min([minimum] + [r["level"] for r in trace])
    return dict(
        morning_pct=round(morning, 1) if morning is not None else None,
        min_pct=round(100 * minimum / capacity, 1),
        end_pct=round(100 * level / capacity, 1),
        export_kwh=round(exported, 3),
        peak_grid_kwh=round(deficit, 3),
        over_slots=overload if grid else None,
        cost=cost,
        export_estimated=estimated_export,
        cycle_exceeded=any(value > max_flow + 1e-6 for value in throughput.values()),
        purchases=[[r["at"], round(r["buy"], 3)] for r in trace if r["buy"] > 0.001],
    )


def compare(now, zone, fp, cfg, reading, inputs=None, model=None):
    """Use one frozen horizon for both variants. No look-ahead outside supplied quarters."""
    now = now.astimezone(UTC)
    measured = observation(fp.get("observed_at", now), reading, cfg)
    report = dict(as_of=now.isoformat(), meter=measured, status="incomplete")
    if fp.get("protected"):
        return report | {"status": "protected"}
    next_night = None
    if cfg.get("strategy.nightly_full"):
        night = fp.get("nightly") or {}
        report["night"] = night.get("state", "pending")
        if night.get("state") not in ("planned", "limited"):
            return report
        # Both scenarios inherit the entire budgeted path to 07:00. Do not
        # move an earlier purchase or spend energy reserved for that morning.
        try:
            due = datetime.fromisoformat(night["deadline"])
            if due.tzinfo is None or due <= now:
                return report | {"night": "pending"}
            due = due.astimezone(UTC)
        except (KeyError, TypeError, ValueError, OverflowError):
            return report | {"night": "pending"}
        fp = fp | {"locked_until": due}
        report["night_due"] = due.isoformat()
        # The projection only reserves the first night. Never extrapolate a
        # seasonal plan through the following night's unpriced charge window.
        next_night = datetime.combine(due.astimezone(zone).date(), time(23), zone).astimezone(UTC)
    rows = []
    cursor = now
    surplus = coverage = 0.0
    prices = []
    for p in fp["projected"][: 7 * 96 + 5]:
        t = p.start.astimezone(UTC)
        if t + QUARTER <= now:
            continue
        if next_night and t >= next_night:
            break
        if max(t, now) != cursor or t not in fp["price_by"]:
            break
        price = fp["price_by"][t]
        end = t + QUARTER
        rows.append((p, cursor, end, price, fp["tier_by"].get(t) == "expensive"))
        span = (min(end, now + timedelta(days=1)) - cursor).total_seconds() / 3600
        if span > 0 and t in fp["solar_slots"]:
            surplus += span * max(0, p.solar_w - p.load_w) / 1000
            coverage += span
            prices.append(price)
        cursor = end
    if not rows:
        return report
    strategy = fp["strategy"]
    if coverage >= 24:
        strategy, _ = select_strategy_with_reason(
            now,
            cfg["strategy.mode"],
            zone,
            surplus_kwh=surplus,
            price_spread_eur=max(prices) - min(prices),
        )
    provisional = (
        report.get("night") == "limited"
        or ("locked_until" in fp and cursor < fp["locked_until"])
        or fp.get("unverified", False)
        or measured["status"] != "measured"
        or fp.get("throughput") is None
        or fp["bought_today"] is None
        or any(p.start not in fp["solar_slots"] for p, *_ in rows)
    )
    base, candidate = {}, {}
    if inputs:
        base, candidate, estimated = car_trial(inputs, cfg, zone, model)
        provisional |= estimated or cursor < inputs["deadline"]
        report["car"] = dict(
            starts=[_starts(base), _starts(candidate)],
            end_pct=[base["end_pct"], candidate["end_pct"]],
            target_pct=inputs["target_pct"],
            departure=inputs["deadline"].isoformat(),
        )
    if model:
        from dataclasses import replace
        # Apply the same demand, PV and efficiency to both simulations. Limit
        # optimistic shifts. The existing operational projection is immutable.
        adjusted = []
        for p, start, end, price, peak in rows:
            load, solar, _, _ = model.estimate(p.start, p.load_w, p.solar_w)
            slot = replace(p, load_w=max(load, p.load_w), solar_w=solar)
            adjusted.append((slot, start, end, price, peak))
        rows = adjusted
        if model.rte and "locked_until" not in fp:
            cfg = cfg | {"planner.round_trip_efficiency": min(
                model.rte, cfg["planner.round_trip_efficiency"])}
    before, after = [
        _home(rows, fp, cfg, zone, ev, variant, strategy, measured)
        for variant, ev in enumerate((base, candidate))
    ]
    if "locked_until" in fp:
        target = fp["nightly"].get("target_pct", 100)
        provisional |= any(item["morning_pct"] is None or item["morning_pct"] < target
                           for item in (before, after))
    provisional |= before["export_estimated"] or after["export_estimated"]
    costs = [before.pop("cost"), after.pop("cost")]
    if (
        not provisional
        and measured["status"] == "measured"
        and not before["cycle_exceeded"]
        and not after["cycle_exceeded"]
        and not before["over_slots"]
        and not after["over_slots"]
        and abs(before["end_pct"] - after["end_pct"]) < 0.05
        and (
            not inputs
            or (
                base["status"] == candidate["status"] == "planned"
                and base["end_pct"] == candidate["end_pct"]
            )
        )
    ):
        report["model_cost_eur"] = [round(cost, 3) for cost in costs]
    return report | dict(
        status="provisional" if provisional else "simulated",
        strategy=strategy,
        until=cursor.isoformat(),
        baseline=before,
        trial=after,
    )
