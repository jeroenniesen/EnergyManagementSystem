"""#480: a real-time charge the master labels "discharging" must not be re-commanded.

Mini 03/04/06-12: −4.4 kW and SoC rising, yet the tower label read "discharge". The idempotency
gate re-commanded CHARGE after every dwell (00:30, 00:40, 00:52 …); each write spent a commitment
switch until the daily commitment cap (4/4) blocked the charge. Measured charging power now wins
over a DISCHARGE/IDLE label — never over AUTO, and a real stall still resumes.
"""
from datetime import timedelta

from ems.control.charge_commitment import ChargeCommitment, measured_charge_overrides_label
from ems.domain import PhysicalMode, RawSample
from ems.tests.test_stalled_charge_resume import DEADLINE, NOW, TZ, _controller, _service


def test_helper_only_corrects_discharge_or_idle_on_clear_charging():
    ok = dict(desired_charge=True, battery_power_w=-4400.0)
    assert measured_charge_overrides_label(observed_label="discharge", **ok) is True
    assert measured_charge_overrides_label(observed_label="idle", **ok) is True
    assert measured_charge_overrides_label(observed_label="auto", **ok) is False
    assert measured_charge_overrides_label(observed_label="charge", **ok) is False
    assert measured_charge_overrides_label(observed_label=None, **ok) is False
    assert measured_charge_overrides_label(
        desired_charge=False, observed_label="discharge", battery_power_w=-4400.0) is False
    for w in (None, 0.0, -99.0, 2200.0, "x"):
        assert measured_charge_overrides_label(
            desired_charge=True, observed_label="discharge", battery_power_w=w) is False
    assert measured_charge_overrides_label(
        desired_charge=True, observed_label="discharge", battery_power_w=-100.0) is True


def _charging_setup(label: PhysicalMode, watts: float):
    controller = _controller(dwell=600.0)
    controller.driver.apply(PhysicalMode.CHARGE, target_soc=63.0)
    controller.last_requested_action = PhysicalMode.CHARGE
    controller.last_confirmed_action = PhysicalMode.CHARGE
    controller.commitment_switches_today = 1
    controller._counter_date = NOW.astimezone(TZ).date()
    controller.last_switch_at = NOW - timedelta(minutes=11)  # dwell elapsed
    controller.set_charge_commitment(ChargeCommitment(
        target_soc=87.0, deadline=DEADLINE, reason="cheap window",
        applied_at=NOW - timedelta(minutes=11), power_w=4400.0,
    ))
    svc, ctx = _service(controller, soc=55.0)
    svc._current_mode = lambda now: label

    def tick(at, w=None):
        ctx.sample_cache["sample"] = RawSample(
            grid_power_w=4800.0, solar_power_w=0.0,
            battery_power_w=watts if w is None else w,
            ev_power_w=0.0, soc_pct=55.0)
        ctx.sample_cache["at"] = at
        return svc.control_tick(at)
    return controller, tick


def _writes(rows):
    return [r for r in rows if (r.get("detail") or {}).get("outcome") == "applied"]


def test_discharge_label_while_charging_is_not_recommanded():
    controller, tick = _charging_setup(PhysicalMode.DISCHARGE, -4400.0)
    rows = []
    for k in range(4):
        rows += tick(NOW + timedelta(minutes=11 * k))
    assert _writes(rows) == []
    assert controller.commitment_switches_today == 1
    notes = [r for r in rows if (r.get("detail") or {}).get("event") == "measured_charge_label"]
    assert len(notes) == 1  # explained once per episode
    assert "treating as charging" in notes[0]["summary"]


def test_discharge_label_without_charging_power_still_recommands():
    # A real stop (0 W) under a wrong label is a stall: the resume must still go out.
    controller, tick = _charging_setup(PhysicalMode.DISCHARGE, 0.0)
    rows = tick(NOW)
    assert len(_writes(rows)) == 1
    assert controller.commitment_switches_today == 2


def test_auto_label_is_never_overridden():
    # The battery may genuinely have dropped back to self-consumption — keep the dwell-gated retry.
    controller, tick = _charging_setup(PhysicalMode.AUTO, -4400.0)
    rows = tick(NOW) + tick(NOW + timedelta(minutes=1))  # re-entry confirms over 2 cycles
    assert len(_writes(rows)) == 1


def test_idle_label_after_restart_is_not_recommanded():
    # After a restart last_confirmed_action is not CHARGE, so the #163 idle hold does not apply.
    controller, tick = _charging_setup(PhysicalMode.IDLE, -4400.0)
    controller.last_confirmed_action = PhysicalMode.AUTO
    rows = tick(NOW) + tick(NOW + timedelta(minutes=11))
    assert _writes(rows) == []
    assert controller.commitment_switches_today == 1


def test_power_dip_mid_episode_does_not_repeat_the_note():
    controller, tick = _charging_setup(PhysicalMode.DISCHARGE, -4400.0)
    controller.min_dwell = timedelta(hours=1)  # keep the 0 W dip cycle from writing
    rows = tick(NOW) + tick(NOW + timedelta(minutes=1), w=-50.0) + tick(NOW + timedelta(minutes=2))
    notes = [r for r in rows if (r.get("detail") or {}).get("event") == "measured_charge_label"]
    assert len(notes) == 1
