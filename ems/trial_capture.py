"""Explain capture from cached readings only. Never reconstruct a missed plan."""

from ems.charger_monitor import MAX_AGE


def price_horizon_short(quarters):
    """Distinguish a known price prefix from a gap or an entirely missing feed."""
    known = [q.get("buy") is not None for q in quarters]
    return bool(known and known[0] and not known[-1] and not any(known[known.index(False):]))


def reason(data, monitor, comparison, now):
    trial = data["parallel"]
    charger = data.get("charger") or {}
    soc = data.get("soc") or {}
    vehicle = data.get("tibber_vehicle") or {}
    journey = data.get("journey") or {}
    state = charger.get("state")
    age = charger.get("age_s")
    if comparison.restoring:
        return "restoring"
    if trial.get("tracking"):
        return "saved"
    if not data["enabled"]:
        return "disabled"
    if data.get("paused_for_away") or (data.get("skip_today") or {}).get("active"):
        return "paused"
    if trial.get("needs_read_only"):
        return "access"
    if not trial.get("reader"):
        return "reader"
    if (
        state not in ("charging", "connected", "unplugged")
        or charger.get("warning")
        or age is None
        or not 0 <= age < MAX_AGE
    ):
        return "charger"
    if state != "unplugged" and getattr(monitor, "trial_recorded", False):
        return "ended"
    if state == "charging" or (
        state == "connected"
        and (charger.get("session_wh") or getattr(monitor, "charge_seen", False))
    ):
        if comparison.missed_reason(monitor, now) == "unseen":
            return "unseen"
        return "started"
    if state == "connected" and getattr(monitor, "charge_seen", False) is None:
        return "unseen"
    if not trial["meter"]:
        return "meter"
    if trial["fuse"] in (None, "unset"):
        return "fuse"
    if trial["source"] == "manual":
        return "source"
    if trial["source"] == "tibber" and vehicle.get("status") in ("unlinked", "authorization"):
        return "link"
    if (
        soc.get("stale")
        or soc.get("soc_pct") is None
        or soc.get("source") != trial["source"]
        or (trial["source"] == "tibber" and vehicle.get("status") != "current")
    ):
        return "soc"
    if data.get("needs_schedule"):
        return "departure"
    if (journey.get("recommended") or {}).get("status") == "met":
        return "met"
    if state == "unplugged":
        return "plug"
    if getattr(getattr(monitor, "latest", None), "total_wh", None) is None:
        return "counter"
    skipped = comparison.last_skip(monitor, now)
    if skipped in ("override", "error", "known"):
        return skipped
    if journey.get("price_horizon_short"):
        return "horizon"
    if data.get("provisional_prices") or journey.get("prices_complete") is False:
        return "prices"
    if journey.get("battery_may_supply_car"):
        return "battery"
    if journey.get("solar_complete") is False or journey.get("home_complete") is False:
        return "provisional"
    return skipped or "waiting"


# The guide describes the next useful action. A missing plan does not imply
# that the provider, power limit or vehicle caused a missed departure.
MESSAGES = {
    "both": (
        "Beide proefplannen vastgelegd", "Both trial plans saved",
        "Na vertrek vergelijken we de plannen met de metingen. Tibber regelt het laden.",
        "After departure we compare both plans with the readings. Tibber controls charging.",
    ),
    "single": (
        "Alleen het oorspronkelijke plan is vastgelegd", "Only the original plan was saved",
        "Het nieuwe plan was niet volledig of had een ander laadvolume.",
        "The new plan was incomplete or had a different charging volume.",
    ),
    "phases": (
        "Fasen van de laadpaal onbekend", "Charger phases unknown",
        "Controleer bij Mijn huis op welke fasen de laadpaal is aangesloten.",
        "Check the phases connected to your charger in My home.",
    ),
    "circuit": (
        "Laadgroep nog niet bevestigd", "Charger circuit unconfirmed",
        "Controleer de laadgroep per fase bij Mijn huis.",
        "Check the charger circuit rating per phase in My home.",
    ),
    "limit": (
        "Laadvermogen te laag", "Charging power too low",
        "Controleer de aansluitgegevens bij Mijn huis.",
        "Check the connection details in My home.",
    ),
    "saved": (
        "Proefplan vastgelegd",
        "Trial plan saved",
        "Laat de auto aangesloten tot vertrek. Tibber regelt het laden.",
        "Stay plugged in until departure. Tibber controls charging.",
    ),
    "restoring": (
        "Proefplan controleren",
        "Checking the saved plan",
        "EMS controleert na de herstart de auto en de meterstanden.",
        "EMS is checking the car and meters after the restart.",
    ),
    "disabled": (
        "Laadadvies staat uit",
        "Charging advice is off",
        "Zet laadadvies aan bij Auto en laden.",
        "Enable advice in Car and charging.",
    ),
    "paused": (
        "Laadadvies gepauzeerd",
        "Charging advice paused",
        "EMS vergelijkt weer zodra het advies actief is.",
        "Comparison resumes when advice is active again.",
    ),
    "access": (
        "Leesmodus controleren",
        "Check read access",
        "Controleer de alleen-lezen toegang van de laadpaal.",
        "Check the charger’s read-only access.",
    ),
    "reader": (
        "Laadpaal ontbreekt",
        "Charger not linked",
        "Koppel je laadpaal bij Mijn huis.",
        "Link your charger in My home.",
    ),
    "charger": (
        "Geen betrouwbare laadpaalmeting",
        "Charger reading unavailable",
        "Controleer de verbinding met de laadpaal in Mijn huis.",
        "Check the charger connection in My home.",
    ),
    "unseen": (
        "Aansluitmoment onbekend", "Plug-in time unknown",
        "Laat Tibber doorladen. EMS kijkt bij de volgende aansluiting weer mee.",
        "Leave Tibber in control. EMS will check the next plug-in.",
    ),
    "ended": (
        "Vergelijking afgerond", "Comparison finished",
        "Bekijk bij Terugblik of dit vertrek meetelt.",
        "Check History to see whether this departure counts.",
    ),
    "started": (
        "Laden begon zonder proefplan",
        "Charging started without a trial plan",
        "EMS kan deze laadbeurt niet achteraf vergelijken. Laat Tibber gewoon doorladen.",
        "EMS cannot compare this session retroactively. Leave Tibber in control.",
    ),
    "meter": (
        "Aparte autometer ontbreekt",
        "Car meter missing",
        "Koppel de aparte meter voor de auto bij Mijn huis.",
        "Link the separate car meter in My home.",
    ),
    "fuse": (
        "Hoofdzekering onbekend",
        "Main fuse unknown",
        "Controleer de netaansluiting bij Mijn huis.",
        "Check the grid connection in My home.",
    ),
    "source": (
        "Automatische accustand nodig",
        "Automatic reading needed",
        "Koppel een autobron bij Auto en laden.",
        "Link a car source in Car and charging.",
    ),
    "link": (
        "Controleer de Tibber-koppeling",
        "Check the Tibber connection",
        "Controleer de toegang tot de auto bij Auto en laden.",
        "Check vehicle access in Car and charging.",
    ),
    "soc": (
        "Wachten op de auto",
        "Waiting for the car",
        "EMS heeft een automatische accustand van maximaal 15 minuten oud nodig.",
        "EMS needs an automatic battery reading from the last 15 minutes.",
    ),
    "departure": (
        "Vertrekdoel ontbreekt",
        "Departure goal missing",
        "Stel een vertrektijd en accudoel in bij Auto.",
        "Set a departure time and battery target in Car.",
    ),
    "met": (
        "Accudoel al bereikt",
        "Battery target already met",
        "Voor dit vertrek is geen extra lading nodig.",
        "This trip needs no additional charge.",
    ),
    "plug": (
        "Wachten op aansluiten",
        "Waiting for plug-in",
        "EMS controleert het proefplan zodra de laadpaal je auto ziet.",
        "EMS checks the trial plan when the charger detects your car.",
    ),
    "counter": (
        "Tellerstand ontbreekt",
        "Energy counter unavailable",
        "EMS wacht op de energieteller van de laadpaal.",
        "EMS is waiting for the charger’s energy counter.",
    ),
    "override": (
        "Tijdelijke batterijactie actief",
        "Temporary battery action active",
        "EMS probeert het opnieuw zodra de actie afloopt.",
        "EMS will retry when the action ends.",
    ),
    "error": (
        "Vergelijking onderbroken",
        "Comparison interrupted",
        "EMS probeert het opnieuw. Controleer bij herhaling de diagnose.",
        "EMS will retry. Check diagnostics if this continues.",
    ),
    "known": (
        "Vertrek al beoordeeld",
        "Departure already reviewed",
        "Elk vertrek telt één keer.",
        "Each departure counts once.",
    ),
    "horizon": (
        "Prijzen nog niet bekend tot vertrek", "Prices do not yet cover departure",
        "EMS probeert het opnieuw zolang de auto nog niet heeft geladen. "
        "Vertrek je eerder? Pas je volgende rit aan.",
        "EMS will retry until charging starts. Leaving sooner? Update your next trip.",
    ),
    "prices": (
        "Wachten op tarieven",
        "Waiting for prices",
        "EMS heeft alle tarieven tot vertrek nodig.",
        "EMS needs prices through departure.",
    ),
    "battery": (
        "Bijdrage thuisaccu onzeker",
        "Home battery contribution uncertain",
        "EMS wacht tot duidelijk is of de thuisaccu de auto zou voeden.",
        "EMS needs to establish whether the home battery could supply the car.",
    ),
    "provisional": (
        "Prognose onvolledig",
        "Forecast incomplete",
        "EMS wacht op een volledige verwachting voor huis en zon.",
        "EMS is waiting for complete home and solar forecasts.",
    ),
    "quality": (
        "Meetgegevens onvolledig",
        "Incomplete readings",
        "Controleer de actuele metingen en prognoses in Diagnose.",
        "Check current readings and forecasts in Diagnostics.",
    ),
    "changed": (
        "Metingen of rit gewijzigd",
        "Readings or trip changed",
        "EMS controleert de nieuwste gegevens opnieuw.",
        "EMS will recheck the latest information.",
    ),
    "forecast": (
        "Huisplan ontbreekt",
        "Home plan unavailable",
        "EMS probeert het opnieuw bij de volgende berekening.",
        "EMS will retry on the next forecast.",
    ),
    "plan": (
        "Geen volledig laadplan",
        "No complete charging plan",
        "Controleer of je doel haalbaar is binnen de beschikbare tijd.",
        "Check if there is enough time to reach your goal.",
    ),
    "waiting": (
        "Auto aangesloten",
        "Car plugged in",
        "EMS controleert of het plan vóór de laadstart kan worden vastgelegd.",
        "EMS is checking whether it can save a plan before charging starts.",
    ),
}


def describe(code, missed=None):
    nl, en, guide_nl, guide_en = MESSAGES[code]
    if missed and code in ("started", "plug") and missed != code:
        prev_nl, prev_en, *_ = MESSAGES[missed]
        guide_nl = f"Bij de laatste laadstart · {prev_nl}. {guide_nl}"
        guide_en = f"At the last charging start · {prev_en}. {guide_en}"
    return dict(code=code, missed_code=missed, summary=dict(nl=nl, en=en),
                guide=dict(nl=guide_nl, en=guide_en))
