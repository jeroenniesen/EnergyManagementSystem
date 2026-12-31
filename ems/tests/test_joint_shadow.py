"""Shadow comparisons never depend on connected hardware or wall clock time."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from ems.joint_shadow import Session, compare
from ems.planner.joint import STEP
from ems.shadow_sim import example, overview, scenarios, summer_summary, summer_trip
from ems.sources.charger import State


def change(s, i, **values):
    rows = list(s.quarters)
    rows[i] = rows[i].model_copy(update=values)
    return s.model_copy(update={"quarters": tuple(rows)})


def test_scenario_verdicts_show_rejections_unknown_prices_and_restarts():
    result = {name: compare(s) for name, s in scenarios()}
    assert result["tussenmeter uit"]["status"] == "invalid_balance"
    assert result["warmtepomp"]["status"] == "blocked"
    assert result["gedeelde laadgroep"]["status"] == "blocked"
    assert result["fase gewijzigd"]["meter_issues"][0]["reason"] == "phase_mismatch:car"
    assert result["teruglevering"]["existing"]["export_wh"] == 250
    assert result["teruglevering"]["joint"]["solar_used_wh"] == 1500
    assert "Tarief ontbreekt" in overview(result["tarief ontbreekt"])
    assert result["herstart"] == result["referentie"]
    assert "0,08" in overview(result["herstart"])
    assert "goedkoper" not in overview(result["tarief ontbreekt"])
    assert "Tekort" in overview(result["laat aangesloten"])
    assert "botsen" in overview(result["te weinig tijd"])
    assert result["zon valt weg"]["forecast_errors"][0]["solar_error_w"] == -5000


def test_same_house_and_tariffs_no_duplicate_energy_on_restart():
    s = example()
    saved = s.model_dump_json()
    result = compare(s)
    assert result["status"] == "feasible" and result["balance"] == "checked"
    assert result["net_difference_eur"] == 0.08
    assert result["existing"]["net_eur"] == 0.735
    assert result["joint"]["net_eur"] == 0.655
    for run in (result["existing"], result["joint"]):
        assert run["departure_wh"] == 2000 and run["home_wh"] == 1000
        assert run["import_wh"] == 4000 and not run["export_wh"]
        assert run["phase_peak_w"] == [4600, 200, 200]
        assert run["phase_estimated_a"][0] == 20
        assert not run["alerts"]
    assert compare(Session.model_validate_json(saved)) == result
    assert s.model_dump_json() == saved


@pytest.mark.parametrize("key", ["car", "connection"])
def test_optional_hardware(key):
    assert compare(example().model_copy(update={key: None})) == {"status": "independent"}


def test_late_plug_and_second_appliance_are_not_retroactively_planned():
    s = example()
    i = next(i for i, row in enumerate(s.quarters) if row.advice_car_w)
    first = s.quarters[i]
    late = change(s, i, observed=replace(first.observed, car_limit_w=0))
    old = compare(late)["existing"]
    assert old["status"] == "blocked" and old["car_missing_wh"] == 1000
    assert compare(late)["net_difference_eur"] is None
    load = change(
        s,
        i,
        observed=replace(first.observed, house=(2100, 200, 200)),
        meters={**first.meters, "grid": first.meters["grid"] + 1500},
    )
    result = compare(load)
    assert result["forecast_errors"][i]["house_error_w"] == 1500
    assert result["joint"]["alerts"] and result["net_difference_eur"] is None
    for entry in result["joint"]["timeline"]:
        assert abs(entry["grid_w"][0]) <= 5000


def test_missing_price_and_voltage_are_not_zero():
    s = example()
    result = compare(change(s, 0, observed=replace(s.quarters[0].observed, buy=None), voltage=None))
    for k in ("existing", "joint"):
        assert result[k]["net_eur"] is None
        assert result[k]["phase_estimated_a"] is None
    assert result["net_difference_eur"] is None


def test_actual_solar_used_once_and_lost_solar_is_visible():
    s = example()
    for i, row in enumerate(s.quarters):
        sunny = replace(row.forecast, solar=(5000, 0, 0))
        s = change(
            s,
            i,
            forecast=sunny,
            observed=sunny,
            meters={**row.meters, "grid": row.meters["grid"] - 5000, "solar": 5000},
        )
    for key in ("existing", "joint"):
        run = compare(s)[key]
        assert run["solar_used_wh"] == 4000 and run["export_wh"] == 1000
        assert run["net_eur"] == -0.05
    cloudy = change(
        s, 0, observed=example().quarters[0].observed, meters=example().quarters[0].meters
    )
    assert compare(cloudy)["forecast_errors"][0]["solar_error_w"] == -5000


def test_meter_overlap_missing_meter_and_mismatched_house_reject_comparison():
    s = example()
    for meters in (
        None,
        {**s.quarters[0].meters, "grid": 9999},
        {**s.quarters[0].meters, "device:garage": 200},
    ):
        report = compare(change(s, 0, meters=meters))
        assert report["status"] == "invalid_balance"
        assert report["meter_issues"] and "joint" not in report


def test_conflict_requires_choice_and_cutoff_is_not_a_shortfall():
    s = example()
    early = compare(s.model_copy(update={"quarters": s.quarters[:2]}))
    assert early["status"] == "incomplete" and "joint" not in early
    for i in [2, 3]:
        q = replace(s.quarters[i].forecast, phase_limits=(3000, 4000, 4000))
        s = change(s, i, forecast=q, observed=q)
    outcome = compare(s)
    assert outcome["status"] == "conflict" and "joint" not in outcome
    assert outcome["alternatives"]["car_first"]["home_missing_wh"] == 1000
    assert outcome["alternatives"]["home_first"]["car_missing_wh"] == 1000


@pytest.mark.parametrize("month,day", [(3, 29), (10, 25)])
def test_amsterdam_clock_change_and_repeated_quarter(month, day):
    s = example(datetime(2026, month, day, 0, 30, tzinfo=UTC))
    times = [datetime.fromisoformat(r["at"]) for r in compare(s)["forecast_errors"]]
    local = [t.astimezone(ZoneInfo("Europe/Amsterdam")) for t in times]
    assert local[0].utcoffset() != local[-1].utcoffset()
    assert times[-1] - times[0] == 3 * STEP
    with pytest.raises(ValueError):
        compare(change(s, 1, observed=s.quarters[0].observed))


def test_stale_evidence_and_unconfirmed_recovery_never_publish_savings():
    s = example()
    stale = replace(s.connection, observed_at=s.now - timedelta(seconds=90))
    assert compare(s.model_copy(update={"connection": stale}))["status"] == "independent"
    limited = replace(
        s.connection,
        max_w=2000,
        per_phase_w=2000,
        has_balancer=True,
        balancer_limits_w=(5000, 4000, 4000),
        recovery_phase_w=4000,
    )
    result = compare(s.model_copy(update={"connection": limited}))
    assert result["status"] == "conditional" and result["net_difference_eur"] is None
    assert result["joint"]["car_missing_wh"] == 2000


def test_garage_limit_is_separate_from_main_grid_and_excludes_home_battery():
    s = example()
    garage = s.layout.nodes[1]
    garage.limits = {"L1": 4100}
    assert compare(s)["status"] == "invalid_balance"
    for i in range(len(s.quarters)):
        s = change(s, i, branch_base_w={garage.id: (200, 0, 0)})
    report = compare(s)
    assert report["status"] == "blocked"
    assert report["net_difference_eur"] is None
    assert report["existing"]["alerts"][0]["reason"] == "branch_limit:garage:L1"
    assert report["existing"]["home_wh"] == 1000
    assert report["joint"]["car_missing_wh"] == 2000
    garage.limits = {"L1": 4200}
    assert compare(s)["joint"]["status"] == "met"
    bad = change(s, 0, branch_base_w={garage.id: (4200, 0, 0)})
    assert compare(bad)["status"] == "invalid_balance"


def test_solar_week_needs_no_user_mode_and_never_uses_the_battery_twice():
    s = summer_trip()
    report = compare(Session.model_validate_json(s.model_dump_json()))
    assert report["planned_phases"] == 1
    assert report["joint"]["departure_wh"] == 48000
    assert report["joint"]["home_wh"] == 3500
    assert report["existing"]["export_wh"] == 16875
    assert report["joint"]["export_wh"] == 0
    strategy = report["forecast_strategy"]
    assert {q["strategy"] for q in strategy} == {"wait", "solar"}
    assert sum(q["car_solar_wh"] for q in strategy) == 16875
    assert len({q["at"][:10] for q in strategy if q["car_solar_wh"]}) == 5
    assert s.connection.active_phases == 3


def test_cloudy_week_discloses_import_and_price_tradeoff():
    report = compare(summer_trip(sunny_days=2))
    assert report["joint"]["car_missing_wh"] == 0
    assert sum(q["car_grid_wh"] for q in report["forecast_strategy"]) == 10125
    assert "duurder" in summer_summary(report)
    cloudy = compare(summer_trip(sunny_days=0))
    assert cloudy["planned_phases"] == 3
    assert cloudy["joint"]["car_missing_wh"] == 0


def test_short_notice_or_no_verified_alternative_keeps_three_phases():
    s = summer_trip()
    end = s.now + 20 * STEP
    rush = s.model_copy(
        update={
            "quarters": s.quarters[:20],
            "car": replace(s.car, deadline=end),
            "battery": replace(s.battery, deadline=end),
        }
    )
    assert compare(rush)["planned_phases"] == 3
    assert compare(rush)["joint"]["car_missing_wh"] == 0
    for settings in (
        {"verified_single_phase": ()},
        {"connection": replace(s.connection, state=State.CHARGING)},
        {"car": replace(s.car, running=True)},
    ):
        assert compare(s.model_copy(update=settings))["planned_phases"] == 3


def test_negative_price_does_not_displace_earlier_sun_in_solar_first_simulation():
    s = example()
    for i, row in enumerate(s.quarters):
        sunny = i in (0, 1, 2)
        q = replace(
            row.observed, buy=None if sunny else -500000, solar=(5000, 0, 0) if sunny else (0, 0, 0)
        )
        s = change(
            s,
            i,
            forecast=q,
            observed=q,
            meters={**row.meters, "grid": row.meters["grid"] - sum(q.solar), "solar": sum(q.solar)},
        )
    report = compare(s)
    assert report["joint"]["export_wh"] == 0
    assert report["joint"]["import_wh"] == 250
    assert report["joint"]["status"] == "met"
    assert report["net_difference_eur"] == -0.55


def test_extra_energy_is_not_mistaken_for_savings():
    report = compare(change(example(), 2, advice_home_w=4000))
    assert report["existing"]["status"] == report["joint"]["status"] == "met"
    assert report["net_difference_eur"] is None


def test_two_fully_priced_plans_cannot_save_money_by_missing_a_goal():
    report = compare(change(example(), 3, advice_home_w=0))
    assert report["existing"]["home_missing_wh"] == 1000
    assert report["net_difference_eur"] is None


def test_verified_pause_allows_economic_phase_choice_only_between_sessions():
    s = summer_trip(sunny_days=2).model_copy(update={"economic": True})
    fixed = compare(s)
    assert fixed["planned_phases"] in (1, 3)
    mixed = compare(s.model_copy(update={"verified_switch_pause": 2}))
    assert fixed["phase_changes"] == 0
    assert 0 < mixed["phase_changes"] <= mixed["pauses"]
    blocks = mixed["forecast_strategy"]
    assert {q["phases"] for q in blocks} == {None, 1, 3}
    assert mixed["joint"]["status"] == "met"
    assert mixed["joint"]["net_eur"] < fixed["joint"]["net_eur"]
    last = None
    for i, block in enumerate(blocks):
        if block["phases"]:
            if last is not None and block["phases"] != blocks[last]["phases"]:
                assert i - last > 2
            last = i
