"""Control service + control-cycle state (BACKLOG B-46, stage 1).

The EMS "brain" — the periodic sense→plan→decide→act→confirm loop (SPEC §13 `cycle()`) — used to
live entirely as nested closures inside `create_app`, sharing ~10 mutable `*_box` dicts and reaching
19 collaborators through closure capture. B-46 lifts the *seam* out: the mutable state becomes a
typed `ControlContext`, and the decision/plan/act logic becomes `ControlService` methods that take
their collaborators explicitly via the constructor. The result is a unit that can be constructed and
ticked with mocks, outside FastAPI (see `ems/tests/test_control_service.py`).

STAGE 1 is deliberately conservative — it moves the *control cycle and its state*, not the whole
organ. The coalesced live reads (`_current_sample`/`_current_towers`/…), the data-quality /
freshness helpers, the strategy/hysteresis resolution and the planner-config builders stay as
closures in `api.py` and are injected here as plain callables (a clean, mockable seam); the
endpoints keep calling those same closures unchanged. `api.py` constructs one `ControlService`
and delegates the control loop / override-triggered cycle to it, keeping thin aliases so every
existing route and every closure-testing test keeps working.

SETTINGS: `settings` is THE live effective-settings dict — mutated in place by the lifespan and by
POST /api/settings (never rebound). The service holds the reference (never a copy), exactly like
`AppContext.settings_cache`, so a just-saved value takes effect on the very next cycle.
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from ems.application.protocols import DataQuality, PlanValidator
from ems.battery_limits import can_plan_must_charge, effective_floor_from_settings
from ems.clock import Clock, SystemClock
from ems.consumers.start_advice import accepted_load_bump_w, accepted_windows_revision
from ems.control.car_mode import (
    _RESERVE_ENTER_PP,
    CarModeAction,
    decide_car_mode_action,
    predict_house_load_w,
)
from ems.control.charge_commitment import (
    ChargeCommitment,
    evaluate_commitment,
    grid_charge_stalled,
    measured_charge_overrides_label,
)
from ems.control.command_fence import (
    BatteryCommandFence,
    CommandClass,
    CommandTicket,
)
from ems.control.decision import ControlDecisionEngine
from ems.control.execution import CommandExecutionBoundary
from ems.control.loop_counters import LOOP_COUNTERS
from ems.control.mode_controller import ModeController
from ems.control.override import NONE as OVERRIDE_NONE
from ems.control.override import Override
from ems.control.reconciliation import CommandReconciliation
from ems.control.safety import (
    SafetyValidator,
    plan_has_later_peak,
    resolve_floor_anti_flap,
    resolve_peak_hold_anti_flap,
)
from ems.domain import BatteryIntent, CapabilityReport, PhysicalMode
from ems.freshness import stale_flags
from ems.lifecycle import Lifecycle, OwnershipState
from ems.perf import PERF_BUDGETS, REGISTRY, atimed, timed
from ems.planner import programs
from ems.planner.adaptive import AdaptiveConfig
from ems.planner.base import PlannerRequest
from ems.planner.budgets import (
    clamp_cycle_budget,
    read_already_bought_today,
    read_cycle_throughput_today,
)
from ems.planner.charge_need import compute_charge_need
from ems.planner.factory import build_planner
from ems.planner.must_charge import nightly_deadline
from ems.planner.projection import BatteryModel, mark_floor_holds, project_energy
from ems.planner.reason import NIGHTLY_CHARGE_SUFFIX, is_resident_must_charge_reason
from ems.planner.recovery import (
    NOT_APPLICABLE,
    CompletionStatus,
    honest_partial_from_projection,
    recover_if_needed,
)
from ems.planner.rule_based import PlannerConfig
from ems.planner.strategy import HysteresisState, resolve_strategy_hysteretic
from ems.planner.summer import SummerConfig
from ems.planner.trading import trading_config_from_settings
from ems.price_quality import PriceHorizonStatus, validate_price_horizon
from ems.runtime.heartbeat import touch_control
from ems.sources.base import Source
from ems.sources.battery import BatteryWriteUnconfirmed, intent_to_mode
from ems.tariffs import setting_price_includes_all_fees

_log = logging.getLogger("ems.recorder")


def _current_slot_is_solar_soak(plan, now: datetime) -> bool:
    """True when the plan slot covering ``now`` is a deliberate winter solar soak (B3)."""
    if plan is None or not hasattr(plan, "intent_at"):
        return False
    from ems.planner.reason import is_solar_soak_slot

    return is_solar_soak_slot(plan.intent_at(now))


class _CommandSuperseded(Exception):
    """Internal control-flow signal: this cycle lost the command-generation race."""

# How long a live meter/SoC read is reused before the hardware is re-read (UI-tunable via
# control.live_read_seconds; this is the fallback). Moved from api.py with the coalesced reads.
_LIVE_SAMPLE_COALESCE_SECONDS = 30.0
# Max age of a last-good sample before SoC is treated as unknown (#134). Aligns with the default
# FreshnessTracker stale window so a kept-after-failure reading cannot outlive freshness.
_SAMPLE_MAX_AGE_SECONDS = 600.0
# Seasonal-transition hysteresis persistence (§8.4 / B-15). The KEY is also read by the api.py
# lifespan to SEED the box at boot, so it's exported here as the single source of truth.
HYSTERESIS_KEY = "strategy:hysteresis"
HYSTERESIS_TTL_SECONDS = 90 * 24 * 3600.0  # long enough to bridge shoulder-season gaps


def _stamp_already_bought(cfg: Any, bought: float | None) -> Any:
    """Attach today's history total without changing any other planner knob."""
    if cfg is None or not hasattr(cfg, "already_bought_today_kwh"):
        return cfg
    return replace(cfg, already_bought_today_kwh=bought)


def _with_throughput(cfg: Any, throughput: tuple[float, float] | None) -> Any:
    if cfg is None or not hasattr(cfg, "charged_today_kwh"):
        return cfg
    charged, discharged = (None, None) if throughput is None else throughput
    return replace(cfg, charged_today_kwh=charged, discharged_today_kwh=discharged)


def apply_control_settings(controller: ModeController, settings: dict[str, Any]) -> None:
    """Push live `control.*` limits onto the ModeController (preserves switch counters)."""
    controller.max_switches_per_day = int(settings["control.max_switches_per_day"])
    controller.max_commitment_switches_per_day = int(
        settings["control.max_commitment_switches_per_day"])
    controller.min_dwell = timedelta(seconds=float(settings["control.min_dwell_seconds"]))
    controller.allow_export_discharge = bool(
        settings.get("control.allow_export_discharge", False))


# --- Cluster per-tower mode mapping (moved verbatim from api.py; re-exported there) --------------
# Cluster per-tower mode LABEL (from tower_mode_label) → PhysicalMode, so the coalesced cluster
# read can serve the control loop's idempotency/reachability without a separate master mode-read.
_LABEL_TO_MODE = {
    "self-consumption": PhysicalMode.AUTO,
    "standby": PhysicalMode.IDLE,
    "charging": PhysicalMode.CHARGE,
    "discharging": PhysicalMode.DISCHARGE,
    "outdoor": PhysicalMode.AUTO,
    "schedule": PhysicalMode.AUTO,
}
# Mode FAMILY for cluster-consistency checks: the STABLE distinction is vendor self-consumption
# (mode 1) vs EMS real-time control (mode 4). charging/discharging/standby are transient real-time
# states (a battery that finished charging shows "standby", not "charging") — so we compare at the
# family level to avoid false "didn't follow" flags. outdoor/schedule/unknown → None (don't judge).
_REALTIME_LABELS = {"standby", "charging", "discharging"}


def _tower_family(label: str | None) -> str | None:
    if label == "self-consumption":
        return "self-consumption"
    if label in _REALTIME_LABELS:
        return "real-time"
    return None


def _commanded_family(mode: PhysicalMode) -> str:
    return "self-consumption" if mode is PhysicalMode.AUTO else "real-time"


def cluster_laggards(desired: PhysicalMode, towers) -> list:
    """Towers NOT in the commanded mode FAMILY (pure; see `cluster_drift_record` for the model).

    Commanded real-time: judge the MASTER only (a following slave keeps reporting
    self-consumption). Commanded AUTO: every online tower must be back in self-consumption."""
    if not towers:
        return []
    want = _commanded_family(desired)
    if want == "self-consumption":
        judged = [t for t in towers if t.online]
    else:
        masters = [t for t in towers if t.online and t.role == "master"]
        judged = masters or [t for t in towers if t.online]
    return [t for t in judged if t.mode and _tower_family(t.mode) not in (want, None)]


# --- Car-charging discharge session constants + pure decisions (moved verbatim from api.py) -------
# How far back to pull observation rows for the non-EV house-load prediction (same-weekday-hour
# matched inside predict_house_load_w). Four weeks gives a few samples per (weekday, hour) bucket;
# a bounded, cheap query cached per control cycle. Horizon: the next ~2h the car keeps charging.
_CAR_PRED_LOOKBACK_DAYS = 28
_CAR_PRED_HORIZON_HOURS = 2.0
# A SEPARATE, deliberately conservative safety dwell between car-mode battery commands (independent
# of the planner's own min_dwell/cap, which a car-session command bypasses as a priority action).
# It bounds how often a moving prediction can re-command the setpoint, on top of car_mode's own
# rebond threshold.
_CAR_SESSION_DWELL = timedelta(minutes=10)
# Hard belt-and-braces ceiling on commands per session — beyond this we hold the last setpoint and
# warn, so a pathologically oscillating prediction can never hammer the battery.
_CAR_SESSION_MAX_COMMANDS = 6
_CAR_ATTEMPTED_OUTCOMES = frozenset(
    {"applied", "unconfirmed", "failed_recovered", "failed_unrecovered"})
# Outcomes that mean the last car command may NOT have actually taken (F1 reconciliation): a
# timed-out write, or a rejection — the battery might still be draining into the car, so re-command.
_CAR_BAD_OUTCOMES = frozenset({"unconfirmed", "failed_recovered", "failed_unrecovered"})


def _decide_car_command(
    session: dict, car_action: CarModeAction, now: datetime, *,
    observed_mode: PhysicalMode | None = None,
    dwell: timedelta = _CAR_SESSION_DWELL, max_commands: int = _CAR_SESSION_MAX_COMMANDS,
    reconcile_spacing: timedelta = _CAR_SESSION_DWELL,
) -> tuple[bool, dict, str]:
    """PURE. Given the current car-session box, the discharge `CarModeAction` decided this cycle and
    `now`, decide whether to actually (re-)command the battery and compute the NEXT session box.

    Returns ``(command, next_session, event)`` where `event` is one of ``"start"`` (first command of
    a session), ``"recommand"`` (a later prediction-driven command), ``"reconcile"`` (a safety
    re-command because the battery isn't actually discharging — see F1), ``"hold"`` (keep the
    current setpoint, no write), ``"cap"`` (a prediction re-command was wanted but the per-session
    command budget is spent → hold+warn) or ``"cap_reconcile"`` (a RECONCILE re-command was wanted
    but the budget is spent → the caller must fall back to the safe HOLD path, never keep holding a
    discharge setpoint the battery never adopted).

    Layered on top of `car_action.recommand` (car_mode's own bounded re-command rule) are two extra
    safety gates in the wiring: a >= `dwell` gap between prediction-driven commands, and a hard
    `max_commands` ceiling per session. This keeps a whole charging session to a handful of writes
    even with a noisy prediction.

    F1 (observed-mode reconciliation): a first write that returns 'unconfirmed' advances the box as
    if it applied, so with a stable prediction the ordinary re-command never fires again and the
    battery can sit in vendor AUTO draining into the car all session. So, independently of the
    prediction, if the session is ACTIVE but the battery is OBSERVED to not be DISCHARGE (a known
    non-DISCHARGE mode), or the last command's outcome was unconfirmed/failed, a re-command is DUE —
    on a SHORT `reconcile_spacing` (>= 1 control cycle, NOT the 10-min prediction dwell; this is
    safety reconciliation), still bounded by `max_commands`."""
    active = bool(session.get("active"))
    setpoint = session.get("setpoint_w")
    commands = int(session.get("commands") or 0)
    commanded_at = session.get("commanded_at")
    last_outcome = session.get("last_outcome")
    first = not active
    elapsed: timedelta | None = None
    if commanded_at:
        try:
            elapsed = now - datetime.fromisoformat(commanded_at)
        except (TypeError, ValueError):
            elapsed = None  # a corrupt timestamp must never wedge the session
    dwell_ok = elapsed is None or elapsed >= dwell
    reconcile_ok = elapsed is None or elapsed >= reconcile_spacing

    # F1: is a safety reconciliation re-command due? Only for an ACTIVE session, when we can see the
    # setpoint didn't take: a KNOWN non-DISCHARGE observed mode (None = unreadable, don't assume
    # drift), or a bad last outcome. Spaced by reconcile_spacing, not the 10-min prediction dwell.
    battery_not_discharging = (
        observed_mode is not None and observed_mode is not PhysicalMode.DISCHARGE)
    reconcile = active and reconcile_ok and (
        battery_not_discharging or last_outcome in _CAR_BAD_OUTCOMES)

    ordinary = car_action.recommand and (first or dwell_ok)
    want = ordinary or reconcile
    if want and commands >= max_commands:
        # Budget spent. If a reconcile was due, holding a discharge setpoint the battery never
        # adopted just keeps draining into the car — the caller must fall back to the safe HOLD.
        return False, dict(session, active=True), ("cap_reconcile" if reconcile else "cap")
    if want:
        nxt = {"active": True, "setpoint_w": car_action.power_w,
               "commanded_at": now.isoformat(), "commands": commands + 1}
        event = "start" if first else ("reconcile" if reconcile and not ordinary else "recommand")
        return True, nxt, event
    # Hold this cycle — keep the session alive at its current setpoint (first cycle seeds it).
    seed = setpoint if setpoint is not None else car_action.power_w
    return False, {"active": True, "setpoint_w": seed,
                   "commanded_at": commanded_at, "commands": commands}, "hold"


def _decide_car_session_end(
    session: dict, *, car_below_threshold: bool, end_cycles: int,
) -> tuple[bool, int]:
    """PURE. Session-END hysteresis (production audit: a Tesla's charging power briefly dips below
    `control.car_charging_threshold_w` — three-phase balancing / ramp pauses — so an active session
    was ending and immediately restarting, each flip issuing a battery mode command).

    Given the current session box and whether THIS cycle read below the threshold, decide whether
    the session should actually end now. Only a below-threshold READ (`car_below_threshold=True`)
    counts toward the grace window: `end_cycles` (>= 1) consecutive below-threshold cycles are
    required before ending, and the counter resets the moment a cycle reads above threshold again.
    `car_below_threshold=False` (this cycle's car reading is still above the threshold, but the
    session is ending for some OTHER reason — the reserve floor reached, the master switch toggled
    off) always ends the session on the spot, counter reset to 0 — those are genuine state changes,
    never power-reading noise, and must never be delayed (safety).

    Returns ``(end_now, next_below_threshold_cycles)``; the caller resets the whole box when
    `end_now`, else merges the counter back into the session box. Session START is untouched —
    it stays immediate, handled entirely by `_decide_car_command` above."""
    if not car_below_threshold:
        return True, 0
    cycles = int(session.get("below_threshold_cycles") or 0) + 1
    if cycles < max(1, end_cycles):
        return False, cycles
    return True, 0


def _decide_grace_action(
    *, override_active: bool, failsafe: bool, soc_pct: float | None, min_reserve_soc: float,
) -> str:
    """PURE. Within the below-threshold GRACE window (a car session is active and the car dipped
    below the charging threshold, but the end-hysteresis has not yet elapsed), decide what to do
    THIS cycle. The grace window's job is to bridge a brief EV-power dip WITHOUT resuming the plan;
    but three things must still act immediately rather than be swallowed by the grace hold:

      * ``"fall_through"`` — a manual override or a data-quality fail-safe wants the battery NOW;
        the caller ends the session and lets the ordinary decide() apply the effective intent this
        cycle (F3: the grace short-circuit must never swallow an override / fail-safe). Unknown SoC
        (`None`) is also fall-through — never invent 0% and trip the reserve floor (#134).
      * ``"reserve_hold"`` — SoC is at/within the reserve floor band; the caller ends the session
        and holds at the reserve floor now, rather than keep discharging the last setpoint through
        the grace window on a nearly-drained battery (F5).
      * ``"hold"`` — a genuine benign EV-power blip; hold the current setpoint through the grace
        window (unchanged behaviour — the reason the grace window exists).

    An override (deliberate operator action) takes precedence over the reserve floor."""
    if override_active or failsafe or soc_pct is None:
        return "fall_through"
    if soc_pct <= min_reserve_soc + _RESERVE_ENTER_PP:
        return "reserve_hold"
    return "hold"


def _commit_hysteresis_state(
    box: dict, lock: threading.Lock, new_state: HysteresisState,
    cache_store: Any | None, key: str, ttl: float, log: logging.Logger = _log,
) -> bool:
    """Thread-safe adopt-and-persist of a seasonal-transition `HysteresisState` (F6).

    `_commit_hysteresis` is reached from THREE unsynchronised threads — the periodic control loop,
    an override-triggered control cycle, and a synchronous dashboard read that resolves the strategy
    — each doing a read-modify-write on the shared `box` plus a `cache_store.set`. Without a lock
    two writers can interleave the box assignment and the persist, losing an update / corrupting the
    KV write. This serialises the whole RMW+persist under `lock`. Returns whether the state changed
    (the TTL is refreshed on every call either way, so a quiet season doesn't expire). Best-effort
    persist: a cache hiccup must never break strategy resolution."""
    with lock:
        changed = new_state != box["state"]
        box["state"] = new_state
        if cache_store is not None:
            try:
                cache_store.set(key, new_state.to_json(), ttl)
            except Exception:
                log.debug("hysteresis state persist failed (non-fatal)", exc_info=True)
        return changed


@dataclass
class ControlContext:
    """The mutable state the control cycle OWNS, as explicit typed fields instead of ~10 free
    `*_box` dicts captured by closure in `create_app`. Every field is the SAME shared object the
    service and (for a few) the read endpoints mutate in place — always pass the reference, never a
    copy (the `settings_cache` convention).

    The dicts keep their single-key `{"...": ...}` box shape deliberately: it lets a closure or a
    method mutate the value through a stable reference (rebinding a bare attribute wouldn't be seen
    by another holder). Initial values match the old `create_app` locals byte-for-byte."""

    # Current manual override (expiry evaluated per request); loaded in lifespan, set by POST
    # /override. Read by the read endpoints AND the control service's effective-intent.
    override_box: dict[str, Override] = field(default_factory=lambda: {"ov": OVERRIDE_NONE})
    # Seasonal-transition hysteresis memory (SPEC §8.4 / B-15). Seeded from the KV cache at boot,
    # persisted only when it CHANGES. Owned by api.py's strategy resolution; lives here so it is one
    # explicit piece of control state.
    hysteresis_box: dict[str, HysteresisState] = field(
        default_factory=lambda: {"state": HysteresisState()})
    # Serialise the hysteresis read-modify-write + persist across the three threads that reach
    # `_commit_hysteresis_state` (periodic loop / override cycle / sync dashboard read) — see F6. A
    # threading.Lock (NOT asyncio.Lock): those paths run synchronously via asyncio.to_thread.
    hysteresis_lock: threading.Lock = field(default_factory=threading.Lock)
    # Serialise control cycles: the periodic loop and an immediate override-triggered cycle must not
    # run decide()/apply() concurrently (two writes racing the battery).
    control_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # Short in-memory coalescing of the (slow) live meter/SoC read + the per-tower cluster read, so
    # one dashboard refresh that fans out to several endpoints reads the hardware once. The
    # single-flight locks mean exactly ONE thread reads per window at cache expiry (flood safety).
    sample_cache: dict[str, Any] = field(
        default_factory=lambda: {"sample": None, "at": None, "soc_at": None})
    tower_cache: dict[str, Any] = field(default_factory=lambda: {"towers": None, "at": None})
    sample_lock: threading.Lock = field(default_factory=threading.Lock)
    tower_lock: threading.Lock = field(default_factory=threading.Lock)
    # B-48 / #87: plan_with_recovery + forward-projection memoized per quantized coalesce
    # window so a dashboard poll (many endpoints × many clients) builds the plan/projection
    # once, not ~6–16×. `key` is the quantized datetime; only successful (non-None) results
    # are published — a failed/`None` build must miss again so the next caller (incl. the
    # control tick) can retry when prices/SoC arrive. Forward also carries `generation`,
    # bumped on invalidate so an in-flight projection cannot republish a pre-clear bundle.
    # Single-slot cache: any caller whose quantized key differs (replay / historical `now`)
    # evicts the live entry — fine for wall-clock UTC production callers.
    plan_cache: dict[str, Any] = field(
        default_factory=lambda: {"key": None, "result": None, "at": None, "builds": 0})
    plan_lock: threading.Lock = field(default_factory=threading.Lock)
    forward_cache: dict[str, Any] = field(
        default_factory=lambda: {
            "key": None, "result": None, "at": None, "builds": 0, "generation": 0,
        })
    forward_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    forward_clear_lock: threading.Lock = field(default_factory=threading.Lock)
    # Cluster-drift dedup: the signature of towers currently NOT in the commanded mode family, so a
    # mismatch (or its resolution) is audited ONCE per episode. Also read by /api/diagnostics.
    drift_box: dict[str, Any] = field(default_factory=lambda: {"sig": None})
    # Held-decision dedup: the (outcome, desired_mode) last audited as a HELD/blocked decision
    # (dwell/cap/not_controlling/unconfirmed), so a recurring hold is explained ONCE, not per cycle.
    held_box: dict[str, Any] = field(default_factory=lambda: {"sig": None})
    # Measured-charge label correction (#480): the observed label last overridden by measured
    # charging power, so the correction is explained ONCE per episode, not per cycle.
    label_override_box: dict[str, Any] = field(default_factory=lambda: {"sig": None})
    # Charge-commitment audit dedup (#479): the (outcome, code, target, deadline) last audited for a
    # commitment, so a steady state is explained ONCE. It cannot ride held_box — the idempotent
    # decide clears that every cycle, which made "resumed" (and the abort → re-persist → abort
    # loop at a reached target) write one row per cycle (2,564 + 1,476 on the Mini in 60 days).
    # Audit only: the commitment itself is still evaluated and acted on every cycle.
    commitment_audit_box: dict[str, Any] = field(default_factory=lambda: {"sig": None})
    # Intent-persistence anti-flap state (07-12 guardrail-starvation incident: 13 routine
    # auto<->idle flaps burned the daily switch cap by 09:48 and then starved a COMMITTED
    # grid-charge). A ROUTINE (non-AUTO) intent change must be OBSERVED for
    # control.intent_persistence_cycles consecutive cycles before it may command the battery.
    # `mode` = the routine desired mode currently accumulating consecutive cycles (or None);
    # `count` = how many consecutive cycles it has been the pending routine switch. The one-row
    # dedup of the "confirming next cycle" audit rides the existing held_box (cleared on any real
    # write), so a flap costs at most one row per flap, never one per cycle.
    intent_persist_box: dict[str, Any] = field(
        default_factory=lambda: {"mode": None, "count": 0})
    # Floor anti-flap latch (#165): once SoC is at/below min_reserve_soc, suppress
    # hold_reserve↔AUTO oscillation until SoC recovers (+3pp hysteresis). `holding` carries the
    # latch across cycles; `audit_sig` dedupes the "why not switching" audit row (held_box is
    # cleared on every idempotent decide, so it cannot own this dedupe).
    floor_anti_flap_box: dict[str, Any] = field(
        default_factory=lambda: {"holding": False, "audit_sig": None})
    # Peak-hold anti-flap latch (EMS-38): above the floor band, arm on planner HOLD with a later
    # peak so morning HOLD↔ALLOW thrash cannot drain bought energy and burn commitment switches
    # on catch-up CHARGE. Fresh ALLOW is never remapped (summer / fail-safe). `no_peak_streak`
    # clears the latch after sustained no-peak cycles (#442 no-trade preserve). Same audit_sig
    # shape as floor_anti_flap_box.
    peak_hold_anti_flap_box: dict[str, Any] = field(
        default_factory=lambda: {"holding": False, "audit_sig": None, "no_peak_streak": 0})
    # Captured by control_tick after effective_intent returns so a control.overrun audit row can
    # attribute the breach to the value the tick reached (B-80 task 4 review). Read by
    # _handle_overrun. None when no tick has run yet (or the tick timed out before reaching
    # effective_intent, e.g. hung in the sense phase).
    intended_mode_box: dict[str, Any] = field(default_factory=lambda: {"value": None})
    # Car-charging discharge session (feat/car-charge-modes). IN-MEMORY ONLY: a restart mid-session
    # simply starts a fresh session and re-commands ONCE next cycle (documented, acceptable). Keys:
    # {active, setpoint_w (last commanded W), commanded_at (iso of last car command), commands,
    # below_threshold_cycles (the end-hysteresis counter, see car_session_end_if_active),
    # reserve_hold (the F2 reserve-floor hysteresis latch), last_outcome (the last car command's
    # controller outcome, for the F1 observed-mode reconciliation)}.
    car_session: dict[str, Any] = field(default_factory=lambda: {
        "active": False, "setpoint_w": None, "commanded_at": None, "commands": 0,
        "below_threshold_cycles": 0, "reserve_hold": False, "last_outcome": None,
        "deferred_charge_cycles": 0})
    # One-shot latch: the next plan_with_recovery should run winter catch-up after a car session
    # that blocked planner grid-charge (deferral or discharge session).
    car_catchup_box: dict[str, bool] = field(default_factory=lambda: {"pending": False})
    # Per-control-cycle cache of recent observation rows for the non-EV house-load prediction,
    # refreshed by the async control cycle ONLY while the car is charging (a bounded, cheap query).
    car_obs_box: dict[str, Any] = field(default_factory=lambda: {"rows": None, "at": None})
    # Strong refs to fire-and-forget override-triggered control cycles (_spawn_tracked). Without
    # this the loop keeps only a weak ref and the task can be GC'd mid-run (the "charge now" no-op).
    override_tasks: set[asyncio.Task] = field(default_factory=set)
    # Cached expected-load profile (learned async in _forward_projection) so the sync plan path can
    # feed the adaptive charger without its own DB read. None until the first projection runs.
    load_profile_box: dict[str, Any] = field(default_factory=lambda: {"profile": None})
    # Cached daily_energy.ev_kwh rows for winter EV-exogenous advisory (#181 / W-B1). Warmed by
    # refresh_ev_daily / _forward_projection; None ⇒ estimator fail-softs to 0 kWh.
    ev_daily_box: dict[str, Any] = field(default_factory=lambda: {"rows": None, "at": None})
    # SAF-01: one synchronous generation fence owns outstanding-work truth AND the physical command
    # boundary. Async timeouts cannot release or overlap a live worker-thread device call.
    command_fence: BatteryCommandFence = field(default_factory=BatteryCommandFence)
    # Strong refs to the shielded to_thread writer tasks so a timed-out (shield-protected) worker
    # can't be GC'd before it runs its slot-releasing `finally` — the event loop keeps only a weak
    # ref (cf. override_tasks / _spawn_tracked). Discarded on the task's done-callback.
    writer_tasks: set = field(default_factory=set)
    # Belt-and-suspenders restart gate: set the instant a restart passes idle-and-safe so no new
    # write starts in the sub-second window before the process actually exits (checked atomically
    # atomically with every writer reservation inside command_fence). A pure "stop work" flag.
    draining: bool = False
    # Single probe result shared by goal admission, planning and validation. Drivers need
    # only return a report from probe(), never maintain a separate cache for the planner.
    capability: CapabilityReport | None = None
    # Resident must-charge override (#322). ``rec`` is a MustChargeOverride or None; ``warning``
    # is the latest unreachable-target reason from the planner (display only).
    must_charge_box: dict[str, Any] = field(
        default_factory=lambda: {"rec": None, "warning": None},
    )


class ControlService:
    """Owns the control cycle: the plan-to-act path, the intent resolution, the car-charging session
    lifecycle, and the single per-cycle battery write. Collaborators are injected explicitly so the
    service is testable outside FastAPI. The coalesced live reads, data-quality, strategy resolution
    and planner-config builders stay in `api.py` and are passed here as callables (`current_soc`,
    `data_quality`, `active_strategy`, `planner_cfg`, …) — the seam B-46 stage 2 pushes further."""

    def __init__(
        self,
        *,
        ctx: ControlContext,
        settings: dict[str, Any],
        controller: Any | None,
        store: Any | None,
        audit_store: Any | None,
        price_source: Any | None,
        solar_forecast: Any | None,
        site_tz: Any,
        dry_run: bool,
        control_cycle_seconds: float = 300.0,
        clock: Clock | None = None,
        # B-46 stage 2: the coalesced live reads need the meter/battery `source` and the seasonal
        # strategy resolution needs the KV `cache_store`; both are OPTIONAL so a unit test can build
        # the service with only the injected callables below (no hardware, no cache).
        source: Any | None = None,
        cache_store: Any | None = None,
        # --- injected callables ------------------------------------------------------------------
        # `data_quality`/`validate_plan_obj` stay api.py closures (freshness- and capability-bound,
        # web-facing) and are always injected. The rest are the reads / config builders / strategy
        # resolution B-46 stage 2 moved INTO this service as methods: they default to those methods,
        # so api.py leaves them None (the service is self-contained), while test_control_service
        # keeps injecting trivial stand-ins (no `source`/`cache_store` needed) — construction and
        # every behaviour-through-the-closures test are byte-for-byte unchanged.
        data_quality: DataQuality,
        validate_plan_obj: PlanValidator,
        current_soc: Callable[[datetime], float | None] | None = None,
        current_mode: Callable[[datetime], PhysicalMode | None] | None = None,
        current_towers: Callable[[datetime], Any] | None = None,
        car_charging: Callable[[datetime], bool] | None = None,
        load_by: Callable[[list[datetime]], dict[datetime, float]] | None = None,
        active_strategy: Callable[[datetime], str] | None = None,
        planner_cfg: Callable[[], Any] | None = None,
        summer_cfg: Callable[[float], Any] | None = None,
        adaptive_cfg: Callable[[], Any] | None = None,
        stale_signals: Callable[[datetime], set[str]] | None = None,
    ) -> None:
        self._ctx = ctx
        self._clock = clock if clock is not None else SystemClock()
        self._settings = settings  # the live shared dict — never copied (see module docstring)
        self._controller = controller
        self._store = store
        self._audit_store = audit_store
        self._price_source = price_source
        self._solar_forecast = solar_forecast
        self._site_tz = site_tz
        self._dry_run = dry_run
        self._control_cycle_seconds = control_cycle_seconds
        self._source = source
        self._cache_store = cache_store
        self._writer_local = threading.local()
        self._execution = (CommandExecutionBoundary(controller, ctx.command_fence)
                           if controller is not None else None)
        self._reconciliation = CommandReconciliation(ctx.command_fence)
        self._price_horizon_status: PriceHorizonStatus | None = None
        # Latched while a recent control.overrun is active (B-09 / #73) — set in `_handle_overrun`,
        # cleared on the next cycle that completes without an overrun so /api/alerts can surface it.
        self._control_overrun_active: bool = False
        self._data_quality = data_quality
        self._validate_plan_obj = validate_plan_obj
        self._safety = SafetyValidator(
            data_quality=self._data_quality,
            validate_plan=lambda plan, now: self._validate_plan_obj(plan, now),
        )
        # Resolve each moved dependency to the injected stand-in when given (tests), else this
        # service's own method (production). Internals call `self._<name>` throughout, unchanged.
        self._current_soc = current_soc if current_soc is not None else self.current_soc
        self._current_mode = current_mode if current_mode is not None else self.current_mode
        self._current_towers = (
            current_towers if current_towers is not None else self.current_towers)
        self._car_charging = car_charging if car_charging is not None else self.car_charging
        self._load_by = load_by if load_by is not None else self.load_by
        self._active_strategy = (
            active_strategy if active_strategy is not None else self.active_strategy)
        self._planner_cfg = planner_cfg if planner_cfg is not None else self.planner_cfg
        self._summer_cfg = summer_cfg if summer_cfg is not None else self.summer_cfg
        self._adaptive_cfg = adaptive_cfg if adaptive_cfg is not None else self.adaptive_cfg
        self._stale_signals = stale_signals
        self._bought_today_memo_key: datetime | None = None
        self._bought_today_memo_val: float | None = None
        self._decision_engine = ControlDecisionEngine(
            data_quality=self._data_quality,
            car_mode_action=self._car_mode_action,
            car_session_active=lambda: bool(self._ctx.car_session["active"]),
            settings=self._settings,
            site_tz=self._site_tz,
            allow_export_discharge=lambda: bool(
                self._controller is not None and (
                    self._controller.allow_export_discharge
                    or self._controller.export_probe_active(self._clock.now_utc())
                )
            ),
            safety=self._safety,
            validate_plan=self._validate_plan_obj,
            # Late-bind so tests that reassign `_current_soc` after construction still apply.
            current_soc=lambda now: self._current_soc(now),
        )
        # B-74 / #84 slice 2: optional canonical DecisionReason builder (wired from api.py after
        # create_app aliases exist). When set, control-loop battery_decision audit rows carry the
        # same object as /api/battery-plan `reason`.
        self._decision_reason: Callable[[datetime], dict] | None = None
        # Optional notifier for a critical control_state lock give-up (F-45). Wired by create_app.
        self._storage_notifier: Any | None = None

    # --- coalesced live reads / config builders / strategy resolution (B-46 stage 2) -------------
    # Moved verbatim from api.py's create_app closures. Kept here because their primary caller is
    # the control cycle (plan path, effective-intent, tick); api.py aliases them so its endpoints
    # keep calling the same names. Pure wrt logic — the only state is `ctx`'s coalescing caches.

    @property
    def price_horizon_status(self) -> PriceHorizonStatus | None:
        """Latest validate_price_horizon result from the control cycle, or None before first tick.
        """
        return self._price_horizon_status

    @property
    def control_overrun_active(self) -> bool:
        """True while a recent control.overrun is latched for /api/alerts (B-09 / #73)."""
        return self._control_overrun_active

    @property
    def charge_blocked_by_cap(self) -> bool:
        """True only while the latest tick saw the cap block a planned grid-charge (#316).

        Cleared at the start of every tick and set again only by the held-decision path.
        Read by /api/alerts and the once-a-day push. Does not change what is decided.
        """
        return bool(self._ctx.held_box.get("charge_blocked_by_cap"))

    def _coalesce_s(self) -> float:
        """How long a live read is reused before re-reading the hardware (UI-tunable, eases load on
        a battery shared with Home Assistant + the Indevolt app); falls back to the module
        default. Also the B-48 / #87 plan + forward-projection memoization window."""
        try:
            return float(self._settings.get("control.live_read_seconds")
                         or _LIVE_SAMPLE_COALESCE_SECONDS)
        except (TypeError, ValueError):
            _log.debug("invalid control.live_read_seconds; default (non-fatal)", exc_info=True)
            return _LIVE_SAMPLE_COALESCE_SECONDS

    def quantize_now(self, now: datetime) -> datetime:
        """Floor `now` to the coalesce window so plan/projection share one key per cycle (#87).

        Same window as `_current_sample` / `_current_towers` (`control.live_read_seconds`). A window
        ≤0 disables quantization (every call is its own key — tests / misconfig fail-soft).
        """
        window = self._coalesce_s()
        if window <= 0:
            return now
        epoch = now.timestamp()
        floored = (epoch // window) * window
        tz = now.tzinfo or UTC
        return datetime.fromtimestamp(floored, tz=tz)

    def _clear_plan_cache_unlocked(self) -> None:
        """Clear plan memo fields. Caller must already hold ``plan_lock`` or accept a race."""
        cache = self._ctx.plan_cache
        cache["key"] = None
        cache["result"] = None
        cache["at"] = None

    def invalidate_plan_cache(self) -> None:
        """Drop the memoized plan (e.g. after a settings change).

        Shares `plan_lock` with `plan_with_recovery`, so an in-flight build cannot publish
        after this clear. Load-profile warm must NOT call this (#87/#180): endpoints keep
        sharing an already-built plan for the cycle; the profile feeds the next miss.
        """
        with self._ctx.plan_lock:
            self._clear_plan_cache_unlocked()

    def invalidate_forward_cache(self) -> None:
        """Drop the memoized forward-projection bundle (settings change / profile rebuild).

        Bumps `generation` under `forward_clear_lock` so an in-flight `_forward_projection`
        that started before this clear discards its result instead of republishing a
        pre-change bundle for the rest of the coalesce window.
        """
        with self._ctx.forward_clear_lock:
            cache = self._ctx.forward_cache
            cache["key"] = None
            cache["result"] = None
            cache["at"] = None
            cache["generation"] = int(cache.get("generation") or 0) + 1

    def invalidate_cycle_caches(self) -> None:
        """Clear plan + forward memoization together (POST /api/settings)."""
        self.invalidate_plan_cache()
        self.invalidate_forward_cache()

    @property
    def plan_builds(self) -> int:
        """How many times plan_with_recovery actually computed (cache misses). Test/diagnostics."""
        return int(self._ctx.plan_cache.get("builds") or 0)

    @property
    def forward_builds(self) -> int:
        """How many times the forward-projection bundle was computed (cache misses)."""
        return int(self._ctx.forward_cache.get("builds") or 0)

    def _sample_max_age_s(self) -> float:
        """How long a freshly-observed SoC may still be treated as known (#134). Beyond this
        SoC is unknown (`None`), never a fabricated 0.0. Tunable via settings
        `control.sample_max_age_seconds` (registered in the settings schema); falls back to the
        module default (matches FreshnessTracker stale window)."""
        try:
            raw = self._settings.get("control.sample_max_age_seconds")
            if raw is None or raw == "":
                return _SAMPLE_MAX_AGE_SECONDS
            return float(raw)
        except (TypeError, ValueError):
            _log.debug("invalid control.sample_max_age_seconds; default (non-fatal)", exc_info=True)
            return _SAMPLE_MAX_AGE_SECONDS

    def _sample_fresh(self, now: datetime) -> bool:
        cache = self._ctx.sample_cache
        at = cache["at"]
        return (at is not None and cache["sample"] is not None
                and (now - at).total_seconds() < self._coalesce_s())

    def _read_live_sample(self, now: datetime) -> None:
        """Populate sample_cache from the source. Prefer `read_sample()` so we know WHICH signals
        were actually refreshed this cycle (#134 / LiveSource): `soc_at` advances only when
        ``"soc" in fresh``. A bare `read()` (mocks) is treated as all-signals-fresh. On raise, the
        cache is left untouched so prior `soc_at` can still age out."""
        from ems.sense import SIGNALS

        read_sample = getattr(self._source, "read_sample", None)
        if read_sample is not None:
            sample, fresh = read_sample()
        else:
            sample = cast(Source, self._source).read()
            fresh = set(SIGNALS)
        cache = self._ctx.sample_cache
        cache["sample"] = sample
        cache["house_observation"] = (sample, now, frozenset(fresh))
        cache["at"] = now
        if "soc" in fresh:
            cache["soc_at"] = now
        if "battery" in fresh:
            cache["power_at"] = now

    def current_sample(self, now: datetime):
        """Coalesced live sample (meters + last-reported SoC field). SoC *trust* is gated separately
        via `soc_at` in `current_soc` — LiveSource keeps returning a numeric `soc_pct` even when the
        battery read failed (seeded 0.0 / last-good), so callers must not treat that field as known
        without checking `current_soc`."""
        if self._sample_fresh(now):  # fast path: no lock when the cache is warm
            return self._ctx.sample_cache["sample"]
        with self._ctx.sample_lock:  # single-flight: one thread reads hardware/window, others reuse
            if self._sample_fresh(now):
                return self._ctx.sample_cache["sample"]
            try:
                self._read_live_sample(now)
            except Exception:
                _log.debug("live sample read failed; keeping last good (non-fatal)", exc_info=True)
                pass  # leave cache (incl. soc_at) unchanged so SoC can age to unknown
            return self._ctx.sample_cache["sample"]

    def soc_timing(self, sample) -> dict[str, str]:
        """Only timestamp the actual observed sample. A cached fallback is not a reading."""
        with self._ctx.sample_lock:
            observation = self._ctx.sample_cache.get("house_observation")
            if observation is None or sample is not observation[0] or "soc" not in observation[2]:
                return {}
            stamp = observation[1]
        return {
            "soc_observed_at": stamp.isoformat(),
            "soc_valid_until": (stamp + timedelta(seconds=self._sample_max_age_s())).isoformat(),
        }

    def current_soc(self, now: datetime) -> float | None:
        """Live SoC percent, or None when SoC was never fresh or is past max age (#134).

        Never fabricates 0.0 for a missing/stale reading — LiveSource may still expose a seeded
        `soc_pct=0.0` on the RawSample; we ignore that unless `soc_at` was set by a fresh soc
        signal and is within the max age.
        """
        self.current_sample(now)  # refresh / coalesce the live read
        cache = self._ctx.sample_cache
        sample, soc_at = cache["sample"], cache.get("soc_at")
        if sample is None or soc_at is None:
            return None
        if (now - soc_at).total_seconds() > self._sample_max_age_s():
            return None
        return float(sample.soc_pct)

    def soc_ready(self, now: datetime) -> bool:
        """True when SoC is known from a non-stale fresh reading — fed into sensing readiness.

        Uses the injectable `_current_soc` seam so tests that stub SoC still drive readiness.
        """
        return self._current_soc(now) is not None

    def _towers_fresh(self, now: datetime) -> bool:
        cache = self._ctx.tower_cache
        at = cache["at"]
        return (at is not None and cache["towers"] is not None
                and (now - at).total_seconds() < self._coalesce_s())

    def current_towers(self, now: datetime):
        """Coalesced + single-flight per-tower battery read (same window as current_sample). Returns
        the cached list of TowerReading, or None when there's no cluster reader (mock). On a read
        failure the last good snapshot is kept (fail-safe). The lock means several tabs hitting
        /api/battery at cache expiry poll the cluster ONCE, not once each."""
        reader = getattr(self._source, "battery", None)
        if reader is None or not hasattr(reader, "read_towers"):
            return None
        if self._towers_fresh(now):  # fast path
            return self._ctx.tower_cache["towers"]
        with self._ctx.tower_lock:
            if self._towers_fresh(now):
                return self._ctx.tower_cache["towers"]
            try:
                self._ctx.tower_cache["towers"], self._ctx.tower_cache["at"] = (
                    reader.read_towers(), now)
            except Exception:
                _log.debug("per-tower read failed; keeping last good (non-fatal)", exc_info=True)
                pass  # keep last good snapshot (fail-safe)
            return self._ctx.tower_cache["towers"]

    def current_towers_recent(self, now: datetime, max_age: timedelta = timedelta(minutes=10)):
        """`current_towers`, but None when the snapshot is older than `max_age` — the cache keeps
        the last good read on a failure, and a frozen snapshot must not look like a live tower
        (#82 not-following check; a silent device is device-unreachable's job)."""
        towers = self.current_towers(now)
        at = self._ctx.tower_cache.get("at")
        if towers is None or at is None or now - at > max_age:
            return None
        return towers

    def current_mode(self, now: datetime):
        """The battery's current physical mode, DERIVED from the shared coalesced cluster read
        (current_towers) — so the dashboard previews AND the control loop reuse that one read
        instead of each hitting the master with its own driver.current_mode(). None in dry-run / no
        controller. Falls back to a direct driver read only when there's no cluster reader at
        all."""
        if self._controller is None or self._dry_run:
            return None
        towers = self._current_towers(now)
        if towers is not None:  # cluster reader present → reuse its coalesced read, not the master
            cand = next((t for t in towers if t.role == "master" and t.online and t.mode), None) \
                or next((t for t in towers if t.online and t.mode), None)
            return _LABEL_TO_MODE.get(cand.mode) if cand is not None else None
        try:
            return self._controller.driver.current_mode()
        except Exception:
            _log.debug("battery mode read failed (non-fatal)", exc_info=True)
            return None

    def _battery_power_w(self, now: datetime) -> float | None:
        """Measured battery watts (+ discharge / − charge), or None when unknown.

        Unknown power is not a stalled charge: a missing sample must not resume a
        commitment on dwell expiry without evidence the pack has stopped.
        """
        if not self._sample_fresh(now):
            if self._source is None:
                return None
            try:
                sample = self.current_sample(now)
            except Exception:
                _log.debug("battery power read failed (non-fatal)", exc_info=True)
                return None
        else:
            sample = self._ctx.sample_cache.get("sample")
        if sample is None:
            return None
        try:
            return float(sample.battery_power_w)
        except (TypeError, ValueError, AttributeError):
            return None

    def _charge_register_magnitude_w(self, now: datetime) -> float | None:
        """Largest unsigned power register on an online tower, or None.

        Signed sample power zeroes a static state even when ``K_POWER`` is still
        hundreds of watts. That magnitude is what separates a real stop (≤ 100 W)
        from a vendor IDLE label during a live charge. Missing towers fall back
        to the signed sample inside ``grid_charge_stalled``.
        """
        try:
            towers = self._current_towers(now)
        except Exception:
            _log.debug("battery magnitude read failed (non-fatal)", exc_info=True)
            return None
        if not towers:
            return None
        mags: list[float] = []
        for tower in towers:
            if not getattr(tower, "online", False):
                continue
            mag = getattr(tower, "power_magnitude_w", None)
            if mag is None:
                continue
            try:
                mags.append(abs(float(mag)))
            except (TypeError, ValueError):
                continue
        return max(mags) if mags else None

    def battery_reachable(self, now: datetime) -> bool:
        """Whether the battery cluster answered THIS read window — reuses the same coalesced reads
        as everything else (no new device read). Any tower online counts; with no cluster reader
        this falls back to whether the last coalesced sample read succeeded (confidence score)."""
        towers = self._current_towers(now)
        if towers is not None:
            return any(t.online for t in towers)
        return self.current_sample(now) is not None

    def car_charging(self, now: datetime) -> bool:
        s = self.current_sample(now)
        return s is not None and float(s.ev_power_w) > self._settings[
            "control.car_charging_threshold_w"]

    def effective_floor_soc(self) -> float:
        return effective_floor_from_settings(self._settings, capability=self._ctx.capability)

    def planner_cfg_from(self, s: dict) -> PlannerConfig:
        return PlannerConfig(
            round_trip_efficiency=s["planner.round_trip_efficiency"],
            degradation_eur_per_kwh=s["planner.degradation_eur_per_kwh"],
            risk_margin_eur_per_kwh=s["planner.risk_margin_eur_per_kwh"],
            charge_slots=s["planner.charge_slots"],
            discharge_slots=s["planner.discharge_slots"],
            negative_price_soak=s["planner.negative_price_soak"],
            import_fee_eur_per_kwh=(
                s.get("grid_fees.import_fee_eur_per_kwh", 0.0)
                if not setting_price_includes_all_fees(s) else 0.0
            ),
            price_includes_all_fees=setting_price_includes_all_fees(s),
            max_daily_grid_charge_kwh=float(s.get("planner.max_daily_grid_charge_kwh", 12.0)),
            max_cycles_per_day=float(s.get("planner.max_cycles_per_day", 1.5)),
            daily_min_savings_eur=float(s.get("planner.daily_min_savings_eur", 0.20)),
            solar_aware=bool(s.get("planner.winter_solar_aware", False)),
            max_buy_eur_per_kwh=float(s.get("planner.max_buy_eur_per_kwh", 0.0)),
            site_tz=self._site_tz,
        )

    def planner_cfg(self) -> PlannerConfig:
        return self.planner_cfg_from(self._settings)

    def night_target_soc(self, soc_pct: float):
        """The night-carry target (overnight load + reserve + floor), via compute_charge_need."""
        s = self._settings
        return compute_charge_need(
            soc_pct=soc_pct, usable_kwh=s["battery.usable_kwh"],
            min_reserve_soc=self.effective_floor_soc(),
            night_reserve_kwh=s["battery.night_reserve_kwh"],
            overnight_load_kwh=s["battery.overnight_load_kwh"],
            round_trip_efficiency=s["planner.round_trip_efficiency"],
        )

    def summer_cfg(self, soc_pct: float) -> SummerConfig:
        s = self._settings
        return SummerConfig(
            usable_kwh=s["battery.usable_kwh"],
            target_soc_pct=self.night_target_soc(soc_pct).target_soc_pct,
            round_trip_efficiency=s["planner.round_trip_efficiency"],
            max_charge_w=s["battery.max_charge_w"],
            expected_load_w=s["battery.overnight_load_kwh"] * 1000.0 / 12.0,
            solar_confidence=s["planner.solar_confidence"] / 100.0,
            allow_grid_topup=s["strategy.summer_grid_topup"],
            max_topup_price_eur_per_kwh=s["strategy.summer_max_topup_price"],
            negative_price_soak=s["planner.negative_price_soak"],
            max_daily_grid_charge_kwh=float(s.get("planner.max_daily_grid_charge_kwh", 12.0)),
            degradation_eur_per_kwh=s["planner.degradation_eur_per_kwh"],
            risk_margin_eur_per_kwh=s["planner.risk_margin_eur_per_kwh"],
            site_tz=self._site_tz,
        )

    def device_charge_limit(self) -> float | None:
        cap = self._ctx.capability
        return cap.max_charge_w if cap is not None else None

    def vacation_load(self, load: dict) -> dict:
        from ems.vacation import base_load_w
        base = base_load_w(self._ctx.load_profile_box["profile"])
        return {t: min(w, base) for t, w in load.items()}

    def adaptive_cfg(self) -> AdaptiveConfig:
        s = self._settings
        cap = self._ctx.capability
        device_min = cap.min_target_soc if cap is not None and cap.min_target_soc > 0 else None
        target_soc = float(s.get("planner.must_charge_target_soc", 30.0))
        floor = effective_floor_from_settings(s, capability=cap)
        resident_target, resident_deadline, timed = self._resident_must_charge_inputs()
        base_limit = float(s.get("planner.must_charge_max_price_eur_per_kwh", 0.40))
        rec = self._ctx.must_charge_box.get("rec")
        if device_min is not None:
            target_soc = max(floor, device_min, min(100.0, target_soc))
        else:
            target_soc = max(floor, min(100.0, target_soc))
        now = self._clock.now_utc()
        # A completed record may still be awaiting cleanup by the next cycle.
        if rec is not None and now >= min(rec.deadline, rec.expires):
            rec = None
        day = now.astimezone(self._site_tz).date()
        program = programs.selection(s, day, live=True)
        nightly = program.nightly and rec is None
        saved = getattr(self._controller, "charge_commitment", None) if nightly else None
        return AdaptiveConfig(
            usable_kwh=s["battery.usable_kwh"],
            reserve_soc_pct=floor,
            round_trip_efficiency=s["planner.round_trip_efficiency"],
            max_charge_w=s["battery.max_charge_w"],
            degradation_eur_per_kwh=s["planner.degradation_eur_per_kwh"],
            risk_margin_eur_per_kwh=s["planner.risk_margin_eur_per_kwh"],
            solar_confidence=s["planner.solar_confidence"] / 100.0,
            negative_price_soak=s["planner.negative_price_soak"],
            max_daily_grid_charge_kwh=float(s.get("planner.max_daily_grid_charge_kwh", 12.0)),
            max_cycles_per_day=float(s.get("planner.max_cycles_per_day", 1.5)),
            site_tz=self._site_tz,
            resident_mode=program.mode if rec is None else "auto",
            resident_value=program.value,
            nightly_full=nightly,
            nightly_power_limit_w=cap.max_charge_w if nightly and cap is not None else None,
            nightly_commitment_deadline=(
                saved.deadline if saved and saved.reason.endswith(NIGHTLY_CHARGE_SUFFIX) else None
            ),
            must_charge_enabled=bool(s.get("planner.must_charge_enabled", False)),
            must_charge_target_soc=target_soc,
            must_charge_max_price_eur_per_kwh=base_limit,
            resident_price_limit=rec.effective_limit(base_limit) if rec and timed else None,
            must_charge_buffer_pp=float(s.get("planner.must_charge_buffer_pp", 10.0)),
            must_charge_capability_ready=can_plan_must_charge(cap),
            must_charge_device_min_target_soc=device_min,
            resident_must_charge_target_soc=resident_target,
            resident_must_charge_deadline=resident_deadline,
            resident_timed_goal=timed,
            resident_cycle_seconds=self._control_cycle_seconds,
            resident_rate_w=self._ctx.must_charge_box.get('rate_w') if timed else None,
            max_buy_eur_per_kwh=float(s.get("planner.max_buy_eur_per_kwh", 0.0)),
            commit_solar_basis=str(s.get("planner.commit_solar_basis", "auto")),
        )

    def already_bought_today_kwh(self, now: datetime) -> float | None:
        """Grid-charge kWh already bought on the local day of `now`, from history.

        Re-read on every call (no in-memory counter). `None` when history cannot be read:
        the planner treats today's cap as reached and does not grid-charge. Discharge and
        the battery's own self-consumption mode are unchanged. Read-only — no battery write.
        """
        store = self._store
        path = getattr(store, "db_path", None) if store is not None else None
        try:
            watts = float(self._settings.get("battery.max_charge_w", 0.0) or 0.0)
        except (TypeError, ValueError):
            watts = 0.0
        return read_already_bought_today(
            path, now, self._site_tz, planned_charge_w=watts,
        )

    def bought_today_for(self, now: datetime) -> float | None:
        """One read per ``quantize_now`` window for planner, recovery and validator (#361)."""
        key = self.quantize_now(now)
        if self._bought_today_memo_key == key:
            return self._bought_today_memo_val
        self._bought_today_memo_val = self.already_bought_today_kwh(now)
        self._bought_today_memo_key = key
        return self._bought_today_memo_val

    def cycle_throughput_today(self, now: datetime) -> tuple[float, float] | None:
        store = self._store
        path = getattr(store, "db_path", None) if store is not None else None
        return read_cycle_throughput_today(path, now, self._site_tz)

    def load_by(self, starts: list[datetime], *, apply_away: bool = True) -> dict[datetime, float]:
        prof = self._ctx.load_profile_box["profile"]
        if prof is None:  # cold start: a flat overnight-derived baseline
            fallback = self._settings["battery.overnight_load_kwh"] * 1000.0 / 12.0
            base = {s: fallback for s in starts}
        else:
            if self._settings.get("planner.load_profile_resolution", "hour") == "quarter":
                base = {s: prof.expected_w(s, resolution="quarter") for s in starts}
            else:
                base = {s: prof.expected_w(s) for s in starts}
        bump = accepted_load_bump_w(self._cache_store, starts, self._clock)
        load = {s: base[s] + max(0.0, bump.get(s, 0.0)) for s in starts}
        if not apply_away:
            return load
        # Vacation mode (homeowner review gap 3): nobody home, so only the always-on load.
        from ems import vacation

        return vacation.apply(self._settings, self._site_tz, load, prof)

    def expected_ev_exogenous(self, now: datetime):
        """Winter EV-day estimate (#181 / SPEC §4.5). Fail-soft to 0 kWh when history/settings
        are missing. Advice/forecast only — never commands a charger."""
        from ems.planner.ev_load import estimate_ev_exogenous_kwh

        s = self._settings
        try:
            expected_day = float(s.get("ev.expected_day_kwh") or 0.0)
        except (TypeError, ValueError):
            expected_day = 0.0
        try:
            typical = float(s.get("ev.charge_kwh") or 20.0)
        except (TypeError, ValueError):
            typical = 20.0
        rows = self._ctx.ev_daily_box.get("rows")
        from ems.settings import ev_skip_date_active

        return estimate_ev_exogenous_kwh(
            now=now,
            tz=self._site_tz,
            expected_day_kwh=expected_day if expected_day > 0.0 else None,
            day_hint=bool(s.get("ev.day_hint")),
            typical_charge_kwh=typical,
            schedule_raw=s.get("ev.schedule"),
            daily_ev_rows=rows if isinstance(rows, list) else None,
            skip_today=(ev_skip_date_active(s.get("ev.skip_date"), now, self._site_tz)
                        or _car_away(s, now, self._site_tz)),
        )

    def strategy_inputs(self, now: datetime):
        """(surplus_kwh, price_spread_eur) over the next ~24h, for the energy-condition `auto`
        strategy choice. Defensive — any failure yields None so it falls back to the season."""
        surplus = spread = None
        try:
            if self._solar_forecast is not None:
                fc = self._solar_forecast.slots()[:96]
                starts = [f.start for f in fc]
                # The season choice must not flip because of a vacation (hysteresis would keep
                # it after the return): use the normal load, without the away cap.
                load = (self.load_by(starts, apply_away=False)
                        if self._load_by == self.load_by else self._load_by(starts))
                surplus = sum(max(0.0, f.p50_w - load.get(f.start, 0.0)) * 0.25 / 1000.0
                              for f in fc)
        except Exception:
            _log.debug("strategy surplus estimate failed (non-fatal)", exc_info=True)
        try:
            if self._price_source is not None:
                ps = [p.eur_per_kwh for p in self._price_source.slots()[:96]]
                if ps:
                    spread = max(ps) - min(ps)
        except Exception:
            _log.debug("strategy price-spread estimate failed (non-fatal)", exc_info=True)
        return surplus, spread

    def commit_hysteresis(self, new_state: HysteresisState) -> None:
        """Adopt `new_state` and persist it to the KV cache so the pending-switch counter survives a
        restart (§8.4 / B-15). Thread-safe (F6) via ctx.hysteresis_lock; best-effort persist."""
        _commit_hysteresis_state(
            self._ctx.hysteresis_box, self._ctx.hysteresis_lock, new_state, self._cache_store,
            HYSTERESIS_KEY, HYSTERESIS_TTL_SECONDS,
        )

    def resolve_strategy(self, now: datetime, *, commit: bool = True) -> tuple[str, str]:
        """(strategy, reason). Forced modes skip the (cheap-but-unneeded) energy-input computation;
        `auto` decides by forecast surplus + price spread, then dampened by the seasonal-transition
        hysteresis (SPEC §8.4 / B-15) so shoulder-month days can't flap."""
        mode = self._settings["strategy.mode"]
        hyst_days = int(self._settings["strategy.hysteresis_days"])
        if mode in ("summer", "winter"):
            surplus = spread = None
        else:
            surplus, spread = self.strategy_inputs(now)
        strat, why, new_state = resolve_strategy_hysteretic(
            now, mode, self._site_tz, self._ctx.hysteresis_box["state"],
            surplus_kwh=surplus, price_spread_eur=spread, hysteresis_days=hyst_days,
        )
        if commit:
            self.commit_hysteresis(new_state)
        return strat, why

    def active_strategy(self, now: datetime) -> str:
        return self.resolve_strategy(now)[0]

    # --- recovery-integrated plan path -----------------------------------------------------------
    def recovery_sizing(self) -> dict:
        """Battery sizing the §8.12 catch-up needs, from the live settings cache."""
        s = self._settings
        return {
            "usable_kwh": s["battery.usable_kwh"],
            "reserve_soc_pct": self.effective_floor_soc(),
            "max_charge_w": s["battery.max_charge_w"],
            "round_trip_efficiency": s["planner.round_trip_efficiency"],
        }

    def _resident_must_charge_inputs(self) -> tuple[float | None, datetime | None, bool]:
        """Current resident target, deadline and whether the goal lasts until that time."""
        rec = self._ctx.must_charge_box.get("rec")
        if rec is not None:
            now = self._clock.now_utc()
            soc = self._current_soc(now)
            protect = rec.protects(now, soc)
            if protect or rec.engages(now, soc):
                return rec.target_soc, rec.deadline, rec.keep_until_deadline
        return None, None, False

    def _resident_override_token(self, now: datetime) -> tuple:
        """Plan-cache identity for the resident override, including expiry and reached target."""
        rec = self._ctx.must_charge_box.get("rec")
        if rec is None:
            return (None,)
        soc = self._current_soc(now)
        cause = rec.end_cause(now, soc)
        if cause is not None:
            return ("ended", cause, rec.created.isoformat())
        if rec.protects(now, soc):
            return ("protect", rec.created.isoformat())
        if not rec.engages(now, soc):
            return ("idle", rec.created.isoformat())
        return ("active", rec.target_soc, rec.deadline.isoformat(), rec.created.isoformat())

    def _note_resident_must_charge(self, plan, prices, now: datetime, soc: float) -> None:
        from ems.planner.must_charge import explain_resident_override

        self._ctx.must_charge_box["warning"] = explain_resident_override(
            plan, prices, now, soc_pct=soc, adaptive_cfg=self._adaptive_cfg(),
        )

    async def _expire_resident_must_charge(self) -> None:
        """Let the API hook audit and clear an override whose deadline passed or target was met."""
        hook = getattr(self, "settle_resident_override", None)
        if hook is None:
            return
        await hook(self._clock.now_utc())

    def build_plan_now(
        self, now: datetime | None = None, *, preview=None,
        preview_config: AdaptiveConfig | None = None,
    ):
        """The fresh plan the active strategy builds THIS instant, BEFORE any missed-window
        recovery. Goes through the Planner port (B-47): registry selects the producer by
        `planner.mode` (default rule_based); seasonal summer/winter dispatch stays inside the
        rule-based adapter. Returns (now, prices, plan) or None."""
        if self._price_source is None:
            return None
        now = self._clock.now_utc() if now is None else now
        prices = self._price_source.slots()
        # #118: drop a memoized backup-era plan as soon as Tibber recovers.
        # Clear in place — do NOT call invalidate_plan_cache() here: plan_with_recovery already
        # holds the non-reentrant plan_lock across this stack (deadlock).
        serving_backup = bool(getattr(self._price_source, "serving_fixed_backup", False))
        horizon = validate_price_horizon(prices, now=now, site_tz=self._site_tz)
        if preview is None:
            if getattr(self, "_prev_serving_fixed_backup", False) and not serving_backup:
                self._clear_plan_cache_unlocked()
            self._prev_serving_fixed_backup = serving_backup
            self._price_horizon_status = horizon
        if not horizon.ok:
            return None
        strategy = (self._active_strategy(now) if preview is None
                    else self.resolve_strategy(now, commit=False)[0])
        # BOTH seasons now use the adaptive (demand-aware) charger, so both need the live SoC, the
        # solar forecast and the expected-load profile — winter sizes the top-up to the evening
        # peak load above reserve, not just the cheapest slots (energy review P1.2).
        soc = self._current_soc(now)
        if soc is None:
            # Unknown/stale SoC (#134) — refuse to plan; EMS is not sensing-ready for control.
            return None
        forecast = self._solar_forecast.slots() if self._solar_forecast is not None else []
        load_by = self._load_by([p.start for p in prices])
        # Winter EV exogenous (#181 / W-B1): pass expected car import for slot reasons / UI;
        # summer ignores it inside build_plan. Buy sizing must not use it (pack ≠ car feed).
        # Fail-soft (0) when no hint/schedule/history.
        ev_est = self.expected_ev_exogenous(now)
        expected_ev_kwh = (
            float(ev_est.expected_kwh) if strategy == "winter" else 0.0
        )
        fc = self._solar_forecast
        forecast_provider = (
            getattr(fc, "source_label", None) or getattr(fc, "provider", None)
            or type(fc).__name__
        ) if fc is not None else None
        forecast_issued_at = getattr(fc, "issued_at", None) if fc is not None else None
        mode = self._settings.get("planner.mode", "rule_based")
        bought = (self.bought_today_for(now) if preview is None
                  else self.already_bought_today_kwh(now))
        throughput = self.cycle_throughput_today(now)
        if preview is None:
            self._cycle_throughput = throughput
        stale_ev, stale_grid = stale_flags(self._stale_signals, now)
        stale_buffer_pp = float(self._settings.get("planner.stale_reserve_buffer_pp", 5.0))
        adaptive = self._adaptive_cfg()
        if preview is not None:
            # Preview uses a private planner request, never swap the live override or plan.
            adaptive = preview_config if preview_config is not None else replace(
                adaptive, resident_must_charge_target_soc=preview.target_soc,
                resident_must_charge_deadline=preview.deadline,
                resident_timed_goal=True, resident_rate_w=None, resident_price_limit=None,
            )
        if adaptive.resident_mode == "trip":
            load_by = self.vacation_load(load_by)
        request = PlannerRequest(
            now=now,
            prices=prices,
            forecast=forecast,
            soc_pct=soc,
            strategy=strategy,
            winter_cfg=_with_throughput(
                _stamp_already_bought(self._planner_cfg(), bought), throughput),
            summer_cfg=_stamp_already_bought(self._summer_cfg(soc), bought),
            load_w_by=load_by,
            adaptive_cfg=_with_throughput(
                _stamp_already_bought(adaptive, bought), throughput),
            expected_ev_kwh=expected_ev_kwh,
            trading_cfg=_with_throughput(trading_config_from_settings(
                self._settings, reserve_soc_pct=self.effective_floor_soc(),
            ), throughput),
            planner_mode=mode,
            price_provenance=type(self._price_source).__name__,
            forecast_provider=forecast_provider,
            forecast_issued_at=forecast_issued_at,
            baseline="load_profile" if load_by else None,
            ev_stale=stale_ev,
            grid_stale=stale_grid,
            stale_reserve_buffer_pp=stale_buffer_pp,
        )
        plan = build_planner(mode).plan(request)
        if preview is None and self._settings.get(programs.KEY):
            # A failed comparison must never interrupt the real control cycle.
            try:
                self._observe_program_trial(request, plan)
            except Exception:
                _log.warning("Battery trial unavailable", exc_info=True)
        return now, prices, plan

    def _observe_program_trial(self, request: PlannerRequest, plan) -> None:
        """Compare a stored trial once per quarter using a private request, without dispatch."""
        now = request.now
        day = now.astimezone(self._site_tz).date()
        cfg = request.adaptive_cfg
        saved = programs.selection(self._settings, day)
        if (cfg is None or saved == programs.selection(self._settings, day, live=True)
                or self._ctx.must_charge_box.get("rec")
                or self._ctx.override_box["ov"].active(now)):
            return
        key = (int(now.timestamp()) // 900, saved)
        if getattr(self, "_last_program_trial", None) == key:
            return
        self._last_program_trial = key
        draft = replace(cfg, resident_mode=saved.mode, resident_value=saved.value,
                        nightly_full=saved.nightly,
                        nightly_power_limit_w=self.device_charge_limit(),
                        nightly_commitment_deadline=None)
        load = request.load_w_by
        if saved.mode == "trip" and load:
            load = self.vacation_load(load)
        trial = build_planner(request.planner_mode).plan(
            replace(request, adaptive_cfg=draft, load_w_by=load))
        live_slot, trial_slot = plan.intent_at(now), trial.intent_at(now)
        if live_slot and trial_slot:
            _log.info("Battery trial (no writes) measured_soc=%.1f active=%s trial=%s target=%s",
                      request.soc_pct, live_slot.intent.value, trial_slot.intent.value,
                      trial.target_soc)

    def plan_with_recovery(self, now: datetime | None = None):
        """Single source of the plan to ACT on (DRY) so /api/plan, /api/savings, /api/decision, the
        control loop and the validator all reflect the SAME computation: the fresh strategy plan
        with SPEC §8.12 missed-window recovery folded in (BACKLOG B-16). Recovery is a PURE,
        deterministic reshape — when a committed grid-charge window is missed and the deadline is
        still ahead, it re-routes the charge to the cheapest REMAINING slots toward the SAME target;
        otherwise it returns the plan untouched. After recovery, an unreachable commitment is
        resized via `honest_partial_from_projection` (#162 / #437): buy setpoint =
        max(floor, measured, buy-window peak), keep charging while there is headroom — never
        fail-safe to AUTO solely for short-of-target.
        The plan still passes through `validate_plan_obj` (§8.11; B-22 short-of-target is **warn**)
        and the control caps/dwell before any write — recovery bypasses nothing. Returns
        (now, prices, plan, status, catch).

        B-48 / #87: memoized per quantized coalesce window (same pattern as current_sample /
        current_towers) so dashboard fan-out + control share one build; Explain/DecisionReason
        reuse this path and must not rebuild a divergent plan just for explain.
        """
        now = self._clock.now_utc() if now is None else now
        key = (
            self.quantize_now(now),
            accepted_windows_revision(self._cache_store, self._clock),
            self._resident_override_token(now),
        )
        cache = self._ctx.plan_cache
        if cache["key"] == key:  # fast path: no lock when this cycle's plan is warm
            return cache["result"]
        with self._ctx.plan_lock:  # single-flight: one thread builds, others reuse
            if cache["key"] == key:
                return cache["result"]
            result = self._plan_with_recovery_uncached(now)
            cache["builds"] = int(cache.get("builds") or 0) + 1
            # Only successful plans occupy the slot — a None (no prices / SoC unknown) must
            # miss again so the control tick can retry within the same coalesce window.
            if result is not None:
                # Publish payload before the key (same order as `_current_sample`) so a
                # lock-free reader never sees the new key with a previous bucket's result.
                cache["result"] = result
                cache["at"] = now
                cache["key"] = key
            return result

    def _plan_with_recovery_uncached(self, now: datetime):
        """Compute plan + recovery without touching the memoization cache."""
        self._bought_today_memo_key = None
        pp = self.build_plan_now(now)
        if pp is None:
            return None
        now, prices, plan = pp
        soc = self._current_soc(now)
        if soc is None:
            # SoC became unknown between plan build and recovery (#134) — leave plan untouched.
            return (
                now, prices, plan,
                CompletionStatus(NOT_APPLICABLE, 0.0, "battery level unknown"),
                None,
            )
        car_catchup = bool(self._ctx.car_catchup_box.pop("pending", False))
        recovered, status, catch = recover_if_needed(
            plan, now, soc_pct=soc, prices=prices,
            enabled=bool(self._settings["planner.recovery_enabled"]),
            max_daily_grid_charge_kwh=float(
                self._settings.get("planner.max_daily_grid_charge_kwh", 12.0)),
            already_bought_today_kwh=self.bought_today_for(now),
            site_tz=self._site_tz,
            degradation_eur_per_kwh=float(self._settings["planner.degradation_eur_per_kwh"]),
            risk_margin_eur_per_kwh=float(self._settings["planner.risk_margin_eur_per_kwh"]),
            max_buy_eur_per_kwh=float(self._settings.get("planner.max_buy_eur_per_kwh", 0.0)),
            car_session_catchup=car_catchup,
            **self.recovery_sizing(),
        )
        # B-22/B-16/#437: if remaining buy slots can't hit the committed target, size the buy
        # setpoint from the GRID_CHARGE window peak (≥ measured), not SoC-at-deadline.
        # #245: never honest-partial below the device SoC write floor (Indevolt 5%). Prefer a
        # cached probe result; fall back to DEFAULT_MIN_TARGET_SOC_PCT.
        from ems.battery_limits import device_min_target_soc

        cap = self._ctx.capability
        floor = effective_floor_from_settings(self._settings, capability=cap)
        projected = self._project_plan(recovered, now, soc)
        recovered = mark_floor_holds(recovered, projected, floor, start_soc_pct=soc)
        recovered = honest_partial_from_projection(
            recovered, projected,
            min_reserve_soc=floor,
            min_target_soc=device_min_target_soc(cap),
            soc_pct=soc,
        )
        tp = getattr(self, "_cycle_throughput", None)
        c_kwh, d_kwh = tp if isinstance(tp, tuple) else (None, None)
        s = self._settings
        recovered = clamp_cycle_budget(
            recovered, c_kwh, d_kwh, float(s.get("planner.max_cycles_per_day", 1.5)),
            float(s.get("battery.usable_kwh", 10.0)),
            round_trip_efficiency=float(s.get("planner.round_trip_efficiency", 0.9)),
            charge_fallback_w=float(s.get("battery.max_charge_w", 4000.0)), tz=self._site_tz,
        )
        self._note_resident_must_charge(recovered, prices, now, soc)
        return now, prices, recovered, status, catch

    def _project_plan(self, plan, now: datetime, soc: float, *, allow_no_solar=False):
        """Best-effort forward SoC projection for honest-partial sizing. Returns None when inputs
        are missing — the validator then skips / warns without a reshape, and fail-safes still
        cover reserve / stale data."""
        if (self._solar_forecast is None and not allow_no_solar) or not plan.slots:
            return None
        try:
            forecast = self._solar_forecast.slots() if self._solar_forecast else []
            solar_by = {f.start: f.p50_w for f in forecast}
            load_by = self._load_by([s.start for s in plan.slots])
            if self.adaptive_cfg().resident_mode == "trip":
                load_by = self.vacation_load(load_by)
            s = self._settings
            model = BatteryModel(
                usable_kwh=s["battery.usable_kwh"],
                max_charge_w=s["battery.max_charge_w"],
                max_discharge_w=s["battery.max_discharge_w"],
                round_trip_efficiency=s["planner.round_trip_efficiency"],
                reserve_soc_pct=self.effective_floor_soc(),
            )
            return project_energy(
                plan.slots, start_soc_pct=soc, solar_w_by=solar_by, load_w_by=load_by,
                model=model, charge_target_soc_pct=None,
            )
        except Exception:
            _log.debug("honest-partial projection failed (non-fatal)", exc_info=True)
            return None

    def current_plan(self, now: datetime | None = None):
        pp = self.plan_with_recovery(now)
        return None if pp is None else pp[:3]

    # --- car-charging guard ----------------------------------------------------------------------
    def _car_predicted_house_w(self, now: datetime) -> float:
        """Predicted non-EV house load (W) for the car-mode discharge setpoint: same-weekday-hour
        observations (cached per cycle in `ctx.car_obs_box`) with the learned load profile as the
        fallback (or the overnight-load baseline if no profile yet). Pure wrt the caller — never
        reads a clock or the device."""
        rows = self._ctx.car_obs_box.get("rows") or []
        prof = self._ctx.load_profile_box["profile"]
        profile_w = (prof.expected_w(now) if prof is not None
                     else self._settings["battery.overnight_load_kwh"] * 1000.0 / 12.0)
        return predict_house_load_w(rows, profile_w, now=now,
                                    horizon_hours=_CAR_PRED_HORIZON_HOURS)

    def _car_mode_action(self, now: datetime, *, current_setpoint_w: float | None = None):
        """Resolve the car-charging battery action this cycle, or None when car-mode is dormant
        (master switch off, or the car isn't drawing above the threshold). Reads the mode + wattage
        from settings, SoC from the coalesced sample (NEVER a fresh device read — flood risk) and
        the predicted house load. Delegates the actual decision to the pure `decide_car_mode_action`
        and does NOT mutate the session box."""
        if (not self._settings["control.hold_battery_when_car_charging"]
                or not self._car_charging(now)):
            return None
        soc = self._current_soc(now)
        if soc is None:
            # Unknown SoC (#134) — do not invent 0% and trip the reserve-floor hold.
            return None
        return decide_car_mode_action(
            self._settings["control.car_charging_battery_mode"],
            car_charging=True, soc_pct=soc,
            min_reserve_soc=self._settings["battery.min_reserve_soc"],
            max_discharge_w=self._settings["battery.max_discharge_w"],
            static_w=self._settings["control.car_discharge_w"],
            predicted_house_w=self._car_predicted_house_w(now),
            current_setpoint_w=current_setpoint_w,
            # F2: carry the reserve-floor hold across cycles so the two-threshold hysteresis (enter
            # +1pp, resume +3pp) actually damps SoC noise around the floor instead of flapping.
            reserve_holding=bool(self._ctx.car_session.get("reserve_hold")),
        )

    # Car-charging intent resolution lives on ControlDecisionEngine._car_guard (includes
    # EXPORT_FOR_PROFIT). The old ControlService copy omitted export and had no callers.

    # --- effective intent ------------------------------------------------------------------------
    def _prices_unavailable_since(self):
        """#126: when the live Tibber source reports an outage, else None."""
        unavail = getattr(self._price_source, "unavailable_since", None)
        return unavail() if callable(unavail) else None

    def effective_intent(self, now: datetime):
        """Resolve intent through the pure decision engine (`ControlDecisionEngine`).

        Tibber-outage / incomplete-price fail-safes fall through to `_car_guard` there — never
        return AUTO early past the car-charging hold (#126 review F1)."""
        return self._decision_engine.effective_intent(
            now,
            override=self._ctx.override_box["ov"],
            current_plan=self.current_plan,
            price_horizon_status=lambda: self._price_horizon_status,
            validate_plan=self._validate_plan_obj,
            current_setpoint_w=self._ctx.car_session["setpoint_w"],
            prices_unavailable_since=self._prices_unavailable_since,
        )

    # --- cluster-drift audit ---------------------------------------------------------------------
    def cluster_drift_record(self, desired: PhysicalMode, towers) -> dict | None:
        """Deduped audit record when the cluster doesn't match the commanded mode FAMILY. Returns a
        record once when drift starts and once when it clears; None while unchanged. towers = the
        coalesced per-tower read (steady-state).

        CLUSTER MODEL (asymmetric, verified live): the EMS commands the MASTER for real-time, which
        drives the slaves in lockstep — a following slave keeps REPORTING self-consumption (7101=1)
        even while it charges. So:
        - Commanded REAL-TIME (charge/discharge/idle): judge the MASTER only (it reflects the mode);
          a slave in self-consumption is FOLLOWING, not a fault — judging it falsely flagged it.
        - Commanded SELF-CONSUMPTION (AUTO): every tower is commanded and must return to it, so flag
          ANY tower still stuck in real-time (the genuine "didn't revert" fault)."""
        if not towers:
            return None
        laggards = cluster_laggards(desired, towers)
        sig = tuple(sorted((t.ip, t.mode) for t in laggards))
        if sig == self._ctx.drift_box["sig"]:
            return None  # already reported this exact state
        prev = self._ctx.drift_box["sig"]
        self._ctx.drift_box["sig"] = sig
        if not laggards:
            return ({"summary": "Battery cluster back in sync — all towers match the commanded "
                                "mode",
                     "detail": {"event": "drift_resolved", "commanded": desired.value}}
                    if prev else None)
        modes = {t.ip: t.mode for t in laggards}
        return {
            "summary": (f"Battery cluster MISMATCH — {len(laggards)} tower(s) NOT following the "
                        f"commanded {desired.value}: {', '.join(sorted(set(modes.values())))}"),
            "detail": {"event": "cluster_drift", "commanded": desired.value, "laggards": modes},
        }

    # --- car-charging session lifecycle ----------------------------------------------------------
    def car_session_reset(self) -> None:
        self._ctx.car_session.update(active=False, setpoint_w=None, commanded_at=None, commands=0,
                                     below_threshold_cycles=0, reserve_hold=False,
                                     last_outcome=None, deferred_charge_cycles=0)

    def car_session_end_if_active(self, now: datetime) -> list[dict] | None:
        """If a car discharge session is active but this cycle is no longer a car discharge (car
        dipped below threshold, mode switched to hold, master toggled off, or the reserve floor
        reached), decide whether to actually end it now.

        A dip below `control.car_charging_threshold_w` (the production flap: three-phase balancing
        / charging ramp pauses briefly drop EV power) is given `control.car_session_end_cycles`
        consecutive cycles of grace (`_decide_car_session_end`) before the session ends — so a
        one-cycle blip no longer flaps the battery mode on and off. Any OTHER reason (reserve
        floor, master switch off) ends the session immediately, exactly as before this fix.

        Returns ``None`` while the grace window is still open — the caller must hold this cycle
        (no ordinary decide() call, no write) rather than resume the plan early. Otherwise returns
        a (possibly empty) list of audit records: non-empty only when a session just ended (a
        hysteresis-deferred end is NOT audited — silence is the point; see the debug log below).
        The NORMAL intent (the resolved plan/hold) then flows through the ordinary decide() path
        below — mirroring how today's car-guard hold simply releases and lets the next intent
        apply (return-to-AUTO / plan intent is never gated)."""
        if not self._ctx.car_session["active"]:
            return []
        end_cycles = int(self._settings["control.car_session_end_cycles"])
        ended, cycles = _decide_car_session_end(
            self._ctx.car_session, car_below_threshold=not self._car_charging(now),
            end_cycles=end_cycles)
        if not ended:
            self._ctx.car_session["below_threshold_cycles"] = cycles
            _log.debug("car session: below-threshold cycle %d/%d — holding session open "
                      "(no end yet)", cycles, end_cycles)
            return None
        blocked_plan_charge = (
            int(self._ctx.car_session.get("deferred_charge_cycles") or 0) > 0
            or int(self._ctx.car_session.get("commands") or 0) > 0
        )
        self.car_session_reset()
        if blocked_plan_charge:
            self._ctx.car_catchup_box["pending"] = True
            self._ctx.held_box["sig"] = None
            self.invalidate_plan_cache()
        return [{"summary": "car session ended — resuming plan",
                 "detail": {"event": "car_session_end",
                            "car_catchup": blocked_plan_charge}}]

    def car_session_command(
        self, now: datetime, car_action: CarModeAction, target_soc, override_active, observed,
    ) -> list[dict]:
        """WRITE PATH: run one cycle of a car-charging discharge session. Consults the bounded
        re-command + 10-min car dwell + 6-command cap (`_decide_car_command`), commands the battery
        through the ONE writer (controller.decide, car_session=True so DISCHARGE_FOR_LOAD becomes a
        real DISCHARGE; force=True only on an actual (re-)command so a setpoint change within
        DISCHARGE isn't swallowed by mode-only idempotency), mutates the in-memory session box, and
        returns audit records. A transport timeout during a car command rides the established
        BatteryWriteUnconfirmed HOLD path (decide never raises past its contract; it returns the
        `unconfirmed` outcome — we hold, we do NOT revert).

        F1: the command decision also consults the OBSERVED battery mode (from the shared coalesced
        read — never a fresh device read) and the last command's outcome, so a discharge that never
        actually took (unconfirmed first write, or the vendor drifting back to AUTO) is reconciled
        by re-commanding on a short (>= 1 cycle) spacing — not left silently draining into the car.
        When the reconciliation budget is spent, it falls back to the safe HOLD (idle) path.

        Car commands pass count_toward_cap=False so they don't spend the planner's daily switch
        budget (F4) — their cadence is already bounded by the car session's own gates."""
        session = self._ctx.car_session
        command, nxt, event = _decide_car_command(
            session, car_action, now, observed_mode=observed,
            reconcile_spacing=timedelta(seconds=self._control_cycle_seconds))
        power = car_action.power_w
        if not command:
            if event == "cap_reconcile":
                # F1: the discharge setpoint never took AND the re-command budget is spent — stop
                # chasing DISCHARGE and fall back to the guard's safe HOLD (idle), idempotently each
                # cycle, so the battery can't keep draining into the car. The safe terminal state.
                with timed("control.write"):
                    dec = self._decide(
                        BatteryIntent.HOLD_RESERVE, now, observed_mode=observed,
                        manual=override_active, priority=True, count_toward_cap=False)
                session.update(nxt)
                session["last_outcome"] = dec.outcome
                return [{"summary": ("car session: command budget spent and the battery never "
                                     "took the discharge — holding at reserve (idle) so it can't "
                                     "drain into the car"),
                         "detail": {"event": "car_session_cap_reconcile", "outcome": dec.outcome,
                                    "commands": session["commands"]}}]
            session.update(nxt)  # keep the session alive (hold the current setpoint, no write)
            if event == "cap":
                return [{"summary": ("car session: command budget spent — holding the current "
                                     f"setpoint (~{session['setpoint_w']:.0f} W), not "
                                     "re-commanding a moving prediction"),
                         "detail": {"event": "car_session_cap",
                                    "setpoint_w": session["setpoint_w"],
                                    "commands": session["commands"]}}]
            return []  # quiet hold — the normal steady state of a car session (no audit spam)
        with timed("control.write"):
            dec = self._decide(
                BatteryIntent.DISCHARGE_FOR_LOAD, now, target_soc=target_soc, power_w=power,
                observed_mode=observed, manual=override_active, priority=True,
                car_session=True, force=True, count_toward_cap=False)
        # Any attempted device write advances the session (bounds retries via the cap); dry-run /
        # not-controlling did not touch the device, so the session doesn't advance on those.
        if dec.outcome in _CAR_ATTEMPTED_OUTCOMES:
            session.update(nxt)
        else:
            # dry_run / not_controlling — no device write (unreachable here in prod: the tick gates
            # on lc.can_command and dry-run never runs the tick). Seed a coherent box anyway so a
            # later real command has a setpoint to compare against (no every-cycle recommand loop).
            session.update(active=True, setpoint_w=power)
        # F1: record the outcome so next cycle's reconciliation can tell whether the write took.
        session["last_outcome"] = dec.outcome
        first = event == "start"
        lead = "car session started" if first else "car session"
        if dec.outcome == "applied":
            summary = f"{lead}: {car_action.reason} (command sent)"
        elif dec.outcome == "unconfirmed":
            summary = (f"{lead}: {power:.0f} W unconfirmed — device slow to respond; holding "
                       "(not reverting), will re-verify next cycle")
        elif dec.outcome in ("failed_recovered", "failed_unrecovered"):
            summary = f"{lead}: discharge command FAILED ({dec.reason})"
        elif dec.outcome == "dry_run":
            summary = f"{lead} (dry-run): would cover the house at {power:.0f} W — no write"
        else:  # not_controlling (or any future outcome) — surfaced honestly
            summary = f"{lead}: not commanded ({dec.reason})"
        return [{"summary": summary,
                 "detail": {"event": "car_session", "first": first, "setpoint_w": power,
                            "commands": session["commands"], "outcome": dec.outcome,
                            "accepted": dec.applied, "reason": car_action.reason,
                            "override_active": override_active}}]

    # --- intent-persistence anti-flap ------------------------------------------------------------
    def _intent_persistence_cycles(self) -> int:
        """How many consecutive cycles a ROUTINE intent change must persist before it commands the
        battery (control.intent_persistence_cycles; 1 = legacy, no smoothing). Defensive: any bad
        value falls back to 1 so a broken setting can never freeze control."""
        try:
            return max(1, int(self._settings["control.intent_persistence_cycles"]))
        except (TypeError, ValueError, KeyError):
            _log.debug("invalid control.intent_persistence_cycles; no smoothing (non-fatal)",
                       exc_info=True)
            return 1

    def _confirm_routine_intent(
        self, intent: BatteryIntent, desired: PhysicalMode, cycles: int,
    ) -> list[dict] | None:
        """Anti-flap gate for a ROUTINE (non-AUTO, non-commitment, non-priority, non-override) mode
        change. Returns None to let this cycle's decide() ACT, or a (possibly empty) list of audit
        records to OBSERVE this cycle instead of writing.

        WHY (07-12 guardrail-starvation incident): 13 routine auto<->idle flaps exhausted the
        10-switch daily cap by 09:48; the afternoon's committed grid-charge was then cap_reached-
        blocked five times and missed its deadline by 66 min. Requiring a routine change to persist
        `cycles` consecutive control cycles (first observes, second acts) means a transient flap
        never spends a switch, so the cap is there when a commitment needs it. Side benefit: fewer
        writes / less wear ('<10 writes/day' goal).

        The "confirming next cycle" hold is deduped via held_box (which the tick clears on any real
        write / idempotent), so a multi-cycle hold is one row and a flap is at most one row per
        flap — never one row per cycle (explainability first, but not spam)."""
        box = self._ctx.intent_persist_box
        if box["mode"] == desired.value:
            box["count"] += 1
        else:  # a different pending routine mode (or the first appearance) — restart the count
            box.update(mode=desired.value, count=1)
        if box["count"] >= cycles:
            box.update(mode=None, count=0)  # confirmed — act now (re-arm for the next change)
            return None
        sig = ("intent_pending", desired.value)
        if self._ctx.held_box["sig"] == sig:
            return []  # already explained this pending switch (deduped)
        self._ctx.held_box["sig"] = sig
        reason = (f"intent changed to {intent.value} — confirming for {cycles} cycles before "
                  f"switching to {desired.value} (anti-flap)")
        return [{"summary": f"Battery NOT switched to {desired.value} yet — {reason}",
                 "detail": {"desired_mode": desired.value, "intent": str(intent),
                            "outcome": "intent_pending", "reason": reason,
                            "override_active": False}}]

    # --- the tick + the cycle --------------------------------------------------------------------
    def control_tick(self, now: datetime) -> list[dict]:
        """Operational mode ONLY: advance the ownership lifecycle and, once CONTROLLING, apply the
        current intent — the single battery write per cycle. Every safety gate (dwell, daily cap,
        fail-safe AUTO on unsafe data, override) is enforced by ModeController.decide /
        effective_intent. Returns audit records for the async caller to log: a CONFIRMED
        mode-change record when a write was attempted (applied/failed), and/or a cluster-mismatch
        record when a tower isn't following the commanded mode (steady state). [] = nothing.

        Also updates thin since-boot soak counters (#179) and emits ``control.cycle_summary``.
        """
        t0 = time.perf_counter()
        records: list[dict] = []
        self._tick_outcome: str | None = None
        try:
            records = self._enrich_decision_reason(now, self._control_tick_body(now))
            # Only here: a round that raised did not steer the battery, and must count as silence.
            touch_control()
            return records
        finally:
            latency_ms = (time.perf_counter() - t0) * 1000.0
            self._observe_cycle_counters(now, records, latency_ms=latency_ms)

    def _enrich_decision_reason(self, now: datetime, records: list[dict]) -> list[dict]:
        """Attach the canonical DecisionReason to control-loop battery_decision details (#84 s2).

        Only rows with a decision `outcome` (command-sent / dwell / cap / unconfirmed / …) get the
        object — cluster-drift / car-session event rows stay as before. Fail-soft: a reason-builder
        exception never blocks the tick.
        """
        if not records or self._decision_reason is None:
            return records
        try:
            structured = self._decision_reason(now)
        except Exception:
            _log.debug("decision_reason for audit failed (non-fatal)", exc_info=True)
            return records
        for rec in records:
            detail = rec.get("detail")
            if not isinstance(detail, dict):
                continue
            if detail.get("outcome") is None:
                continue
            if "decision_reason" in detail:
                continue
            detail["decision_reason"] = structured
        return records

    def _observe_cycle_counters(
        self, now: datetime, records: list[dict], *, latency_ms: float,
    ) -> None:
        """Bump soak counters + one structured log line (diagnostics UI / logs only — #179).

        F-45: several stores share one WAL writer (history samples / plan / gas / carbon /
        finance, audit, settings, cache, control_state, plus checkpoint/VACUUM). A lock error
        used to be counted here whenever a decision reason said "holding self-consumption" or
        "fail-safe", which marked ``fail_safe`` without a battery fault. Storage-lock text
        does not count. Unsafe data quality, a bad price horizon, startup AUTO, overrun and
        an explicit ``fail_safe`` outcome still do — a real sensor/price/battery failure
        stays on AUTO.
        """
        outcome: str | None = getattr(self, "_tick_outcome", None)
        fail_safe = False
        for rec in reversed(records):
            detail = rec.get("detail") or {}
            o = detail.get("outcome")
            if o and outcome is None:
                outcome = str(o)
            event = detail.get("event")
            if event in ("startup_safe_auto", "control.overrun") or o == "fail_safe":
                fail_safe = True
            reason = str(detail.get("reason") or "")
            if _reason_counts_as_fail_safe(reason):
                fail_safe = True
        # Data-quality unsafe / incomplete prices also count as fail-safe soak signal.
        dq = self._data_quality(now)
        # F-46 (#313): data_quality is complete|degraded|price_fallback|unsafe — never "fresh".
        stale = dq in ("degraded", "unsafe")
        if dq == "unsafe":
            fail_safe = True
        if self._price_horizon_status is not None and not self._price_horizon_status.ok:
            fail_safe = True
        LOOP_COUNTERS.record_cycle(
            latency_ms=latency_ms,
            outcome=outcome,
            fail_safe=fail_safe,
            stale_sensors=stale,
        )
        snap = LOOP_COUNTERS.snapshot()
        outcomes = snap["outcomes"]
        assert isinstance(outcomes, dict)
        _log.info(
            "control.cycle_summary cycles=%s latency_ms=%.0f outcome=%s "
            "stale_sensors=%s http_retries=%s applies=%s validator_rejects=%s "
            "fail_safe=%s idempotent=%s dry_run=%s",
            snap["cycles"],
            latency_ms,
            outcome or "-",
            "1" if stale else "0",
            snap["http_retries"],
            snap["mode_applies"],
            snap["validator_rejects"],
            outcomes.get("fail_safe", 0),
            outcomes.get("idempotent", 0),
            outcomes.get("dry_run", 0),
        )

    def _planned_grid_charge_minutes(self, now: datetime) -> float:
        """Minutes of the plan slot covering `now` when that slot is a grid-charge, else 0.

        Fail-soft: a planner miss counts as no planned slot, so the cap alert stays off.
        Does not build a different plan and does not write.
        """
        try:
            built = self.current_plan(now)
        except Exception:
            _log.debug("planned grid-charge slot lookup failed (non-fatal)", exc_info=True)
            return 0.0
        if not built or len(built) < 3:
            return 0.0
        plan = built[2]
        slot = plan.intent_at(now) if plan is not None and hasattr(plan, "intent_at") else None
        if slot is None or slot.intent is not BatteryIntent.GRID_CHARGE_TO_TARGET:
            return 0.0
        return max(0.0, (slot.slot_end - slot.start).total_seconds() / 60.0)

    def _control_tick_body(self, now: datetime) -> list[dict]:
        """Inner tick body — wrapper records soak counters (#179)."""
        if self._controller is None:
            return []
        # #316: the cap-block alert is true only for a tick that observes it again.
        self._ctx.held_box["charge_blocked_by_cap"] = False
        apply_control_settings(self._controller, self._settings)
        lc = self._controller.lifecycle
        if lc.state is OwnershipState.INACTIVE:
            lc.start(now)
        # Readiness sequence (SPEC §13.3): validated sensors, a reachable battery, a loaded plan.
        # Wrapped in `control.sense` for B-80 perf attribution (dominant-phase sample on overrun).
        with timed("control.sense"):
            if self._data_quality(now) != "unsafe":
                lc.mark_sensors_validated()
            # Reachability + idempotency reuse the SHARED coalesced cluster read (observed) instead
            # of a separate per-cycle master mode-read — far gentler on a device shared with HA +
            # the app. IMPORTANT: "reachable" = the battery RESPONDED this cycle (a tower online),
            # NOT that its mode decoded to a known label — else an unexpected mode value would stall
            # ALL control (incl. manual overrides). `observed` may be None; decide() reads fresh.
            observed = self._current_mode(now)
            towers = self._current_towers(now)
            reachable = any(t.online for t in towers) if towers else observed is not None
            if reachable:
                lc.mark_probe_ok()  # battery readable this cycle
            if self.current_plan(now) is not None:
                lc.mark_plan_loaded()
            lc.tick(now)
            if not lc.can_command(now):
                # #177: abort a persisted charge commitment with an EXPLICIT reason even when we
                # cannot command (dry_run / unarmed / expired / unsafe) — never a silent wipe after
                # shutdown_restore. Then the #127 crash fail-safe AUTO path as before.
                records = self._resolve_charge_commitment(now, lc, commanding=False)
                records.extend(self._startup_safe_auto_if_needed(now, lc, observed))
                return records
        with timed("control.decide"):
            intent, _reason, override_active, tgt, pw, _v, car_action = self.effective_intent(now)
            # Soak counters (#179): count §8.11 rejects once per operational tick only —
            # effective_intent is also called from UI/recorder/advisory paths and must not
            # inflate validator_rejects / pending fail_safe there.
            if getattr(self._decision_engine, "last_validator_rejected", False):
                LOOP_COUNTERS.incr_validator_rejects()
            # #177: resume a still-valid GRID_CHARGE commitment after restart (overrides a
            # planner slot that may have been rebuilt empty), or abort with a clear reason.
            c_records, intent, _reason, tgt, pw = self._apply_charge_commitment_to_intent(
                now, lc, intent, _reason, tgt, pw, override_active)
            # captured for the control.overrun audit detail (B-80 task 4 review)
            intended_mode = intent
            self._ctx.intended_mode_box["value"] = intended_mode
        if intent is None:
            # End a dangling session, nothing else to do — [] both when already inactive and when
            # the end-hysteresis grace window is still open (nothing to act on either way).
            return c_records + (self.car_session_end_if_active(now) or [])
        # Seed audit with any commitment resume/abort rows from above.
        records = list(c_records)
        # A car-charging discharge session owns its own bounded command cadence (a real DISCHARGE at
        # the covered-house setpoint) — handled separately from the ordinary single-write path.
        if car_action is not None and car_action.action == "discharge":
            self._ctx.car_session["below_threshold_cycles"] = 0  # car read above threshold this cyc
            self._ctx.car_session["reserve_hold"] = False  # F2: discharging → not in reserve hold
            return records + self.car_session_command(
                now, car_action, tgt, override_active, observed)
        # F2: a RESERVE-floor hold that interrupts an ACTIVE session (car still charging, SoC in the
        # floor band). Keep the session ALIVE and idle the battery through the ordinary idempotent
        # HOLD path; reserve_hold sticks (resume only at +3pp) so floor noise can't flap it. Do NOT
        # run the end hysteresis — this is not the car stopping, and a reserve hold must not end the
        # session (it resumes discharging once SoC recovers).
        if (car_action is not None and car_action.action == "hold"
                and car_action.reserve_hold and self._ctx.car_session["active"]):
            entering = not self._ctx.car_session.get("reserve_hold")
            self._ctx.car_session["reserve_hold"] = True
            self._ctx.car_session["below_threshold_cycles"] = 0
            with timed("control.write"):
                dec = self._decide(
                    BatteryIntent.HOLD_RESERVE, now, observed_mode=observed,
                    manual=override_active, priority=True, count_toward_cap=False)
            self._ctx.car_session["last_outcome"] = dec.outcome
            if entering:
                return records + [
                    {"summary": f"car session held at the reserve floor — {car_action.reason}",
                     "detail": {"event": "car_session_reserve_hold", "outcome": dec.outcome}}]
            return records  # steady reserve hold — quiet (idempotent downstream)
        # F2 (production audit: ~15 write timeouts/week, ALL inside ~10 kW car-charging windows —
        # the Indevolt's single embedded HTTP server saturates and register writes time out). While
        # a car discharge session is ACTIVE and the car is still drawing under car-mode management,
        # DEFER a non-safety planner grid-charge instead of writing into the saturated device: no
        # command, no daily-switch-cap / dwell spend, and the session stays alive. The B-16
        # recovery/replan path re-issues the charge on the first post-session tick if it's still
        # wanted. This NEVER defers a safety action: a manual override (override_active) is a
        # deliberate priority command; the car-guard hold and the reserve hold act ABOVE (they set
        # car_action and return); return-to-AUTO and the data fail-safe substitute self-consumption
        # (AUTO), not GRID_CHARGE — so gating on GRID_CHARGE_TO_TARGET + not override_active is
        # sufficient. Gated on the car ACTUALLY charging under the master switch so the deferral
        # releases the instant the car stops (or the switch is off), letting the session end and the
        # charge apply. Deduped via `held_box` so a long car+charge window is explained ONCE, not a
        # row per cycle (explainability first, but not spam — mirrors a recurring held decision).
        if (self._ctx.car_session["active"] and not override_active
                and intent is BatteryIntent.GRID_CHARGE_TO_TARGET
                and self._settings["control.hold_battery_when_car_charging"]
                and self._car_charging(now)):
            sig = ("deferred", PhysicalMode.CHARGE.value)
            if self._ctx.held_box["sig"] == sig:
                # Already explained this deferral episode (deduped like a held decision).
                return records
            self._ctx.held_box["sig"] = sig
            self._ctx.car_session["deferred_charge_cycles"] = (
                int(self._ctx.car_session.get("deferred_charge_cycles") or 0) + 1
            )
            reason = ("car charging in progress — deferring grid-charge command to avoid Indevolt "
                      "write timeouts; will retry after session ends")
            return records + [{"summary": reason,
                     "detail": {"desired_mode": PhysicalMode.CHARGE.value, "intent": str(intent),
                                "outcome": "deferred", "reason": reason,
                                "override_active": override_active}}]
        # Not a car discharge/reserve-hold this cycle: if a session was active (car dipped below
        # threshold / master off / plan resumed) decide whether to end it now
        # (see car_session_end_if_active) — a below-threshold dip gets a few cycles' grace, so
        # `None` means "still in the grace window".
        end_records = self.car_session_end_if_active(now)
        if end_records is None:
            # Within the below-threshold GRACE window. The grace hold exists to bridge a benign
            # EV-power blip WITHOUT resuming the plan — but three things must still act THIS cycle
            # and never be swallowed by the hold: a manual override or data-quality fail-safe (F3),
            # and the reserve floor (F5). Only a genuine blip holds the current setpoint.
            price_failsafe = (
                self._price_horizon_status is not None and not self._price_horizon_status.ok
            )
            failsafe = (
                self._data_quality(now) == "unsafe"
                or (_v is not None and not _v.ok)
                or price_failsafe
            )
            grace = _decide_grace_action(
                override_active=override_active, failsafe=failsafe, soc_pct=self._current_soc(now),
                min_reserve_soc=self._settings["battery.min_reserve_soc"])
            if grace == "hold":
                return records  # benign blip — hold the current setpoint through the grace window
            self.car_session_reset()  # F3/F5: end the session; act THIS cycle
            if grace == "reserve_hold":
                with timed("control.write"):
                    dec = self._decide(BatteryIntent.HOLD_RESERVE, now,
                                                  observed_mode=observed, manual=override_active,
                                                  priority=True, count_toward_cap=False)
                return records + [{
                    "summary": ("car session ended at the reserve floor — holding (idle) so "
                                "the battery can't drain into the car"),
                    "detail": {"event": "car_session_end", "reason": "reserve_floor",
                               "outcome": dec.outcome},
                }]
            # grace == "fall_through": end + fall through to apply the override/fail-safe via the
            # ordinary decide() below, so it takes effect THIS cycle (not after the grace elapses).
            records = records + [
                {"summary": "car session ended — override/fail-safe takes precedence",
                 "detail": {"event": "car_session_end", "reason": "override_or_failsafe"}}]
        else:
            records = records + end_records
        # Floor anti-flap (#165): at/below min_reserve_soc, collapse hold_reserve↔self-consumption
        # to ONE safe mode so overnight idle↔auto thrash cannot burn the daily switch budget
        # (intent-persistence alone is insufficient — return-to-AUTO is exempt and immediate).
        # Manual overrides are never remapped. Runs before intent-persistence so the latched intent
        # is what persistence / decide see. See resolve_floor_anti_flap for AUTO-vs-idle choice.
        floor_note: str | None = None
        peak_note: str | None = None
        if not override_active:
            soc_now = self._current_soc(now)
            floor = float(self._settings["battery.min_reserve_soc"])
            box = self._ctx.floor_anti_flap_box
            intent, floor_note, holding = resolve_floor_anti_flap(
                intent,
                soc_pct=soc_now,
                min_reserve_soc=floor,
                observed_mode=observed,
                holding=bool(box.get("holding")),
            )
            box["holding"] = holding
            if not holding:
                box["audit_sig"] = None
            # Peak-hold anti-flap (EMS-38): above the floor band, arm on planner HOLD with a later
            # peak so HOLD↔ALLOW flaps cannot drain bought energy and spend commitment switches on
            # catch-up CHARGE. Fresh ALLOW is never remapped (summer adaptive / fail-safe AUTO).
            # Fail-safe / unsafe validation / incomplete prices clear the latch immediately.
            # Skipped while the floor latch owns the band. GRID_CHARGE / DISCHARGE / EXPORT clear
            # via resolve_peak_hold_anti_flap (non-HOLD/ALLOW intents).
            peak_box = self._ctx.peak_hold_anti_flap_box
            if not holding:
                price_failsafe = (
                    self._price_horizon_status is not None
                    and not self._price_horizon_status.ok
                )
                peak_failsafe = (
                    self._data_quality(now) == "unsafe"
                    or (_v is not None and not _v.ok)
                    or price_failsafe
                    or getattr(self._decision_engine, "last_validator_rejected", False)
                )
                plan_for_peak = None
                try:
                    pp = self.current_plan(now)
                    plan_for_peak = None if pp is None else pp[2]
                except Exception:
                    _log.debug("peak-hold plan lookup failed (non-fatal)", exc_info=True)
                intent, peak_note, peak_holding, no_peak_streak = resolve_peak_hold_anti_flap(
                    intent,
                    soc_pct=soc_now,
                    min_reserve_soc=floor,
                    observed_mode=observed,
                    has_later_peak=plan_has_later_peak(plan_for_peak, now),
                    holding=bool(peak_box.get("holding")),
                    no_peak_streak=int(peak_box.get("no_peak_streak") or 0),
                    clear_after=self._intent_persistence_cycles(),
                    failsafe=peak_failsafe,
                    solar_soak=_current_slot_is_solar_soak(plan_for_peak, now),
                )
                peak_box["holding"] = peak_holding
                peak_box["no_peak_streak"] = no_peak_streak
                if not peak_holding:
                    peak_box["audit_sig"] = None
            else:
                peak_box["holding"] = False
                peak_box["no_peak_streak"] = 0
                peak_box["audit_sig"] = None
            self._ctx.intended_mode_box["value"] = intent
        # decide() uses `observed` for the idempotency gate; its post-write CONFIRM re-reads the
        # device fresh, so a stale observation only risks a redundant idempotent write. `manual` (an
        # active operator override) and `priority` (a SAFETY action — the car-guard hold while the
        # car charges) bypass the automatic dwell/cap gates: never leave the battery draining into
        # the car just because today's switch budget is spent (a return to AUTO is always allowed
        # too; see _gate).
        priority = self._car_charging(now)
        commitment = intent is BatteryIntent.GRID_CHARGE_TO_TARGET
        # Intent-persistence anti-flap (07-12 starvation incident — see _confirm_routine_intent).
        # A ROUTINE (non-AUTO) mode change must persist a few cycles before it commands the battery,
        # so a transient auto<->idle flap can't burn the daily cap and starve a committed charge.
        # First overnight GRID_CHARGE still acts immediately (commitment_switches_today == 0).
        # Later catch-up CHARGE re-entries (EMS-38) use the same persistence so one-cycle
        # HOLD↔CHARGE flaps cannot burn max_commitment_switches_per_day. Still EXEMPT: manual
        # override, car-charging safety (priority), and return-to-AUTO / fail-safe.
        cycles = self._intent_persistence_cycles()
        desired = intent_to_mode(
            intent,
            allow_export_discharge=(
                self._controller.allow_export_discharge
                or self._controller.export_probe_active(now)
            ),
        )
        # #480: the master's state register often labels a real-time charge "discharging"/static.
        # Trust clear measured charging over that label, so the idempotency + re-entry gates do not
        # re-command CHARGE after every dwell (each write spent a commitment switch → cap 4/4).
        label_box = self._ctx.label_override_box
        battery_w = self._battery_power_w(now) if desired is PhysicalMode.CHARGE else None
        if observed is not None and measured_charge_overrides_label(
            desired_charge=desired is PhysicalMode.CHARGE,
            observed_label=observed.value,
            battery_power_w=battery_w,
        ):
            label_sig = observed.value
            if label_box["sig"] != label_sig:
                label_box["sig"] = label_sig
                records = records + [{
                    "summary": (f"Battery reports {observed.value} but measures "
                                f"{battery_w:.0f} W charging — treating as charging; "
                                "not re-commanding CHARGE"),
                    "detail": {"event": "measured_charge_label", "observed_label": observed.value,
                               "battery_power_w": battery_w,
                               "towers": [{"role": t.role, "mode": t.mode, "power_w": t.power_w}
                                          for t in (self._current_towers(now) or [])]},
                }]
            observed = PhysicalMode.CHARGE
        elif desired is not PhysicalMode.CHARGE:
            label_box["sig"] = None  # episode over; a power dip mid-charge must not re-arm it
        # Use the date-aware counter so yesterday's commitment count cannot delay today's first
        # GRID_CHARGE (re-entry check runs before decide()'s midnight roll).
        commitment_used = int(self._controller._effective_commitment_switches(now))
        commitment_cap = int(
            getattr(self._controller, "max_commitment_switches_per_day", 6) or 6)
        # Re-entry confirmation only while budget remains — a spent cap must still surface
        # `cap_reached` from decide() (not look like intent_pending).
        # A stalled open commitment (target not reached, device not actually charging) is
        # not that flap: the resume must reach decide(). Dwell and the commitment cap still
        # gate the write. Unknown battery power does not count as a stall.
        stalled_charge = False
        if (
            commitment
            and not override_active
            and self._controller is not None
            and self._controller.charge_commitment is not None
        ):
            cmt = self._controller.charge_commitment
            stalled_charge = grid_charge_stalled(
                soc_pct=self._current_soc(now),
                target_soc=cmt.target_soc,
                reason=cmt.reason,
                deadline=cmt.deadline,
                now=now,
                battery_power_w=self._battery_power_w(now),
                power_magnitude_w=self._charge_register_magnitude_w(now),
            )
        commitment_reentry = (
            commitment
            and desired is PhysicalMode.CHARGE
            and observed is not None
            and observed is not PhysicalMode.CHARGE
            and 0 < commitment_used < commitment_cap
        )
        routine_pending = (
            cycles > 1 and not override_active and not priority
            and desired is not PhysicalMode.AUTO
            and (observed is None or desired is not observed)
            and (not commitment or commitment_reentry)
        )
        if stalled_charge:
            # Not a flap — drop any half-counted confirmation so the next real change starts clean.
            self._ctx.intent_persist_box.update(mode=None, count=0)
        elif routine_pending:
            hold = self._confirm_routine_intent(intent, desired, cycles)
            if hold is not None:  # observe this cycle; a later cycle acts once it persists
                return records + hold
        else:  # exempt / idempotent / a switch just confirmed — re-arm the anti-flap counter
            self._ctx.intent_persist_box.update(mode=None, count=0)
        with timed("control.write"):
            dec = self._decide(intent, now, target_soc=tgt, power_w=pw,
                                          observed_mode=observed, manual=override_active,
                                          priority=priority, commitment=commitment,
                                          charge_stalled=stalled_charge)
        held = self._ctx.held_box
        if dec.outcome in ("applied", "failed_recovered", "failed_unrecovered"):
            # An ACTUAL device write — audit it. `accepted` = the device acknowledged the command
            # (result:true); the mode switches with latency, so whether it actually TOOK is verified
            # on a later cycle by the cluster-consistency check below (which flags a tower that
            # never follows). So this logs "command sent" / "FAILED", not a premature "confirmed".
            held["sig"] = None  # an action happened — re-explain any future hold afresh
            self._ctx.floor_anti_flap_box["audit_sig"] = None
            self._ctx.peak_hold_anti_flap_box["audit_sig"] = None
            before = observed.value if observed is not None else "unknown"
            accepted = dec.applied
            reason = floor_note or peak_note or dec.reason
            records.append({
                "summary": (f"Battery mode {before} → {dec.desired_mode.value} — "
                            + ("command sent" if accepted else f"command FAILED ({dec.reason})")),
                "detail": {"from_mode": before, "desired_mode": dec.desired_mode.value,
                           "intent": str(dec.intent), "outcome": dec.outcome,
                           "accepted": accepted, "reason": reason}})
            # #177: persist an active GRID_CHARGE commitment with the apply (survives restart).
            if accepted and dec.intent is BatteryIntent.GRID_CHARGE_TO_TARGET:
                self._persist_charge_commitment(now, tgt, pw, _reason or dec.reason)
            elif accepted and dec.desired_mode is PhysicalMode.AUTO:
                # Leaving charge for AUTO (fail-safe / plan) — only clear if commitment is no
                # longer valid; explicit abort path already cleared via evaluate.
                pass
        elif dec.outcome == "idempotent":
            # Steady state: EMS believes it's already in `desired`. VERIFY the whole cluster —
            # a tower that didn't follow (still self-consuming while we commanded real-time) is the
            # silent slave-not-following bug. Towers are fresh here (no write this cycle).
            held["sig"] = None
            # #177: refresh/keep commitment while already charging under GRID_CHARGE.
            if (dec.intent is BatteryIntent.GRID_CHARGE_TO_TARGET
                    and dec.desired_mode is PhysicalMode.CHARGE
                    and self._controller is not None
                    and self._controller.charge_commitment is None
                    and tgt is not None):
                self._persist_charge_commitment(now, tgt, pw, _reason or dec.reason)
            drift = self.cluster_drift_record(dec.desired_mode, towers)
            if drift is not None:
                records.append(drift)
            # Floor / peak-hold anti-flap suppressed a hold↔auto switch: explain once why we are
            # NOT acting (CLAUDE.md explainability). Deduped on the latch boxes — held_box is
            # cleared above on every idempotent, so it cannot own these rows.
            if floor_note:
                sig = ("floor_anti_flap", dec.desired_mode.value)
                if self._ctx.floor_anti_flap_box.get("audit_sig") != sig:
                    self._ctx.floor_anti_flap_box["audit_sig"] = sig
                    records.append({
                        "summary": f"Battery NOT switched — {floor_note}",
                        "detail": {"desired_mode": dec.desired_mode.value,
                                   "intent": str(dec.intent),
                                   "outcome": "floor_anti_flap", "reason": floor_note,
                                   "override_active": override_active}})
            elif peak_note:
                sig = ("peak_hold_anti_flap", dec.desired_mode.value)
                if self._ctx.peak_hold_anti_flap_box.get("audit_sig") != sig:
                    self._ctx.peak_hold_anti_flap_box["audit_sig"] = sig
                    records.append({
                        "summary": f"Battery NOT switched — {peak_note}",
                        "detail": {"desired_mode": dec.desired_mode.value,
                                   "intent": str(dec.intent),
                                   "outcome": "peak_hold_anti_flap", "reason": peak_note,
                                   "override_active": override_active}})
        elif dec.outcome == "unconfirmed":
            # The write TIMED OUT (device slow/unreachable) — we did NOT revert (the device likely
            # got it; reverting would also time out). Surface it so a recurring "charge isn't
            # sticking because the battery is slow to answer" is visible, not silent — but let the
            # controller's F3 episode de-dupe decide whether THIS unconfirmed is a NEW incident row
            # via `dec.audit`: True for the first unconfirmed of a stuck episode and again once
            # ~60 min pass, False for the repeats in between. One incident per episode (with hourly
            # evidence for a long outage), not the live 13-row-per-episode inflation. This is the
            # dec.audit consumer (F3) — the gate lives in the controller; the tick just honours it,
            # which SUPERSEDES the held-box latch here (the latch would swallow the hourly re-log).
            # A write was attempted, so clear held["sig"] like the applied/failed paths — a later
            # genuine dwell/cap hold then re-explains afresh.
            held["sig"] = None
            if dec.audit:
                records.append({
                    "summary": (f"Battery {dec.desired_mode.value} unconfirmed — device slow to "
                                "respond; holding and retrying (not reverting)"),
                    "detail": {"desired_mode": dec.desired_mode.value, "intent": str(dec.intent),
                               "outcome": dec.outcome, "reason": dec.reason,
                               "override_active": override_active}})
        elif dec.outcome in ("dwell", "cap_reached", "not_controlling"):
            # A HELD decision: the EMS WANTED to switch but a guardrail blocked it. Never silent
            # (CLAUDE.md "explainability first — including why it is NOT acting"). Deduped so a
            # recurring hold is explained once per (outcome, desired_mode), not every cycle. With
            # the manual/return-to-AUTO bypass this only fires for the AUTOMATIC planner now.
            # #316: tag + count a cap block of a planned GRID_CHARGE slot of >= 15 min.
            # The counter is per cycle (the audit row stays deduped). No change to the decision.
            blocked = (
                dec.outcome == "cap_reached"
                and dec.intent is BatteryIntent.GRID_CHARGE_TO_TARGET
                and self._planned_grid_charge_minutes(now) >= 15
            )
            held["charge_blocked_by_cap"] = blocked
            if blocked:
                LOOP_COUNTERS.incr_charge_blocked_by_cap()
            sig = (dec.outcome, dec.desired_mode.value)
            if held["sig"] != sig:
                held["sig"] = sig
                detail = {"desired_mode": dec.desired_mode.value, "intent": str(dec.intent),
                          "outcome": dec.outcome, "reason": dec.reason,
                          "override_active": override_active}
                if blocked:
                    detail["charge_blocked_by_cap"] = True
                records.append({
                    "summary": f"Battery NOT switched to {dec.desired_mode.value} — {dec.reason}",
                    "detail": detail})
        return records

    async def refresh_car_obs(self, now: datetime) -> None:
        """Warm `ctx.car_obs_box` with a bounded recent slice of observations for the non-EV
        house-load prediction — ONLY while the car is charging (that's the only time the prediction
        is used, so the cheap query never runs otherwise). Best-effort: a failed read keeps the last
        good rows, and an empty box just falls back to the load profile inside
        `_car_predicted_house_w`."""
        if self._store is None or not self._car_charging(now):
            return
        start = (now - timedelta(days=_CAR_PRED_LOOKBACK_DAYS)).isoformat()
        try:
            self._ctx.car_obs_box["rows"] = await self._store.observations_between(
                start, now.isoformat())
            self._ctx.car_obs_box["at"] = now
        except Exception:
            _log.debug("car-mode observation read failed; keeping last good (non-fatal)",
                       exc_info=True)

    async def refresh_ev_daily(self, now: datetime) -> None:
        """Warm `ctx.ev_daily_box` with recent `daily_energy` rows for winter EV-exogenous advisory
        (#181). Best-effort / fail-soft: a failed read keeps the last good rows; an empty box makes
        the estimator return 0 kWh (no EV addend). Never touches the battery or a charger."""
        if self._store is None:
            return
        try:
            local = now.astimezone(self._site_tz).date()
            start = (local - timedelta(days=28)).isoformat()
            end = (local + timedelta(days=1)).isoformat()
            self._ctx.ev_daily_box["rows"] = await self._store.daily_energy_between(start, end)
            self._ctx.ev_daily_box["at"] = now
        except Exception:
            _log.debug("EV daily_energy read failed; keeping last good (non-fatal)",
                       exc_info=True)

    # --- Battery-command generation fence (SAF-01; extends PR #51 restart registry) -------------
    # Reserve a slot SYNCHRONOUSLY at submission (before spawning the to_thread worker) and release
    # it ONLY from the worker's real completion — never on a wait_for timeout. All three write paths
    # (periodic tick, override cycle — both via run_cycle — and overrun-AUTO) go through these.

    def reserve_writer(
        self, command_class: CommandClass = CommandClass.OVERRIDE,
    ) -> CommandTicket | None:
        """Reserve a generic outstanding-write slot; returns a token to release on real completion,
        or None when we are DRAINING for a restart (checked atomically with the reservation under
        the fence lock — so a restart that set `draining` while this path was mid-await can't be
        raced into starting a new writer during the shutdown window)."""
        return self._ctx.command_fence.reserve(command_class)

    def release_writer(self, token: CommandTicket) -> None:
        """Release a slot reserved by `reserve_writer` — call ONLY from the worker's real completion
        (the blocking function's `finally`), so a timed-out `wait_for` never frees a live writer.
        IDEMPOTENT: `discard` is a no-op on an already-released token, and keyed by token identity
        it can never free a DIFFERENT writer's slot — so the override leak-safety done-callback
        (`spawn_override_cycle`) can release unconditionally without risking a double-free."""
        self._reconciliation.release(token)

    def writer_registry_empty(self) -> bool:
        return self._ctx.command_fence.empty()

    def writer_snapshot(self):
        return self._ctx.command_fence.snapshot()

    def _spawn_writer(self, coro) -> asyncio.Task:
        """Wrap a `to_thread` writer coroutine in a TRACKED task so `asyncio.shield` can protect it
        from a `wait_for` timeout. Without shield, a timeout cancels the awaiter AND the underlying
        task; if the default executor is saturated and the worker is still QUEUED (not started), the
        cancellation drops it from the queue so its slot-releasing `finally` never runs — the slot
        leaks forever and coalesces every future cycle. Shielding keeps the task alive until the
        thread really runs; the strong ref here stops it being GC'd while pending."""
        task = asyncio.ensure_future(coro)
        self._ctx.writer_tasks.add(task)
        task.add_done_callback(self._ctx.writer_tasks.discard)
        return task

    def _admit_cycle(self) -> CommandTicket | None:
        """Admission gate for the PERIODIC control tick: reserve a slot IFF the outstanding-write
        registry is EMPTY and we are not draining. Returns a token (release with `_release_cycle`),
        or None to refuse. This is the SINGLE-ADMISSION rule and it is for the periodic tick ONLY —
        an override never goes through here (it reserve-but-never-refuses via `reserve_writer`; see
        `reserve_override_cycle`). Requiring an empty registry (not just "no other cycle") enforces
        the single-writer rule against BOTH a still-outstanding prior tick AND a lingering
        overrun-AUTO recovery token (which can outlive its own timeout after the original tick
        finished) — never two concurrent writers. Refusing on `draining` closes the race where a
        restart passes the gate during run_cycle's `refresh_car_obs` await, sets draining, and
        returns 202: the resumed cycle must not start a battery writer that outlives shutdown."""
        return self._ctx.command_fence.admit_routine()

    def _decide(self, *args, **kwargs):
        """Enter the fence only when the tick can reach its physical write seam."""
        if self._execution is None:
            dec = cast(ModeController, self._controller).decide(*args, **kwargs)
        else:
            self._execution.writer_local = self._writer_local
            dec = self._execution.decide(*args, **kwargs)
        # Soak counters (#179): capture decide outcome even when the tick stays quiet (idempotent).
        if dec is not None and getattr(dec, "outcome", None) is not None:
            self._tick_outcome = str(dec.outcome)
        return dec

    def _ensure_fence_entered(self) -> None:
        """Enter the generation fence before a physical write (same latch as decide())."""
        if self._execution is None:
            return
        self._execution.writer_local = self._writer_local
        ticket = getattr(self._writer_local, "ticket", None)
        if ticket is not None and not getattr(self._writer_local, "entered", False):
            if not self._ctx.command_fence.enter(ticket):
                raise _CommandSuperseded
            self._writer_local.entered = True

    def _charge_deadline(self, now: datetime) -> datetime | None:
        """Deadline for the current GRID_CHARGE slot/plan, if any."""
        pp = self.current_plan(now)
        if pp is None:
            return None
        plan = pp[2]
        slot = plan.intent_at(now)
        if slot is not None and slot.deadline is not None:
            return slot.deadline
        if plan.deadline is not None:
            return plan.deadline
        if slot is not None:
            return slot.slot_end
        return None

    def _persist_charge_commitment(
        self,
        now: datetime,
        target_soc: float | None,
        power_w: float | None,
        reason: str | None,
    ) -> None:
        """Store an active GRID_CHARGE commitment alongside control state (#177)."""
        if self._controller is None or target_soc is None:
            return
        deadline = self._charge_deadline(now)
        if deadline is None:
            # No planner deadline — still persist with a conservative same-day bound so a
            # mid-window restart has *something* to evaluate (abort if that bound passes).
            deadline = now + timedelta(hours=4)
        existing = self._controller.charge_commitment
        # Refresh in place when the contract is unchanged (avoid churning applied_at).
        if (existing is not None
                and abs(existing.target_soc - float(target_soc)) < 0.05
                and existing.deadline == deadline):
            return
        self._controller.set_charge_commitment(ChargeCommitment(
            target_soc=float(target_soc),
            deadline=deadline,
            reason=reason or "grid_charge_to_target",
            applied_at=now,
            power_w=float(power_w) if power_w is not None else None,
        ))

    def _commitment_audit(self, verdict_reason: str, *, event: str, outcome: str) -> dict:
        return {
            "summary": verdict_reason,
            "detail": {
                "event": event,
                "outcome": outcome,
                "reason": verdict_reason,
            },
        }

    def _commitment_audit_once(
        self, verdict_reason: str, *, outcome: str, commitment: ChargeCommitment | None,
    ) -> list[dict]:
        """`_commitment_audit` deduped on (outcome, code, target[, deadline]) — #479.

        The code is the reason text before " — " (the live SoC after it changes every cycle). An
        abort leaves the deadline out: it clears the commitment, and the idempotent re-persist
        that recreates it may carry a fresh `now + 4h` fallback deadline every cycle."""
        sig = (
            outcome,
            verdict_reason.split(" — ", 1)[0],
            round(commitment.target_soc) if commitment is not None else None,
            commitment.deadline.isoformat()
            if commitment is not None and outcome != "aborted" else None,
        )
        box = self._ctx.commitment_audit_box
        if box["sig"] == sig:
            return []
        box["sig"] = sig
        return [self._commitment_audit(verdict_reason, event="charge_commitment", outcome=outcome)]

    def _resolve_charge_commitment(
        self, now: datetime, lc: Lifecycle, *, commanding: bool,
    ) -> list[dict]:
        """Evaluate a persisted commitment when we are NOT commanding (dry_run / observing).

        Abort with an explicit audited reason; never silently drop a cheap-window charge (#177).
        Resume is handled by `_apply_charge_commitment_to_intent` on the commanding path.
        """
        if self._controller is None or self._controller.charge_commitment is None:
            return []
        armed = bool(self._controller.driver.armed)
        verdict = evaluate_commitment(
            self._controller.charge_commitment,
            now=now,
            soc_pct=self._current_soc(now),
            dry_run=self._dry_run or lc.dry_run,
            armed=armed,
            data_quality=self._data_quality(now),
            grace_elapsed=lc.grace_elapsed(now),
        )
        if verdict.action == "hold":
            # During grace: explain once, keep the commitment for post-grace resume.
            return self._commitment_audit_once(
                verdict.reason, outcome="hold", commitment=verdict.commitment)
        if verdict.action == "abort":
            self._controller.clear_charge_commitment()
            self._ctx.held_box["sig"] = None
            return self._commitment_audit_once(
                verdict.reason, outcome="aborted", commitment=verdict.commitment)
        if verdict.action == "resume" and not commanding:
            # Controllable on next CONTROLLING tick — keep stored; no silent wipe.
            return []
        return []

    def _apply_charge_commitment_to_intent(
        self,
        now: datetime,
        lc: Lifecycle,
        intent: BatteryIntent | None,
        reason: str | None,
        tgt: float | None,
        pw: float | None,
        override_active: bool,
    ) -> tuple[list[dict], BatteryIntent | None, str | None, float | None, float | None]:
        """On the commanding path: abort/clear or force-resume a still-valid GRID_CHARGE (#177).

        A manual override always wins. Fail-safe abort clears the commitment with an audited
        reason. Resume replaces a missing/mismatched planner intent so a restart mid-window
        does not lose the cheap charge after #127 AUTO restore.
        """
        records: list[dict] = []
        if self._controller is None or self._controller.charge_commitment is None:
            return records, intent, reason, tgt, pw
        if override_active:
            # A GRID_CHARGE override *is* the commitment (manual "charge now") — keep it so the
            # next cycle does not audit-abort the apply we just persisted (#177 / CI regression).
            # Only abort when the operator overrides *away* from grid-charge.
            if intent is BatteryIntent.GRID_CHARGE_TO_TARGET:
                return records, intent, reason, tgt, pw
            c = self._controller.charge_commitment
            self._controller.clear_charge_commitment()
            note = (f"commitment_aborted: manual_override — cleared GRID_CHARGE to "
                    f"{c.target_soc:.0f}% by {c.deadline.isoformat()}")
            records.append(self._commitment_audit(
                note, event="charge_commitment", outcome="aborted"))
            return records, intent, reason, tgt, pw

        # A saved timed charge must still have a validated resident slot. A cancelled
        # request or a slot dropped by a cap cannot be resurrected by restart recovery.
        # Conversely, an older automatic target cannot replace the new resident setpoint.
        saved = self._controller.charge_commitment
        resident = (
            intent is BatteryIntent.GRID_CHARGE_TO_TARGET
            and is_resident_must_charge_reason(reason)
        )
        # A previous seasonal buy cannot run through a newly selected night hold.
        day = now.astimezone(self._site_tz).date()
        program = programs.selection(self._settings, day, live=True)
        night = (program.mode != "auto"
                 and self._ctx.must_charge_box.get("rec") is None
                 and (program.mode in ("self", "trip")
                      or nightly_deadline(now, self._site_tz) is not None))
        if resident or is_resident_must_charge_reason(saved.reason) or night:
            if (not resident or not is_resident_must_charge_reason(saved.reason)
                    or saved.target_soc != tgt or saved.deadline != self._charge_deadline(now)):
                self._controller.clear_charge_commitment()
                records.append(self._commitment_audit(
                    "commitment_aborted: resident_plan_changed — use current validated plan",
                    event="charge_commitment", outcome="aborted"))
                return records, intent, reason, tgt, pw

        armed = bool(self._controller.driver.armed)
        verdict = evaluate_commitment(
            self._controller.charge_commitment,
            now=now,
            soc_pct=self._current_soc(now),
            dry_run=self._dry_run or lc.dry_run,
            armed=armed,
            data_quality=self._data_quality(now),
            grace_elapsed=lc.grace_elapsed(now),
        )
        if verdict.action == "abort":
            self._controller.clear_charge_commitment()
            records.extend(self._commitment_audit_once(
                verdict.reason, outcome="aborted", commitment=verdict.commitment))
            return records, intent, reason, tgt, pw
        if verdict.action == "hold":
            records.extend(self._commitment_audit_once(
                verdict.reason, outcome="hold", commitment=verdict.commitment))
            return records, intent, reason, tgt, pw
        if verdict.action != "resume" or verdict.commitment is None:
            return records, intent, reason, tgt, pw

        c = verdict.commitment
        # Already on the same grid-charge intent with a compatible target — keep planner reason.
        if (intent is BatteryIntent.GRID_CHARGE_TO_TARGET
                and tgt is not None
                and abs(float(tgt) - c.target_soc) < 1.0):
            return records, intent, reason, tgt, pw

        # Force resume: re-apply CHARGE toward the persisted target/deadline.
        resume_reason = verdict.reason
        records.extend(self._commitment_audit_once(
            resume_reason, outcome="resumed", commitment=c))
        return (
            records,
            BatteryIntent.GRID_CHARGE_TO_TARGET,
            resume_reason,
            c.target_soc,
            c.power_w if c.power_w is not None else pw,
        )

    def _startup_safe_auto_if_needed(
        self, now: datetime, lc: Lifecycle, observed: PhysicalMode | None,
    ) -> list[dict]:
        """After grace, force AUTO when readiness is incomplete and the battery is not in AUTO.

        Complements graceful `_shutdown_restore`: a crash leaves the last forced mode in place, and
        stale sensors would otherwise keep the lifecycle in OBSERVING forever (never CONTROLLING,
        never a plan-driven write). Dry-run / unarmed / active operator override / already-AUTO →
        no write. Operator overrides live in `ctx.override_box` (not Lifecycle.manual_override).
        """
        operator_override = self._ctx.override_box["ov"].active(now)
        if (
            self._dry_run
            or self._controller is None
            or not self._controller.driver.armed
            or not lc.grace_elapsed(now)
            or operator_override
            or lc.override_active(now)
            or lc.ready_to_act(now)
            or observed is None
            or observed is PhysicalMode.AUTO
        ):
            return []
        outcome = "failed"
        try:
            self._ensure_fence_entered()
            confirmed = (
                self._execution.apply(PhysicalMode.AUTO)
                if self._execution is not None
                else bool(self._controller.driver.apply(PhysicalMode.AUTO))
            )
        except _CommandSuperseded:
            return []
        except BatteryWriteUnconfirmed:
            # Timeout: device likely received the write but we never confirmed — same I2 bookkeeping
            # as decide()/overrun-AUTO (block refuse-when-busy until a confirmed cycle).
            self._controller.note_overrun_recovery()
            outcome = "unconfirmed"
            confirmed = False
        except Exception:
            _log.warning("startup safe-AUTO write failed (non-fatal)", exc_info=True)
            self._controller.note_overrun_recovery()
            outcome = "failed"
            confirmed = False
        else:
            if confirmed:
                self._controller.note_confirmed_auto()
                self._ctx.held_box["sig"] = None  # success clears any prior hold episode
                outcome = "applied"
            else:
                # apply() returned False (rejection / unconfirmed without raising).
                self._controller.note_overrun_recovery()
                outcome = "unconfirmed"

        # Retry AUTO every cycle (fail-safe), but audit only once per outcome episode (Indevolt
        # saturation can otherwise produce ~288 identical rows/day).
        sig = ("startup_safe_auto", outcome, observed.value)
        if self._ctx.held_box["sig"] == sig:
            return []
        self._ctx.held_box["sig"] = sig
        if outcome == "applied":
            summary = (
                f"Post-restart fail-safe — forced battery to AUTO (confirmed) because readiness "
                f"is incomplete and observed mode was {observed.value}"
            )
            reason = "readiness incomplete after startup grace; refuse to leave forced mode"
        elif outcome == "unconfirmed":
            summary = (
                "Post-restart fail-safe — AUTO write unconfirmed while readiness is incomplete; "
                "battery may still be in a forced mode"
            )
            reason = "AUTO write timed out or was not accepted; will retry next cycle"
        else:
            summary = (
                "Post-restart fail-safe — could not force AUTO while readiness is incomplete; "
                "battery may still be in a forced mode"
            )
            reason = "write raised; readiness incomplete after grace"
        return [{
            "summary": summary,
            "detail": {
                "event": "startup_safe_auto",
                "outcome": outcome,
                "observed_mode": observed.value,
                "reason": reason,
            },
        }]

    def _release_cycle(self, token: CommandTicket) -> None:
        self.release_writer(token)

    def reserve_override_cycle(self) -> CommandTicket | None:
        """Reserve the cycle slot for an OVERRIDE-triggered run SYNCHRONOUSLY at submission — called
        on the event loop from the override endpoint BEFORE the asyncio.Task is created — so the
        refuse-when-busy restart gate observes the override through the outstanding-write registry
        (`idle_for_restart` reads it as `outstanding_write` while the override write is in flight).

        RESERVE-BUT-NEVER-REFUSE. Overrides are user/safety actions (manual override,
        clear/return-to-AUTO, car-guard priority) that must APPLY PROMPTLY: the slot is reserved via
        `reserve_writer` (which ALWAYS succeeds unless draining) — deliberately NOT `_admit_cycle` —
        so an override is never refused/dropped or deferred to the next periodic tick just because a
        control cycle is already outstanding. It reserves its OWN slot and then queues behind the
        current writer via `control_lock` inside run_cycle, applying once that writer finishes.
        Single-admission (refuse-second-concurrent) is for the PERIODIC TICK ONLY (`_admit_cycle`);
        an override MUST NOT coalesce, or it would silently delay clear/return-to-AUTO and car-guard
        re-evaluation by a full control cadence.

        Returns a token to pass to `run_cycle(cycle_token=…)`, or None only when there is no
        controller or we are DRAINING for a restart (a restart is imminent and
        the new process re-reads the override on boot). The reserved slot is released on the
        worker's REAL completion inside run_cycle — or, if the task is cancelled before run_cycle
        starts, by the submitting endpoint's done-callback (`spawn_override_cycle`) — never here."""
        if self._controller is None:
            return None
        return self.reserve_writer(CommandClass.OVERRIDE)

    def spawn_override_cycle(
        self, spawn: Callable[[Any], asyncio.Task]
    ) -> asyncio.Task | None:
        """Reserve an override slot AT SUBMISSION (reserve-but-never-refuse; see
        `reserve_override_cycle`) and spawn `run_cycle` via `spawn` (the app's `_spawn_tracked`,
        which keeps a strong ref + crash logging), wiring a LEAK-SAFE release so the pre-reserved
        slot can never be orphaned. Returns the spawned task, or None when there is nothing to run.

        Why the extra release wiring: the slot is reserved OUTSIDE the run_cycle coroutine (so the
        restart gate sees it the instant it is submitted). If that task is cancelled before
        its first turn (pre-start cancellation) — or task creation raises — run_cycle never reaches
        its slot-releasing `try/finally`, so the token would leak FOREVER and wedge
        `idle_for_restart` at `outstanding_write` (a restart could never succeed again). Two guards
        close that:
          (a) a synchronous spawn failure releases the token immediately;
          (b) a task done-callback releases the token IFF run_cycle never started to own it
              (`run_cycle_started` stays False on a pre-start cancel). Once run_cycle has started it
              owns the release — on the worker's REAL completion, even after a `wait_for` timeout —
              so the callback must NOT release then (that would free a still-live writer's slot).
        `release_writer` is idempotent (discards by token identity): the callback can never
        double-free, nor free a DIFFERENT override's slot."""
        token = self.reserve_override_cycle()
        if token is None:
            return None
        run_cycle_started = False

        async def _run() -> None:
            nonlocal run_cycle_started
            # Set before run_cycle's first await, so if this coroutine runs at all its try/finally
            # is entered and owns the token's release. A pre-start cancel never reaches this line.
            run_cycle_started = True
            await self.run_cycle(cycle_token=token)

        def _release_if_orphaned(_task: asyncio.Task) -> None:
            if not run_cycle_started:
                self.release_writer(token)

        coro = _run()
        try:
            task = spawn(coro)
        except Exception:
            coro.close()  # suppress "coroutine was never awaited"; the coroutine never ran
            self.release_writer(token)  # synchronous spawn failure → free the pre-reserved slot
            raise
        task.add_done_callback(_release_if_orphaned)
        return task

    def _tick_worker(self, now: datetime, token: CommandTicket) -> list[dict]:
        """Runs the blocking control tick and releases the cycle slot on REAL completion — this
        `finally` fires when the thread actually finishes, NOT when a wait_for timeout cancels the
        awaiting coroutine (which would free a still-live writer)."""
        entered = False
        try:
            self._writer_local.ticket = token
            self._writer_local.entered = False
            return self.control_tick(now)
        except _CommandSuperseded:
            _log.info("control.cycle: superseded before physical command boundary")
            return []
        finally:
            entered = bool(getattr(self._writer_local, "entered", False))
            if entered:
                self._ctx.command_fence.leave(token)
            self._writer_local.ticket = None
            self._writer_local.entered = False
            self._release_cycle(token)

    def _overrun_auto_worker(self, token: CommandTicket) -> bool:
        """Force the battery to AUTO off the event loop; returns whether the write was CONFIRMED (so
        the caller reports success honestly — a rejected/unconfirmed AUTO must NOT be logged as
        'forced to AUTO'). Releases the slot on real completion AND marks the controller's
        restart-gate state UNCONFIRMED (this bypasses decide(), and an overrun can race a
        still-running tick, so the gate must be re-confirmed by a normal cycle before a restart is
        allowed — see `note_overrun_recovery`). The state note is in a `finally` so it holds even if
        the AUTO write itself raises `BatteryWriteUnconfirmed`."""
        entered = False
        # Only a service with a controller runs cycles, so only such a one can overrun.
        controller = cast(ModeController, self._controller)
        execution = cast(CommandExecutionBoundary, self._execution)
        try:
            entered = self._ctx.command_fence.enter(token)
            if not entered:
                return False
            try:
                confirmed = execution.apply(PhysicalMode.AUTO)
            except Exception:
                controller.note_overrun_recovery()
                raise
            if confirmed:
                controller.note_confirmed_auto()
            else:
                controller.note_overrun_recovery()
            return confirmed
        finally:
            if entered:
                self._ctx.command_fence.leave(token)
            self.release_writer(token)

    def mark_draining(self) -> None:
        # Fence-owned draining orders atomically against every reservation: once set, no new
        # routine/override/recovery writer can be admitted concurrently.
        self._ctx.command_fence.mark_draining()
        self._ctx.draining = True

    def clear_draining(self) -> None:
        self._ctx.draining = False
        self._ctx.command_fence.clear_draining()

    def idle_for_restart(self) -> tuple[bool, str]:
        """SYNCHRONOUS, no-`await` snapshot for the refuse-when-busy restart gate. Idle-and-safe iff
        we are NOT already draining, the outstanding-write registry is EMPTY, the last command is
        NOT unconfirmed, AND `last_confirmed_action ∈ {AUTO, None}`. Returns (idle, reason). The
        caller sets `_restart_requested`/`draining` immediately after with NO yield in between, so
        nothing changes between the read and the decision. Dry-run / no controller is always safe
        (driver never armed).

        Consulting `draining` here is defense-in-depth: the invariant `draining implies a restart is
        already requested` is only implicit (the endpoint sets both together), so refusing directly
        on `draining` means a stuck/leftover drain can NEVER read as idle and let a restart proceed.

        The registry ALONE is the outstanding-work guarantee. Every battery-affecting path — the
        periodic tick, override cycles (`reserve_override_cycle`, reserved SYNCHRONOUSLY at
        submission BEFORE the asyncio.Task is spawned), and the overrun-AUTO recovery — reserves its
        slot at submission and releases it only on real completion. There is deliberately NO
        separate override-task fallback check: per spec §B.0.2 the unified registry subsumes
        per-task tracking, so an admitted-but-not-yet-running override is already visible here as a
        non-empty registry (`outstanding_write`) — nobody can remove an auxiliary check and
        reintroduce a race, because there is no auxiliary check to remove."""
        if self._ctx.draining:
            return False, "draining"
        if not self._ctx.command_fence.empty():
            return False, "outstanding_write"
        controller = self._controller
        if self._dry_run or controller is None:
            return True, "idle"  # driver never armed
        if getattr(controller, "last_command_unconfirmed", False):
            return False, "last_command_unconfirmed"
        last = controller.last_confirmed_action
        if last is not None and last is not PhysicalMode.AUTO:
            return False, "last_action_not_auto"
        return True, "idle"

    def restore_for_shutdown(
        self, target: PhysicalMode, timeout_seconds: float = 120.0,
    ) -> bool:
        """Serialize graceful-shutdown restoration behind every older physical write.

        A worker thread already inside the driver cannot be cancelled. Reserving SHUTDOWN
        supersedes routines that have not entered and waits behind one that has; AUTO therefore
        lands after any unkillable stale call and remains the final command.
        """
        if self._dry_run or self._controller is None:
            return False
        ticket = self._ctx.command_fence.reserve(CommandClass.SHUTDOWN)
        if ticket is None:  # SHUTDOWN admission is permitted even while draining
            return False
        entered = False
        try:
            entered = self._ctx.command_fence.enter(ticket, timeout_seconds=timeout_seconds)
            if not entered:
                return False
            return cast(CommandExecutionBoundary, self._execution).apply(target)
        finally:
            if entered:
                self._ctx.command_fence.leave(ticket)
            self._ctx.command_fence.release(ticket)

    async def run_cycle(self, cycle_token: CommandTicket | None = None) -> None:
        """One operational control cycle: run the (blocking) tick off the event loop, then AUDIT the
        CONFIRMED mode change it reports. Serialised by `ctx.control_lock` so the periodic loop and
        an immediate override-triggered run can't overlap (two concurrent writes to the battery).

        Wrapped with a hard `asyncio.wait_for(..., timeout=PERF_BUDGETS["control.cycle"])` deadline
        (B-80): a hung tick (deadlock, infinite loop, blocked device read) cannot stall the loop
        indefinitely. On overrun we audit-log the event and force the battery to AUTO via the
        single-writer seam — but ONLY when the lifecycle allows commanding AND we are not in
        dry-run. See design spec §4.3.

        `cycle_token`: an OVERRIDE-triggered run reserves its cycle slot SYNCHRONOUSLY at submission
        (BEFORE its asyncio.Task exists — `reserve_override_cycle`) and passes the token here, so
        the refuse-when-busy restart gate already sees the override via the outstanding-write
        registry while the task is merely queued. This method uses that slot instead of admitting a
        fresh one. The periodic loop passes None and admits its own slot. Either way the slot is
        handed to the tick worker and released on the worker's REAL completion; if the worker is
        never spawned (dry-run / draining / an early error before the write) the `finally` releases
        the pre-reserved slot so the registry can't leak."""
        spawned = False  # True once the tick worker OWNS the token (releases it on real completion)
        try:
            await self._expire_resident_must_charge()
            if self._controller is None:
                return
            # Belt-and-suspenders: a restart just passed idle-and-safe and is about to exit — do not
            # start a new write in the sub-second window before the process goes down. (A
            # pre-reserved override holds a registry slot, so a restart can't have set draining
            # underneath it; this guard still matters for the periodic path.)
            if self._ctx.draining:
                _log.info("control.cycle: draining for restart; not starting a new tick")
                return
            async with self._ctx.control_lock:
                now = self._clock.now_utc()
                await self.refresh_car_obs(now)  # warm house-load prediction before the (sync) tick
                await self.refresh_ev_daily(now)  # warm EV-day history for winter advisory (#181)
                if cycle_token is None:
                    # Single-admission: reserve the cycle slot SYNCHRONOUSLY before spawning the
                    # worker. If a prior tick worker is still outstanding (e.g. it timed out and
                    # runs on), refuse rather than start a second concurrent writer to the battery.
                    cycle_token = self._admit_cycle()
                    if cycle_token is None:
                        _log.warning("control.cycle: prior write worker still outstanding; "
                                     "coalescing")
                        return
                timed_out = False
                recovery_token: CommandTicket | None = None
                recovery_suppressed = False
                records: list[dict] = []
                try:
                    async with atimed("control.cycle"):
                        try:
                            # The worker releases the slot from its own `finally` on REAL
                            # completion; a wait_for timeout cancels only the shield, never the
                            # (tracked) worker task, so the thread still runs and releases even
                            # under executor saturation.
                            worker = self._spawn_writer(
                                asyncio.to_thread(self._tick_worker, now, cycle_token))
                            spawned = True  # worker now OWNS the token (releases on completion)
                            records = await asyncio.wait_for(
                                asyncio.shield(worker),
                                timeout=PERF_BUDGETS["control.cycle"] / 1000.0,  # ms -> s
                            )
                        except TimeoutError:
                            timed_out = True
                            # Reserve + supersede synchronously before any audit await. This closes
                            # the registry-empty window and guarantees recovery executes after an
                            # already-entered stale call, or instead of a stale pre-entry call.
                            recovery_token = self._ctx.command_fence.begin_recovery(cycle_token)
                            recovery_suppressed = recovery_token is None
                            _log.warning("control.overrun: cycle exceeded %.1fs budget (timeout)",
                                         PERF_BUDGETS["control.cycle"] / 1000.0)
                        except Exception as exc:
                            from ems.storage.sqlite_guard import is_sqlite_lock_error
                            if is_sqlite_lock_error(exc):
                                # A storage lock is not a battery fault and must not be labelled
                                # fail-safe (F-45). The next cycle retries the write.
                                _log.warning(
                                    "control tick hit a sqlite writer lock; "
                                    "battery command unchanged")
                            else:
                                _log.exception(
                                    "control tick failed; retry next cycle (fail-safe)")
                            return  # the worker's `finally` already released the slot
                except Exception:
                    # Defensive: atimed itself should never raise, but a registry push failure must
                    # not wedge the control loop.
                    pass
                recent = REGISTRY.recent("control.cycle")
                if recent and (recent[-1].over_budget or timed_out):
                    with timed("control.overrun_audit"):
                        await self._handle_overrun(
                            now, timed_out, recent[-1], recovery_token=recovery_token,
                            recovery_suppressed=recovery_suppressed)
                else:
                    # A clean cycle clears the B-09 overrun latch so the alert does not stick.
                    self._control_overrun_active = False
                async with atimed("control.audit"):
                    for rec in records:
                        if self._audit_store is not None:
                            try:
                                await self._audit_store.append(now.isoformat(), "battery_decision",
                                                               rec["summary"], rec["detail"])
                            except Exception:
                                _log.warning("battery-decision audit write failed", exc_info=True)
        finally:
            # A cycle slot we hold (whether pre-reserved by an override at submission, or admitted
            # here for the periodic tick) that NEVER reached a worker — dry-run / no-controller /
            # draining / an early error before the spawn — must be released here so the registry
            # slot can't leak. Once the worker is spawned it OWNS the token and releases it on REAL
            # completion (never here); the `spawned` guard prevents a double-release.
            if cycle_token is not None and not spawned:
                self._release_cycle(cycle_token)
            try:
                await self._report_critical_storage_failures(self._clock.now_utc())
            except Exception:
                _log.warning("control_state lock report failed", exc_info=True)

    async def _report_critical_storage_failures(self, now: datetime) -> None:
        """Alert + audit after control_state exhausts its retries. No battery write (F-45)."""
        from ems.storage.sqlite_guard import drain_critical_failures

        failures = drain_critical_failures()
        if not failures:
            return
        for failure in failures:
            if self._audit_store is not None:
                try:
                    await self._audit_store.append(
                        now.isoformat(),
                        "control_state_write_failed",
                        "control_state write failed after retries; no extra battery command",
                        {
                            "audit_id": "F-45",
                            "store": failure.store,
                            "writer": failure.writer,
                            "attempts": failure.attempts,
                            "duration_ms": round(failure.duration_ms, 1),
                        },
                    )
                except Exception:
                    _log.warning("control_state lock audit failed", exc_info=True)
            notifier = self._storage_notifier
            if notifier is not None:
                try:
                    await notifier.send(
                        "control_state_locked",
                        "Stuurstatus batterij niet opgeslagen",
                        "De database was bezet toen EMS de stuurstatus wilde opslaan. EMS heeft "
                        "daarom geen extra batterijcommando gestuurd en probeert het de volgende "
                        "cyclus opnieuw. Je hoeft niets te doen.",
                        dedupe_key="control_state_locked",
                    )
                except Exception:
                    _log.warning("control_state lock alert failed", exc_info=True)

    async def _handle_overrun(
        self, now: datetime, timed_out: bool, sample, *,
        recovery_token: CommandTicket | None = None,
        recovery_suppressed: bool = False,
    ) -> None:
        """Force the battery to AUTO if not dry-run AND the lifecycle allows commanding; otherwise
        log only. ALWAYS audit-logs the event (a budget breach with no device write is still a
        budget breach). The three guard layers in order:

        1. dry-run — never write the device, but still audit (operators need to see overruns even
           when the writer is disarmed);
        2. lifecycle grace — if we're not yet CONTROLLING (sensors not validated, battery
           unreachable, plan not loaded) we MUST NOT issue a forced write either — `can_command` is
           the single gate every other write goes through, and bypassing it here would be a
           foot-gun;
        3. the AUTO write itself is wrapped in try/except so an unreachable driver during the
           recovery is logged-and-swallowed (non-fatal: the next cycle re-attempts via the normal
           path, and the audit row already records the original overrun)."""
        # Latch for /api/alerts (B-09) even when dry-run / lifecycle blocks the AUTO write —
        # operators still need the calm banner when a cycle blew its budget.
        self._control_overrun_active = True
        if self._audit_store is not None:
            try:
                intended_mode = self._ctx.intended_mode_box["value"]
                await self._audit_store.append(
                    now.isoformat(), "control.overrun",
                    f"control cycle exceeded budget: {sample.duration_ms:.0f} ms",
                    {
                        "duration_ms": sample.duration_ms,
                        "reason": "timeout" if timed_out else "duration",
                        "phase": _dominant_phase(),
                        "intended_mode": (str(intended_mode)
                                          if intended_mode is not None else None),
                    },
                )
            except asyncio.CancelledError:
                if recovery_token is not None:
                    self.release_writer(recovery_token)
                raise
            except Exception:
                _log.warning("failed to write control-overrun audit", exc_info=True)
        if self._dry_run:
            if recovery_token is not None:
                self.release_writer(recovery_token)
            return
        lc = self._controller.lifecycle if self._controller is not None else None
        if lc is None or not lc.can_command(now):
            if recovery_token is not None:
                self.release_writer(recovery_token)
            return
        # The overrun-AUTO recovery is a battery write too: reserve a slot SYNCHRONOUSLY at
        # submission and move it onto a worker whose `finally` releases on real completion, so a
        # wait_for timeout here never frees a still-running AUTO write. Reserving before spawn means
        # a restart requested in this window sees the registry non-empty and refuses.
        token = recovery_token
        if token is None and not recovery_suppressed:
            token = self.reserve_writer(CommandClass.RECOVERY)
        if token is None:
            # A restart passed the gate while this over-budget cycle was awaiting its audit write:
            # do NOT start a forced-AUTO writer during the shutdown window (the lifespan
            # `_shutdown_restore` will set AUTO on the way out anyway).
            _log.info("control.overrun: draining for restart; skipping forced-AUTO recovery")
            return
        spawned = False  # True once the AUTO worker OWNS the token (releases it on real completion)
        try:
            try:
                # Shielded + tracked, same as the tick worker: a timeout must not cancel a queued
                # AUTO write before it runs (its `finally` releases the slot + reconciles safety).
                worker = self._spawn_writer(asyncio.to_thread(self._overrun_auto_worker, token))
                spawned = True  # worker now OWNS the token (releases it on REAL completion)
                confirmed = await asyncio.wait_for(
                    asyncio.shield(worker),
                    timeout=PERF_BUDGETS["control.cycle"] / 1000.0,
                )
                if confirmed:
                    _log.warning("control.overrun: forced battery to AUTO")
                else:
                    _log.warning("control.overrun: AUTO recovery REJECTED/unconfirmed — "
                                 "battery may still be in a forced mode")
            except TimeoutError:
                _log.warning(
                    "control.overrun: AUTO recovery write timed out — "
                    "battery may still be in non-AUTO mode"
                )
            except Exception:
                _log.exception("control.overrun: AUTO write failed (non-fatal)")
        finally:
            # Leak-safety, mirroring run_cycle's `not spawned` guard: if the worker was NEVER
            # spawned — a synchronous `_spawn_writer`/`ensure_future` failure before the to_thread
            # task exists — its slot-releasing `finally` never runs, so release the pre-reserved
            # token here or it leaks FOREVER and `_admit_cycle` then refuses EVERY future tick.
            # Once spawned, the worker owns the release (on REAL completion, even after a wait_for
            # timeout); the `spawned` guard prevents a double-release of a still-live writer's slot.
            if not spawned:
                self.release_writer(token)


def _reason_counts_as_fail_safe(reason: str) -> bool:
    """True when a decision reason is a real fail-safe, not a storage-lock hiccup (F-45)."""
    low = reason.lower()
    if "fail-safe" in low or "holding self-consumption" in low:
        return True
    if (
        "database is locked" in low
        or "database is busy" in low
        or "sqlite write lock" in low
        or "sqlite lock event" in low
        or "non-critical sqlite write" in low
    ):
        return False
    return False


def _dominant_phase() -> str | None:
    """Name of the slowest `control.<phase>` sample so far in this cycle, or None when no phase
    samples have been pushed yet (e.g. a tick timed out before reaching any phase). Read by
    `_handle_overrun` to attribute the overrun to its likely cause on the audit row."""
    samples: list[tuple[str, float]] = []
    for name in ("control.sense", "control.decide", "control.write", "control.audit"):
        recent = REGISTRY.recent(name, n=1)
        if recent:
            samples.append((name, recent[-1].duration_ms))
    if not samples:
        return None
    samples.sort(key=lambda x: x[1], reverse=True)
    return samples[0][0]


def _car_away(settings, now: datetime, tz) -> bool:
    """Vacation mode with car advice paused: no EV-day energy to plan for (the car is away)."""
    from ems import vacation

    return vacation.car_advice_paused(settings, now, tz)
