"""One vocabulary for the two clients. Times always belong to the home."""

from datetime import datetime
from zoneinfo import ZoneInfo


def present(trial, language, *, tibber_status=None):
    zone = ZoneInfo(trial["zone"])
    nl = language == "nl"

    def t(a, b):
        return a if nl else b

    weekdays = t("ma di wo do vr za zo", "Mon Tue Wed Thu Fri Sat Sun").split()

    def local(value):
        return datetime.fromisoformat(value).astimezone(zone)

    def label(value):
        dt = local(value)
        return f"{weekdays[dt.weekday()]} {dt.day} · {dt:%H:%M}"

    texts = {
        "car_solar": (
            t("Auto op zon", "Car on solar"),
            t(
                "Wat je huis en thuisbatterij overhouden, kan naar de auto.",
                "Your car can use the solar power left after your home and battery.",
            ),
        ),
        "car_grid": (
            t("Auto op netstroom", "Car on grid power"),
            t(
                "Er is nu geen zon over. Het net levert de stroom voor de rit.",
                "There is no spare solar power. The grid covers this part of your trip.",
            ),
        ),
        "car_mixed": (
            t("Zon en net voor de auto", "Solar and grid for the car"),
            t(
                "De zon levert een deel. Het net vult de rest aan.",
                "The sun covers part of the charge. The grid supplies the rest.",
            ),
        ),
        "home_solar": (
            t("Zon voor je thuisbatterij", "Solar for your home battery"),
            t(
                "Je wekt meer op dan je huis gebruikt. De batterij bewaart het overschot.",
                "Your panels produce more than you need. The battery stores the surplus.",
            ),
        ),
        "home_charge": (
            t("Thuisbatterij laden", "Charging your home battery"),
            t(
                "Je thuisplan reserveert dit moment. De zon alleen levert te weinig.",
                "Your home plan sets this time aside. Solar alone is not enough.",
            ),
        ),
        "home_supply": (
            t("Stroom uit je batterij", "Your battery helps at home"),
            t(
                "Je huis gebruikt opgeslagen stroom. De auto wacht tijdens het ontladen.",
                "Your home uses stored energy. Car charging waits during discharge.",
            ),
        ),
        "export": (
            t("Terug naar het net", "Sending power to the grid"),
            t(
                "Je wekt meer op dan je thuis gebruikt of opslaat.",
                "You generate more than your home uses or stores.",
            ),
        ),
        "hold": (
            t("Geen laadbeurt", "No charging"),
            t(
                "Je huis gebruikt nu stroom zonder de batterij bij te laden.",
                "Your home uses power without topping up the battery.",
            ),
        ),
        "unknown": (
            t("Nog geen huisplan", "Home plan pending"),
            t(
                "Dit moment valt buiten de bekende batterijplanning.",
                "This time is beyond the available battery forecast.",
            ),
        ),
    }
    notices = {
        "soc": t("Werk de accustand van je auto bij.", "Update your car’s battery level."),
        "paused": t("Het autoadvies staat op pauze.", "Car advice is paused."),
        "departure": t("Plan een vertrek bij Auto.", "Set a departure in Car."),
        "charger": t(
            "Controleer de laadpaal. Alleen het huisplan is zichtbaar.",
            "Check the charger. Only the home plan is shown.",
        ),
        "limited": t(
            "De laadpaal beperkt het vermogen. We rekenen met die grens.",
            "The charger is limiting power. The plan uses that limit.",
        ),
        "unverified": t(
            "Geen laadpaalmeting. Het autoadvies is een schatting.",
            "No charger reading. Car advice is an estimate.",
        ),
        "unknown": t("Het autoadvies is nog niet beschikbaar.", "Car advice is not available yet."),
    }
    modes = {
        "economic": t("Slim combineren", "Smart plan"),
        "solar_first": t("Eerst zon", "Solar first"),
        "immediate": t("Zo snel mogelijk", "As soon as possible"),
        "home": t("Thuis", "Home"),
    }
    plans = []
    for plan in trial["plans"]:
        events = []
        first_charge = None
        for e in plan["events"]:
            dt = local(e["at"])
            title, why = texts[e["action"]]
            if e["car_w"] and not first_charge:
                first_charge = label(e["at"])
            if e["battery_w"] is None and e["car_w"]:
                why = texts["unknown"][1]
            clock = dt.strftime("%H:%M")
            if dt.replace(fold=0).utcoffset() != dt.replace(fold=1).utcoffset():
                clock += " " + dt.tzname()
            events.append(
                e
                | {
                    "time": clock,
                    "day": f"{weekdays[dt.weekday()]} {dt.day}",
                    "title": title,
                    "why": why,
                    "end": label(e["until"]),
                }
            )
        notice = notices.get(trial["notice"])
        if trial["notice"] == "soc" and tibber_status:
            notice = (
                t(
                    "Wachten op een nieuwe accustand van Tibber.",
                    "Waiting for a new battery level from Tibber.",
                )
                if tibber_status in ("older", "waiting", "current", "limited", "offline")
                else t(
                    "Controleer de Tibber-koppeling bij Auto.",
                    "Check the Tibber connection in Car.",
                )
            )
        if trial["notice"] == "plug" and first_charge:
            notice = t(f"Sluit de auto aan vóór {first_charge}.", f"Plug in by {first_charge}.")
            if events[0]["car_w"] and events[0]["at"] == trial["as_of"]:
                notice = t("Sluit de auto nu aan.", "Plug the car in now.")
        if plan["finish"]:
            finish = label(plan["finish"])
            detail = t(f"Verwacht klaar op {finish}", f"Expected ready {finish}")
            if trial["provisional"] or trial["notice"] in {"plug", "unverified"}:
                detail = t(f"Voorlopige eindtijd {finish}", f"Tentative finish {finish}")
            if plan.get("previous_finish"):
                old = label(plan["previous_finish"])
                detail += t(f" · eerder berekend voor {old}", f" · previously {old}")
                if plan.get("shift") == "limit":
                    detail += t(
                        ". De laadpaal meldt nu een lagere limiet.",
                        ". The charger now reports a lower limit.",
                    )
                elif plan.get("shift") == "restored":
                    detail += t(
                        ". De eerdere laadlimiet is opgeheven.",
                        ". The previous charging limit has lifted.",
                    )
                elif plan.get("shift") == "solar":
                    change = plan["solar_change"]
                    amount = f"{abs(change):.1f}"
                    direction = "meer" if change > 0 else "minder"
                    detail += t(
                        f". Het plan gebruikt {amount.replace('.', ',')} kWh {direction} zon.",
                        f". The plan uses {amount} kWh {'more' if change > 0 else 'less'} solar.",
                    )
        elif plan["status"] == "met":
            detail = (
                t(
                    "Geschat doel bereikt. Controleer de accustand in de auto.",
                    "Estimated target reached. Check the battery level in the car.",
                )
                if trial.get("estimated_car")
                else t("Laaddoel al bereikt", "Charge target already reached")
            )
        elif plan["status"] == "incomplete":
            detail = t(
                "Nog te weinig gegevens voor een eindtijd.",
                "More data is needed to estimate a finish time.",
            )
        elif plan["status"] == "independent":
            detail = t(
                "De thuisbatterij volgt het eigen plan.", "Your home battery follows its own plan."
            )
        else:
            detail = t(
                "Je laaddoel is nog niet haalbaar.", "Your charge target is not yet within reach."
            )
        if outlook := plan.get("outlook"):
            days = {}
            for e in events:
                if not (part := e.get("charge")):
                    continue
                totals = days.setdefault(e["date"], dict(solar=0.0, grid=0.0, cost=0.0))
                totals["solar"] += part["solar_kwh"]
                totals["grid"] += part["grid_kwh"]
                totals["cost"] += part["grid_eur"] + part["export_eur"]
            grid = outlook["grid"]
            latest = outlook["latest"]

            def number(n):
                text = f"{n:.2f}".rstrip("0").rstrip(".")
                return text.replace(".", ",") if nl else text

            if grid is not None:
                title = t(
                    f"Minder zon? Reken dan op {number(grid)} kWh uit het net.",
                    f"Less sun? Allow for {number(grid)} kWh from the grid.",
                )
                note = (
                    t(
                        f"Uiterste start bij minder zon in dit proefplan · {label(latest)}",
                        f"Latest start with less sun in this simulation · {label(latest)}",
                    )
                    if latest
                    else t("Uiterste start onbekend.", "Latest start unknown.")
                )
            else:
                title = t(
                    "Met minder zon is het doel onzeker.", "With less sun the target is uncertain."
                )
                note = t(
                    "Controleer het vertrek bij je laadregelaar.",
                    "Check departure with your charging provider.",
                )
            source = t("We gebruiken de lage zonverwachting.", "We use the low solar forecast.")
            if outlook["fallback"]:
                source = t(
                    "Waar de lage verwachting ontbreekt, rekenen we met 60% van de zon.",
                    "Where the low forecast is missing, we use 60% of expected solar.",
                )
            if outlook["adjusted"]:
                source += t(
                    " We houden ook rekening met eerder huisverbruik en zonafwijkingen.",
                    " We also allow for past home demand and solar deviations.",
                )
            basis = t(
                "Metingen" if outlook["learned"] else "Aannames",
                "Readings" if outlook["learned"] else "Assumptions",
            )
            power = number(outlook["max_w"] / 1000)
            efficiency = number(outlook["efficiency_pct"])
            assumptions = t(
                f"{basis} · auto tot {power} kW · rendement {efficiency}%",
                f"{basis} · car up to {power} kW · efficiency {efficiency}%",
            )
            if outlook["rte_pct"] is not None:
                rte = number(outlook["rte_pct"])
                assumptions += t(
                    f" · thuisaccu circa {rte}% over 14 dagen",
                    f" · home battery approx. {rte}% over 14 days",
                )
            plan = plan | {
                "outlook": dict(
                    title=title, note=note, source=source, assumptions=assumptions, days=days
                )
            }
        plans.append(
            plan
            | {"events": events, "title": modes[plan["mode"]], "detail": detail, "message": notice}
        )
    caution = None
    if trial["provisional"]:
        caution = t(
            "Voorlopig advies. Een deel van de verwachting of tarieven ontbreekt.",
            "Provisional advice. Some prices or forecasts are missing.",
        )
        if trial.get("uncertain_supply"):
            caution = t(
                "De thuisbatterij kan de auto voeden. De kosten zijn daardoor onzeker.",
                "Your home battery could supply the car, so charging costs are uncertain.",
            )
    return trial | {
        "caution": caution,
        "plans": plans,
        "due": label(trial["departure"]) if trial["departure"] else None,
        "battery_due": label(trial["home_due"]) if trial["home_due"] else None,
    }


def replay_summary(report, language, zone):
    """The same small, localized readout for both clients. Never expose the raw trace."""
    nl = language == "nl"

    def t(a, b):
        return a if nl else b

    def fmt(number, decimals=1):
        text = f"{number:.{decimals}f}"
        return text.replace(".", ",") if nl else text

    meter = report["meter"]
    status = meter["status"]
    time = datetime.fromisoformat(report["as_of"]).astimezone(zone).strftime("%H:%M")
    lines = [t("Proefberekening zonder aansturing", "Simulation only") + " · " + time]
    if meter.get("at"):
        stamp = datetime.fromisoformat(meter["at"]).astimezone(zone).strftime("%H:%M")
        lines.append(
            t("Netafname (+) of teruglevering (−)", "Grid import (+) or export (−)")
            + f" · {stamp} · {fmt(meter['grid_w']/1000, 2)} kW"
        )
    if meter.get("phase_a"):
        lines.append(
            t("Gemeten fasestroom", "Measured phase current")
            + " · "
            + " / ".join(fmt(v) for v in meter["phase_a"])
            + " A"
        )
    if status == "over":
        lines.append(
            t("Momentopname boven de ingestelde grens.", "Snapshot above the configured limit.")
        )
    elif status == "total_only":
        lines.append(
            t(
                "Alleen het totaal is bekend. De belasting per fase is onzeker.",
                "Only total power is known. Individual phase loads are uncertain.",
            )
        )
    elif status == "unknown_limit":
        lines.append(t("De aansluitlimiet ontbreekt.", "Connection limit unknown."))
    elif status != "measured":
        lines.append(t("Geen recente net- en accumeting.", "No recent grid and battery reading."))
    if night := report.get("night"):
        if night == "planned":
            due = datetime.fromisoformat(report["night_due"]).astimezone(zone).strftime("%H:%M")
            lines.append(t(f"Beide plannen volgen je nachtplan tot {due}.",
                           f"Both plans follow your overnight schedule until {due}."))
        elif night == "limited":
            lines.append(t("Het nachtdoel is beperkt. We tonen geen kostenvergelijking.",
                           "The overnight target is constrained. Costs are hidden."))
        else:
            lines.append(t("We wachten op een bruikbaar nachtplan.",
                           "Waiting for an available overnight schedule."))
    if report["status"] == "no_trip":
        lines.append(
            t(
                "Nog nodig voor de proef · vertrek en recente automatische accustand.",
                "A comparison needs a departure and a recent automatic battery reading.",
            )
        )
    elif report["status"] == "protected":
        lines.append(t("Je vaste laaddoel heeft voorrang.", "Your charge target takes priority."))
    elif report.get("trial"):
        until = datetime.fromisoformat(report["until"]).astimezone(zone)
        lines.append(t("Proef tot ", "Simulation until ") + until.strftime("%d-%m %H:%M"))
        lines.append(t("EMS-simulaties · standaard → nieuw", "EMS simulations · standard → new"))
        before, after = report["baseline"], report["trial"]
        for key, label, unit in [
            (
                "peak_grid_kwh",
                t("Huis uit het net tijdens piekuren", "Grid energy for home at peak times"),
                " kWh",
            ),
            ("min_pct", t("Laagste thuisaccustand", "Lowest home battery level"), "%"),
            ("export_kwh", t("Teruglevering", "Export"), " kWh"),
        ]:
            lines.append(f"{label} · {fmt(before[key])} → {fmt(after[key])}{unit}")
        if before["over_slots"] or after["over_slots"]:
            lines.append(
                t("Kwartieren boven de netgrens", "Intervals over the grid limit")
                + f" · {before['over_slots']} → {after['over_slots']}"
            )
        if car := report.get("car"):
            lines.append(
                t(
                    "Beide laadplannen zijn schattingen van EMS.",
                    "Both charging plans are EMS estimates.",
                )
            )
            lines.append(
                t("Laadstarts", "Charging starts") + f" · {car['starts'][0]} → {car['starts'][1]}"
            )
            departure = datetime.fromisoformat(car["departure"]).astimezone(zone)
            lines.append(
                t("Vertrek", "Departure")
                + departure.strftime(" · %d-%m %H:%M")
                + t(" · doel ", " · target ")
                + fmt(car["target_pct"])
                + "%"
            )
            a, b = car["end_pct"]
            lines.append(t("Auto bij vertrek", "Car at departure") + f" · {fmt(a)}% → {fmt(b)}%")
        if costs := report.get("model_cost_eur"):
            lines.append(
                t("Geschatte kosten met slijtage", "Estimated costs including wear")
                + f" · €{fmt(costs[0], 2)} → €{fmt(costs[1], 2)}"
            )
        else:
            lines.append(
                t("Nog geen betrouwbare kostenvergelijking.", "No reliable cost comparison yet.")
            )
    if point := report.get("point"):
        if point["house_known"] or point["sun_known"]:
            lines.append(t("Persoonlijke raming · alleen in de proef",
                           "Personal forecast · simulation only"))
        else:
            lines.append(t("EMS verzamelt nog vergelijkbare dagen.",
                           "EMS is still collecting comparable days."))
        if report.get("rte_pct"):
            lines.append(t("Geschat rendement thuisaccu", "Estimated home battery efficiency")
                         + f" · {fmt(report['rte_pct'])}%")
    if (reserve := report.get("reserve")) and reserve["below"]:
        floor = fmt(reserve["reference_pct"])
        low = fmt(reserve["minimum_pct"])
        n = reserve["below"]
        lines.append(t(
            f"{n} metingen onder de huidige reserve van {floor}% "
            f"({reserve['samples']} metingen in 14 dagen). Minimum {low}%.",
            f"{n} readings below the current {floor}% reserve "
            f"({reserve['samples']} readings in 14 days). Minimum {low}%.",
        ))
    if accuracy := report.get("accuracy"):
        lines.append(t("Gemiddelde afwijking in 14 dagen · standaard → persoonlijk",
                       "14-day mean absolute error · standard → personal"))
        for key, label in (("load", t("Huis", "Home")), ("solar", t("Zon", "Solar"))):
            if item := accuracy.get(key):
                a, b = item["errors"]
                lines.append(f"{label} · {a} → {b} W · {item['count']} "
                             + t("kwartieren", "intervals"))
    if report["status"] in ("provisional", "incomplete"):
        lines.append(
            t(
                "Voorlopig. Er ontbreken metingen of tarieven.",
                "Provisional. Some readings or prices are missing.",
            )
        )
    return {
        "title": t("Hoe verhouden de plannen zich?", "How do the plans compare?"),
        "lines": lines,
    }
