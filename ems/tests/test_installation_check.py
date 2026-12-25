from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from ems.installation_check import installation_check

NOW = datetime(2026, 12, 21, 12, tzinfo=UTC)
SETTINGS = {
    "ev.car_id": "tesla-model-y-long-range",
    "ev.tibber_smart_charging": True,
    "house.charger_load_balancing": True,
    "meters.car_ip": "private",
}


def snapshot(*, age=0, settings=SETTINGS, **overrides):
    sample = SimpleNamespace(grid_power_w=0, ev_power_w=123)
    cache = {"house_observation": (sample, NOW - timedelta(seconds=age), {"grid", "ev"})}
    data = dict(
        enabled=True,
        parallel=dict(fuse="3x25"),
        soc=dict(soc_pct=0, stale=False, source_label="Tibber"),
        charger=dict(state="charging", age_s=2, power_w=0, home_limit="confirmed"),
        plan=dict(deadlines=[dict(min_pct=80, ready_by=NOW.isoformat())]),
    )
    return installation_check(data | overrides, settings, cache, NOW, UTC)


def checks(result):
    return {i["id"]: i["status"] for i in result["items"]}


def test_flags_only_confirmed_observations():
    result = snapshot()
    assert checks(result) == dict(
        charger="ok", battery="ok", meter="ok", balance="ok", joulo="wait", trial="wait"
    )
    assert result["metrics"][0]["value"]["en"] == "0%"
    assert result["valid_for"] == 88
    assert "private" not in str(result)
    assert checks(snapshot(age=90))["meter"] == "warn"
    assert checks(snapshot(charger=dict(state="connected", age_s=1)))["balance"] == "wait"
    assert snapshot(soc={"stale": True, "soc_pct": 71})["target"] == "battery"
    assert snapshot(settings={})["declared"] is False


@pytest.mark.parametrize(
    "extra", [{"age_s": 90}, {"age_s": -1}, {"warning": True}, {"state": "fault"}]
)
def test_bad_charger_never_shows_live_limit(extra):
    result = snapshot(
        charger=dict(state="charging", age_s=1, home_limit="confirmed", power_w=7600) | extra
    )
    assert result["target"] == "charger"
    assert checks(result)["balance"] != "ok"
    assert result["metrics"][1]["value"]["nl"] == "—"


def test_session_and_ere_bound_to_newest_completed_charge():
    row = dict(end=NOW.isoformat(), charger_wh=5000, homewizard_wh=5010)
    charger = dict(state="unplugged", age_s=1, recent=[row])
    report = dict(status="online", months=[dict(sessions=[row | dict(state="matched", fee=99)])])

    def check():
        return checks(snapshot(charger=charger, charging_costs=report))

    assert check()["joulo"] == "ok"
    charger["state"] = "charging"
    assert check()["joulo"] == "wait"
    charger["state"] = "unplugged"
    row["end"] = (NOW + timedelta(seconds=5)).isoformat()
    assert check()["joulo"] == "wait"
    row["homewizard_wh"] = 200
    assert check()["meter"] == "warn"


def test_only_valid_trip_costs_count():
    session = dict(measured_eur=3, planned_eur=2)
    sessions = [session, session | dict(reason="goal"), session | dict(measured_eur=None)]
    result = snapshot(parallel={"sessions": sessions, "fuse": "3x25"})["items"][-1]
    assert result["status"] == "wait"
    assert result["facts"][-1]["value"]["en"] == "1.00 €"
    assert checks(snapshot(parallel={"sessions": [session] * 3, "fuse": "3x25"}))["trial"] == "ok"


def test_settlement_uses_instant_and_fails_closed():
    last = dict(end=NOW.isoformat(), charger_wh=1200)
    charger = dict(state="unplugged", age_s=1, recent=[last])
    rows = [
        {
            "end": "2026-12-21T13:00:00+01:00",
            "charger_wh": 1200,
            "state": "matched",
            "cost": 60,
            "fee": 11,
        }
    ]
    report = dict(status="online", months=[{"sessions": rows}])
    data = snapshot(charger=charger, charging_costs=report)
    assert data["session"]["facts"][-1]["value"]["en"] == "0.49 €"
    assert checks(data)["joulo"] == "ok"
    rows[0].pop("end")
    assert checks(snapshot(charger=charger, charging_costs=report))["joulo"] == "wait"
    assert snapshot(age=95)["valid_for"] > 0


def test_manual_anchor_cannot_start_trial():
    manual = snapshot(soc={"soc_pct": 45, "stale": False})
    assert manual["target"] == "trial"
    assert checks(manual)["trial"] == "warn"


def test_trial_uses_latest_three_eligible_departures():
    trips = [
        dict(departure=(NOW + timedelta(days=n)).isoformat(), measured_eur=n, planned_eur=0)
        for n in (1, 4, 3, 2)
    ]
    result = snapshot(parallel={"sessions": trips, "fuse": "3x25"})
    assert result["items"][-1]["facts"][-1]["value"]["en"] == "9.00 €"


def test_explicit_missing_meter_falls_back_to_matching_settlement():
    last = dict(end=NOW.isoformat(), charger_wh=1200, homewizard_wh=None)
    charger = dict(state="unplugged", age_s=1, recent=[last])
    row = last | dict(homewizard_wh=1210, state="matched", fee=0)
    report = dict(status="online", months=[{"sessions": [row]}])
    joulo = snapshot(charger=charger, charging_costs=report)["items"][4]
    assert joulo["facts"][2]["value"]["en"] == "1.21 kWh"
    assert joulo["facts"][-1]["value"]["en"] == "0.00 €"


def test_live_power_does_not_imply_a_recorded_trial():
    assert snapshot()["heading"]["en"] == "No trial recorded yet"
    tracked = snapshot(parallel={"tracking": True, "fuse": "3x25"})
    assert tracked["heading"]["en"] == "Nothing to do right now"


def test_capture_progress_and_unconfirmed_circuit_are_independent():
    from ems.trial_capture import describe

    parallel = dict(fuse="3x25", capture=describe("saved"), tracking=True, profile=dict(
        days=28, comparable=2, samples=1, review_minimum=10, minimum=5, review=False
    ))
    check = snapshot(parallel=parallel, settings=SETTINGS | {"ev.circuit_a": 0})
    assert checks(check)["balance"] == "wait"
    assert check["heading"]["en"] == "Trial plan saved"
    trial = next(i for i in check["items"] if i["id"] == "trial")
    assert [f["value"]["en"] for f in trial["facts"]] == ["2 / 10", "1 / 5"]
    assert trial["summary"]["en"] == "Trial plan saved"
    complete = snapshot(parallel=parallel, settings=SETTINGS | {"ev.circuit_a": 16})
    assert checks(complete)["balance"] == "ok"
