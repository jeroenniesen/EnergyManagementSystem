"""Phase 31 advisory plan: forecast-only, deterministic, never driven by observed values."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from ems.joint_shadow import Session
from ems.planner.household_shadow import evaluate
from ems.planner.joint import ZERO
from ems.shadow_sim import example, scenarios, summer_trip


def change(s, i, **values):
    rows = list(s.quarters)
    rows[i] = rows[i].model_copy(update=values)
    return s.model_copy(update={"quarters": tuple(rows)})


def without_hindsight(report):
    return {k: v for k, v in report.items() if k != "hindsight"}


def sunny_unpriced(s):
    """Three sunny quarters without a tariff, then one negative price. Forecast only."""
    for i, row in enumerate(s.quarters):
        sunny = i < 3
        q = replace(
            row.forecast,
            buy=None if sunny else -500000,
            solar=(5000, 0, 0) if sunny else ZERO,
        )
        s = change(s, i, forecast=q, observed=q)
    return s


def test_reference_advice_is_deterministic_json_and_restart_stable():
    s = example()
    saved = s.model_dump_json()
    out = evaluate(s)
    json.dumps(out, allow_nan=False)
    assert out["status"] == "advice" and out["fallback"] is None
    rec = out["recommendation"]
    assert rec["mode"] == "solar_first" and rec["why"] == "preferred_mode"
    assert rec["cost_eur"] == 0.655 and rec["cost_known"] and rec["phases"] == 1
    for cand in out["candidates"].values():
        assert cand["expected"]["status"] == cand["low_pv"]["status"] == "met"
        assert cand["expected"]["car_missing_wh"] == cand["expected"]["home_missing_wh"] == 0
    assert out["comparison"]["solar_first_extra_eur"] == 0
    assert out["risks"] == []
    blocks = out["timeline"]
    assert blocks[0]["from"] == out["horizon"]["from"] and blocks[-1]["to"] == out["horizon"]["to"]
    assert {b["day"] for b in blocks} == {0}
    assert sum(b["car_grid_wh"] for b in blocks) == 2000
    assert blocks[-1]["car_wh"] == 2000 and blocks[-1]["home_wh"] == 1000
    assert out["change"] == {"since": None, "reasons": ["first_plan"]}
    assert out["hindsight"]["net_difference_eur"] == 0.08
    assert evaluate(s) == out
    assert evaluate(Session.model_validate_json(saved)) == out
    assert s.model_dump_json() == saved


@pytest.mark.parametrize(
    "name", ["laat aangesloten", "extra verbruiker", "tussenmeter uit", "dubbel geteld"]
)
def test_observed_values_never_change_version_choice_or_explanation(name):
    cases = dict(scenarios())
    reference = evaluate(cases["referentie"])
    out = evaluate(cases[name])
    assert without_hindsight(out) == without_hindsight(reference)
    assert out["hindsight"] != reference["hindsight"]


def test_tussenmeter_uit_is_visible_only_in_hindsight():
    out = evaluate(dict(scenarios())["tussenmeter uit"])
    assert out["status"] == "advice"
    assert out["hindsight"]["status"] == "invalid_balance"


def test_changed_forecast_replans_and_explains_the_change():
    cases = dict(scenarios())
    reference = evaluate(cases["referentie"])
    assert evaluate(cases["referentie"], previous=reference)["change"] == {
        "since": reference["version"],
        "reasons": ["unchanged"],
    }
    sunny = evaluate(cases["zon valt weg"], previous=reference)
    assert sunny["version"] != reference["version"]
    assert "forecast_changed" in sunny["change"]["reasons"]
    assert "goals_changed" not in sunny["change"]["reasons"]
    first = set(sunny["timeline"][0]["reasons"])
    assert first & {"car_solar", "car_solar_and_grid", "home_solar"}
    assert sunny["hindsight"]["max_solar_error_w"] == 5000


def test_conflict_keeps_existing_plans_and_only_suggests_home_first():
    cases = dict(scenarios())
    out = evaluate(cases["te weinig tijd"], previous=evaluate(cases["referentie"]))
    assert out["status"] == "conflict" and out["recommendation"] is None
    assert out["timeline"] == [] and out["plan_digest"] is None
    fallback = out["fallback"]
    assert fallback["action"] == "keep_existing_plans" and fallback["suggested"] == "home_first"
    assert fallback["options"]["home_first"]["home_missing_wh"] == 0
    assert {"goals_changed", "status_changed", "recommendation_changed"} <= set(
        out["change"]["reasons"]
    )


def test_lower_pv_sensitivity_drives_a_robust_choice_and_withholds_levels():
    s = sunny_unpriced(example())
    full = evaluate(s, solar_floor_pct=100)
    assert full["recommendation"]["mode"] == "solar_first"
    assert full["recommendation"]["why"] == "preferred_mode"
    assert "low_pv_shortfall" not in full["risks"] and "unknown_tariff" in full["risks"]

    low = evaluate(s, solar_floor_pct=60, previous=full)
    assert low["version"] != full["version"]
    assert "settings_changed" in low["change"]["reasons"]
    for cand in low["candidates"].values():
        assert cand["expected"]["status"] == "met" and cand["low_pv"]["status"] != "met"
    rec = low["recommendation"]
    assert rec["mode"] == "economic" and rec["why"].startswith("less_")
    assert "low_pv_shortfall" in low["risks"]
    blocks = low["timeline"]
    risky = next(i for i, b in enumerate(blocks) if "low_pv_risk" in b["reasons"])
    assert all(b["car_wh"] is None and b["home_wh"] is None for b in blocks[risky:])
    assert all(b["car_wh"] is not None for b in blocks[:risky])


def test_unknown_tariff_is_not_priced_as_zero():
    out = evaluate(dict(scenarios())["tarief ontbreekt"])
    assert out["status"] == "advice"
    assert out["recommendation"]["cost_eur"] is None
    assert out["recommendation"]["cost_known"] is False
    assert out["comparison"]["solar_first_extra_eur"] is None
    assert "unknown_tariff" in out["risks"]


@pytest.mark.parametrize("key,reason", [("car", "no_car"), ("connection", "no_charger")])
def test_house_only_stays_independent(key, reason):
    out = evaluate(example().model_copy(update={key: None}))
    assert out["status"] == "independent" and out["fallback"]["reason"] == reason
    assert out["recommendation"] is None and out["candidates"] == {} and out["timeline"] == []
    assert out["hindsight"] is None
    json.dumps(out, allow_nan=False)


def test_stale_unready_or_satisfied_car_falls_back_honestly():
    s = example()
    stale = replace(s.connection, observed_at=s.now - timedelta(seconds=90))
    out = evaluate(s.model_copy(update={"connection": stale}))
    assert (out["status"], out["fallback"]["reason"]) == ("independent", "charger_not_ready")
    full = evaluate(s.model_copy(update={"car": replace(s.car, stored_wh=2000)}))
    assert full["fallback"]["reason"] == "car_goal_met"


def test_short_horizon_unverified_support_and_broken_series_never_advise():
    s = example()
    short = evaluate(s.model_copy(update={"quarters": s.quarters[:2]}))
    assert short["status"] == "incomplete" and short["recommendation"] is None
    limited = replace(
        s.connection,
        max_w=2000,
        per_phase_w=2000,
        has_balancer=True,
        balancer_limits_w=(5000, 4000, 4000),
        recovery_phase_w=4000,
    )
    relief = evaluate(s.model_copy(update={"connection": limited}))
    assert relief["status"] == "conditional" and relief["fallback"]["reason"] == "conditional"
    q = s.quarters
    gap = evaluate(s.model_copy(update={"quarters": (q[0], q[2], q[3])}))
    assert gap["status"] == "invalid" and gap["fallback"]["reason"] == "invalid_input"
    assert gap["hindsight"] == {"status": "invalid_trace"}


def test_layout_phase_mismatch_is_not_planned_around():
    out = evaluate(dict(scenarios())["fase gewijzigd"])
    assert out["status"] == "invalid_layout" and out["timeline"] == []
    assert out["fallback"]["issues"] == ["phase_mismatch:car"]


def test_previous_report_is_only_explained_never_reused():
    s = example()
    reference = evaluate(s)
    for junk in ({}, {"inputs": "x"}, "junk"):
        assert evaluate(s, previous=junk)["change"]["reasons"] == ["previous_unreadable"]
    econ = evaluate(s.model_copy(update={"economic": True}), previous=reference)
    assert econ["recommendation"]["mode"] == "economic"
    assert {"settings_changed", "recommendation_changed"} <= set(econ["change"]["reasons"])
    assert econ["timeline"] == reference["timeline"]
    with pytest.raises(ValueError):
        evaluate(s, solar_floor_pct=101)


def test_every_shadow_scenario_is_json_ready_and_repeatable():
    allowed = {
        "advice",
        "independent",
        "invalid",
        "invalid_layout",
        "incomplete",
        "conflict",
        "conditional",
        "unavailable",
        "unverified",
    }
    for _, session in scenarios():
        out = evaluate(session)
        json.dumps(out, allow_nan=False)
        assert out["status"] in allowed
        assert evaluate(session) == out


def test_solar_week_prefers_sun_on_one_phase_and_stays_compact():
    out = evaluate(summer_trip())
    assert out["status"] == "advice"
    rec = out["recommendation"]
    assert rec["mode"] == "solar_first" and rec["phases"] == 1
    assert "low_pv_shortfall" not in out["risks"]
    assert out["comparison"]["solar_first_import_change_wh"] == 0
    assert out["candidates"]["solar_first"]["expected"]["export_wh"] == 0
    blocks = out["timeline"]
    assert len(blocks) < 96
    assert {b["day"] for b in blocks} == set(range(6))
    assert {b["car_phases"] for b in blocks if b["car_w"]} == {1}
    assert sum(b["car_grid_wh"] for b in blocks) == 0
    assert blocks[-1]["car_wh"] == 48000 and blocks[-1]["home_wh"] == 3500
    assert any("car_solar" in b["reasons"] for b in blocks)


@pytest.mark.parametrize("month, hour", [(7, 21), (12, 22)])
def test_timeline_splits_identical_actions_at_local_midnight(month, hour):
    s = example(datetime(2027, month, 5, hour, 45, tzinfo=UTC))
    blocks = evaluate(s)["timeline"]
    assert blocks[0]["date"] == f"2027-{month:02}-05"
    assert blocks[0]["to"] == blocks[1]["from"] == (s.now + timedelta(minutes=15)).isoformat()
    assert blocks[1]["date"] == f"2027-{month:02}-06"


def test_no_complete_forecast_until_both_deadlines_even_when_energy_fits():
    s = example()
    late = replace(s.car, deadline=s.car.deadline + timedelta(hours=5))
    out = evaluate(s.model_copy(update={"car": late}))
    assert out["status"] == "incomplete"
    assert out["timeline"] == [] and out["recommendation"] is None


def test_ambiguous_profile_is_not_replayed_as_verified():
    s = example()
    car = replace(s.car, levels=s.car.levels * 2)
    out = evaluate(s.model_copy(update={"car": car}))
    assert out["fallback"]["reason"] == "ambiguous_phase_profile"
    assert out["recommendation"] is None


def test_extra_energy_at_negative_prices_is_not_a_comparable_saving():
    s = example()
    car = replace(s.car, target_wh=500, levels=((2000, 0, 0), (4000, 0, 0)), min_w=2000)
    home = replace(s.battery, stored_wh=s.battery.target_wh)
    q = replace(s.quarters[0].forecast, buy=-500000)
    session = change(s, 0, forecast=q).model_copy(update={"car": car, "battery": home})
    out = evaluate(session)
    assert out["candidates"]["economic"]["expected"]["departure_wh"] == 1000
    assert out["candidates"]["solar_first"]["expected"]["departure_wh"] == 500
    assert out["comparison"] is None
