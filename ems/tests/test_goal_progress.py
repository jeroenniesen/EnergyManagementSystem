from datetime import UTC, datetime, timedelta

from ems.control.override_must_charge import MustChargeOverride
from ems.web import goal_progress as gp

NOW = datetime(2026, 12, 16, 14, tzinfo=UTC)
DUE = NOW + timedelta(hours=1)
REC = MustChargeOverride(50, DUE, NOW, DUE, True)


def test_compare_and_recover_preserves_original_after_restart():
    points = [{"ts": NOW.isoformat(), "soc_pct": 10}, {"ts": DUE.isoformat(), "soc_pct": 50}]
    goal = dict(state="planned", ready_at=DUE.isoformat(), points=points)
    prev = gp.record(gp.begin(REC), gp.evaluate(REC, NOW, 10, goal), watts=1000)
    assert gp.measured_rate(prev, NOW + timedelta(minutes=1), 1200, 4000) == 1100
    assert gp.measured_rate(prev, NOW + timedelta(minutes=10), 1200, 4000) is None
    half = NOW + timedelta(minutes=30)
    assert gp.restore(prev, REC, half) == prev
    update = gp.evaluate(REC, half, 22, {**goal, "points": points[1:]})
    saved = gp.record(prev, update, watts=1100, rate=1100)
    assert saved["state"] == "adjusted" and saved["expected_pct"] == 30
    assert saved["original"] == points
    assert saved["events"][-1]["reason"] == "slow"
    assert gp.record(saved, update, watts=1100, rate=1100)["events"] == saved["events"]


def test_results_require_reliable_end_measurement():
    prev = gp.begin(REC)
    assert gp.finish(prev, REC, DUE, 50, DUE)["state"] == "reached"
    assert gp.finish(prev, REC, DUE, 49, DUE)["state"] == "missed"
    late = DUE + timedelta(minutes=3)
    for now, stamp in [(DUE, None), (DUE, DUE - timedelta(minutes=3)), (late, late)]:
        result = gp.finish(prev, REC, now, 60, stamp)
        assert result["state"] == "unknown" and result["soc_pct"] is None
    assert gp.restore(result, None, late + timedelta(days=1)) is None


def test_warn_before_a_late_start_without_changing_the_estimate_or_result():
    eta = (DUE - timedelta(minutes=3)).isoformat()
    goal = dict(state="planned", ready_at=eta, points=[{"soc_pct": 50}])
    tight = gp.evaluate(REC, NOW, 49, goal, start_margin_seconds=300)
    assert (tight["state"], tight["reason"], tight["ready_at"]) == ("risk", "tight", eta)
    assert gp.evaluate(REC, NOW, 49, goal, start_margin_seconds=120)["state"] == "on_track"
    paused = gp.evaluate(REC, NOW, 49, goal, blocked="manual", start_margin_seconds=300)
    assert paused["state"] == "paused"
