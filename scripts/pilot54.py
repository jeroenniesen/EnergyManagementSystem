"""Aggregate the local phase 54 score sheet without printing participant-level information."""

import csv
import json
import sys
from collections import Counter
from datetime import date

TASKS = ("vandaag_5s", "regie", "eerder_vertrek", "accustand", "weekbedrag", "herstel")
INCIDENTS = ("misverstand_regie", "misverstand_vertrek", "misverstand_geld")
ANSWERS = ("ja", "nee", "twijfel")
PRICES = ("4,99", "7,99")


def summarize(stream, today):
    groups = {"praktijk": [], "demo": []}
    seen = set()
    for row in csv.DictReader(stream, delimiter=";"):
        if row["toestemming_taken"] != "1":
            continue
        if date.fromisoformat(row["verwijderdatum"]) <= today:
            raise ValueError("Retention period ended")
        if not row["code"] or row["code"] in seen:
            raise ValueError("Invalid participant code")
        seen.add(row["code"])
        groups[row["demo_of_praktijk"]].append(row)

    reports = {}
    for kind, records in groups.items():
        if not records:
            continue
        tasks = {}
        for task in TASKS:
            scores = [r[task] for r in records if r[task]]
            if set(scores) - {"0", "1"}:
                raise ValueError("Unknown task score")
            tasks[task] = dict(zelfstandig=scores.count("1"), beoordeeld=len(scores))
        numbers = {}
        for field in (*INCIDENTS, "hulp_minuten", "dagen_eigen_initiatief_week1"):
            values = [int(r[field]) for r in records if r[field]]
            if any(n < 0 or (field.startswith("dagen") and n > 7) for n in values):
                raise ValueError("Bad count")
            numbers[field] = dict(totaal=sum(values), ingevuld=len(values))
        prices = {p: Counter(dict.fromkeys(ANSWERS, 0)) for p in PRICES}
        for row in records:
            if row["toestemming_prijs"] == "1" and (answer := row["ja_nee_twijfel"]):
                if answer not in ANSWERS:
                    raise ValueError("Unknown answer")
                prices[row["voorbeeldprijs_per_maand"]][answer] += 1
        reports[kind] = dict(huishoudens=len(records), taken=tasks, tellingen=numbers, prijs=prices)
    return reports


if __name__ == "__main__":
    try:
        result = summarize(sys.stdin, date.today())
    except (ValueError, KeyError, TypeError, csv.Error):
        sys.exit("Controleer lokaal de kolommen, codes, tellingen en verwijderdatums.")
    print(json.dumps(result, indent=2))
