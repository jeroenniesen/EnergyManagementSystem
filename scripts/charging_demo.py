"""Generate offline phase 53 prototype inputs from the synthetic summer experiment."""

import json
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from ems.joint_shadow import compare
from ems.shadow_sim import summer_trip


def cents(value):
    return int((Decimal(str(value)) * 100).to_integral_value(rounding=ROUND_HALF_UP))


def scenario(sun, economic):
    session = summer_trip(sunny_days=sun).model_copy(update={"economic": economic})
    report = compare(session)
    if report["status"] != "feasible" or report["joint"]["status"] != "met":
        raise ValueError("Revisit the illustration before publishing")
    rows = []
    previous = None
    car = session.car
    battery = session.battery
    car_wh, home_wh = car.stored_wh, battery.stored_wh
    for q, step in zip(report["forecast_strategy"], report["joint"]["timeline"], strict=True):
        at = datetime.fromisoformat(q["at"]).astimezone(ZoneInfo("Europe/Amsterdam"))
        mode = q["strategy"] if step["car_w"] else "home" if step["battery_w"] else "wait"
        if mode == "wait":
            previous = None
            continue
        if mode != previous:
            rows.append(dict(mode=mode, day=at.weekday(), begin=at.strftime("%H:%M"), wh=0))
        previous = mode
        car_wh += step["car_w"] * car.efficiency_permille / 1000 / 4
        home_wh += step["battery_w"] * battery.efficiency_permille / 1000 / 4
        rows[-1].update(
            end=(at + timedelta(minutes=15)).strftime("%H:%M"),
            car=round(100 * car_wh / car.capacity_wh, 1),
            home=round(100 * home_wh / battery.capacity_wh, 1),
        )
        rows[-1]["wh"] += (step["car_w"] + step["battery_w"]) // 4
    return dict(
        phases=report["planned_phases"],
        solar=sum(x["car_solar_wh"] for x in report["forecast_strategy"]),
        grid=sum(x["car_grid_wh"] for x in report["forecast_strategy"]),
        price=cents(report["joint"]["net_eur"]),
        rows=rows,
    )


if __name__ == "__main__":
    data = {str(sun): [scenario(sun, e) for e in (True, False)] for sun in (0, 2, 5)}
    root = Path(__file__).resolve().parents[1]
    src = root / "ems/web/frontend/src"
    template = (root / "docs/design/charging-demo.html.in").read_text()
    print(
        template.replace("/*DATA*/null", json.dumps(data, separators=(",", ":")))
        .replace("<!--CAR-->", (src / "vehicle.svg").read_text())
        .replace("/*SCENE*/", (src / "vehicle.css").read_text().split(".ride {")[0])
    )
