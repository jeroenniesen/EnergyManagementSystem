"""Shared web and iOS copy. The trial is an estimate, never a measured saving."""


def present_review(report, language):
    nl = language == "nl"

    def t(a, b):
        return a if nl else b

    def fmt(number, digits=1):
        value = f"{number:.{digits}f}"
        return value.replace(".", ",") if nl else value

    def money(value):
        return ("€ " if nl else "€") + fmt(abs(value), 2)

    def cost(value):
        if not value:
            return t("Geen kostenverschil", "No cost difference")
        return money(value) + (t(" goedkoper", " less") if value > 0 else t(" duurder", " more"))

    lines = []

    def line(key, title, text):
        lines.append(dict(kind=key, title=title, text=text))

    saved = report["saved_vs_auto_eur"]
    matched, slots = report["matched"], report["slots"]
    summary = t("Je dag in beeld", "Your day in review")
    note = t(
        "Voor een kostenvergelijking hebben we een hele dag met metingen en prijzen nodig.",
        "A cost comparison needs a full day of measurements and prices.",
    )
    if saved is not None:
        summary = (
            cost(saved) + t(" dan in de automatische stand", " than in automatic mode")
            if saved
            else cost(0)
        )
        note = t(
            "Schatting op basis van metingen en een simulatie, inclusief batterijslijtage.",
            "Estimate using readings and a simulation of automatic battery mode, including wear.",
        )
    if matched:
        line(
            "home",
            t("Verbruik thuis", "Home use"),
            t(
                "Apart gemeten autoladen telt niet mee.",
                "Separately metered car charging is excluded.",
            ),
        )
        line(
            "solar",
            t("Zonnestroom", "Solar output"),
            t(
                "We vergelijken alleen kwartieren met een verwachting én een meting.",
                "We compare only intervals with both a forecast and a reading.",
            ),
        )
        for item, prefix in zip(lines, ("load", "solar"), strict=True):
            actual = fmt(report[prefix + "_kwh"], 2)
            predicted = fmt(report["expected_" + prefix + "_kwh"], 2)
            item["value"] = t(
                f"{actual} kWh gemeten · {predicted} verwacht",
                f"{actual} kWh measured · {predicted} forecast",
            )
        delta = report["peak_delta_w"]
        if delta is not None and abs(delta) >= 50:
            difference = fmt(abs(delta), 0)
            time = report["peak_time"]
            what = t("meer", "more") if delta > 0 else t("minder", "less")
            line(
                "peak",
                t("Grootste verschil", "Largest difference"),
                t(
                    f"Rond {time} gebruikte je thuis gemiddeld {difference} W {what} dan verwacht.",
                    f"Around {time} your home used {difference} W {what} than forecast on average.",
                ),
            )
    charge, measured = report["planned_charge"], report["actual_charge"]
    if charge or measured:
        if charge and measured:
            timing = t(
                f"De thuisbatterij laadde vanaf {measured}. Het eerste plan ging uit van {charge}.",
                f"Charging measured from {measured}. The first plan expected {charge}.",
            )
        elif charge:
            timing = t(
                f"Het plan voorzag laden vanaf {charge}. We zagen geen kwartier waarin de "
                "thuisbatterij met gemiddeld 150 W of meer laadde.",
                f"Charging was planned from {charge}. No interval averaged 150 W or more "
                "of home battery charging.",
            )
        else:
            timing = t(
                f"De thuisbatterij laadde vanaf {measured}. Het eerste plan voorzag geen "
                "laadkwartier van gemiddeld 150 W of meer.",
                f"Charging measured from {measured}. The first plan had no charging interval "
                "averaging 150 W or more.",
            )
        line(
            "battery",
            t("Eerste laadkwartier", "First charging interval"),
            timing,
        )
    trip = report["trip"]
    if trip:
        amount = fmt(trip["charge_kwh"], 2)
        sun = trip["extra_solar_kwh"]
        effect = cost(trip["difference_eur"])
        solar = t("Evenveel zonnestroom.", "Same solar use.")
        if sun:
            change = t("meer", "more") if sun > 0 else t("minder", "less")
            solar = t(
                f"{fmt(abs(sun), 2)} kWh {change} zonnestroom.",
                f"{fmt(abs(sun), 2)} kWh {change} solar energy.",
            )
        line(
            "car",
            t("Proefplan voor de auto", "Car trial"),
            t(
                f"{effect} bij {amount} kWh laden. {solar} Simulatie tegenover het bestaande "
                "autoadvies met de gemeten zon en het huisverbruik. Het batterijplan bleef gelijk.",
                f"{effect} for a {amount} kWh charge. {solar} Simulation against existing car "
                "advice using observed solar and home use, with the same home battery plan.",
            ),
        )
    n = report["personal_matched"]
    profile = t("Het profiel leert nog", "Your profile is still learning")
    explanation = t(
        "Per kwartier zijn vier vergelijkbare dagen nodig. EMS houdt weekends en werkdagen apart.",
        "Each interval needs four comparable days. EMS separates weekdays and weekends.",
    )
    if n >= 16:
        base, personal = round(report["baseline_mae_w"]), round(report["personal_mae_w"])
        profile = (
            t("Je persoonlijke profiel zat dichterbij", "Your personal profile was closer")
            if personal < base
            else t("De standaardverwachting zat dichterbij", "The standard forecast was closer")
            if base < personal
            else t(
                "Beide verwachtingen waren even nauwkeurig", "Both forecasts were equally accurate"
            )
        )
        explanation = t(
            f"Gemiddelde afwijking over dezelfde {n} kwartieren. "
            f"Persoonlijk {personal} W, standaard {base} W.",
            f"Average error over the same {n} intervals. Personal {personal} W, standard {base} W.",
        )
    elif n:
        explanation = t(
            f"Er zijn {n} vergelijkbare kwartieren. Vanaf 16 laten we het verschil zien.",
            f"There are {n} comparable intervals. We show the difference from 16 onwards.",
        )
    line(
        "profile",
        profile,
        explanation
        + " "
        + t("Het profiel stuurt niets aan.", "The profile does not control devices."),
    )
    coverage = (
        t(
            f"{matched} van {slots} kwartieren vergeleken",
            f"{matched} of {slots} intervals compared",
        )
        if matched
        else t(
            "Nog geen eerdere verwachting met bijbehorende meting.",
            "No earlier forecast with a matching reading yet.",
        )
    )
    return dict(summary=summary, note=note, coverage=coverage, details=lines, metrics=report)
