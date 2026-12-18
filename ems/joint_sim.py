"""Reproducible phase 27 night example. Synthetic aggregate power, no device access."""

import argparse
from datetime import datetime
from zoneinfo import ZoneInfo

from ems.planner.joint import STEP, ZERO, Connection, Demand, Interval, Result, coordinate
from ems.sources.charger import State

ZONE = ZoneInfo("Europe/Amsterdam")


def night(available_kw: int, *, vehicle: bool = True, charger: bool = True) -> Result:
    """One aggregate channel for the simplified, lossless example from the roadmap."""
    now = datetime(2026, 12, 18, 2, tzinfo=ZONE)
    car = Demand(
        0,
        18000,
        60000,
        now + 20 * STEP,
        tuple((w * 1000, 0, 0) for w in (2, 4, 5, 6, 7, 9)),
        2000,
        9000,
        1000,
    )
    home = Demand(0, 4000, 10000, now + 10 * STEP, ((2000, 0, 0), (4000, 0, 0)), 2000, 4000, 1000)
    plug = Connection(State.CONNECTED, now, True, True, 9000)
    slots = []
    for i in range(20):
        # No headroom beyond 05:00. Cover the full horizon up to the later deadline.
        cap = 9000 if i < 8 else available_kw * 1000 if i < 12 else 0
        slots.append(
            Interval(
                now + i * STEP,
                ZERO,
                ZERO,
                (cap, 0, 0),
                9000,
                4000,
                150000 if i < 8 else 250000,
                50000,
            )
        )
    return coordinate(
        now, slots, battery=home, car=car if vehicle else None, connection=plug if charger else None
    )


def main() -> None:
    p = argparse.ArgumentParser(description="Simuleer een nacht. Er worden geen apparaten bediend.")
    p.add_argument(
        "--kw",
        type=int,
        choices=range(2, 7),
        default=6,
        help="Beschikbaar vermogen van 04.00 tot 05.00 uur",
    )
    p.add_argument("--zonder", choices=("auto", "laadpaal"))
    p.add_argument("--voorrang", choices=("auto", "thuis"))
    args = p.parse_args()
    result = night(args.kw, vehicle=args.zonder != "auto", charger=args.zonder != "laadpaal")
    if result.status == "independent":
        print("Geen gezamenlijk schema. De bestaande thuisplanning blijft gelden.")
        return
    chosen = result.plan
    if chosen:
        print(
            "Beide doelen haalbaar. Uiterlijk beginnen om",
            result.latest_start.astimezone(ZONE).strftime("%H:%M"),
        )
    elif result.status == "conflict":
        for key, option in (("auto", result.car_first), ("thuis", result.battery_first)):
            print(
                f"Voorrang {key} — tekort auto {option.car_missing_wh / 1000:g} kWh,"
                f" tekort thuis {option.battery_missing_wh / 1000:g} kWh"
            )
            if args.voorrang == key:
                chosen = option
        if not chosen:
            print("Vergelijk met --voorrang auto of --voorrang thuis.")
            return
    else:
        print("Geen betrouwbare vergelijking beschikbaar.")
        return
    print("Vanaf    Auto    Thuis   Net")
    for s in chosen.steps:
        print(
            f"{s.start.astimezone(ZONE):%H:%M}  {s.car_w / 1000:5g}   "
            f"{s.battery_w / 1000:5g}   {sum(s.grid) / 1000:5g} kW"
        )
    print(f"Extra laadkosten € {chosen.cost_eur:.2f}")


if __name__ == "__main__":
    main()
