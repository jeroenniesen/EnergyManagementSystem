"""Reproducible phase 27 night example. Synthetic aggregate power, no device access."""

import argparse
from datetime import datetime
from zoneinfo import ZoneInfo

from ems.planner.joint import STEP, ZERO, Connection, Demand, Interval, Result, coordinate
from ems.sources.charger import Reading, State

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


def balanced(*, enabled: bool, vehicle: bool = True, charger: bool = True) -> Result:
    """Synthetic 3-phase case. At first the house battery needs L1. It then stops."""
    now = datetime(2026, 12, 18, 2, tzinfo=ZONE)
    car = Demand(0, 4140, 60000, now + 2 * STEP, ((1840,) * 3, (3680,) * 3), 5520, 11040, 1000)
    home = Demand(0, 500, 10000, now + STEP, ((2000, 0, 0),), 2000, 2000, 1000, running=True)
    reading = Reading(
        State.CHARGING, effective_ma=8000, requested_ma=16000, phase_count=3, household_limited=True
    )
    plug = Connection.from_meter(
        reading,
        now,
        authorized=True,
        verified=True,
        active_phases=3,
        conservative_voltage=230,
        verified_phase_ma=16000,
        balancer_limits_w=(4000,) * 3,
        settings={"house.charger_load_balancing": enabled},
    )
    slots = [
        Interval(now + i * STEP, (160, 0, 0), ZERO, (6000,) * 3, 11040, 2000, 200000, 50000)
        for i in range(2)
    ]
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
    p.add_argument("--load-balancing", choices=("aan", "uit"), help="Proef met drie fasen")
    args = p.parse_args()
    devices = dict(vehicle=args.zonder != "auto", charger=args.zonder != "laadpaal")
    result = (
        balanced(enabled=args.load_balancing == "aan", **devices)
        if args.load_balancing
        else night(args.kw, **devices)
    )
    if result.status == "independent":
        print("Geen gezamenlijk schema. De bestaande thuisplanning blijft gelden.")
        return
    chosen = result.plan
    if result.status == "conditional":
        print("Beide doelen lukken alleen als de laadpaal straks meer stroom kan vrijgeven.")
    elif chosen:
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
