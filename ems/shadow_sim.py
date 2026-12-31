"""Run a local offline comparison. Input and output contain no device commands."""

import argparse
import json
import sys
from dataclasses import replace
from datetime import UTC, datetime

from ems.ev_planner import plan_car_charging
from ems.house_layout import Layout, Node
from ems.joint_shadow import Quarter, Session, compare
from ems.planner.joint import STEP, ZERO, Connection, Demand, Interval
from ems.sources.charger import State


def example(start: datetime = datetime(2026, 12, 18, 1, tzinfo=UTC)) -> Session:
    """Example with full quarters from the existing EV advisor and a fixed home plan."""
    if start.utcoffset() is None:
        raise ValueError("An offset is required")
    start = start.astimezone(UTC)
    end = start + 4 * STEP
    car = Demand(0, 2000, 50000, end, ((4000, 0, 0),), 4000, 4000, 1000)
    battery = replace(car, target_wh=1000, capacity_wh=10000)
    link = Connection(State.CONNECTED, start, True, True, 4000, 4000, 1)
    prices = [(start + i * STEP, p) for i, p in enumerate((0.10, 0.12, 0.24, 0.32))]
    old = plan_car_charging(
        start,
        [{"ready_by": end, "min_pct": 4, "day": "example"}],
        prices,
        {},
        soc_pct=0,
        battery_net_kwh=50,
        power_kw=4,
        charge_efficiency=1,
    )
    advice = {datetime.fromisoformat(x["start"]): round(x["ac_kwh"] * 4000) for x in old["slots"]}
    layout = Layout(
        nodes=[
            Node(id="grid", kind="grid", source="grid"),
            Node(id="garage", kind="meter", parent="grid", source="device:garage"),
            Node(id="car", kind="charger", parent="garage", source="ev", witness="charger"),
            Node(id="solar", kind="solar", parent="grid", source="solar"),
            Node(id="battery", kind="battery", parent="grid", source="battery"),
        ]
    )
    quarters = []
    for i, (stamp, price) in enumerate(prices):
        q = Interval(
            stamp, (600, 200, 200), ZERO, (5000, 4000, 4000), 4000, 4000, round(price * 1e6), 50000
        )
        # Reconstruct the underlying house once from the recorded use, excluding actual EV.
        ev = advice.get(stamp, 0)
        home = 4000 if i == 3 else 0
        meters = {
            "grid": 1000 + ev + home,
            "device:garage": 200 + ev,
            "ev": ev,
            "charger": ev,
            "solar": 0,
            "battery": -home,
        }
        quarters.append(
            Quarter(
                forecast=q,
                observed=q,
                advice_car_w=ev,
                advice_home_w=home,
                meters=meters,
                voltage=(230, 230, 230),
            )
        )
    return Session(
        now=start,
        battery=battery,
        car=car,
        connection=link,
        quarters=tuple(quarters),
        layout=layout,
    )


def summer_trip(*, sunny_days=5):
    """Five days until Saturday at 07:00 Amsterdam time. Synthetic installed limits."""
    start = datetime(2027, 7, 5, 5, tzinfo=UTC)
    end = start + 480 * STEP
    car = Demand(31800, 48000, 60000, end, ((1500, 1500, 1500),), 4500, 4500, 960)
    battery = Demand(2000, 3500, 10000, start + 96 * STEP, ((1500, 0, 0),), 1500, 1500, 1000)
    connection = Connection(
        State.CONNECTED,
        start,
        True,
        True,
        4500,
        1500,
        3,
        has_balancer=True,
        balancer_limits_w=(4000, 4000, 4000),
    )
    rows = []
    for i in range(480):
        day, slot = divmod(i, 96)
        pv = 2100 if day < sunny_days and 16 <= slot < 25 + (4 if day == 0 else 0) else 0
        # The independent schedules charge at night and fill the home battery on Monday.
        old_car = 4500 if i >= 465 else 0
        old_home = 1500 if 16 <= i < 20 else 0
        q = Interval(
            start + i * STEP,
            (200, 200, 200),
            (pv, 0, 0),
            (5000, 5000, 5000),
            4500,
            1500,
            100000 if i >= 465 else 250000,
            50000,
        )
        meters = {
            "grid": 600 + old_car + old_home - pv,
            "device:garage": 200 + old_car,
            "ev": old_car,
            "charger": old_car,
            "solar": pv,
            "battery": -old_home,
        }
        rows.append(
            Quarter(
                forecast=q, observed=q, advice_car_w=old_car, advice_home_w=old_home, meters=meters
            )
        )
    layout = example().layout
    layout.nodes[2].balancing = True
    layout.nodes[2].scope = "grid"
    return Session(
        now=start,
        battery=battery,
        car=car,
        connection=connection,
        verified_single_phase=((1500, 0, 0),),
        quarters=tuple(rows),
        layout=layout,
        reserve_wh=2000,
    )


def summer_summary(report):
    if report["status"] != "feasible":
        return overview(report)
    steps = report["forecast_strategy"]
    pv = sum(x["car_solar_wh"] for x in steps) / 1000
    grid = sum(x["car_grid_wh"] for x in steps) / 1000
    phases = report["planned_phases"]
    export = report["joint"]["export_wh"] / 1000
    return (
        (
            f"{phases} {'fase' if phases == 1 else 'fasen'}, auto op {pv:g} kWh zon en "
            f"{grid:g} kWh net, teruglevering {export:g} kWh"
        ).replace(".", ",")
        + ". "
        + overview(report)
    )


def scenarios():
    """Deterministic inputs. The same schedule is never recomputed from later observations."""
    s = example()
    yield "referentie", s
    first, *rest = s.quarters

    def change_first(**fields):
        row = first.model_copy(update=fields)
        return s.model_copy(update={"quarters": (row, *rest)})

    yield (
        "laat aangesloten",
        change_first(
            observed=replace(first.observed, car_limit_w=0),
            meters={**first.meters, "ev": 0, "charger": 0, "grid": 1000, "device:garage": 200},
        ),
    )
    yield (
        "tarief ontbreekt",
        change_first(
            forecast=replace(first.forecast, buy=None), observed=replace(first.observed, buy=None)
        ),
    )
    yield "zon valt weg", change_first(forecast=replace(first.forecast, solar=(5000, 0, 0)))
    yield (
        "extra verbruiker",
        change_first(
            observed=replace(first.observed, house=(2100, 200, 200)),
            meters={**first.meters, "grid": first.meters["grid"] + 1500},
        ),
    )
    yield (
        "tussenmeter uit",
        change_first(meters={k: v for k, v in first.meters.items() if k != "device:garage"}),
    )
    pump = change_first(
        observed=replace(first.observed, house=(2600, 200, 200)),
        meters={**first.meters, "grid": first.meters["grid"] + 2000, "device:pump": 2000},
    )
    pump_layout = s.layout.model_copy(deep=True)
    pump_layout.heating = "pump"
    pump_layout.nodes.append(Node(id="pump", kind="heat", parent="grid", source="device:pump"))
    yield (
        "warmtepomp",
        pump.model_copy(
            update={
                "layout": pump_layout,
                "quarters": (
                    pump.quarters[0],
                    *(
                        r.model_copy(update={"meters": {**r.meters, "device:pump": 0}})
                        for r in rest
                    ),
                ),
            }
        ),
    )
    shared = s.layout.model_copy(deep=True)
    shared.nodes[2].group = True
    yield (
        "gedeelde laadgroep",
        s.model_copy(
            update={
                "layout": shared,
                "quarters": tuple(
                    row.model_copy(
                        update={
                            "observed": replace(row.observed, car_limit_w=2000),
                            "meters": {
                                **row.meters,
                                "grid": row.meters["grid"] - row.meters["ev"],
                                "device:garage": 200,
                                "ev": 0,
                                "charger": 0,
                            },
                        }
                    )
                    for row in s.quarters
                ),
            }
        ),
    )
    moved = s.layout.model_copy(deep=True)
    moved.nodes[2].phase = "L2"
    yield "fase gewijzigd", s.model_copy(update={"layout": moved})
    sunny = replace(first.observed, solar=(6000, 0, 0), phase_limits=(6000, 4000, 4000))
    yield (
        "teruglevering",
        change_first(
            forecast=sunny,
            observed=sunny,
            meters={**first.meters, "grid": first.meters["grid"] - 6000, "solar": 6000},
        ),
    )
    yield "dubbel geteld", change_first(meters={**first.meters, "device:garage": 200})
    yield (
        "te weinig tijd",
        s.model_copy(
            update={
                "car": replace(s.car, target_wh=4000),
            }
        ),
    )
    yield "zomertijd", example(datetime(2026, 3, 29, 0, 30, tzinfo=UTC))
    yield "wintertijd", example(datetime(2026, 10, 25, 0, 30, tzinfo=UTC))
    yield "herstart", Session.model_validate_json(s.model_dump_json())
    yield "zonder auto", s.model_copy(update={"car": None})
    yield "zonder laadpaal", s.model_copy(update={"connection": None})


def overview(report):
    """Short Dutch verdict, including why a saving cannot be quoted."""
    status = report["status"]
    if status == "independent":
        return "De bestaande planning blijft gelden."
    if status == "invalid_balance":
        return "Controleer de meters. De metingen sluiten niet aan."
    if status == "incomplete":
        return "De meetreeks dekt niet beide deadlines."
    if status == "unavailable":
        return "Geen betrouwbare vergelijking mogelijk."
    if status == "conflict":
        options = report["alternatives"]
        return "Doelen botsen. " + " / ".join(
            f"{title} eerst: tekort auto {gap['car_missing_wh']} Wh, "
            f"thuis {gap['home_missing_wh']} Wh"
            for title, gap in (("Auto", options["car_first"]), ("Thuis", options["home_first"]))
        )
    if status == "conditional":
        return "Alleen haalbaar als de laadpaal later meer vermogen vrijgeeft."
    joint = report["joint"]
    if status in ("blocked", "shortfall"):
        return (
            f"Gezamenlijk plan niet uitvoerbaar. Tekort auto {joint['car_missing_wh']} Wh, "
            f"thuis {joint['home_missing_wh']} Wh."
        )
    if "unknown_tariff" in {a["reason"] for a in report["existing"]["alerts"]}:
        return "Tarief ontbreekt. Het eerdere advies is niet te controleren."
    if report["existing"]["status"] != "met":
        old = report["existing"]
        if old["status"] == "unavailable":
            return "Geen betrouwbare vergelijking met het eerdere advies."
        return (
            "Alleen het gezamenlijke plan past. Tekort eerder advies "
            f"auto {old['car_missing_wh']} Wh, thuis {old['home_missing_wh']} Wh."
        )
    diff = report["net_difference_eur"]
    if diff is None:
        return "Beide doelen gehaald. De kosten zijn niet vergelijkbaar."
    if abs(diff) < 0.005:
        return "Beide doelen gehaald. De netkosten zijn afgerond gelijk."
    price = f"{abs(diff):.2f}".replace(".", ",")
    return f"Beide doelen gehaald. Samen € {price} {'goedkoper' if diff > 0 else 'duurder'}."


def example_budget():
    """Two competing goals, a protected evening reserve and a verified supply block."""
    from ems.planner.energy_budget import Budget

    s = example()
    return Budget(
        now=s.now,
        intervals=tuple(replace(r.forecast, phase_limits=(9000, 4000, 4000)) for r in s.quarters),
        battery=replace(s.battery, stored_wh=5000, target_wh=3000),
        car=s.car,
        connection=s.connection,
        reserve_wh=1000,
        evening_wh=3000,
        stored_value=80000,
        wear=20000,
        discharge_efficiency=900,
        nightly_full=False,
        verified_supply=(2000, 0, 0),
    )


def main():
    parser = argparse.ArgumentParser(
        description="Vergelijk twee plannen zonder apparaten te bedienen."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--summer", action="store_true", help="Schrijf de fictieve zomerweek als JSON"
    )
    mode.add_argument("--example", action="store_true", help="Schrijf een fictieve sessie als JSON")
    mode.add_argument("--stdin", action="store_true", help="Lees een sessie als JSON van stdin")
    mode.add_argument(
        "--household",
        action="store_true",
        help="Vergelijk een geverifieerde sessie van stdin met minder zon en beide laadvoorkeuren",
    )
    mode.add_argument(
        "--scenarios", action="store_true", help="Toon de resultaten voor de fictieve proeven"
    )
    mode.add_argument("--budget-example", action="store_true", help="Fictief energiebudget")
    mode.add_argument("--budget", action="store_true", help="Simuleer een energiebudget van stdin")
    args = parser.parse_args()
    if args.budget_example:
        print(example_budget().model_dump_json(indent=2))
        return
    if args.scenarios:
        print("Fictieve proeven, zonder apparaatbediening")
        for name, session in scenarios():
            print(f"{name:20} {overview(compare(session))}")
        for days in (5, 2, 0):
            report = compare(summer_trip(sunny_days=days))
            print(f"Dagen met zon {days}/5       {summer_summary(report)}")
        return
    if args.summer:
        print(summer_trip().model_dump_json(indent=2))
        return
    if args.example:
        print(example().model_dump_json(indent=2))
        return
    try:
        if args.stdin or args.household or args.budget:
            payload = sys.stdin.buffer.read(4_000_001)
            if len(payload) > 4_000_000:
                raise ValueError("Oversized session")
            if args.budget:
                from ems.planner.energy_budget import Budget, simulate

                print(
                    json.dumps(
                        simulate(Budget.model_validate_json(payload)), indent=2, allow_nan=False
                    )
                )
                return
            session = Session.model_validate_json(payload)
        else:
            session = example()
        if args.household:
            from ems.planner.household_shadow import evaluate

            result = evaluate(session)
        else:
            result = compare(session)
    except ValueError:
        parser.error(
            "Ongeldige sessie. Controleer meetwaarden, grenzen en opeenvolgende kwartieren."
        )
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
