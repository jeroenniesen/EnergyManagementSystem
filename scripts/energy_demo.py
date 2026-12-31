"""Generate the self-contained resident demo with synthetic forecasts only."""

import base64
import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from ems.planner.energy_budget import simulate
from ems.planner.joint import STEP
from ems.shadow_sim import example_budget

ROOT = Path(__file__).resolve().parents[1]


def scenarios():
    base = example_budget()
    start = datetime(2026, 12, 31, 11, tzinfo=UTC)
    for name in ("sun", "cloud", "evening", "transfer", "unknown"):
        both = name in ("sun", "cloud")
        slots = []
        prices = (210000, 180000, 300000, 400000)
        for i, orig in enumerate(base.intervals):
            solar = (9000, 5000, 0, 0)[i] if name == "sun" else 0
            slots.append(
                replace(
                    orig,
                    start=start + i * STEP,
                    house=(1000, 0, 0),
                    solar=(solar, 0, 0),
                    phase_limits=(5500, 5500, 5500),
                    buy=prices[i],
                    car_limit_w=4000 if i < 2 else 0,
                )
            )
        # In the last example the house is covered by solar in the later quarters.
        if name == "transfer":
            for i in (2, 3):
                slots[i] = replace(slots[i], solar=(1000, 0, 0))
        data = base.model_copy(
            update=dict(
                now=start,
                intervals=tuple(slots),
                car=replace(base.car, deadline=start + 2 * STEP),
                connection=replace(
                    base.connection,
                    observed_at=start,
                    has_balancer=True,
                    active_phases=None if name == "unknown" else 1,
                    balancer_limits_w=(5500,) * 3,
                ),
                battery=replace(
                    base.battery,
                    stored_wh=3000 if both else 5000,
                    target_wh=4000 if both else 3000,
                    deadline=start + 4 * STEP,
                ),
            )
        )
        yield name, simulate(data) | {
            "tariffs": [p / 1e6 for p in prices],
            "opening_wh": data.battery.stored_wh,
        }


def render():
    file = ROOT / "docs/design/energy-demo.html.in"
    house = ROOT / "ems/web/frontend/src/assets/home/day.webp"
    return (
        file.read_text()
        .replace("__DATA__", json.dumps(dict(scenarios()), allow_nan=False))
        .replace("__HOME__", base64.b64encode(house.read_bytes()).decode())
    )


if __name__ == "__main__":
    print(render())
