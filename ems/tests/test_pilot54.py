import csv
from datetime import date
from io import StringIO
from pathlib import Path

import pytest

from scripts.pilot54 import summarize

TODAY = date(2026, 12, 31)
TEMPLATE = Path(__file__).resolve().parents[2] / "docs" / "phase-54-pilot.csv"


def sheet(*changes):
    with TEMPLATE.open() as template:
        reader = csv.DictReader(template, delimiter=";")
        output = StringIO()
        writer = csv.DictWriter(output, fieldnames=reader.fieldnames, delimiter=";")
        writer.writeheader()
        for row, update in zip(reader, changes, strict=False):
            row.update(
                toestemming_taken="1", demo_of_praktijk="praktijk", verwijderdatum="2027-01-30"
            )
            writer.writerow(row | update)
    output.seek(0)
    return output


def test_only_consenting_households_separate_demo_and_no_private_text():
    with TEMPLATE.open() as template:
        assert summarize(template, TODAY) == {}
    data = sheet(
        dict(regie=1, toestemming_prijs="0", ja_nee_twijfel="ja", reden="privé"),
        dict(toestemming_taken="0", toestemming_prijs="1", ja_nee_twijfel="ja"),
        dict(demo_of_praktijk="demo", regie=0, toestemming_prijs="1", ja_nee_twijfel="twijfel"),
        dict(vandaag_5s=0, hulp_minuten=5),
    )
    report = summarize(data, TODAY)
    assert "privé" not in str(report) and "P01" not in str(report)
    practice = report["praktijk"]
    assert practice["huishoudens"] == 2
    assert practice["taken"]["regie"] == {"zelfstandig": 1, "beoordeeld": 1}
    assert practice["tellingen"]["hulp_minuten"] == {"totaal": 5, "ingevuld": 1}
    assert practice["prijs"]["4,99"]["ja"] == 0
    assert report["demo"]["prijs"]["4,99"]["twijfel"] == 1


@pytest.mark.parametrize(
    "bad",
    [
        {"code": "P01"},
        {"verwijderdatum": "2026-12-31"},
        {"regie": "2"},
        {"dagen_eigen_initiatief_week1": "8"},
    ],
)
def test_invalid_or_expired_records_stop_summary(bad):
    with pytest.raises(ValueError):
        summarize(sheet({}, bad), TODAY)
