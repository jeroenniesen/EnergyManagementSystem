"""Local-only evidence for the read-only car trial. No provider credentials or commands."""

import hashlib
import json
from datetime import UTC, timedelta
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from ems.household_review import floor, stamp
from ems.planner.car_journey import journey
from ems.rolling_trial import Rolling, validate


class Evidence(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Span(Evidence):
    start: AwareDatetime
    end: AwareDatetime
    solar: bool = False


class Scenario(Evidence):
    sun_pct: Literal[0, 50, 100, 125]
    home_kwh: float = 0
    battery_kwh: float = 0
    generation_kwh: float = 0
    solar_kwh: float
    grid_kwh: float
    cost_eur: float | None
    complete: bool
    windows: list[Span] = Field(max_length=700)


class Assumptions(Evidence):
    personal: bool
    assumed_w: float = Field(gt=0)
    efficiency: float = Field(gt=0, le=1)


class Checkpoint(Evidence):
    candidate_skip: Literal["phases"] | None = None
    charge_estimate: float | None = None
    rolling: Rolling | None = None
    candidate: list[tuple[AwareDatetime, AwareDatetime, float]] | None = Field(
        default=None, min_length=1, max_length=700)
    assumptions: Assumptions | None = None
    installation: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    start: AwareDatetime
    departure: AwareDatetime
    last: AwareDatetime
    target: float = Field(ge=0, le=100)
    soc: float = Field(ge=0, le=100)
    meter: int = Field(ge=0)
    latest: int = Field(ge=0)
    identity: str = Field(pattern=r"^[a-f0-9]{64}$")
    limit: float = Field(gt=0)
    rates: list[tuple[AwareDatetime, float, float]] = Field(min_length=1, max_length=680)
    windows: list[tuple[AwareDatetime, AwareDatetime, float]] = Field(min_length=1, max_length=700)
    scenarios: list[Scenario] = Field(max_length=4)
    level_at: AwareDatetime | None = None
    level_pct: float | None = Field(default=None, ge=0, le=100)
    reached: AwareDatetime | None = None

    def resume(self):
        a, b = self.start, self.departure
        if not (a <= self.last < b <= a + timedelta(days=7) and self.latest >= self.meter):
            raise ValueError("Invalid trial boundaries")
        if self.rolling:
            validate(self.rolling, a, b, self.last, self.windows)
        cursor = a
        for start, end, power in self.windows:
            if not cursor <= start < end <= b or power <= 0:
                raise ValueError("Invalid trial windows")
            cursor = end
        if self.candidate:
            from ems.rolling_trial import energy
            cursor = a
            for start, end, power in self.candidate:
                if not cursor <= start < end <= b or not 0 < power <= self.limit:
                    raise ValueError("Invalid candidate")
                cursor = end
            if abs(energy(self.windows) - energy(self.candidate)) > 1e-6:
                raise ValueError("Unequal candidate volume")
        rates = {t.astimezone(UTC): (buy, sell) for t, buy, sell in self.rates}
        if len(rates) != len(self.rates) or any(t != floor(t) for t in rates):
            raise ValueError("Invalid trial prices")
        if self.level_at and (self.level_at > self.last or self.level_pct is None):
            raise ValueError("Invalid observation")
        if self.reached and not a <= self.reached <= self.last:
            raise ValueError("Invalid target time")
        for scenario in self.scenarios:
            if any(not a <= w.start < w.end <= b for w in scenario.windows):
                raise ValueError("Invalid scenario")
        return {
            **self.model_dump(exclude={"scenarios"}),
            "departure": b.astimezone(UTC).isoformat(),
            "scenarios": [s.model_dump(mode="json") for s in self.scenarios],
            "rates": rates,
            "restored": True,
            "epoch": None,
        }


def checkpoint(run):
    data = {k: run[k] for k in Checkpoint.model_fields if k in run}
    data["rates"] = [(at, *pair) for at, pair in run["rates"].items()]
    checked = Checkpoint.model_validate(data)
    checked.resume()
    return checked.model_dump(mode="json")


def fingerprint(settings, monitor, vehicle, revision):
    # The epoch is process-local. Only compare it within one process.
    keys = (
        "ev.car_id",
        "ev.schedule",
        "ev.soc_source",
        "ev.charger_kw",
        "ev.circuit_a",
        "control.hold_battery_when_car_charging",
        "control.car_charging_battery_mode",
        "ev.battery_kwh",
        "ev.charge_efficiency",
        "meters.car_ip",
        "control.grid_fuse",
        "control.grid_limit_w",
        "ev.skip_date",
        "away.start",
        "away.end",
        "away.pause_car_advice",
        "house.charger_load_balancing",
        "prices.export_price_model",
        "prices.energy_tax_eur_per_kwh",
        "prices.fixed_feed_in_eur_per_kwh",
    )
    values = [settings.get(k) for k in keys]
    values.extend(
        [
            revision,
            getattr(monitor, "trial_identity", None),
            getattr(getattr(vehicle, "reader", None), "trial_identity", None),
        ]
    )
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def scenarios(inputs, frozen=None):
    """Replan only at capture time. Keep reserved home power and blocked slots in all variants."""
    if "now" not in inputs:
        return []
    variants = []
    for pct in (100, 0, 50, 125):
        quarters = []
        generation = home = battery = 0.0
        for q in inputs["quarters"]:
            pv = max(0, q["solar_w"] * pct / 100)
            begin = max(inputs["now"].astimezone(UTC), q["start"])
            end = min(inputs["deadline"].astimezone(UTC), q["start"] + timedelta(minutes=15))
            hours = max(0, (end - begin).total_seconds()) / 3600000
            used = min(pv, max(0, q["house_w"]))
            generation += pv * hours
            home += used * hours
            battery += min(pv - used, max(0, q.get("battery_w") or 0)) * hours
            # Match evaluate_reserved: new household deficits could trigger discharge.
            blocked = q.get("blocked", False) or pv < q["house_w"] <= q["solar_w"]
            quarters.append(q | {"solar_w": pv, "blocked": blocked})
        if pct == 100 and frozen is not None:
            # Show the exact events that freeze() uses for the cost replay.
            plan = dict(
                status=frozen["status"],
                cost_eur=frozen["cost"],
                solar_kwh=frozen["solar_kwh"],
                grid_kwh=frozen["grid_kwh"],
                windows=[
                    dict(
                        start=e["at"],
                        end=e["until"],
                        source="solar" if e["action"] == "car_solar" else "grid",
                    )
                    for e in frozen["events"]
                    if e["car_w"]
                ],
            )
        else:
            plan = journey(**(inputs | {"quarters": quarters}), include_export=True)
        complete = plan["status"] == "planned"
        variants.append(
            Scenario(
                sun_pct=pct,
                home_kwh=round(home, 3),
                battery_kwh=round(battery, 3),
                generation_kwh=round(generation, 3),
                complete=complete,
                cost_eur=plan["cost_eur"] if complete else None,
                solar_kwh=plan["solar_kwh"],
                grid_kwh=plan["grid_kwh"],
                windows=[
                    Span(start=w["start"], end=w["end"], solar=w["source"] == "solar")
                    for w in plan["windows"]
                ],
            ).model_dump(mode="json")
        )
    return variants


def receipt(session, report):
    """Join one completed plug window, not simply the most recent monthly payment."""
    if (
        not session.get("plug_start")
        or not session.get("charger_kwh")
        or report.get("status") != "online"
    ):
        return None
    matches = []
    for month in report.get("months") or []:
        for row in month.get("sessions") or []:
            if row.get("start") != session["plug_start"]:
                continue
            try:
                end = stamp(row.get("end"))
            except (TypeError, ValueError, OverflowError):
                return None
            wh = row.get("charger_wh")
            if (
                type(wh) is not int
                or abs(wh - session["charger_kwh"] * 1000) > 1
                or end < stamp(session["departure"])
            ):
                return None
            matches.append(row)
    if len(matches) != 1:
        return None
    row = matches[0]
    fields = ("joulo_wh", "fee", "cost", "transactions")
    # Keep optional report failures out of both clients' car-plan decoders.
    if not isinstance(row.get("state"), str) or any(
        row.get(k) is not None and type(row[k]) is not int for k in fields
    ):
        return None
    return {key: row.get(key) for key in ("state", *fields)}
