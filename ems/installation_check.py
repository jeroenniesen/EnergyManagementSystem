"""Read-only EV installation evidence shared by web and iOS. Never poll a device here."""

from datetime import UTC, datetime

from ems.cars import by_id
from ems.charger_monitor import MAX_AGE
from ems.charging_costs import agrees
from ems.house_layout import readings


def text(nl, en=None):
    return {"nl": nl, "en": en or nl}


def number(value, unit, decimals=1):
    if value is None:
        return text("—")
    s = f"{value:.{decimals}f}{unit}"
    return text(s.replace(".", ","), s)


def fact(label, value):
    return dict(label=label, value=value)


def item(key, title, status, summary, guide, facts):
    return dict(id=key, title=title, status=status, summary=summary, guide=guide, facts=facts)


def _charger(c, live, blocked, when):
    state = c.get("state")
    title = text(c["label"]) if c.get("label") else text("Laadpaal", "Charger")
    status = "warn"
    if blocked:
        summary = text("Leestoegang nodig", "Read access needed")
        guide = text(
            "Controleer de API-toegang bij Huis. Laat de koppeling met Joulo staan.",
            "Check API access under Home. Keep the Joulo connection in place.",
        )
    elif not c:
        summary = text("Nog niet gekoppeld", "Not linked yet")
        guide = text(
            "Koppel de laadpaal bij Instellingen → Huis. Kies alleen lezen.",
            "Link the charger under Settings → Home. Choose read-only access.",
        )
    elif not live:
        summary = (
            text("Storing gemeld", "Fault reported")
            if state == "fault"
            else text("Waarschuwing van de laadpaal", "Charger warning")
            if c.get("warning")
            else text("Geen actuele meting", "No current reading")
        )
        guide = text(
            "Bekijk de status op de laadpaal en controleer de lokale verbinding.",
            "Check the charger status and its local connection.",
        )
    else:
        status = "ok"
        summary = {
            "charging": text("Aan het laden", "Charging"),
            "connected": text("Aangesloten", "Plugged in"),
            "unplugged": text("Geen auto aangesloten", "Unplugged"),
        }[state]
        guide = text(
            "EMS leest het laadvermogen en de kabelstatus. De laadpaal houdt de regie over "
            "de stroomlimiet.",
            "EMS reads power and cable status. The charger manages its own current limit.",
        )
    facts = [fact(text("Laatste meting", "Last reading"), when(c.get("observed_at")))]
    if live:
        facts.append(
            fact(text("Laadvermogen", "Charging power"), number(c.get("power_w"), " W", 0))
        )
        if c.get("session_wh") is not None:
            facts.append(
                fact(text("Deze sessie", "This session"), number(c["session_wh"] / 1000, " kWh", 2))
            )
        if c.get("phase_count"):
            facts.append(
                fact(text("Fasen laadpaal", "Charger phases"), text(str(c["phase_count"])))
            )
    return item("charger", title, status, summary, guide, facts)


def _battery(data, soc, level, when):
    source = text(soc["source_label"]) if soc.get("source_label") else text("Handmatig", "Manual")
    if level is not None:
        status = "ok"
        summary = text(f"{level:.0f}% · {source['nl']}", f"{level:.0f}% · {source['en']}")
        guide = text(
            "EMS gebruikt deze stand om te berekenen hoeveel energie je nog nodig hebt.",
            "EMS uses this level to estimate the energy you still need.",
        )
    elif not data["enabled"] or data.get("paused_for_away"):
        status = "wait"
        summary = text("Laadadvies staat uit of is gepauzeerd", "Advice is off or paused")
        guide = text(
            "Zodra je laadadvies actief is, kan EMS de accustand controleren.",
            "EMS can check the battery level once charging advice is active.",
        )
    else:
        status = "warn"
        summary = (
            text("Accustand verouderd", "Outdated battery level")
            if soc.get("stale") or data.get("vehicle_issue") == "expired"
            else text("Accustand ontbreekt", "Battery level missing")
        )
        guide = text(
            "Controleer de autobron of vul de actuele accustand in bij Auto.",
            "Check the vehicle source or enter the current level under Car.",
        )
    facts = []
    if soc:
        facts = [
            fact(text("Bron", "Source"), source),
            fact(text("Laatste invoer", "Last update"), when(soc.get("anchor_ts"))),
        ]
    vehicle = data.get("tibber_vehicle")
    if vehicle and status == "warn":
        guide = text(
            "Controleer je Tibber-koppeling bij Instellingen → Auto en laden.",
            "Check your Tibber connection in Settings → Car and charging.",
        )
        if vehicle["status"] == "older":
            guide = text(
                "Je auto kan slapen. EMS wacht op een nieuwe stand van Tibber.",
                "Your car may be asleep. EMS is waiting for a new level from Tibber.",
            )
        if vehicle.get("pct") is not None:
            facts = [
                fact(text("Laatst bekend", "Last known"), number(vehicle["pct"], "%", 0)),
                fact(text("Tibber-contact", "Tibber contact"), when(vehicle["reported_at"])),
            ]
    return item("battery", text("Auto-accu", "Car battery"), status, summary, guide, facts)


def _meters(power, configured, last):
    facts = [
        fact(text("Netaansluiting", "Grid"), number(power.get("grid"), " W", 0)),
        fact(text("Autometer", "Car meter"), number(power.get("ev"), " W", 0)),
    ]
    wh, measured = last.get("charger_wh"), last.get("homewizard_wh")
    mismatch = (
        wh is not None
        and not last.get("partial")
        and measured is not None
        and not agrees(wh, measured)
    )
    if mismatch:
        facts += [
            fact(
                text("Laatste sessie · laadpaal", "Last session · charger"),
                number(wh / 1000, " kWh", 2),
            ),
            fact(text("Autometer", "Car meter"), number(measured / 1000, " kWh", 2)),
        ]
    if not configured:
        summary = text("Autometer ontbreekt", "Car meter missing")
    elif mismatch:
        summary = text("Laatste sessie wijkt af", "Last session differs")
    elif "ev" not in power or "grid" not in power:
        summary = (
            text("Geen actuele autometing", "No fresh car reading")
            if "ev" not in power
            else text("Geen actuele netmeting", "No fresh grid reading")
        )
    else:
        return item(
            "meter",
            text("HomeWizard"),
            "ok",
            text("Net en auto meten", "Grid and car reporting"),
            text(
                "Ook 0 W is een meting. EMS telt het laadvermogen niet dubbel.",
                "Zero watts is also a reading. EMS avoids counting car power twice.",
            ),
            facts,
        )
    return item(
        "meter",
        text("HomeWizard"),
        "warn",
        summary,
        text(
            "Controleer bij Huis of de autometer alleen de laadpaal meet. Zonder "
            "betrouwbare meting kan EMS de kosten niet vergelijken.",
            "Under Home, check that the car meter measures only the charger. EMS needs "
            "reliable data to compare costs.",
        ),
        facts,
    )


def _balance(settings, c, requested_ma):
    configured = settings.get("house.charger_load_balancing") is True
    active = c.get("home_limit")
    fuse = settings.get("control.grid_fuse")
    if fuse == "custom":
        rating = number(settings.get("control.grid_limit_w"), " W", 0)
    elif fuse and fuse != "unset":
        rating = text(fuse.replace("x", " × ") + " A")
    else:
        rating = text("Niet bevestigd", "Unconfirmed")
    facts = [fact(text("Hoofdzekering", "Main fuse"), rating)]
    if settings.get("ev.circuit_a"):
        facts.append(
            fact(
                text("Laadgroep per fase", "Circuit per phase"),
                number(settings["ev.circuit_a"], " A", 0),
            )
        )
    else:
        facts.append(fact(text("Laadgroep per fase", "Circuit per phase"),
                          text("Niet bevestigd", "Unconfirmed")))
    if c and requested_ma is not None:
        facts.append(fact(text("Gevraagd", "Requested"), number(requested_ma / 1000, " A")))
    if c.get("limit_ma") is not None:
        facts.append(
            fact(text("Actuele limiet", "Current limit"), number(c["limit_ma"] / 1000, " A"))
        )
    if active == "confirmed" and configured:
        status, summary = "ok", text("Laadpaal begrenst nu", "Charger is limiting now")
    elif active:
        status, summary = "warn", text("Controleer de huisinstelling", "Check the home setting")
    elif configured and not c:
        status, summary = "wait", text("Wacht op de laadpaal", "Waiting for charger")
    elif configured:
        status, summary = (
            "wait",
            text("Ingesteld, geen beperking gezien", "Configured, no limit observed"),
        )
    else:
        status, summary = "wait", text("Niet ingesteld in EMS", "Not configured in EMS")
    return item(
        "balance",
        text("Load balancing"),
        status,
        summary,
        text(
            "Controleer bij Huis of de instelling klopt. Alleen een melding van de "
            "laadpaal bevestigt dat hij nu begrenst. EMS past geen limieten aan.",
            "Check the setting under Home. Only the charger can confirm active limiting. "
            "EMS never adjusts these limits.",
        ),
        facts,
    )


def _instant(value):
    try:
        dt = datetime.fromisoformat(value)
        return dt.astimezone(UTC) if dt.utcoffset() is not None else None
    except (ValueError, TypeError, OverflowError):
        return None


def _settlement(report, last):
    # Both records must identify the same completed session, including its energy.
    end = _instant(last.get("end"))
    if not end or last.get("partial") or last.get("charger_wh") is None:
        return {}
    matches = [
        r
        for m in report.get("months", [])
        for r in m.get("sessions", [])
        if _instant(r.get("end")) == end and r.get("charger_wh") == last["charger_wh"]
    ]
    return matches[0] if len(matches) == 1 else {}


def _joulo(report, last, row, active, when):
    state = row.get("state")
    status = report.get("status")
    verdict = "wait"
    summary = text("Wacht op een afgeronde sessie", "Waiting for a completed session")
    guide = text(
        "Na het loskoppelen vergelijkt EMS de laadpaal, de autometer en Joulo. Een "
        "ontbrekende vergoeding blijft onbekend.",
        "After unplugging, EMS compares charger, car meter and Joulo. Missing "
        "reimbursement stays unknown.",
    )
    if status in ("offline", "configuration"):
        verdict = "warn"
        summary = text("Joulo niet bereikbaar", "Joulo unavailable")
        guide = text(
            "Controleer de Joulo-koppeling. Dit zegt niets over het laden zelf.",
            "Check the Joulo connection. This does not indicate a charging fault.",
        )
    elif status in (None, "unlinked"):
        summary = text("Geen Joulo-rapport gekoppeld", "No Joulo report linked")
    elif active:
        summary = text("Wacht op loskoppelen", "Waiting for unplug")
    elif state in ("mismatch", "ambiguous", "incomplete"):
        verdict = "warn"
        summary = text("Sessie niet bevestigd", "Session not confirmed")
        guide = text(
            "Bekijk de laatste sessie bij Laadkosten. De metingen verschillen of zijn onvolledig.",
            "Review the last session under Charging costs. Readings differ or are incomplete.",
        )
    elif (
        status == "online"
        and state in ("matched", "mixed", "excluded")
        and row.get("fee") is not None
    ):
        verdict = "ok"
        summary = {
            "matched": text("Laatste sessie bevestigd", "Last session verified"),
            "mixed": text("Deels vergoed", "Partly eligible"),
            "excluded": text("Geen vergoeding van toepassing", "Not eligible"),
        }[state]
    elif last:
        summary = text("Wacht op de afrekening", "Awaiting settlement")
    facts = []
    if last:
        facts.append(fact(text("Laatste sessie", "Last session"), when(last.get("end"))))
        for key, label in [
            ("charger_wh", text("Laadpaal", "Charger")),
            ("homewizard_wh", text("HomeWizard")),
            ("joulo_wh", text("Joulo")),
        ]:
            value = last.get(key)
            if value is None:
                value = row.get(key)
            facts.append(
                fact(label, number(value / 1000 if value is not None else None, " kWh", 2))
            )
        fee = row.get("fee") if status == "online" else None
        facts.append(
            fact(
                text("ERE · geschat", "ERE · estimate"),
                number(fee / 100 if fee is not None else None, " €", 2),
            )
        )
    return item("joulo", text("Joulo · ERE"), verdict, summary, guide, facts)


def _session(c, last, row, active, when, online):
    if active:
        title = text("Huidige laadsessie", "Current session")
        guide = text(
            "De laadpaal meet de geleverde energie. De accustand komt apart van de auto of "
            "je eigen invoer.",
            "The charger measures energy delivered. Battery level comes separately from "
            "the car or your input.",
        )
        wh = c.get("session_wh")
        facts = [
            fact(text("Vermogen", "Power"), number(c.get("power_w"), " W", 0)),
            fact(
                text("Geladen", "Delivered"),
                number(wh / 1000 if wh is not None else None, " kWh", 2),
            ),
        ]
        return item("session", title, "wait", when(c.get("observed_at")), guide, facts)
    if last:
        cost = row.get("cost")
        fee = row.get("fee") if online else None
        net = cost - fee if cost is not None and fee is not None else None
        wh = last.get("charger_wh")
        facts = [
            fact(
                text("Geladen", "Delivered"),
                number(wh / 1000 if wh is not None else None, " kWh", 2),
            )
        ]
        for label, amount in [
            (text("Stroom", "Energy cost"), cost),
            (text("ERE", "ERE"), fee),
            (text("Netto", "Net"), net),
        ]:
            facts.append(fact(label, number(amount / 100 if amount is not None else None, " €", 2)))
        return item(
            "session",
            text("Laatste laadsessie", "Last session"),
            "wait" if net is None else "ok",
            when(last.get("end")),
            text(
                "Schatting voor de auto. Een streepje betekent dat er nog geen betrouwbaar "
                "bedrag is. De vergelijking met Tibber gaat over het hele huis.",
                "Car estimates only. A dash means no reliable amount yet. The Tibber "
                "comparison covers the whole home.",
            ),
            facts,
        )
    return item(
        "session",
        text("Je eerste laadsessie", "Your first session"),
        "wait",
        text("Voor vertrek", "Before departure"),
        text(
            "Kies hetzelfde vertrek en doel in EMS en Tibber. Laat de kabel tot vertrek zitten.",
            "Use the same departure and target in EMS and Tibber. Stay connected until departure.",
        ),
        [
            fact(
                text("Voor het laden", "Before charging"), text("Proefplan maken", "Record trial")
            ),
            fact(
                text("Tijdens laden", "While charging"),
                text("Meters vergelijken", "Compare meters"),
            ),
            fact(
                text("Na loskoppelen", "After unplugging"), text("Joulo controleren", "Check Joulo")
            ),
        ],
    )


def _trial(data, declared, level):
    trial = data.get("parallel") or {}
    profile = trial.get("profile")
    rows = [
        r
        for r in trial.get("sessions", [])
        if not profile or (r.get("matched") and 0 <= r.get("age_days", -1) < profile["days"])
        if not r.get("reason")
        and r.get("measured_eur") is not None
        and r.get("planned_eur") is not None
    ]
    rows.sort(
        key=lambda r: _instant(r.get("departure")) or datetime.min.replace(tzinfo=UTC), reverse=True
    )
    rows = rows[:3]
    facts = [fact(text("Vergelijkbare ritten", "Comparable trips"), text(f"{len(rows)} / 3"))]
    if rows:
        measured = sum(r["measured_eur"] for r in rows)
        planned = sum(r["planned_eur"] for r in rows)
        facts.extend(
            [
                fact(text("Huis met Tibber", "Home with Tibber"), number(measured, " €", 2)),
                fact(text("EMS · proefplan", "EMS · simulation"), number(planned, " €", 2)),
                fact(
                    text("Tibber − EMS · schatting", "Tibber − EMS · estimate"),
                    number(round(measured - planned, 2), " €", 2),
                ),
            ]
        )
    verdict = "wait"
    guide = text(
        "Laat de auto aangesloten tot vertrek. EMS vergelijkt maximaal drie recente, "
        "vergelijkbare ritten zonder ERE. Positief betekent dat het proefplan goedkoper was.",
        "Stay plugged in until departure. EMS compares up to three recent comparable trips "
        "before ERE. A positive difference means the trial plan cost less.",
    )
    if not declared:
        summary = text("Slim laden niet bevestigd", "Smart charging unconfirmed")
        guide = text(
            "Gebruik je Slim laden via Tibber? Bevestig dit bij Instellingen → Auto. EMS "
            "kan de instelling in Tibber niet uitlezen.",
            "Using Tibber Smart Charging? Confirm under Settings → Car. EMS cannot read "
            "this setting from Tibber.",
        )
    elif (
        not data["enabled"]
        or data.get("paused_for_away")
        or (data.get("skip_today") or {}).get("active")
    ):
        summary = text("Laadadvies niet actief", "Advice inactive")
        guide = text(
            "De vergelijking wacht tot het laadadvies weer actief is.",
            "Comparison resumes when advice is active again.",
        )
    elif level is None:
        summary = text("Actuele accustand nodig", "Current battery level needed")
    elif not (data.get("plan") or {}).get("deadlines"):
        summary = text("Geen vertrekdoel", "No departure goal")
        guide = text(
            "Stel je vertrektijd en doel in bij Auto en controleer ze ook in Tibber.",
            "Set the departure time and goal under Car and check them in Tibber too.",
        )
    elif not (data.get("soc") or {}).get("source_label") or trial.get("source") == "manual":
        verdict, summary = "warn", text("Automatische accustand nodig", "Automatic reading needed")
        guide = text(
            "Een handmatige stand helpt bij het plannen. Koppel voor de proef een "
            "automatische autobron bij Auto.",
            "A manual level helps with planning. Link an automatic source under Car for the trial.",
        )
    elif trial.get("fuse") in (None, "unset"):
        verdict, summary = "warn", text("Bevestig de hoofdzekering", "Confirm the main fuse")
        guide = text(
            "Controleer de aansluiting bij Mijn huis voordat je plannen vergelijkt.",
            "Check the connection under My home before comparing plans.",
        )
    elif len(rows) == 3:
        verdict, summary = "ok", text("Drie ritten vergeleken", "Three trips compared")
    elif trial.get("tracking"):
        summary = text("Proefplan vastgelegd", "Trial plan recorded")
    else:
        summary = text(f"{len(rows)} van 3 ritten vergeleken", f"{len(rows)} of 3 trips compared")
    if declared and profile:
        facts[0:1] = [
            fact(text("Vergelijkbare vertrekken", "Comparable departures"),
                 text(f"{profile['comparable']} / {profile['review_minimum']}")),
            fact(text("Profielmetingen", "Profile readings"),
                 text(f"{profile['samples']} / {profile['minimum']}")),
        ]
        if rows:
            facts.insert(2, fact(text("Recente ritten voor kosten", "Recent trips priced"),
                                 text(str(len(rows)))))
        verdict = "ok" if profile["review"] else "wait"
        summary = text("Genoeg gegevens" if profile["review"] else "Nog aan het meten",
                       "Enough data" if profile["review"] else "Still collecting data")
        if capture := trial.get("capture"):
            summary, guide = capture["summary"], capture["guide"]
            if capture["code"] in ("meter", "fuse", "access", "reader", "source", "link",
                                    "charger", "counter", "error",
                                    "departure", "disabled"):
                verdict = "warn"
            elif capture["code"] != "saved":
                verdict = "wait"
    check = item("trial", text("EMS en Tibber", "EMS and Tibber"), verdict, summary, guide, facts)
    return check, len(rows)


def installation_check(data, settings, cache, now, zone, *, requested_ma=None):
    def when(stamp):
        instant = _instant(stamp)
        if not instant:
            return text("—")
        dt = instant.astimezone(zone)
        return text(dt.strftime("%d-%m · %H:%M"), dt.strftime("%d %b · %H:%M"))

    c = data.get("charger") or {}
    report = data.get("charging_costs") or {}
    blocked = report.get("access") == "blocked" or (data.get("parallel") or {}).get(
        "needs_read_only"
    )
    age = c.get("age_s")
    live = (
        not blocked
        and not c.get("warning")
        and age is not None
        and 0 <= age < MAX_AGE
        and c.get("state") in ("charging", "connected", "unplugged")
    )
    active = live and (
        c["state"] == "charging" or (c["state"] == "connected" and c.get("session_wh"))
    )
    last = (c.get("recent") or [{}])[0]
    row = _settlement(report, last)
    power, _, at = readings(cache, c if live else {}, [], now)
    soc = data.get("soc") or {}
    level = None if soc.get("stale", True) else soc.get("soc_pct")
    declared = bool(settings.get("ev.tibber_smart_charging"))
    meter = bool(str(settings.get("meters.car_ip") or "").strip())
    trial, comparisons = _trial(data, declared, level)
    items = [
        _charger(c, live, blocked, when),
        _battery(data, soc, level, when),
        _meters(power, meter, last),
        _balance(settings, c if live else {}, requested_ma),
        _joulo(report, last, row, active, when),
        trial,
    ]
    session = _session(c, last, row, active, when, report.get("status") == "online")
    capture = (data.get("parallel") or {}).get("capture")
    unconfirmed = declared and "ev.circuit_a" in settings and not settings["ev.circuit_a"]
    if unconfirmed:
        balance = next((i for i in items if i["id"] == "balance"), None)
        if balance and balance["status"] != "warn":
            balance.update(status="wait",
                           summary=text("Laadgroep onbekend", "Charger circuit unknown"),
                           guide=text("Controleer de laadgroep per fase bij Mijn huis.",
                                      "Check the charger circuit current per phase in My home."))
    setup = ((data.get("parallel") or {}).get("learning") or {}).get("setup")
    if declared and setup and setup["code"] != "circuit":
        balance = next((i for i in items if i["id"] == "balance"), None)
        if balance and balance["status"] != "warn":
            balance.update(status="wait", summary=setup["summary"], guide=setup["guide"])
    issue = next((i for i in items if i["status"] == "warn"), None)
    if issue:
        target, heading, hint = issue["id"], issue["summary"], issue["guide"]
    elif capture:
        target, heading, hint = "trial", capture["summary"], capture["guide"]
    elif (
        not declared
        or not data["enabled"]
        or level is None
        or not (data.get("plan") or {}).get("deadlines")
        or (data.get("skip_today") or {}).get("active")
    ):
        target, heading, hint = "trial", trial["summary"], trial["guide"]
    elif not active and comparisons:
        target = "trial"
        heading = trial["summary"]
        hint = text(
            "Bekijk de geschatte kosten van het hele huis, zonder ERE.",
            "Compare estimated costs for the whole home before ERE.",
        )
    elif c.get("state") == "unplugged":
        target = "session"
        heading = text("Klaar voor de volgende rit", "Ready for the next trip")
        hint = text(
            "Sluit de auto aan om de volgende sessie te volgen.",
            "Plug in to follow the next session.",
        )
    elif not (data.get("parallel") or {}).get("tracking"):
        target = "session"
        heading = text("Nog geen proefplan vastgelegd", "No trial recorded yet")
        hint = text(
            "EMS heeft voor deze rit nog geen plan om mee te vergelijken. "
            "Tibber kan gewoon blijven laden.",
            "EMS has no trial plan to compare for this trip yet. Tibber can keep charging.",
        )
    else:
        target = "session"
        heading = text("Je hoeft nu niets te doen", "Nothing to do right now")
        hint = text(
            "Laat de kabel tot vertrek zitten. EMS kan dan de metingen met het proefplan "
            "vergelijken.",
            "Stay plugged in until departure so EMS can compare readings with the trial plan.",
        )
    model = by_id(settings.get("ev.car_id") or "")
    deadline = next(iter((data.get("plan") or {}).get("deadlines", [])), None)
    watts = c.get("power_w") if live else None
    ttl = min(90, MAX_AGE - age if live else 90, 90 - (now - at).total_seconds() if at else 90)
    return dict(
        checked_at=now.isoformat(),
        valid_for=ttl,
        night=not 7 <= now.astimezone(zone).hour < 19,
        vehicle=text(f"{model.brand} {model.model}") if model else text("Jouw auto", "Your car"),
        connection=c["state"] if live else "unknown",
        declared=declared,
        circuit_unconfirmed=unconfirmed,
        items=items,
        target=target,
        session=session,
        heading=heading,
        hint=hint,
        metrics=[
            fact(text("Accu", "Battery"), number(level, "%", 0)),
            fact(
                text("Laadpaal", "Charger"),
                number(watts / 1000 if watts is not None else None, " kW"),
            ),
            fact(text("Doel", "Goal"), number(deadline["min_pct"] if deadline else None, "%", 0)),
        ],
        departure=when(deadline["ready_by"]) if deadline else None,
    )
