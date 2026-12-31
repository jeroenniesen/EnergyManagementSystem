"""Phase 28. Replay two frozen schedules against one quarter-hour trace, never a device."""

from dataclasses import replace
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from ems.house_layout import Layout, assess
from ems.planner.joint import (
    STEP,
    UNIT,
    WEEK_QUARTERS,
    ZERO,
    Connection,
    Demand,
    Interval,
    Phases,
    _choices,
    _cooldown,
    _missing,
    _phases,
    _solve,
    _utc,
    coordinate,
)
from ems.sources.charger import State


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Quarter(Input):
    forecast: Interval
    observed: Interval
    # The independent plans, captured before this interval. Positive AC mean W.
    advice_car_w: int = Field(ge=0)
    advice_home_w: int = Field(ge=0)
    # Optional signed measurements for the active home layout. Never add these to house.
    meters: dict[str, int] | None = None
    voltage: Phases | None = None
    # Signed net flow BEFORE the two flexible loads, indexed by submeter node ID.
    branch_base_w: dict[str, Phases] = Field(default_factory=dict)


class Session(Input):
    now: datetime
    battery: Demand
    car: Demand | None
    connection: Connection | None
    quarters: tuple[Quarter, ...] = Field(min_length=1, max_length=WEEK_QUARTERS)
    # Optional second verified profile for the same car and installation, before start.
    # This never follows from the cable state or the number of phases alone.
    verified_single_phase: tuple[Phases, ...] = ()
    # Separate evidence is required for changing between two verified profiles.
    verified_switch_pause: int | None = Field(default=None, ge=1, le=96)
    economic: bool = False
    layout: Layout | None = None
    reserve_wh: int = Field(default=0, ge=0)
    discharge_efficiency: int = Field(default=1000, ge=1, le=1000)


def _balance(layout: Layout, q: Interval, meters: dict[str, int] | None) -> list[str]:
    if not meters:
        return ["missing_meters"]
    check = assess(layout, meters, {})
    if check["issues"]:
        return [i["code"] + ":" + i["node"] for i in check["issues"]]
    charging = sum(meters[node.source] for node in layout.nodes if node.kind == "charger")
    # Compare reconstructed *non-EV* demand to the trace, before simulating either plan.
    if abs(check["total"] - charging - sum(q.house)) > 50:
        return ["house_mismatch"]
    if abs(meters.get("solar", 0) - sum(q.solar)) > 50:
        return ["solar_mismatch"]
    return []


def _branches(layout: Layout):
    """Ancestors of each flexible load. Group headroom cannot stand in for site limits."""
    index = {n.id: n for n in layout.nodes}
    paths = {}
    for kind in ("charger", "battery"):
        nodes = [n for n in layout.nodes if n.kind == kind]
        if len(nodes) > 1:
            raise ValueError("This session requires a single flexible pair")
        path = set()
        if nodes:
            parent = nodes[0].parent
            while parent:
                path.add(parent)
                parent = index[parent].parent
        paths[kind] = path
    return paths


def _limits(s, row, paths, step):
    """Check declared limits as additional offline constraints, never as permissions."""
    if not s.layout:
        return None
    car = next((p for p in s.car.levels if sum(p) == step.car_w), ZERO)
    home = (
        tuple(-w for w in row.observed.discharge)
        if step.battery_w < 0
        else next((p for p in s.battery.levels if sum(p) == step.battery_w), ZERO)
    )
    for node in s.layout.nodes:
        for phase, limit in node.limits.items():
            i = int(phase[1]) - 1
            if node.kind == "grid":
                watts = step.grid[i]
            else:
                watts = row.branch_base_w[node.id][i]
                if node.id in paths["charger"]:
                    watts += car[i]
                if node.id in paths["battery"]:
                    watts += home[i]
            if abs(watts) > limit:
                return f"branch_limit:{node.id}:{phase}"
    return None


def _branch_issues(layout, row, paths):
    for node in layout.nodes:
        if node.kind != "meter" or not node.limits:
            continue
        if node.id not in row.branch_base_w:
            yield "missing_phase_data:" + node.id
            continue
        recorded = row.meters[node.source]
        for child in layout.nodes:
            if child.kind in paths and node.id in paths[child.kind]:
                sign = 1 if child.kind == "charger" else -1
                recorded -= sign * row.meters[child.source]
        if abs(sum(row.branch_base_w[node.id]) - recorded) > 50:
            yield "branch_mismatch:" + node.id


def _profile_issues(session):
    for kind, demand in (("charger", session.car), ("battery", session.battery)):
        node = next((n for n in session.layout.nodes if n.kind == kind), None)
        if node is None:
            yield "missing_device:" + kind
            continue
        if node.phase in ("L1", "L2", "L3"):
            index = int(node.phase[1]) - 1
            if any(sum(level) != level[index] for level in demand.levels) or (
                kind == "battery"
                and any(
                    sum(row.observed.discharge) != row.observed.discharge[index]
                    for row in session.quarters
                )
            ):
                yield "phase_mismatch:" + node.id
        if node.balancing and not session.connection.has_balancer:
            yield "balancer_mismatch:" + node.id


def _check(session: Session):
    start = _utc(session.quarters[0].forecast.start)
    paths = _branches(session.layout) if session.layout else {}
    errors = []
    issues = (
        [{"at": start.isoformat(), "reason": x} for x in _profile_issues(session)]
        if session.layout
        else []
    )
    for i, row in enumerate(session.quarters):
        expected = start + i * STEP
        f, q = row.forecast, row.observed
        if _utc(f.start) != expected or _utc(q.start) != expected:
            raise ValueError("Both series must have the same continuous UTC quarters")
        if row.advice_home_w and any(q.discharge):
            raise ValueError("Charging and fixed discharge overlap")
        if f.discharge != q.discharge:
            raise ValueError("Fixed home supply must be identical for both schedules")
        if row.voltage is not None and min(row.voltage) <= 0:
            raise ValueError("Expected positive phase voltages")
        for p in (q.house, q.solar, q.phase_limits, q.discharge):
            _phases(p)
        if session.layout is not None:
            problems = _balance(session.layout, q, row.meters)
            if not problems:
                problems.extend(_branch_issues(session.layout, row, paths))
            for reason in problems:
                issues.append({"at": expected.isoformat(), "reason": reason})
        elif row.meters is not None or row.branch_base_w:
            raise ValueError("Meter readings require the matching house layout")
        errors.append(
            {
                "at": expected.isoformat(),
                "house_error_w": sum(q.house) - sum(f.house),
                "solar_error_w": sum(q.solar) - sum(f.solar),
            }
        )
    return errors, issues


def _score(s: Session, requests: list[tuple[int, int]]) -> dict:
    """Only credit verified steps. On mismatch skip the flexible pair, record the rejection."""
    car, home, link = s.car, s.battery, s.connection
    paths = _branches(s.layout) if s.layout else {}
    c, b = car.stored_wh * UNIT, home.stored_wh * UNIT
    cp = -1 if car.running else car.cooldown
    bp = -1 if home.running else home.cooldown
    peak = [0] * 3
    amps = [0.0] * 3
    known_volts = True
    changes = [0, 0]
    cost = solar = imported = exported = 0
    known_cost = True
    alerts = []
    timeline = []
    for row, (aw, bw) in zip(s.quarters, requests, strict=True):
        q = row.observed
        stamp = _utc(q.start).isoformat()
        choices = list(_choices(q, car, home, link, 0, s.discharge_efficiency))
        selected = next((x for x in choices if (x[0].car_w, x[0].battery_w) == (aw, bw)), None)
        reason = None
        if not selected:
            reason = (
                "unknown_tariff"
                if q.buy is None and (aw or bw > 0) and sum(q.solar) < sum(q.house) + aw + bw
                else "outside_limits"
            )
        elif (aw and cp > 0) or (bw > 0 and bp > 0):
            reason = "minimum_pause"
        elif c + selected[2] > car.capacity_wh * UNIT or b + selected[3] > home.capacity_wh * UNIT:
            reason = "capacity"
        else:
            reason = _limits(s, row, paths, selected[0])
        if reason:
            alerts.append({"at": stamp, "reason": reason, "car_w": aw, "battery_w": bw})
            selected = next((x for x in choices if not x[0].car_w and x[0].battery_w <= 0), None)
        if (
            selected is None
            or _limits(s, row, paths, selected[0])
            or (b + selected[3] < s.reserve_wh * UNIT and selected[3] < 0)
        ):
            # Even an idle pair is unsafe. Never report a partial total as a full session.
            return {
                "status": "unavailable",
                "alerts": [*alerts, {"at": stamp, "reason": "base_or_reserve"}],
            }
        step, _, dc, db = selected
        c += dc
        b += db
        ca, ba = step.car_w > 0, step.battery_w > 0
        changes[0] += (cp == -1) != ca
        changes[1] += (bp == -1) != ba
        cp, bp = _cooldown(cp, ca, car.pause_quarters), _cooldown(bp, ba, home.pause_quarters)
        net = sum(step.grid)
        imported += max(0, net)
        exported += max(0, -net)
        if q.buy is None and net > 0:
            known_cost = False
        cost += max(0, net) * (q.buy or 0) + min(0, net) * q.sell
        solar += min(sum(q.solar), sum(q.house) + step.car_w + max(0, step.battery_w))
        for j, w in enumerate(step.grid):
            peak[j] = max(peak[j], abs(w))
            if row.voltage:
                amps[j] = max(amps[j], abs(w) / row.voltage[j])
            else:
                known_volts = False
        timeline.append(
            {"at": stamp, "car_w": step.car_w, "battery_w": step.battery_w, "grid_w": step.grid}
        )
    gaps = (
        _missing(car.target_wh * UNIT, c),
        _missing(max(home.target_wh, s.reserve_wh) * UNIT, b),
    )
    return {
        "status": "blocked" if alerts else "shortfall" if any(gaps) else "met",
        "car_missing_wh": gaps[0],
        "home_missing_wh": gaps[1],
        "departure_wh": c / UNIT,
        "home_wh": b / UNIT,
        "net_eur": cost / 4e9 if known_cost else None,
        "import_wh": imported / 4,
        "export_wh": exported / 4,
        "solar_used_wh": solar / 4,
        "phase_peak_w": peak,
        "phase_estimated_a": [round(a, 2) for a in amps] if known_volts else None,
        "car_switches": changes[0],
        "home_switches": changes[1],
        "alerts": alerts,
        "timeline": timeline,
    }


def _auto_plan(s: Session, forecast):
    def plan(profile):
        return coordinate(
            s.now,
            forecast,
            car=profile.car,
            battery=s.battery,
            connection=profile.connection,
            reserve_wh=s.reserve_wh,
            discharge_efficiency=s.discharge_efficiency,
            prefer_surplus=not s.economic,
            week_ahead=True,
        )

    def rank(result):
        steps = result.plan.steps
        imported = sum(max(0, sum(x.grid)) for x in steps)
        if s.economic:
            return result.plan.cost_eur, imported
        return imported, result.plan.cost_eur

    default = plan(s)
    link = s.connection
    if (
        not s.verified_single_phase
        or default.status not in ("feasible", "conditional", "conflict")
        or link.state != State.CONNECTED
        or s.car.running
        or link.active_phases != 3
        or not link.per_phase_w
        or link.per_phase_w < 0
    ):
        return s, default
    levels = s.verified_single_phase
    if len({sum(p) for p in levels}) != len(levels) or any(
        sum(w > 0 for w in p) != 1 for p in levels
    ):
        raise ValueError("Invalid one-phase alternative")
    # Keep all rate, site and authorization constraints. Never move a running charge.
    alt = s.model_copy(
        update={
            "car": replace(s.car, levels=levels, min_w=min(map(sum, levels))),
            "connection": replace(
                link,
                active_phases=1,
                max_w=min(link.max_w, link.per_phase_w),
                recovery_phase_w=None,
            ),
        }
    )
    if alt.layout and any(_profile_issues(alt)):
        return s, default
    single = plan(alt)
    if single.status == "feasible" and (
        default.status != "feasible" or rank(single) < rank(default)
    ):
        best = alt, single
    else:
        best = s, default
    if (
        not s.verified_switch_pause
        or not s.economic
        or single.status not in ("feasible", "conflict")
        or len(s.car.levels) + len(levels) > 16
        or any(sum(w > 0 for w in p) != 3 for p in s.car.levels)
        or set(map(sum, levels)) & set(map(sum, s.car.levels))
    ):
        return best
    # Both profiles were separately validated above. No hypothetical recovery,
    # no change while charging and no power outside the measured per-phase cap.
    car = replace(
        s.car, levels=s.car.levels + levels,
        min_w=min(s.car.min_w, alt.car.min_w),
        pause_quarters=max(s.car.pause_quarters, s.verified_switch_pause),
    )
    mixed_link = replace(link, active_phases=None, recovery_phase_w=None)
    mixed = _solve(
        forecast, car, s.battery, mixed_link, mixed_link,
        s.reserve_wh, 0, s.discharge_efficiency, False, switch_profile=True,
    )
    if mixed.status == "feasible" and (
        best[1].status != "feasible" or rank(mixed) < rank(best[1])
    ):
        return s.model_copy(update={"car": car, "connection": mixed_link}), mixed
    return best


def _intent(result, forecast):
    """Energy allocation, never a claim about a device's selected firmware mode."""
    for q, step in zip(forecast, result.plan.steps, strict=True):
        surplus = max(0, sum(q.solar) - sum(q.house) - max(0, step.battery_w))
        pv = min(surplus, step.car_w)
        grid = step.car_w - pv
        mode = "wait" if not step.car_w else "solar" if not grid else "mixed" if pv else "grid"
        yield {
            "at": _utc(q.start).isoformat(),
            "strategy": mode,
            "car_solar_wh": pv / 4,
            "car_grid_wh": grid / 4,
        }


def interruptions(profile, steps):
    """Count stops between charges and changes of verified phase profile."""
    phases = {sum(p): sum(w > 0 for w in p) for p in profile.car.levels}
    previous = None
    idle = False
    pauses = changes = 0
    for step in steps:
        if not step.car_w:
            idle = previous is not None
            continue
        current = phases[step.car_w]
        pauses += int(idle)
        changes += int(previous is not None and current != previous)
        previous, idle = current, False
    return {"pauses": pauses, "phase_changes": changes}


def compare(s: Session) -> dict:
    """Plan with forecast only. Use observations exclusively for evaluation."""
    if s.car is None or s.connection is None:
        return {"status": "independent"}
    for d in (s.car, s.battery):
        if len({sum(p) for p in d.levels}) != len(d.levels):
            raise ValueError("Each power must identify a unique phase profile")
    errors, warnings = _check(s)
    summary = {
        "forecast_errors": errors,
        "meter_issues": warnings,
        "balance": "issues" if warnings else "checked" if s.layout else "not_supplied",
    }
    if warnings:
        return {**summary, "status": "invalid_balance"}
    forecast = [r.forecast for r in s.quarters]
    profile, result = _auto_plan(s, forecast)
    if result.status == "independent":
        return {"status": "independent"}
    last = _utc(forecast[-1].start) + STEP
    deadlines = [_utc(d.deadline) for d in (s.car, s.battery)]
    if last < max(deadlines) or min(deadlines) < _utc(forecast[0].start):
        return {**summary, "status": "incomplete"}
    reference = _score(
        s, [(r.advice_car_w, r.advice_home_w - sum(r.observed.discharge)) for r in s.quarters]
    )
    out = {**summary, "status": result.status, "existing": reference, "net_difference_eur": None}
    if result.status == "conflict":
        out["alternatives"] = {
            label: {"car_missing_wh": opt.car_missing_wh, "home_missing_wh": opt.battery_missing_wh}
            for label, opt in (
                ("car_first", result.car_first),
                ("home_first", result.battery_first),
            )
        }
    if result.plan is None:
        return out
    out["planned_phases"] = profile.connection.active_phases
    out["forecast_strategy"] = list(_intent(result, forecast))
    out.update(interruptions(profile, result.plan.steps))
    phases = {sum(p): sum(w > 0 for w in p) for p in profile.car.levels}
    for block, step in zip(out["forecast_strategy"], result.plan.steps, strict=True):
        block["phases"] = phases.get(step.car_w)
    candidate = _score(profile, [(x.car_w, x.battery_w) for x in result.plan.steps])
    out["joint"] = candidate
    out["forecast_status"] = result.status
    if candidate["status"] != "met" and result.status == "feasible":
        out["status"] = candidate["status"]
    if (
        result.status == "feasible"
        and candidate["status"] == reference["status"] == "met"
        and candidate["departure_wh"] == reference["departure_wh"]
        and candidate["home_wh"] == reference["home_wh"]
        and candidate["net_eur"] is not None
        and reference["net_eur"] is not None
    ):
        out["net_difference_eur"] = round(reference["net_eur"] - candidate["net_eur"], 8)
    return out
