import io
import json
from datetime import UTC, datetime, timedelta

import pytest

from ems.charging_review import evaluate, main


def departure(day, **updates):
    end = datetime(2026, 12, 24, 6, tzinfo=UTC) - timedelta(days=day)
    return (
        dict(
            age_days=day,
            matched=True,
            departure=end.isoformat(),
            target=80,
            level_at=(end - timedelta(minutes=15)).isoformat(),
            level_pct=80,
            start=(end - timedelta(hours=5)).isoformat(),
            measured_eur=3.12,
            planned_eur=2.80,
        )
        | updates
    )


def trial(*rows, count=None):
    return dict(
        declared=True,
        profile=dict(days=28, departures=len(rows) if count is None else count),
        sessions=rows,
    )


def test_confirmations_and_equal_volume_costs_have_separate_denominators():
    result = evaluate(
        trial(
            departure(0, receipt={"fee": 1000}),
            departure(1, planned_eur=4.12),
            departure(2, measured_eur=-1, planned_eur=-1),
            departure(3, reason="energy"),
            departure(4, level_pct=79, reason="goal"),
            departure(5, level_at=None),
            departure(6, planned_eur=None),
            departure(7, reason="limit"),
            departure(8, reason="battery"),
            departure(1, matched=False),
            departure(-1),
            departure(28),
            count=9,
        )
    )
    assert result == dict(
        confirmed=7,
        below=1,
        unknown=1,
        compared=3,
        cheaper=1,
        dearer=1,
        measured_cents=524,
        planned_cents=592,
        excluded=dict(energy=1, goal=2, price=1, limit=1, battery=1),
    )


@pytest.mark.parametrize("when", ["05:44:59Z", "06:00:01Z", "06:00:00", "bad"])
def test_cannot_infer_departure_from_stale_late_or_invalid_reading(when):
    result = evaluate(trial(departure(0, level_at="2026-12-24T" + when)))
    assert result["unknown"] == 1
    assert result["measured_cents"] is result["planned_cents"] is None


def test_incomplete_or_duplicate_archive_fails_closed():
    for value in (trial(count=1), trial(departure(1), departure(1)), trial() | {"declared": False}):
        with pytest.raises(ValueError):
            evaluate(value)


def test_cli_outputs_aggregates_only(monkeypatch, capsys):
    data = dict(can_operate=True, parallel=trial(departure(1, private="secret")))
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(data)))
    main()
    out = capsys.readouterr().out
    assert "secret" not in out and "2026-" not in out and json.loads(out)["compared"] == 1
    data["can_operate"] = False
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(data)))
    with pytest.raises(SystemExit):
        main()
    assert not capsys.readouterr().out
