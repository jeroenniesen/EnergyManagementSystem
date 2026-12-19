"""#177 — restart-/deploy-safe GRID_CHARGE commitment.

Persists an active charge contract across shutdown_restore → AUTO (#127), then either resumes
CHARGE on a live boot or aborts with an explicit audited reason (never a silent wipe via
AUTO + dry_run). No hardware — mock drivers only.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from ems.control.charge_commitment import (
    ABORT_DRY_RUN,
    ABORT_EXPIRED,
    ABORT_PRICE_FALLBACK,
    ABORT_TARGET_REACHED,
    ABORT_UNARMED,
    ABORT_UNSAFE,
    CHARGE_TARGET_TOLERANCE_PP,
    ChargeCommitment,
    charge_target_met,
    evaluate_commitment,
    grid_charge_stalled,
    shutdown_preserve_reason,
)
from ems.control.mode_controller import ModeController
from ems.control.service import ControlContext, ControlService
from ems.domain import BatteryIntent, PhysicalMode
from ems.lifecycle import Lifecycle, OwnershipState
from ems.settings import effective_settings
from ems.storage.control_state import ControlStateStore

AMS = ZoneInfo("Europe/Amsterdam")
NOW = datetime(2026, 9, 28, 12, 0, tzinfo=UTC)
DEADLINE = NOW + timedelta(hours=2)


class _WritesDriver:
    def __init__(self, mode=PhysicalMode.AUTO, *, armed: bool = True):
        self._mode = mode
        self.writes: list[PhysicalMode] = []
        self._armed = armed

    @property
    def armed(self) -> bool:
        return self._armed

    def current_mode(self):
        return self._mode

    def configure_power_limits(self, *, max_charge_w: float, max_discharge_w: float) -> None:
        return None

    def apply(self, mode, *, target_soc=None, power_w=None):
        self.writes.append(mode)
        self._mode = mode
        return True

    def probe(self):
        raise RuntimeError("no probe")


def _commitment(**kwargs) -> ChargeCommitment:
    base = dict(
        target_soc=80.0,
        deadline=DEADLINE,
        reason="cheap window €0.30",
        applied_at=NOW,
        power_w=4800.0,
    )
    base.update(kwargs)
    return ChargeCommitment(**base)


# --- pure evaluate -------------------------------------------------------------------------------

def test_evaluate_none_when_absent():
    v = evaluate_commitment(
        None, now=NOW, soc_pct=20.0, dry_run=False, armed=True,
        data_quality="fresh", grace_elapsed=True)
    assert v.action == "none"


def test_evaluate_abort_expired():
    v = evaluate_commitment(
        _commitment(deadline=NOW - timedelta(minutes=1)),
        now=NOW, soc_pct=20.0, dry_run=False, armed=True,
        data_quality="fresh", grace_elapsed=True)
    assert v.action == "abort"
    assert ABORT_EXPIRED in v.reason


def test_evaluate_abort_target_reached():
    v = evaluate_commitment(
        _commitment(target_soc=50.0),
        now=NOW, soc_pct=55.0, dry_run=False, armed=True,
        data_quality="fresh", grace_elapsed=True)
    assert v.action == "abort"
    assert ABORT_TARGET_REACHED in v.reason


def test_charge_target_met_tolerates_indevolt_whole_percent():
    """Indevolt often reports whole %; fractional plan targets must still complete."""
    assert CHARGE_TARGET_TOLERANCE_PP == 1.0
    assert charge_target_met(80.0, 80.807) is True
    assert charge_target_met(80.0, 80.0) is True
    assert charge_target_met(81.0, 80.807) is True
    assert charge_target_met(79.0, 80.807) is False
    assert charge_target_met(79.807, 80.807) is True  # exactly 1.0 pp short


def test_evaluate_abort_near_target_within_tolerance():
    """Night 7→8 Dec: 80.0% vs commitment 80.807% must clear, not resume."""
    v = evaluate_commitment(
        _commitment(target_soc=80.807),
        now=NOW, soc_pct=80.0, dry_run=False, armed=True,
        data_quality="fresh", grace_elapsed=True)
    assert v.action == "abort"
    assert ABORT_TARGET_REACHED in v.reason


def test_evaluate_resume_when_more_than_tolerance_short():
    v = evaluate_commitment(
        _commitment(target_soc=80.807),
        now=NOW, soc_pct=79.0, dry_run=False, armed=True,
        data_quality="fresh", grace_elapsed=True)
    assert v.action == "resume"


def test_resident_stall_uses_the_same_exact_target_as_completion():
    from ems.planner.reason import format_resident_must_charge_reason

    goal = dict(target_soc=80, deadline=DEADLINE, now=NOW,
                reason=format_resident_must_charge_reason(80, "07:00", 0.4))
    assert grid_charge_stalled(**goal, soc_pct=79, battery_power_w=0)
    assert not grid_charge_stalled(**goal, soc_pct=80, battery_power_w=0)
    assert not grid_charge_stalled(**goal, soc_pct=79, battery_power_w=None)
    assert not grid_charge_stalled(**goal, soc_pct=79, battery_power_w=0, power_magnitude_w=700)
    assert not grid_charge_stalled(**{**goal, "reason": "automatic"}, soc_pct=79, battery_power_w=0)
    assert not grid_charge_stalled(**{**goal, "now": DEADLINE}, soc_pct=79, battery_power_w=0)


def test_grid_charge_stalled_false_when_near_target():
    """0 W near target is completion, not a #476 stall-resume."""
    assert grid_charge_stalled(
        soc_pct=80.0, target_soc=80.807, deadline=DEADLINE, now=NOW,
        battery_power_w=0.0,
    ) is False
    assert grid_charge_stalled(
        soc_pct=79.0, target_soc=80.807, deadline=DEADLINE, now=NOW,
        battery_power_w=0.0,
    ) is True


def test_evaluate_abort_dry_run():
    v = evaluate_commitment(
        _commitment(),
        now=NOW, soc_pct=20.0, dry_run=True, armed=True,
        data_quality="fresh", grace_elapsed=True)
    assert v.action == "abort"
    assert ABORT_DRY_RUN in v.reason
    assert "80%" in v.reason


def test_evaluate_abort_unarmed():
    v = evaluate_commitment(
        _commitment(),
        now=NOW, soc_pct=20.0, dry_run=False, armed=False,
        data_quality="fresh", grace_elapsed=True)
    assert v.action == "abort"
    assert ABORT_UNARMED in v.reason


def test_evaluate_abort_unsafe():
    v = evaluate_commitment(
        _commitment(),
        now=NOW, soc_pct=20.0, dry_run=False, armed=True,
        data_quality="unsafe", grace_elapsed=True)
    assert v.action == "abort"
    assert ABORT_UNSAFE in v.reason


def test_evaluate_abort_price_fallback():
    """#118: never resume GRID_CHARGE while badge is price_fallback (fixed backup)."""
    v = evaluate_commitment(
        _commitment(),
        now=NOW, soc_pct=20.0, dry_run=False, armed=True,
        data_quality="price_fallback", grace_elapsed=True)
    assert v.action == "abort"
    assert ABORT_PRICE_FALLBACK in v.reason


def test_evaluate_hold_during_grace():
    v = evaluate_commitment(
        _commitment(),
        now=NOW, soc_pct=20.0, dry_run=False, armed=True,
        data_quality="fresh", grace_elapsed=False)
    assert v.action == "hold"


def test_evaluate_resume_when_valid():
    v = evaluate_commitment(
        _commitment(),
        now=NOW, soc_pct=20.0, dry_run=False, armed=True,
        data_quality="fresh", grace_elapsed=True)
    assert v.action == "resume"
    assert "resuming GRID_CHARGE" in v.reason


def test_shutdown_preserve_reason_mentions_auto_and_target():
    note = shutdown_preserve_reason(_commitment(target_soc=72.0))
    assert note is not None
    assert "AUTO" in note
    assert "72%" in note
    assert shutdown_preserve_reason(None) is None


def test_commitment_roundtrip_dict():
    c = _commitment()
    restored = ChargeCommitment.from_dict(c.to_dict())
    assert restored == c
    assert ChargeCommitment.from_dict({"intent": "hold_reserve", "target_soc": 50}) is None
    assert ChargeCommitment.from_dict(None) is None
    assert ChargeCommitment.from_dict({"target_soc": 50}) is None  # missing deadline


# --- control-state persistence -------------------------------------------------------------------

def test_commitment_survives_control_state_roundtrip(tmp_path):
    store = ControlStateStore(str(tmp_path / "c.sqlite"))
    store.init()
    ctl = ModeController(
        _WritesDriver(PhysicalMode.CHARGE), Lifecycle(dry_run=False), dry_run=False,
        on_state_change=store.save,
    )
    ctl.set_charge_commitment(_commitment())
    loaded = store.load()
    assert "charge_commitment" in loaded
    other = ModeController(
        _WritesDriver(PhysicalMode.AUTO), Lifecycle(dry_run=False), dry_run=False)
    other.restore_state(loaded)
    assert other.charge_commitment is not None
    assert other.charge_commitment.target_soc == 80.0
    assert other.charge_commitment.deadline == DEADLINE


def test_note_confirmed_auto_keeps_commitment(tmp_path):
    """#127 shutdown reconcile must NOT wipe the #177 commitment."""
    store = ControlStateStore(str(tmp_path / "c.sqlite"))
    store.init()
    ctl = ModeController(
        _WritesDriver(PhysicalMode.CHARGE), Lifecycle(dry_run=False), dry_run=False,
        on_state_change=store.save,
    )
    ctl.last_confirmed_action = PhysicalMode.CHARGE
    ctl.set_charge_commitment(_commitment())
    ctl.note_confirmed_auto()  # what _shutdown_restore does
    assert ctl.last_confirmed_action is PhysicalMode.AUTO
    assert ctl.charge_commitment is not None
    assert ctl.charge_commitment.target_soc == 80.0
    # Survives a fresh process restore too.
    boot = ModeController(
        _WritesDriver(PhysicalMode.AUTO), Lifecycle(dry_run=False), dry_run=False)
    boot.restore_state(store.load())
    assert boot.charge_commitment is not None
    assert boot.last_confirmed_action is PhysicalMode.AUTO


# --- control-tick resume / abort -----------------------------------------------------------------

def _service(controller, *, dry_run: bool, soc: float = 20.0, data_quality: str = "fresh"):
    ctx = ControlContext()
    svc = ControlService(
        ctx=ctx,
        settings=effective_settings({}),
        controller=controller,
        store=None,
        audit_store=None,
        price_source=None,
        solar_forecast=None,
        site_tz=AMS,
        dry_run=dry_run,
        current_soc=lambda now: soc,
        current_mode=lambda now: controller.driver.current_mode(),
        current_towers=lambda now: None,
        data_quality=lambda now: data_quality,
        car_charging=lambda now: False,
        load_by=lambda starts: {s: 0.0 for s in starts},
        active_strategy=lambda now: "winter",
        validate_plan_obj=lambda plan, now: type("V", (), {"ok": True, "findings": []})(),
        planner_cfg=lambda: None,
        summer_cfg=lambda soc: None,
        adaptive_cfg=lambda: None,
    )
    return svc, ctx


def test_restart_mid_commitment_resumes_charge_when_live():
    """After #127 AUTO restore, a still-valid commitment re-applies CHARGE on a live boot."""
    driver = _WritesDriver(PhysicalMode.AUTO, armed=True)  # post-shutdown_restore
    lc = Lifecycle(dry_run=False, startup_grace_seconds=0.0)
    ctl = ModeController(driver, lc, dry_run=False)
    ctl.last_confirmed_action = PhysicalMode.AUTO
    ctl.set_charge_commitment(_commitment(target_soc=70.0, power_w=4000.0))
    # Mark readiness so we reach CONTROLLING without a real plan.
    lc.start(NOW)
    lc.mark_sensors_validated()
    lc.mark_probe_ok()
    lc.mark_plan_loaded()
    svc, _ = _service(ctl, dry_run=False, soc=25.0)

    # Force CONTROLLING + inject resume via _apply (no plan → effective_intent returns None;
    # exercise the resume helper + decide path directly through resolve+decide).
    lc.tick(NOW)
    assert lc.state is OwnershipState.CONTROLLING
    records, intent, reason, tgt, pw = svc._apply_charge_commitment_to_intent(
        NOW, lc, None, None, None, None, False)
    assert intent is BatteryIntent.GRID_CHARGE_TO_TARGET
    assert tgt == 70.0
    assert any(r["detail"]["outcome"] == "resumed" for r in records)
    assert "resuming GRID_CHARGE" in (reason or "")

    dec = ctl.decide(intent, NOW, target_soc=tgt, power_w=pw, commitment=True)
    assert dec.outcome == "applied"
    assert driver.writes[-1] is PhysicalMode.CHARGE
    assert ctl.charge_commitment is not None  # still active until target/deadline


def test_restart_mid_commitment_dry_run_aborts_with_reason_no_write():
    """Deploy into watch-only: commitment aborted explicitly; battery never written."""
    driver = _WritesDriver(PhysicalMode.AUTO, armed=True)
    lc = Lifecycle(dry_run=True, startup_grace_seconds=0.0)
    ctl = ModeController(driver, lc, dry_run=True)
    ctl.set_charge_commitment(_commitment())
    lc.start(NOW)
    lc.mark_sensors_validated()
    lc.mark_probe_ok()
    lc.mark_plan_loaded()
    svc, _ = _service(ctl, dry_run=True, soc=25.0)
    lc.tick(NOW)
    assert lc.state is OwnershipState.DRY_RUN
    assert lc.can_command(NOW) is False

    records = svc._resolve_charge_commitment(NOW, lc, commanding=False)
    assert ctl.charge_commitment is None
    assert any(r["detail"]["outcome"] == "aborted" for r in records)
    assert any(ABORT_DRY_RUN in r["detail"]["reason"] for r in records)
    assert driver.writes == []


def test_restart_mid_commitment_unsafe_aborts_with_reason():
    driver = _WritesDriver(PhysicalMode.AUTO, armed=True)
    lc = Lifecycle(dry_run=False, startup_grace_seconds=0.0)
    ctl = ModeController(driver, lc, dry_run=False)
    ctl.set_charge_commitment(_commitment())
    lc.start(NOW)
    svc, _ = _service(ctl, dry_run=False, soc=25.0, data_quality="unsafe")
    records = svc._resolve_charge_commitment(NOW, lc, commanding=False)
    assert ctl.charge_commitment is None
    assert any(ABORT_UNSAFE in r["detail"]["reason"] for r in records)


def test_expired_commitment_aborts_on_boot():
    driver = _WritesDriver(PhysicalMode.AUTO, armed=True)
    lc = Lifecycle(dry_run=False, startup_grace_seconds=0.0)
    ctl = ModeController(driver, lc, dry_run=False)
    ctl.set_charge_commitment(_commitment(deadline=NOW - timedelta(minutes=5)))
    lc.start(NOW)
    svc, _ = _service(ctl, dry_run=False, soc=25.0)
    records, intent, *_ = svc._apply_charge_commitment_to_intent(
        NOW, lc, BatteryIntent.ALLOW_SELF_CONSUMPTION, "plan", None, None, False)
    assert ctl.charge_commitment is None
    assert intent is BatteryIntent.ALLOW_SELF_CONSUMPTION
    assert any(ABORT_EXPIRED in r["detail"]["reason"] for r in records)


def test_target_reached_clears_commitment():
    driver = _WritesDriver(PhysicalMode.CHARGE, armed=True)
    lc = Lifecycle(dry_run=False, startup_grace_seconds=0.0)
    ctl = ModeController(driver, lc, dry_run=False)
    ctl.set_charge_commitment(_commitment(target_soc=50.0))
    lc.start(NOW)
    svc, _ = _service(ctl, dry_run=False, soc=55.0)
    records, *_ = svc._apply_charge_commitment_to_intent(
        NOW, lc, BatteryIntent.GRID_CHARGE_TO_TARGET, "charge", 50.0, 4000.0, False)
    assert ctl.charge_commitment is None
    assert any(ABORT_TARGET_REACHED in r["detail"]["reason"] for r in records)


def test_near_target_clears_commitment_without_resume():
    """80.0% vs 80.807%: clear commitment; do not force GRID_CHARGE resume."""
    driver = _WritesDriver(PhysicalMode.IDLE, armed=True)
    lc = Lifecycle(dry_run=False, startup_grace_seconds=0.0)
    ctl = ModeController(driver, lc, dry_run=False)
    ctl.last_confirmed_action = PhysicalMode.CHARGE
    ctl.set_charge_commitment(_commitment(target_soc=80.807))
    lc.start(NOW)
    svc, _ = _service(ctl, dry_run=False, soc=80.0)
    records, intent, *_ = svc._apply_charge_commitment_to_intent(
        NOW, lc, BatteryIntent.HOLD_RESERVE, "hold", None, None, False)
    assert ctl.charge_commitment is None
    assert intent is BatteryIntent.HOLD_RESERVE
    assert any(ABORT_TARGET_REACHED in r["detail"]["reason"] for r in records)
    assert not any(r["detail"].get("outcome") == "resumed" for r in records)
    assert driver.writes == []


def test_persist_charge_commitment_from_service():
    driver = _WritesDriver(PhysicalMode.AUTO, armed=True)
    lc = Lifecycle(dry_run=False, startup_grace_seconds=0.0)
    ctl = ModeController(driver, lc, dry_run=False)
    svc, _ = _service(ctl, dry_run=False, soc=20.0)
    # No plan → deadline falls back to now+4h.
    svc._persist_charge_commitment(NOW, 65.0, 4800.0, "cheap midday")
    assert ctl.charge_commitment is not None
    assert ctl.charge_commitment.target_soc == 65.0
    assert ctl.charge_commitment.deadline == NOW + timedelta(hours=4)


def test_grid_charge_override_keeps_commitment_without_abort_audit():
    """Manual GRID_CHARGE override must not immediately abort the commitment it just created
    (otherwise the abort row becomes the newest battery_decision and lacks desired_mode)."""
    driver = _WritesDriver(PhysicalMode.CHARGE, armed=True)
    lc = Lifecycle(dry_run=False, startup_grace_seconds=0.0)
    ctl = ModeController(driver, lc, dry_run=False)
    ctl.set_charge_commitment(_commitment(target_soc=100.0))
    lc.start(NOW)
    lc.mark_sensors_validated()
    lc.mark_probe_ok()
    lc.mark_plan_loaded()
    lc.tick(NOW)
    svc, _ = _service(ctl, dry_run=False, soc=25.0)
    records, intent, reason, tgt, pw = svc._apply_charge_commitment_to_intent(
        NOW, lc, BatteryIntent.GRID_CHARGE_TO_TARGET, "manual override", 100.0, 4800.0, True)
    assert records == []
    assert ctl.charge_commitment is not None
    assert intent is BatteryIntent.GRID_CHARGE_TO_TARGET
    assert tgt == 100.0


def test_non_charge_override_aborts_commitment_with_reason():
    driver = _WritesDriver(PhysicalMode.CHARGE, armed=True)
    lc = Lifecycle(dry_run=False, startup_grace_seconds=0.0)
    ctl = ModeController(driver, lc, dry_run=False)
    ctl.set_charge_commitment(_commitment())
    lc.start(NOW)
    svc, _ = _service(ctl, dry_run=False, soc=25.0)
    records, intent, *_ = svc._apply_charge_commitment_to_intent(
        NOW, lc, BatteryIntent.ALLOW_SELF_CONSUMPTION, "manual override", None, None, True)
    assert ctl.charge_commitment is None
    assert intent is BatteryIntent.ALLOW_SELF_CONSUMPTION
    assert any("manual_override" in r["detail"]["reason"] for r in records)


def test_shutdown_restore_audit_preserves_commitment_flag():
    """Lifespan shutdown keeps commitment in controller state (interaction with #127)."""
    from fastapi.testclient import TestClient

    from ems.sources.mock import MockSource
    from ems.sources.prices import MockPriceSource
    from ems.web.api import create_app

    driver = _WritesDriver(PhysicalMode.CHARGE, armed=True)
    ctl = ModeController(driver, Lifecycle(dry_run=False), dry_run=False)
    ctl.last_confirmed_action = PhysicalMode.CHARGE
    ctl.set_charge_commitment(_commitment())
    app = create_app(
        MockSource(), dry_run=False, dev_mode="live", tz=AMS,
        price_source=MockPriceSource(AMS), controller=ctl,
        control_cycle_seconds=3600,
    )
    with TestClient(app):
        pass  # graceful shutdown → AUTO
    assert driver.writes[-1] is PhysicalMode.AUTO
    # Commitment must still be present after #127 restore (resume/abort on next boot).
    assert ctl.charge_commitment is not None
    assert ctl.charge_commitment.target_soc == 80.0
    assert ctl.last_confirmed_action is PhysicalMode.AUTO


# --- #479: commitment audit is deduped, the behaviour is not ---

def _live_ctl(mode, commitment):
    driver = _WritesDriver(mode, armed=True)
    lc = Lifecycle(dry_run=False, startup_grace_seconds=0.0)
    ctl = ModeController(driver, lc, dry_run=False)
    ctl.set_charge_commitment(commitment)
    lc.start(NOW)
    return ctl, lc


def test_steady_resume_is_audited_once_but_still_forces_charge_every_cycle():
    ctl, lc = _live_ctl(PhysicalMode.CHARGE, _commitment(target_soc=63.0))
    svc, ctx = _service(ctl, dry_run=False, soc=30.0)
    rows = []
    for i in range(5):
        ctx.held_box["sig"] = None  # what the idempotent decide does every cycle
        recs, intent, _r, tgt, _p = svc._apply_charge_commitment_to_intent(
            NOW + timedelta(minutes=i), lc, BatteryIntent.HOLD_RESERVE, "hold", None, None, False)
        rows += recs
        assert intent is BatteryIntent.GRID_CHARGE_TO_TARGET and tgt == 63.0
    assert [r["detail"]["outcome"] for r in rows] == ["resumed"]


def test_abort_repersist_loop_at_full_is_audited_once():
    # Mini 02-12: SoC 100% ≥ target 100%; abort clears, the idempotent CHARGE re-persists the same
    # commitment, next cycle aborts again — 1,476 identical rows. Still cleared every cycle.
    ctl, lc = _live_ctl(PhysicalMode.CHARGE, _commitment(target_soc=100.0))
    svc, _ = _service(ctl, dry_run=False, soc=100.0)
    rows = []
    for i in range(5):
        if ctl.charge_commitment is None:
            ctl.set_charge_commitment(_commitment(target_soc=100.0))  # the idempotent re-persist
        recs, *_ = svc._apply_charge_commitment_to_intent(
            NOW + timedelta(minutes=i), lc, BatteryIntent.GRID_CHARGE_TO_TARGET, "charge",
            100.0, 4000.0, False)
        rows += recs
        assert ctl.charge_commitment is None
    assert len(rows) == 1 and ABORT_TARGET_REACHED in rows[0]["detail"]["reason"]


def test_a_new_commitment_or_outcome_is_audited_again():
    ctl, lc = _live_ctl(PhysicalMode.CHARGE, _commitment(target_soc=63.0))
    svc, _ = _service(ctl, dry_run=False, soc=30.0)
    first, *_ = svc._apply_charge_commitment_to_intent(
        NOW, lc, None, None, None, None, False)
    ctl.set_charge_commitment(_commitment(target_soc=76.0))  # next night's commitment
    second, *_ = svc._apply_charge_commitment_to_intent(
        NOW, lc, None, None, None, None, False)
    svc._current_soc = lambda now: 80.0  # target reached → a different outcome
    third, *_ = svc._apply_charge_commitment_to_intent(
        NOW, lc, None, None, None, None, False)
    assert [r["detail"]["outcome"] for r in first + second + third] == [
        "resumed", "resumed", "aborted"]


def test_abort_loop_with_a_drifting_fallback_deadline_is_audited_once():
    # No planner deadline: each re-persist gets a fresh now+4h deadline (review #479).
    ctl, lc = _live_ctl(PhysicalMode.CHARGE, _commitment(target_soc=100.0))
    svc, _ = _service(ctl, dry_run=False, soc=100.0)
    rows = []
    for i in range(4):
        t = NOW + timedelta(minutes=i)
        if ctl.charge_commitment is None:
            ctl.set_charge_commitment(
                _commitment(target_soc=100.0, deadline=t + timedelta(hours=4)))
        recs, *_ = svc._apply_charge_commitment_to_intent(
            t, lc, BatteryIntent.GRID_CHARGE_TO_TARGET, "charge", 100.0, 4000.0, False)
        rows += recs
    assert len(rows) == 1


def test_stored_commitment_cannot_replace_or_resurrect_a_resident_goal():
    from ems.planner.reason import format_resident_must_charge_reason

    lc = Lifecycle(dry_run=False, startup_grace_seconds=0.0)
    ctl = ModeController(_WritesDriver(PhysicalMode.AUTO, armed=True), lc, dry_run=False)
    lc.start(NOW)
    svc, _ = _service(ctl, dry_run=False, soc=25.0)
    reason = format_resident_must_charge_reason(50, "04:30", 0.40)
    ctl.set_charge_commitment(_commitment(target_soc=80))
    records, intent, _, tgt, _ = svc._apply_charge_commitment_to_intent(
        NOW, lc, BatteryIntent.GRID_CHARGE_TO_TARGET, reason, 50, 4000, False)
    assert intent is BatteryIntent.GRID_CHARGE_TO_TARGET and tgt == 50
    assert ctl.charge_commitment is None and "resident_plan_changed" in records[0]["summary"]
    ctl.set_charge_commitment(_commitment(target_soc=50, reason=reason))
    records, intent, _, tgt, _ = svc._apply_charge_commitment_to_intent(
        NOW, lc, BatteryIntent.HOLD_RESERVE, "cancelled", None, None, False)
    assert intent is BatteryIntent.HOLD_RESERVE and tgt is None
    assert ctl.charge_commitment is None and "resident_plan_changed" in records[0]["summary"]
