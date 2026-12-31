"""One prospective alternative to the frozen plan. No telemetry I/O and no control path."""

from datetime import timedelta
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from ems.household_review import STEP, floor, stamp
from ems.planner.car_journey import journey

Window = tuple[AwareDatetime, AwareDatetime, float]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Revision(Record):
    at: AwareDatetime
    effective: AwareDatetime
    reason: Literal["limit", "forecast", "reserve"]
    finish: AwareDatetime
    remaining_kwh: float = Field(gt=0)


class Rolling(Record):
    windows: list[Window] = Field(min_length=1, max_length=700)
    changes: list[Revision] = Field(default_factory=list, max_length=680)
    checked: AwareDatetime
    phases: Literal[1, 3]
    failed: Literal["gap", "limit", "changed", "energy", "battery"] | None = None


class Outcome(Record):
    changes: list[Revision] = Field(max_length=680)
    pauses: int = Field(ge=0)
    phases: Literal[1, 3]
    reason: Literal["gap", "limit", "changed", "energy", "battery", "price", "goal"] | None
    cost_eur: float | None = None
    solar_kwh: float | None = None
    home_pct: float | None = Field(default=None, ge=0, le=100)
    windows: list[Window] | None = Field(default=None, max_length=700)


def energy(windows):
    return sum((b - a).total_seconds() * w for a, b, w in windows) / 3600000


def validate(track, start, end, last, original):
    previous = start
    for a, b, w in track.windows:
        if not previous <= a < b <= end or w <= 0:
            raise ValueError("Invalid shadow interval")
        previous = b
    if not start <= track.checked <= last or abs(energy(track.windows) - energy(original)) > 0.001:
        raise ValueError("Invalid rolling volume or observation time")
    previous = start
    for change in track.changes:
        if (
            not previous <= change.at <= track.checked
            or not change.at < change.effective < change.finish <= end
        ):
            raise ValueError("Invalid revision order")
        previous = change.effective


def revise(run, now, inputs):
    """Lock through the current quarter. Never borrow actual EV progress for a simulation."""
    track = run["rolling"]
    end = stamp(run["departure"])
    if track["failed"] or end <= now:
        return track
    if track["windows"][-1][1] <= track["checked"]:
        return track
    if now - track["checked"] > timedelta(minutes=11):
        return track | {"failed": "gap"}
    boundary = floor(now) + STEP
    if (
        inputs["deadline"] != end
        or inputs["target_pct"] != run["target"]
        or inputs["phases"] != track["phases"]
    ):
        return track | {"failed": "changed"}
    previous = track["windows"]
    # Do not silently assume that a locked window can still charge.
    cap = inputs.get("grid_limit_w")
    if not cap:
        return track | {"failed": "limit"}
    for a, b, w in previous:
        if a >= boundary or b <= now:
            continue
        slot = next((q for q in inputs["quarters"] if q["start"] == floor(now)), None)
        if not slot:
            return track | {"failed": "gap"}
        if slot.get("blocked"):
            return track | {"failed": "battery"}
        free = cap + slot["solar_w"] - slot["house_w"] - slot["battery_w"]
        if w > min(free, inputs["max_w"]):
            return track | {"failed": "limit"}
    if boundary >= end or floor(track["checked"]) == floor(now):
        return track | {"checked": now}
    prefix = [(a, min(b, boundary), w) for a, b, w in previous if a < boundary]
    remaining = energy(run["windows"]) - energy(prefix)
    updated = track | {"checked": now}
    if remaining <= 0.001:
        return updated
    # Fresh prices and reservations only. A wait of at most the current quarter
    # absorbs transients. An observed cap is never relaxed by this calculation.
    future = [q for q in inputs["quarters"] if boundary <= q["start"] < end]
    if (
        not future
        or any(q["start"] != boundary + i * STEP for i, q in enumerate(future))
        or future[-1]["start"] + STEP < end
        or any(q.get("buy") is None or q.get("sell") is None for q in future)
    ):
        return updated | {"failed": "gap"}
    assumptions = run["assumptions"]
    efficiency = assumptions["efficiency"]
    soc = run["target"] - remaining * 100 * efficiency / inputs["capacity_kwh"]
    if soc < -0.01:
        return updated | {"failed": "energy"}
    config = inputs | dict(
        now=boundary, soc_pct=max(0, soc), efficiency=efficiency, quarters=future
    )
    plan = journey(**config, include_export=True)
    if plan["status"] != "planned":
        return updated | {"failed": "limit" if plan["status"] == "shortfall" else "gap"}
    proposed = [(stamp(x["start"]), stamp(x["end"]), x["power_w"]) for x in plan["windows"]]
    # Compare like-for-like runs. Splitting at a decision boundary is not a restart.
    before = [(max(a, boundary), b, w) for a, b, w in previous if b > boundary]
    if before == proposed:
        return updated
    if prefix and proposed and prefix[-1][1] == proposed[0][0] and prefix[-1][2] == proposed[0][2]:
        a, _, w = prefix.pop()
        proposed[0] = (a, proposed[0][1], w)
    windows = prefix + proposed
    if len(windows) > 700 or abs(energy(windows) - energy(run["windows"])) > 0.001:
        return updated | {"failed": "energy"}
    reason = "forecast"
    if any(w > inputs["max_w"] for _, _, w in before):
        reason = "limit"
    elif any(
        q.get("blocked") and any(a < q["start"] + STEP and b > q["start"] for a, b, _ in before)
        for q in future
    ):
        reason = "reserve"
    revision = dict(
        at=now, effective=boundary, reason=reason, finish=windows[-1][1], remaining_kwh=remaining
    )
    return updated | dict(windows=windows, changes=[*track["changes"], revision])
