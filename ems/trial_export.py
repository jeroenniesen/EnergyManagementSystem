"""Operator-only EV trial export. No settings, raw checkpoints or support logs."""

import csv
import io
import json
from decimal import Decimal

from ems.charge_profile import WINDOW, completed_sessions, profile
from ems.charging_review import _cents, evaluate, usable_sample
from ems.export_package import build_zip
from ems.household_review import stamp
from ems.rolling_trial import Outcome
from ems.tibber_trial import Candidate, Result

_DEPARTURE = (
    "start departure target start_pct level_at level_pct reached departure_status "
    "reason comparable profile_sample measured_kwh planned_kwh charger_kwh active_w "
    "efficiency_pct measured_eur planned_eur difference_eur quarter_count "
    "charge_estimate charge_actual "
    "measured_solar planned_solar revised_eur revised_solar home_end_pct "
    "revision_count revised_pauses phases revised_reason "
    "candidate_eur candidate_solar candidate_starts candidate_reason"
).split()
_SESSION = "start end charger_wh homewizard_wh".split()
_QUARTER = (
    "start end buy sell home_net_kwh measured_kwh planned_kwh measured_priced_kwh "
    "planned_priced_kwh measured_eur planned_eur"
).split()
_NOTES = """EMS – Hoe slim laden we? / Charging trial
28 dagen tot het exportmoment. Tijden in UTC. CSV met puntkomma en decimale komma.
De ingestelde laadregelaar is Tibber. EMS kent het Tibber-schema niet.
Een positief verschil is een geschat voordeel van het proefplan, geen besparing op je factuur.

vertrekken.csv – Alleen beoordeelde vertrekken van de huidige installatie.
Filter op comparable = 1. Tel gemeten netkosten (measured_eur) en geschatte
netkosten (planned_eur) apart op. Het verschil is gemeten min gepland.
Het gaat om huis en auto bij gelijk laadvolume, zonder ERE of Joulo.
Laatste accustand in de 15 minuten tot en met vertrek: confirmed / below / unknown.
Uitsluitingen: goal doel niet bevestigd, gap onvolledige meting, price tarief,
energy laadvolume, changed wijziging, limit netgrens, battery thuisaccu ontlaadde.
Leeg is onbekend of niet van toepassing. Geen match met de installatie? Dan zijn
er geen vertrekregels. Alleen een vooraf vastgelegd plan kan meetellen.

laadsessies.csv – Afgeronde laadpaalsessies, ook zonder vertrekplan. De onafhankelijke
meters in Wh niet optellen. Eén vertrek hoeft niet precies één sessie te zijn.
kwartieren.csv – Beschikbare oorspronkelijke intervallen, gekoppeld via departure.
Oudere of uitgesloten vertrekken kunnen details missen (quarter_count = 0).
buy/sell in EUR/kWh. home_net_kwh is zonder auto. *_priced_kwh is omgerekend
naar gelijk volume. Sommeer *_eur per vertrek en rond dan af op centen.
Afname en teruglevering kunnen binnen een kwartier wisselen.
charge_estimate en charge_actual zijn de geraamde en gemeten extra netkosten
voor de auto bij de respectieve laadvolumes, inclusief gemiste teruglevering.
Ze zijn onderdeel van de netrekening. Tel ze niet op bij het huisbedrag.
revised_eur en revised_solar gebruiken het bijgestelde plan bij hetzelfde laadvolume.
*_solar is eigen zon in kWh. home_end_pct is de laatste thuisaccumeting bij vertrek.
Het huisplan is gelijk gehouden, het verschil in eindvoorraad is dus nul.
revised_pauses telt onderbrekingen tussen laadvensters. Dit plan houdt het
faseprofiel vast. rolling.changes bevat de herzieningen, rolling.windows de
uiteindelijke vensters met begin, einde en watt. Bedragen in profile.evaluation
zijn centen. Vergelijk binnen rolling alleen dezelfde vertrekken.
validatie.json – Invoer voor de vergelijking, bewaarde laadvensters, metingen,
uitsluitingen en totalen in centen. Geen volledige herhaling van de optimalisatie.

candidate_eur en candidate_solar vergelijken de nieuwe laadplanning met dezelfde
huisbelasting en hetzelfde laadvolume. Filter op niet-lege candidate_eur voor
alle drie bedragen. candidate_starts telt laadstarts. Een leeg bedrag betekent
dat de proef ontbreekt of niet vergelijkbaar is. De thuisaccu blijft gelijk.
prognoses.csv – Indien beschikbaar, maximaal 14 dagen. Eerste prognose 15 tot
30 minuten vooraf. Vermogens in W. Vergelijk base_ en trial_ met load (huis
zonder auto) en solar. Voor huis alleen house_known=1, voor zon sun_known=1
en base_solar >= 100. Het gaat om gemiddelde absolute afwijking per kwartier.

English: UTC, decimal comma. Filter comparable=1. Difference = observed minus
simulated whole-home cost for equal charge volume. Sum interval costs per
departure before rounding to cents. Empty fields indicate missing or inapplicable
data. Sessions are independent. This supports comparison checks, not optimizer replay.
"""


def _time(value):
    try:
        return stamp(value).isoformat() if value else None
    except (TypeError, ValueError, OverflowError):
        return None


def _intervals(values, fields):
    if values is None:
        return None
    return [
        {key: _time(v[key]) if key in ("start", "end") else v[key] for key in fields}
        for v in values
    ]


def _session(row):
    meter = row.get("homewizard_wh")
    return dict(start=_time(row.get("start")), end=_time(row["end"]),
                charger_wh=row["charger_wh"],
                homewizard_wh=meter if type(meter) is int and 0 <= meter < 2**63 else None)


def snapshot(trial, monitor, scope, now, zone):
    archive = getattr(monitor, "archive", ())
    stats = profile(trial.recent, now, scope, archive)
    view = trial.summary(now=now, scope=scope, review=True)
    stats["evaluation"] = evaluate(dict(declared=True, profile=stats, sessions=view["sessions"]))
    departures = []
    for item in view["sessions"]:
        if not item["matched"] or not 0 <= item["age_days"] < WINDOW.days:
            continue
        # The validated result schema, never an arbitrary settings or API dict.
        row = {k: item.get(k) for k in _DEPARTURE if k in Result.model_fields}
        for key in ("start", "departure", "level_at", "reached"):
            row[key] = _time(row[key])
        included = item["reason"] is None
        row.update(departure_status=item["departure_status"], comparable=included,
                   profile_sample=included and usable_sample(item), difference_eur=None)
        if included:
            actual, plan = _cents(item["measured_eur"]), _cents(item["planned_eur"])
            row.update(measured_eur=actual / 100, planned_eur=plan / 100,
                       difference_eur=(actual - plan) / 100)
        else:
            row.update(measured_eur=None, planned_eur=None)
        # Select fields even for nested evidence. Do not copy future device metadata.
        assumptions = item.get("assumptions")
        row["assumptions"] = {
            k: assumptions[k] for k in ("personal", "assumed_w", "efficiency")
        } if assumptions else None
        row["restored"] = item["restored"]
        row.update(revised_eur=None, revised_solar=None, home_end_pct=None,
                   revision_count=None, revised_pauses=None, phases=None, revised_reason=None)
        row.update(candidate_eur=None, candidate_solar=None, candidate_starts=None,
                   candidate_reason=None)
        if included and item.get("candidate"):
            candidate = Candidate.model_validate(item["candidate"])
            row["candidate_reason"] = candidate.reason
            if not candidate.reason:
                row.update(candidate_eur=candidate.cost_eur, candidate_solar=candidate.solar_kwh,
                           candidate_starts=candidate.starts,
                           candidate_windows=candidate.model_dump(mode="json")["windows"])
        if included and item.get("rolling"):
            alt = Outcome.model_validate(item["rolling"])
            row["rolling"] = alt.model_dump(mode="json")
            row.update(revision_count=len(alt.changes), phases=alt.phases,
                       revised_reason=alt.reason, home_end_pct=alt.home_pct,
                       revised_pauses=alt.pauses)
            if not alt.reason:
                row.update(revised_eur=alt.cost_eur, revised_solar=alt.solar_kwh)
        if not included:
            row.update(measured_solar=None,planned_solar=None)
        for key in ("planned_windows", "measured_windows"):
            row[key] = _intervals(item.get(key), ("start", "end", "solar"))
        row["quarters"] = _intervals(item.get("quarters"), _QUARTER)
        row["quarter_count"] = len(row["quarters"] or ())
        departures.append(row)
    sessions = [_session(r) for r in completed_sessions(archive, now)]
    return dict(schema_version=1, recorded_at=now.isoformat(), site_timezone=zone,
                since_exclusive=(now - WINDOW).isoformat(), controller_declared="tibber",
                optimizer_replay=False, profile=stats, departures=departures, sessions=sessions)


def _csv(columns, records):
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";")
    writer.writerow(columns)
    for record in records:
        values = []
        for field in columns:
            value = record[field]
            if isinstance(value, bool):
                value = int(value)
            elif isinstance(value, float):
                value = format(Decimal(str(value)), "f").replace(".", ",")
            elif isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
                value = "'" + value
            values.append(value)
        writer.writerow(values)
    return "\ufeff" + out.getvalue()


def build_trial_zip(data):
    departures = data["departures"]
    quarters = (
        dict(q, departure=row["departure"])
        for row in departures for q in row["quarters"] or ()
    )
    extra = {}
    if "forecast_points" in data:
        extra["prognoses.csv"] = _csv(
            ("issued_at target base_load trial_load load house_known "
             "base_solar trial_solar solar sun_known").split(),
            data["forecast_points"])
    return build_zip({
        **extra,
        "LEESMIJ.txt": _NOTES,
        "vertrekken.csv": _csv(_DEPARTURE, departures),
        "laadsessies.csv": _csv(_SESSION, data["sessions"]),
        "kwartieren.csv": _csv(["departure", *_QUARTER], quarters),
        "validatie.json": json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2),
    })
