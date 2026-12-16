"""One local battery day, shared by web and iOS. Never infer a decision from a meter."""

from datetime import UTC, datetime, timedelta
from math import isfinite

from ems.control.override_must_charge import AUDIT_CANCEL, AUDIT_END, AUDIT_START
from ems.web.goal_progress import AUDIT_CHANGE

QUARTER = timedelta(minutes=15)


def instant(value):
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.astimezone(UTC) if stamp.tzinfo else None
    except (ValueError, TypeError):
        return None


def number(value):
    return value if isinstance(value, (float, int)) and isfinite(value) else None


def solar_revision(rows, start, until):
    """Compare only like-for-like future quarters across two actual forecast issues."""
    issues = {}
    for row in rows:
        at, target = instant(row["issued_at"]), instant(row["target_start"])
        watts = number(row["expected_w"])
        if at and target and at <= until and target >= at and watts is not None:
            issues.setdefault(at, {})[target] = watts
    if len(issues) < 2:
        return None
    new = max(issues)
    if new < start:
        return None
    for old in sorted(issues):
        if old >= new:
            break
        common = issues[old].keys() & issues[new].keys()
        if len(common) < 4:
            continue
        before, after = [sum(issues[t][k] for k in common) / 4000 for t in (old, new)]
        if abs(after - before) >= max(0.25, before * 0.1):
            return new, before, after, len(common)
    return None


def evening_pattern(rows, start, zone):
    """Compare like hours on the previous four matching local weekdays.

    Only complete, well-covered intervals count. Never substitute total load
    (which can include an EV) or the planner's forecast for an observation.
    """
    today = start.astimezone(zone).date()
    days = {}
    for row in rows:
        at = instant(row.get("slot_start"))
        watts = number(row.get("mean_non_ev_load_w"))
        if at is None or watts is None or watts < 0 or row.get("flags"):
            continue
        local = at.astimezone(zone)
        if (today - local.date()).days not in (7, 14, 21, 28):
            continue
        if (number(row.get("coverage")) or 0) < 0.75 or local.minute % 15:
            continue
        days.setdefault(local.date(), {})[local.hour * 4 + local.minute // 15] = watts
    pairs = []
    for buckets in days.values():
        midday = [buckets[k] for k in range(48, 60) if k in buckets]
        evening = [buckets[k] for k in range(68, 80) if k in buckets]
        if len(midday) == len(evening) == 12:
            pairs.append((sum(midday), sum(evening)))
    if len(pairs) < 2:
        return None
    return {
        "days": len(pairs),
        "higher": sum(pm > noon for noon, pm in pairs),
        "midday_kwh": round(sum(a for a, _ in pairs) / (4000 * len(pairs)), 2),
        "evening_kwh": round(sum(b for _, b in pairs) / (4000 * len(pairs)), 2),
    }


def shift_example(slots, first_minute):
    """One hour of constant grid demand, starting at or after the next quarter."""
    starts = {}
    for minute in slots:
        if minute < first_minute:
            continue
        prices = [slots.get(minute + offset, {}).get("price") for offset in range(0, 60, 15)]
        if None not in prices:
            starts[minute] = sum(prices) / 4
    # No forward fill across missing prices or a site's midnight.
    first = min(starts, default=None)
    if first is None or first - first_minute >= 15:
        return None
    later = [m for m in starts if m >= first + 60]
    if not later:
        return None
    best = min(later, key=starts.get)
    return {
        "first": slots[first]["time"], "later": slots[best]["time"],
        "first_rate": starts[first], "later_rate": starts[best],
    }


def build_day(
    *,
    start,
    end,
    zone,
    now,
    language,
    actual,
    prices,
    plan,
    audits,
    history,
    forecasts,
    observations=(),
    manual=False,
    advice=False,
):
    """Timestamps are ordered by elapsed time, including on 23/25-hour days."""
    nl = language == "nl"

    def tr(dutch, english):
        return dutch if nl else english

    def clock(dt):
        local = dt.astimezone(zone)
        ambiguous = local.replace(fold=0).utcoffset() != local.replace(fold=1).utcoffset()
        return local.strftime("%H:%M %Z" if ambiguous else "%H:%M")

    def minutes(dt):
        return int((dt - start).total_seconds() // 60)

    def dec(n):
        txt = f"{n:.1f}"
        return txt.replace(".", ",") if nl else txt

    def tariff(n):
        return dec(100 * n) + " ct/kWh"

    def quarter(dt):
        return start + (dt - start) // QUARTER * QUARTER

    current = start <= now < end
    if not current:
        plan = None
    graph = (plan or {}).get("graph", {})
    by_price = {p.start.astimezone(UTC): number(p.eur_per_kwh) for p in prices}
    slots = {}
    stamps = set()
    events = []
    goal = graph.get("charge_goal")
    paused = plan and plan["status"] in ("paused_safely", "data_stale")
    allowed = current and plan and not manual and not paused and plan["current_action"] != "paused"
    duration = minutes(end)
    for m in range(0, duration, 15):
        at = start + timedelta(minutes=m)
        slots[m] = {
            "minute": m,
            "time": clock(at),
            "price": by_price.get(at),
            "soc": None,
            "kind": "missing",
            "action": None,
        }

    first_minute = (now - start).total_seconds() / 60 if current else 0
    shift = shift_example(slots, first_minute)

    def event(at, kind, icon, title, why, detail="", target=None, measured=None):
        if at is None or not start <= at < end:
            return
        minute = minutes(at)
        stamps.add(minute)
        events.append(
            {
                "minute": minute,
                "time": clock(at),
                "kind": kind,
                "icon": icon,
                "title": title,
                "why": why,
                "detail": detail,
                "target": target,
                "measured": measured,
            }
        )

    def point(at, soc, kind, action):
        if start <= at < end:
            m = minutes(at)
            slots[m] = {
                "minute": m,
                "time": clock(at),
                "price": by_price.get(quarter(at)),
                "soc": number(soc),
                "kind": kind,
                "action": action,
            }

    descriptions = {
        "solar_charge": (
            tr("Laden met zon", "Solar charging"),
            tr(
                "Je zonnepanelen leverden meer dan je huis nodig had.",
                "Your panels produced more than your home needed.",
            ),
        ),
        "grid_charge": (
            tr("Laden uit het net", "Charging from the grid"),
            tr(
                "De meeste laadstroom kwam van het net.",
                "Most of the charging power came from the grid.",
            ),
        ),
        "discharge": (
            tr("De batterij leverde stroom", "The battery supplied power"),
            tr("Je gebruikte opgeslagen energie.", "Stored energy was used."),
        ),
        "idle": (
            tr("Batterij in rust", "Battery idle"),
            tr(
                "De meter zag weinig of geen stroom van of naar de batterij.",
                "The meter saw little or no power going into or out of the battery.",
            ),
        ),
    }
    prev = None
    for at, soc, action in actual:
        if at >= min(end, now) or at < start:
            continue
        point(at, soc, "actual", action)
        if prev != (at - QUARTER, action):
            title, why = descriptions[action]
            event(
                at,
                "actual",
                action,
                title,
                why,
                tr(
                    "Gebaseerd op het gemiddelde vermogen in dit kwartier.",
                    "Based on the average power during this quarter hour.",
                ),
            )
        prev = (at, action)

    # A decision is not evidence that the hardware followed it.
    for row in audits:
        at = instant(row.get("ts"))
        if not at or at > now:
            continue
        data = row.get("detail") or {}
        if not isinstance(data, dict):
            continue
        category = row["category"]
        if category == "battery_decision":
            reason = str(data.get("reason", "")).lower()
            outcome = data.get("outcome")
            if outcome == "unconfirmed" or data.get("accepted") is False:
                event(
                    at,
                    "decision",
                    "warning",
                    tr("Opdracht niet bevestigd", "Command not confirmed"),
                    tr(
                        "EMS heeft geen bevestiging van de batterij ontvangen.",
                        "EMS did not receive confirmation from the battery.",
                    ),
                    tr(
                        "Kijk bij de metingen om te zien wat de batterij werkelijk deed.",
                        "Check the readings to see what the battery actually did.",
                    ),
                )
            elif outcome == "cap_reached" or data.get("charge_blocked_by_cap"):
                event(
                    at,
                    "decision",
                    "hold",
                    tr("Limiet bereikt", "Limit reached"),
                    tr(
                        "Door de ingestelde limiet kon EMS niet van stand wisselen.",
                        "A configured limit prevented a mode change.",
                    ),
                )
            elif outcome == "dwell":
                event(
                    at,
                    "decision",
                    "hold",
                    tr("Even wachten met wisselen", "Waiting to switch"),
                    tr(
                        "EMS voorkomt dat de batterij te snel van stand wisselt.",
                        "EMS avoids switching battery modes too quickly.",
                    ),
                )
            elif data.get("override_active") or data.get("override"):
                event(
                    at,
                    "decision",
                    "hold",
                    tr("Handmatige keuze", "Manual control"),
                    tr(
                        "Je eigen keuze ging voor op het automatische plan.",
                        "Your choice took priority over the automatic plan.",
                    ),
                )
            elif "spread below break-even" in reason:
                event(
                    at,
                    "decision",
                    "hold",
                    tr("Geen extra stroom inkopen", "No extra purchase"),
                    tr(
                        "Het prijsverschil was te klein om de laadverliezen terug te verdienen.",
                        "The price difference was too small to cover charging losses.",
                    ),
                )
            continue
        target = number(data.get("target_soc"))
        due = instant(data.get("deadline"))
        if not due or target is None:
            continue
        label = f"{target:g}% · {clock(due)}"
        if category == AUDIT_START:
            event(
                at,
                "decision",
                "goal",
                tr("Laaddoel ingesteld", "Charge target set"),
                label,
                target=target,
            )
        elif category == AUDIT_CHANGE:
            eta = instant(data.get("ready_at"))
            before = instant(data.get("previous_eta"))
            reason = data.get("reason")
            if data.get("state") == "risk":
                title = tr("Laaddoel in gevaar", "Charge target at risk")
                why = {
                    "price": tr("Te weinig tijd onder je prijsgrens.",
                                "Too little time within your price limit."),
                    "budget": tr("De daglimiet is bereikt.", "The daily limit was reached."),
                    "stalled": tr("Er was laden gepland, maar we maten geen laadvermogen.",
                                  "Charging was planned but no charging power was measured."),
                }.get(reason, tr("Je doel lijkt niet meer haalbaar.",
                                 "Your target may be out of reach."))
            elif data.get("state") == "adjusted":
                title = tr("Laadplan aangepast", "Charge plan adjusted")
                why = (tr("De batterij laadde langzamer dan verwacht.",
                          "The battery charged more slowly than expected.")
                       if reason == "slow" else
                       tr("De batterij liep achter op het eerste plan.",
                          "The battery fell behind the original plan."))
            else:
                title = tr("Laadplan op schema", "Charging on track")
                why = tr("Je doel lijkt haalbaar.", "Your target looks achievable.")
            if eta:
                why += tr(f" Verwacht rond {clock(eta)}.", f" Expected around {clock(eta)}.")
            if before and (not eta or clock(before) != clock(eta)):
                label += tr(f" · Eerder verwacht om {clock(before)}",
                            f" · Previously expected at {clock(before)}")
            event(at, "decision", "goal", title, why, label,
                  target=target, measured=number(data.get("soc_pct")))
        elif category == AUDIT_CANCEL:
            event(
                at, "decision", "goal", tr("Laaddoel geannuleerd", "Charge target cancelled"), label
            )
        elif category == AUDIT_END:
            # A late restart may settle an old request. Never pass a later SoC off as the
            # charge measured at the deadline.
            soc = number(data.get("soc_pct"))
            timed = data.get("cause") == "deadline"
            if timed and not 0 <= (at - due).total_seconds() <= 120:
                soc = None
            if soc is None:
                title = tr("Uitkomst onbekend", "Result unknown")
                why = tr(
                    "Geen betrouwbare meting bij het einde van je laaddoel.",
                    "No reliable reading near the end of your request.",
                )
            else:
                title = (
                    tr("Doel bereikt", "Target reached")
                    if soc >= target
                    else tr("Doel gemist", "Target missed")
                )
                why = tr(
                    f"{soc:g}% gemeten bij afloop. Je vroeg {target:g}%.",
                    f"Measured {soc:g}% at the end. You requested {target:g}%.",
                )
            warning = str(data.get("warning") or "")
            extra = ""
            if soc is not None and soc < target:
                extra = tr(
                    "EMS heeft geen precieze oorzaak vastgelegd.",
                    "EMS did not record an exact cause.",
                )
                if warning.startswith("Prijsplafond"):
                    extra = tr(
                        "Volgens het laatste plan was er te weinig tijd onder je prijsgrens.",
                        "The last plan had too little time below your price limit.",
                    )
                elif warning.startswith("Batterijvermogen"):
                    extra = tr(
                        "Met het beschikbare laadvermogen was er te weinig tijd.",
                        "There was too little time at the available charging power.",
                    )
                elif warning.startswith(("Dagplafond", "Cycle-budget", "Dagteller")):
                    extra = tr(
                        "De daglimiet beperkte het laden.", "The daily limit restricted charging."
                    )
            stamp = due if timed else at
            if soc is not None and start <= stamp < end:
                # The end reading is more specific than the average of that quarter.
                point(stamp, soc, "actual", None)
            event(stamp, "outcome", "goal", title, why, extra, target, soc)

    # A changed plan can keep the same device mode. Compare recorded commitments for
    # the same deadline, never different nights or the resident's own target.
    last = None
    for row in history:
        at, due = instant(row.get("ts")), instant(row.get("deadline"))
        target = number(row.get("target_soc"))
        if not at or at > now or not due or target is None or at >= due:
            continue
        if last and last[0] == due and abs(last[1] - target) >= 1:
            event(
                at,
                "decision",
                "change",
                tr("EMS heeft het plan aangepast", "EMS revised the plan"),
                tr(
                    f"Het geplande niveau voor {clock(due)} veranderde van "
                    f"{last[1]:g}% naar {target:g}%.",
                    f"The plan for {clock(due)} changed from {last[1]:g}% to {target:g}%.",
                ),
                tr(
                    "Dit is het doel van het automatische plan.",
                    "This is the automatic plan target.",
                ),
            )
        last = due, target

    revision = solar_revision(forecasts, start, min(now, end))
    if revision:
        stamp, before, after, count = revision
        event(
            stamp,
            "decision",
            "sun",
            tr("Minder zon verwacht", "Less solar expected")
            if after < before
            else tr("Meer zon verwacht", "More solar expected"),
            tr(
                f"De verwachte opbrengst veranderde van {dec(before)} naar {dec(after)} kWh.",
                f"Expected solar output changed from {dec(before)} to {dec(after)} kWh.",
            ),
            tr(
                f"De vergelijking gaat over dezelfde {count} kwartieren. De "
                f"werkelijke opbrengst kan afwijken.",
                f"Both forecasts cover the same {count} quarters. Actual output can differ.",
            ),
        )

    if current and plan:
        soc = number(plan.get("current_soc_pct"))
        if not paused and soc is not None:
            point(now, soc, "actual", None)
        if manual or not allowed:
            why = (
                tr("Je handmatige keuze heeft nu voorrang.", "Your manual choice takes priority.")
                if manual
                else tr("Er is nog geen betrouwbaar plan.", "No reliable plan is available yet.")
            )
            event(now, "decision", "hold", tr("Planning gepauzeerd", "Planning paused"), why)
        elif soc is not None and soc <= plan.get("reserve_soc_pct", -1):
            event(
                now,
                "actual",
                "hold",
                tr("Op de reserve", "At reserve"),
                tr(
                    "De batterij zit op of onder de ingestelde reserve.",
                    "The battery is at or below your reserve.",
                ),
            )

    if allowed:
        kind = "advice" if advice else "planned"
        blocks = graph.get("planned_actions", [])
        actions = {}
        for block in blocks:
            a, b = instant(block["start"]), instant(block["end"])
            if not a or not b or b <= now or a >= end:
                continue
            act = block["action"]
            t = max(now, a)
            price = by_price.get(quarter(t))
            current_price = by_price.get(quarter(now))
            later = [p for k, p in by_price.items() if b <= k < end and p is not None]
            for m in range(max(0, minutes(a)), min(duration, minutes(b)), 15):
                actions[m] = act
            if act == "grid_charge":
                title = tr("Laden uit het net", "Charge from the grid")
                why = tr("Zo is er later stroom beschikbaar.", "This stores electricity for later.")
                if price is not None and later and price + 0.005 < max(later):
                    why = tr(
                        f"Stroom kost dan {tariff(price)}. Later vandaag loopt "
                        f"de prijs op tot {tariff(max(later))}.",
                        f"Power costs {tariff(price)} here. Later today it rises "
                        f"to {tariff(max(later))}.",
                    )
            elif act == "solar_charge":
                title = tr("Laden met zon", "Charge from solar")
                why = tr(
                    "Wat je huis overhoudt aan zonnestroom kan naar de batterij.",
                    "Surplus solar can go into the battery.",
                )
            elif act == "discharge":
                title = tr("Stroom voor je huis", "Power for your home")
                why = tr("Zo koop je minder stroom in.", "This reduces grid purchases.")
                if (
                    price is not None
                    and current_price is not None
                    and price > current_price + 0.005
                ):
                    why = tr(
                        f"Stroom is dan duurder dan nu. Je betaalt "
                        f"{tariff(price)} in plaats van {tariff(current_price)}.",
                        f"Grid power will cost {tariff(price)}, up from "
                        f"{tariff(current_price)} now.",
                    )
            elif act == "full_speed_discharge":
                title = tr("Stroom terugleveren", "Export electricity")
                why = tr(
                    "Het net krijgt de stroom die je huis niet nodig heeft.",
                    "The grid receives power your home does not use.",
                )
            elif act == "hold":
                title = tr("Stroom bewaren", "Keep stored energy")
                why = tr(
                    "De opgeslagen stroom blijft beschikbaar voor later.",
                    "Stored energy remains available for later.",
                )
            else:
                title = tr("Eerst eigen stroom", "Use your own power first")
                why = tr(
                    "Het net vult aan wat je huis tekortkomt.",
                    "The grid covers the remaining household demand.",
                )
            if t == now and "spread below break-even" in str(plan.get("current_reason")).lower():
                why = tr(
                    "Het prijsverschil is te klein om de laadverliezen terug te verdienen.",
                    "The price difference is too small to cover charging losses.",
                )
            until = tr("Tot morgen ", "Until tomorrow ") if b >= end else tr("Tot ", "Until ")
            event(t, kind, act, title, why, until + clock(b))
        # The projection gives end-of-quarter SoC. A timed request has a finer curve.
        for p in graph.get("forecast_soc", []):
            at = instant(p["ts"])
            if at and at + QUARTER > now and minutes(at + QUARTER) > minutes(now):
                point(at + QUARTER, p["soc_pct"], kind, actions.get(minutes(at)))
        if goal:
            for p in goal["points"]:
                at = instant(p["ts"])
                if at and at > now and minutes(at) > minutes(now):
                    point(at, p["soc_pct"], kind, actions.get(minutes(quarter(at))))

    if goal:
        due = instant(goal["deadline"])
        target = goal["target_soc_pct"]
        ready = (
            instant(goal["ready_at"])
            if allowed and not advice and goal["state"] == "planned"
            else None
        )
        if ready and (not due or not now <= ready <= due):
            ready = None
        begin = instant(goal["charge_start"]) if ready else None
        if begin and begin > now:
            event(
                begin,
                "planned",
                "goal",
                tr("Begin van het laden", "Charging starts"),
                tr(f"Om je doel van {target:g}% te halen.", f"To reach your {target:g}% target."),
            )
        if ready and due and ready <= due:
            event(
                ready,
                "planned",
                "goal",
                tr(f"{target:g}% verwacht", f"{target:g}% expected"),
                tr(
                    f"Volgens het plan blijft er {minutes(due) - minutes(ready)} "
                    f"minuten speling over.",
                    f"The plan leaves {minutes(due) - minutes(ready)} minutes to spare.",
                ),
            )
        why = {
            "met": tr("Je batterij heeft dit niveau al bereikt.", "Already at your target."),
            "limited": tr(
                "Het laden is beperkt. Je doel is onzeker.",
                "Charging is limited. Your target is uncertain.",
            ),
            "shortfall": tr(
                "Met dit plan haal je het doel waarschijnlijk niet.", "This plan may fall short."
            ),
            "watch_only": tr("EMS geeft alleen advies.", "Advice only."),
            "paused": tr("Het laden is gepauzeerd.", "Charging paused."),
        }.get(goal["state"], tr("Eindtijd nog onbekend.", "No estimate yet."))
        if ready:
            tomorrow = tr("morgen ", "tomorrow ") if ready >= end else ""
            why = tr("Verwacht rond ", "Expected around ") + tomorrow + clock(ready)
        if due:
            event(
                due,
                "goal",
                "goal",
                tr(f"Jouw laaddoel · {target:g}%", f"Your target · {target:g}%"),
                why,
                target=target,
            )
        goal = {
            "target": target,
            "due": clock(due),
            "next_day": due >= end,
            "status": why,
            "minute": minutes(due),
        }

    # Non-quarter events share a tariff, never a made-up measurement.
    for m in stamps - slots.keys():
        at = start + timedelta(minutes=m)
        point(at, None, "missing", None)
    if current and minutes(now) not in slots:
        point(now, None, "missing", None)
    return {
        "date": start.astimezone(zone).date().isoformat(),
        "pattern": evening_pattern(observations, start, zone),
        "shift": shift,
        "duration": duration,
        "now": minutes(now) if current else None,
        "points": [slots[k] for k in sorted(slots)],
        "events": sorted(events, key=lambda e: e["minute"]),
        "goal": goal,
    }
