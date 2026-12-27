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


def snapshot(n=10):
    rows = [
        departure(
            i, start_pct=60, efficiency_pct=90, charger_kwh=15, active_w=7100 if i < 5 else None
        )
        for i in range(n)
    ]
    data = trial(*rows)
    data.update(tracking=False, capture={"code": "plug", "missed_code": "prices"})
    data["profile"].update(
        scope_known=True,
        minimum=5,
        review_minimum=10,
        samples=min(n, 5),
        sessions=15,
        comparable=n,
        learned=n >= 5,
        review=n >= 10,
    )
    data["profile"]["evaluation"] = evaluate(data)
    return dict(can_operate=True, parallel=data)


def test_audit_reports_only_allowlisted_counts_and_status_codes(monkeypatch, capsys):
    data = snapshot()
    data["parallel"]["capture"]["guide"] = "private"
    data["parallel"]["sessions"][0]["receipt"] = dict(fee=999999, name="private")
    data["installation_check"] = dict(
        items=[
            dict(id="balance", status="ok", guide="private"),
            dict(id="private", status="warn"),
            dict(id="joulo", status="private"),
        ]
    )
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(data)))
    main(["--audit"])
    out = capsys.readouterr().out
    assert not any(word in out for word in ("private", "2026-", "999999", "7100"))
    report = json.loads(out)
    assert report["installation"]["balance"] == "ok"
    assert report["installation"]["joulo"] is None
    assert report["capture"] == dict(code="plug", missed_code="prices")
    assert report["profile"]["enough_for_review"]
    assert report["profile"]["difference_cents"] == 320


def test_audit_no_comparisons_and_no_profile_are_distinct():
    from ems.charging_review import audit

    data = snapshot(0)
    p = audit(data)["profile"]
    assert p["sessions"] == 15 and p["departures"] == 0
    assert p["difference_cents"] is None and not p["enough_for_review"]
    data["parallel"].pop("profile")
    data["parallel"]["capture"]["code"] = "private"
    assert audit(data)["profile"] is None
    assert audit(data)["capture"]["code"] is None


def test_audit_refuses_to_endorse_inconsistent_or_unavailable_evidence():
    from ems.charging_review import _CAPTURE, audit
    from ems.trial_capture import MESSAGES

    assert _CAPTURE == set(MESSAGES)
    data = snapshot()
    data["parallel"]["profile"]["samples"] = 6
    report = audit(data)["profile"]
    assert not report["consistent"] and not report["enough_for_review"]
    data = snapshot()
    data["parallel"]["profile"]["evaluation"]["measured_cents"] += 1
    assert not audit(data)["profile"]["enough_for_review"]
    data = snapshot()
    data["parallel"]["profile"]["scope_known"] = False
    assert not audit(data)["profile"]["enough_for_review"]
    with pytest.raises(ValueError):
        audit(dict(can_operate=False, parallel=data["parallel"]))


@pytest.mark.parametrize("payload", ['{"detail":"private"}', '{"can_operate":true}', "private"])
def test_audit_never_echoes_errors(payload, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO(payload))
    with pytest.raises(SystemExit) as exc:
        main(["--audit"])
    assert "private" not in str(exc.value)
    assert not capsys.readouterr().out


@pytest.mark.parametrize("missing", ["scope_known", "evaluation"])
def test_audit_cannot_verify_old_rules_or_missing_totals(missing):
    from ems.charging_review import audit

    data = snapshot()
    data["parallel"]["profile"].pop(missing)
    report = audit(data)["profile"]
    assert report["consistent"] is None
    assert report["enough_for_review"] is False
    assert report["comparable"] == 10


@pytest.mark.parametrize(
    "updates, expected",
    [
        ({"start_pct": 70, "efficiency_pct": 70}, True),
        ({"efficiency_pct": 100}, True),
        ({"start_pct": 71}, False),
        ({"start_pct": -1}, False),
        ({"efficiency_pct": 69}, False),
        ({"efficiency_pct": 101}, False),
        ({"active_w": 150}, False),
        ({"charger_kwh": True}, False),
    ],
)
def test_learning_requires_sufficient_evidence(updates, expected):
    from ems.charging_review import usable_sample

    row = snapshot()["parallel"]["sessions"][0]
    assert usable_sample(row | updates) is expected


def test_standalone_audit_needs_no_dependencies_and_never_echoes_a_bad_code():
    import subprocess
    import sys

    from ems import charging_review

    args = [sys.executable, "-IS", charging_review.__file__, "--audit"]
    data = snapshot()
    ok = subprocess.run(args, input=json.dumps(data), text=True, capture_output=True, check=True)
    assert json.loads(ok.stdout)["profile"]["enough_for_review"]
    data["parallel"]["capture"]["code"] = ["private"]
    failed = subprocess.run(args, input=json.dumps(data), text=True, capture_output=True)
    assert failed.returncode and not failed.stdout
    assert "private" not in failed.stderr and "Traceback" not in failed.stderr
