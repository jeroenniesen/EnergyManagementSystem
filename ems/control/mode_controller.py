"""The mode controller (SPEC §6.5/§13): turns a planner BatteryIntent into at most one battery
write, gated for safety — dry-run, ownership (only commands while CONTROLLING), idempotency,
minimum dwell, a daily switch cap (reset at local midnight), and a failure→AUTO recovery.

`preview()` is read-only (for GET /api/decision — NEVER writes). `decide()` is the write path and
the ONLY caller of BatteryDriver.apply; it belongs to the control loop, not an HTTP GET.
NOTE: switches_today/last_switch_at are in-memory; SPEC §13.3 wants them persisted across
restarts (runtime_state.py) — a documented follow-up.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, cast
from zoneinfo import ZoneInfo

from ems.control.charge_commitment import ChargeCommitment
from ems.domain import BatteryIntent, PhysicalMode
from ems.lifecycle import Lifecycle
from ems.sources.battery import BatteryDriver, BatteryWriteUnconfirmed, intent_to_mode
from ems.storage.control_state import CONTROL_STATE_CORRUPT

if TYPE_CHECKING:
    from ems.storage.control_state import _CorruptControlState

log = logging.getLogger(__name__)


def _mode_or_unknown(value: object) -> tuple[PhysicalMode | None, bool]:
    """`(mode, unknown)` from a stored value, tolerant of bad blobs:
    - empty/absent (`None`/"") → `(None, False)`: genuinely nothing stored — fine, a fresh field.
    - a KNOWN mode string → `(PhysicalMode, False)`.
    - a present-but-UNRECOGNIZED value (a stale/foreign mode name, or a non-string) →
      `(None, True)`: the snapshot is malformed/foreign, so the caller must treat the device state
      as unknown and fail safe rather than silently coercing it to `None` (which read as "safe")."""
    if not value:
        return None, False
    try:
        return PhysicalMode(cast(str, value)), False
    except (ValueError, TypeError):
        return None, True


@dataclass(frozen=True)
class ActionDecision:
    intent: BatteryIntent
    desired_mode: PhysicalMode
    applied: bool
    # dry_run | not_controlling | idempotent | dwell | cap_reached | would_apply |
    # applied | failed_recovered | failed_unrecovered | unconfirmed
    outcome: str
    reason: str
    # F3 incident de-dupe: whether this decision is worth writing to the incident/audit trail as a
    # NEW row. True for every ordinary outcome; set False on REPEAT `unconfirmed` cycles within one
    # stuck episode so a single "charge isn't sticking" incident is logged once (then again only
    # after ~60 min), not inflated to a row every dwell cycle. Control behaviour is unaffected —
    # this only governs audit noise; the caller logs a new row when `audit` is True.
    audit: bool = True


class ModeController:
    def __init__(
        self,
        driver: BatteryDriver,
        lifecycle: Lifecycle,
        *,
        dry_run: bool,
        allow_export_discharge: bool = False,
        max_switches_per_day: int = 10,
        max_commitment_switches_per_day: int = 6,
        commitment_reserve: int = 0,
        min_dwell_seconds: float = 600.0,
        tz: ZoneInfo | None = None,
        on_state_change: Callable[[dict], None] | None = None,
    ) -> None:
        self.driver = driver
        self.lifecycle = lifecycle
        self.dry_run = dry_run
        self.allow_export_discharge = allow_export_discharge
        # B-107 Test batterij: bounded window where EXPORT_FOR_PROFIT maps to DISCHARGE without
        # flipping the operator arming flag (`control.allow_export_discharge`). None = inactive.
        self._export_probe_until: datetime | None = None
        self.max_switches_per_day = max_switches_per_day
        # Separate hard cap for committed GRID_CHARGE writes (#309 / audit F-01): routine flaps can
        # no longer starve a planned cheap window once the routine budget is spent.
        self.max_commitment_switches_per_day = max_commitment_switches_per_day
        # Deprecated (no behaviour): kept so old settings blobs/UI keys load without error (#309).
        self.commitment_reserve = commitment_reserve
        self.min_dwell = timedelta(seconds=min_dwell_seconds)
        self.tz = tz or ZoneInfo("UTC")
        self.switches_today = 0
        # Today's committed GRID_CHARGE mode writes (separate budget from switches_today). Reset at
        # local midnight with switches_today (#309).
        self.commitment_switches_today = 0
        self.last_switch_at: datetime | None = None
        self._counter_date: date | None = None
        # Persisted across restarts (SPEC §13.3) so dwell + the daily cap survive a reboot, and so
        # we can hand the battery back to the mode it was in before EMS took control.
        self.last_requested_action: PhysicalMode | None = None
        self.last_confirmed_action: PhysicalMode | None = None
        self.original_vendor_mode: PhysicalMode | None = None
        # "Last battery command is unconfirmed / device state unknown" (I2 refuse-when-busy
        # restart). Set when a write returns `BatteryWriteUnconfirmed` (timed out — the device
        # likely received it but we never confirmed) or when a rejection's AUTO recovery itself
        # can't be confirmed; cleared ONLY on a confirmed SetData acceptance (incl. a confirmed
        # AUTO recovery). `last_confirmed_action` can read AUTO/None while this is True (that's the
        # exact gap the naive "action in {AUTO,None}" predicate missed), so the restart gate must
        # honour BOTH. Persisted via state_snapshot()/restore_state() so it survives a restart.
        self.last_command_unconfirmed: bool = False
        # Sticky write-path outcome from decide() for /api/alerts (B-09 / #73). preview() never
        # emits unconfirmed/failed_*; alerts read this (or last_command_unconfirmed) instead.
        # Cleared to None on a confirmed applied write so failure banners don't stick forever.
        self.last_write_outcome: str | None = None
        # F3 incident de-dupe: the currently-open "unconfirmed" episode, so a stuck intent audits
        # once per episode rather than every dwell cycle (one live episode inflated to 13 rows).
        # Keyed by (intent, desired-mode); `_at` is when the episode was first (or last re-)logged.
        self._unconfirmed_key: tuple[BatteryIntent, PhysicalMode] | None = None
        self._unconfirmed_logged_at: datetime | None = None
        # Active GRID_CHARGE contract (#177): survives shutdown_restore → AUTO so the next boot
        # can resume or abort with an explicit reason (never a silent cheap-window wipe).
        self.charge_commitment: ChargeCommitment | None = None
        # Called (with state_snapshot()) whenever persistable state changes; the caller persists it.
        self._on_state_change = on_state_change

    def state_snapshot(self) -> dict:
        """JSON-serialisable persistable control state (counters, dwell, last actions, vendor mode).
        Modes are stored as their PhysicalMode value; datetimes/dates as ISO strings."""
        return {
            "switches_today": self.switches_today,
            "commitment_switches_today": self.commitment_switches_today,
            "last_switch_at": self.last_switch_at.isoformat() if self.last_switch_at else None,
            "counter_date": self._counter_date.isoformat() if self._counter_date else None,
            "last_requested_action": self.last_requested_action.value
            if self.last_requested_action else None,
            "last_confirmed_action": self.last_confirmed_action.value
            if self.last_confirmed_action else None,
            "original_vendor_mode": self.original_vendor_mode.value
            if self.original_vendor_mode else None,
            "last_command_unconfirmed": self.last_command_unconfirmed,
            "charge_commitment": (
                self.charge_commitment.to_dict() if self.charge_commitment is not None else None
            ),
        }

    def set_charge_commitment(self, commitment: ChargeCommitment | None) -> None:
        """Persist (or clear) the active GRID_CHARGE commitment (#177)."""
        self.charge_commitment = commitment
        self._persist()

    def clear_charge_commitment(self) -> None:
        if self.charge_commitment is not None:
            self.charge_commitment = None
            self._persist()

    def restore_state(self, state: dict | None | _CorruptControlState) -> None:
        """Load a state_snapshot() (e.g. at startup) — tolerant of missing/garbage fields.

        FAIL-SAFE on the refuse-when-busy restart flag (3-reviewer consensus): the last battery
        command's device state must read as UNKNOWN — i.e. `last_command_unconfirmed=True`, which
        BLOCKS a restart — whenever we cannot prove it was confirmed. So ALL of these yield True: a
        present blob MISSING the `last_command_unconfirmed` key (e.g. a pre-I2 persisted state); a
        present key whose value is NOT a real JSON bool (`null`/`0`/a string — no longer silently
        `bool()`-coerced); a present but UNRECOGNIZED persisted mode string (stale/foreign name,
        previously coerced to a "safe"-looking None); a corrupt/unparseable blob (any field fails
        to parse); and the store's `CONTROL_STATE_CORRUPT` sentinel (a row EXISTS but `load()` could
        not read it — unparseable JSON, wrong-shape JSON, or a read failure). Only a fully
        well-formed snapshot is honoured: a real `True`/`False` alongside known modes restores its
        stored value exactly as before. An entirely absent state (`None`/empty `{}`) is genuinely
        "no persisted state at all" — a fresh boot with no prior write — and keeps the clean
        in-memory default (False).

        The sentinel is the LOAD-BOUNDARY half of the fail-safe: `load()` used to collapse both
        "no row" and "corrupt row" to `{}`, so a corrupt persisted blob reached here as `{}` and
        failed OPEN. `load()` now signals corruption distinctly and this maps it to fail-safe."""
        if state is CONTROL_STATE_CORRUPT:
            # A row EXISTS but the store could not read it (corrupt JSON / read failure). We cannot
            # prove the last command confirmed → fail SAFE: unknown device state blocks a restart
            # until a normal confirmed cycle (or note_confirmed_auto) re-establishes safe AUTO.
            self.last_command_unconfirmed = True
            return
        if not isinstance(state, dict) or not state:
            # None / empty {} / (defensively) a non-dict that slipped past load() → nothing to
            # restore; keep the clean in-memory default (a genuine fresh boot).
            return
        try:
            self.switches_today = int(state.get("switches_today") or 0)
            self.commitment_switches_today = int(state.get("commitment_switches_today") or 0)
            lsa = state.get("last_switch_at")
            self.last_switch_at = datetime.fromisoformat(lsa) if lsa else None
            cd = state.get("counter_date")
            self._counter_date = date.fromisoformat(cd) if cd else None
            # A present-but-UNRECOGNIZED persisted mode (stale/foreign name, or a non-string) means
            # the snapshot is malformed — the device state it describes can't be trusted, so fail
            # safe below rather than silently coercing the bad mode to None (which read as "safe").
            self.last_requested_action, req_unknown = _mode_or_unknown(
                state.get("last_requested_action"))
            self.last_confirmed_action, conf_unknown = _mode_or_unknown(
                state.get("last_confirmed_action"))
            self.original_vendor_mode, vendor_unknown = _mode_or_unknown(
                state.get("original_vendor_mode"))
            mode_unknown = req_unknown or conf_unknown or vendor_unknown
            # FAIL-SAFE on the refuse-when-busy flag: honour a stored value ONLY when it is a real
            # JSON bool AND no persisted mode string was unrecognized. A present-but-non-bool value
            # (`null`/`0`/...), a MISSING key (e.g. a pre-I2 blob), or any unrecognized mode all
            # leave the last command's device state UNPROVABLE ⇒ True (block the restart). A fully
            # well-formed snapshot (real True/False + known modes) restores exactly as before.
            raw_unconfirmed = state.get("last_command_unconfirmed")
            if isinstance(raw_unconfirmed, bool) and not mode_unknown:
                self.last_command_unconfirmed = raw_unconfirmed
            else:
                self.last_command_unconfirmed = True
            # #177: restore a well-formed charge commitment; garbage → absent (no silent resume).
            self.charge_commitment = ChargeCommitment.from_dict(state.get("charge_commitment"))
        except (ValueError, TypeError, AttributeError):
            # A corrupt/unparseable blob must not crash startup — but it must FAIL SAFE, not fail
            # open: an unknown device state blocks a refuse-when-busy restart until a normal
            # confirmed cycle (or the shutdown-restore's note_confirmed_auto) re-establishes AUTO.
            self.last_command_unconfirmed = True
            self.charge_commitment = None

    def _persist(self) -> None:
        if self._on_state_change is not None:
            try:
                self._on_state_change(self.state_snapshot())
            except Exception as e:
                # Persistence is best-effort; never fail a control decision over it — but don't
                # swallow it silently (a broken store must be visible in the logs).
                log.warning("persist failed: %s", e)

    def export_probe_active(self, now: datetime) -> bool:
        """True while a B-107 Test batterij probe window is open (does not imply armed)."""
        until = self._export_probe_until
        return until is not None and now < until

    def begin_export_probe(self, until: datetime) -> None:
        """Open a temporary EXPORT→DISCHARGE mapping window (B-107). Does not set arming."""
        self._export_probe_until = until

    def clear_export_probe(self) -> None:
        """End the B-107 probe window; arming flag is untouched."""
        self._export_probe_until = None

    def _desired(
        self, intent: BatteryIntent, *, car_session: bool = False, now: datetime | None = None,
    ) -> PhysicalMode:
        allow = self.allow_export_discharge
        if (
            not allow
            and intent is BatteryIntent.EXPORT_FOR_PROFIT
            and now is not None
            and self.export_probe_active(now)
        ):
            allow = True
        return intent_to_mode(intent, allow_export_discharge=allow, car_session=car_session)

    # F3: re-log a still-stuck episode at most this often, so a long outage still leaves periodic
    # evidence in the incident trail (not one row for hours, not a row every cycle).
    _UNCONFIRMED_RELOG = timedelta(minutes=60)

    def _note_unconfirmed_episode(
        self, intent: BatteryIntent, desired: PhysicalMode, now: datetime,
    ) -> bool:
        """Record that `(intent, desired)` just came back `unconfirmed` and return whether THIS one
        is audit-worthy (a NEW incident row). True for the first unconfirmed of an episode and again
        once >60 min have passed since it was last logged; False for repeats in between. An episode
        ends (and the next unconfirmed re-audits) when a write confirms or the intent/mode changes —
        see `_clear_unconfirmed_episode`, called from decide()'s applied/failed paths."""
        key = (intent, desired)
        if (self._unconfirmed_key != key or self._unconfirmed_logged_at is None
                or now - self._unconfirmed_logged_at >= self._UNCONFIRMED_RELOG):
            self._unconfirmed_key = key
            self._unconfirmed_logged_at = now
            return True
        return False  # same episode, within the re-log window → suppress the duplicate row

    def _clear_unconfirmed_episode(self) -> None:
        """End any open unconfirmed episode (a write confirmed, or was rejected and reverted to
        AUTO) so a subsequent unconfirmed is audited as a fresh incident."""
        self._unconfirmed_key = None
        self._unconfirmed_logged_at = None

    def _effective_switches(self, now: datetime) -> int:
        """Today's TOTAL switch count, treating a new local date as a fresh 0 (read-only)."""
        if self._counter_date is not None and self._counter_date != now.astimezone(self.tz).date():
            return 0
        return self.switches_today

    def _effective_commitment_switches(self, now: datetime) -> int:
        """Today's COMMITMENT switch count, treating a new local date as a fresh 0 (read-only)."""
        if self._counter_date is not None and self._counter_date != now.astimezone(self.tz).date():
            return 0
        return self.commitment_switches_today

    def _cap_block(
        self, intent: BatteryIntent, desired: PhysicalMode, now: datetime, *, commitment: bool,
    ) -> ActionDecision | None:
        """Daily-cap gate with independent routine vs commitment budgets (#309 / F-01).
        Returns a blocking `cap_reached` ActionDecision, or None to allow the write. Routine
        planner writes consume `switches_today` only; committed grid-charge writes consume
        `commitment_switches_today` only — so a spent routine cap cannot block a commitment."""
        if commitment:
            used = self._effective_commitment_switches(now)
            cap = self.max_commitment_switches_per_day
            if used >= cap:
                return ActionDecision(
                    intent, desired, False, "cap_reached",
                    f"commitment-limiet bereikt ({used}/{cap} commitment-schakelingen vandaag); "
                    "holding")
            return None
        routine_used = self._effective_switches(now)
        cap = self.max_switches_per_day
        if routine_used >= cap:
            return ActionDecision(
                intent, desired, False, "cap_reached",
                f"daily switch cap reached ({routine_used}/{cap} used); holding")
        return None

    def _gate(
        self, intent: BatteryIntent, now: datetime, desired: PhysicalMode,
        *, observed_mode: PhysicalMode | None = None, manual: bool = False,
        priority: bool = False, force: bool = False, commitment: bool = False,
        charge_stalled: bool = False,
    ) -> ActionDecision | None:
        """Return a blocking ActionDecision, or None if a write should proceed. No side effects.
        `observed_mode`, when supplied (by the read-only UI preview), is used for the idempotency
        check INSTEAD of reading the device — so a dashboard poll doesn't add a battery mode-read
        every cycle. The write path (decide) passes None and always reads fresh hardware.

        The dwell + daily-cap gates exist to limit the AUTOMATIC planner's churn (the "<10
        writes/day, mode-switching not continuous" rule). Three kinds of action BYPASS them:
        - `manual=True`  — an explicit operator override (a deliberate command, not churn);
        - `priority=True` — a SAFETY action, e.g. the car-guard hold: never drain the battery into
          the car just because today's switch budget is spent (a capped hold left it self-consuming
          into a 10 kW car — the live bug);
        - `desired is AUTO` — returning to safe vendor self-consumption is always allowed (the
          fail-safe can never be blocked, or an expiring override/hold could leave the battery
          stuck in real-time).
        dry_run / not_controlling / idempotency still apply to everyone; idempotency means even a
        bypassed write happens at most once per actual mode change (no device hammering). An
        already-confirmed CHARGE request is also treated as idempotent when the vendor reports a
        transient IDLE (#163) — see the active-charge hold below.

        `force=True` skips ONLY the idempotency check (dry_run / not_controlling still apply). It
        exists for the car-charging discharge session (feat/car-charge-modes): the setpoint
        (power_w) can change while the physical mode stays DISCHARGE, and a mode-only idempotency
        check would otherwise swallow that re-command. The caller (control tick) sets it only when
        it has decided a bounded re-command is warranted (car_mode.recommand + a 10-min car dwell),
        so it never re-introduces device hammering. `force=True` also skips the active-charge hold.

        `commitment=True` marks a deadline-bearing committed grid-charge: it uses the separate
        `max_commitment_switches_per_day` budget (not `switches_today`). See `_cap_block`. It
        changes ONLY the cap gate; dry_run / not_controlling / idempotency / dwell
        and every bypass (manual / priority / return-to-AUTO) are unaffected."""
        if self.dry_run:
            return ActionDecision(
                intent, desired, False, "dry_run", f"dry-run: would set {desired}"
            )
        if not self.lifecycle.can_command(now):
            return ActionDecision(
                intent, desired, False, "not_controlling",
                f"not commanding (state={self.lifecycle.state})",
            )
        current = observed_mode if observed_mode is not None else self.driver.current_mode()
        # A stalled open commitment (target not reached, device not actually charging) must
        # be able to send one resume even if the mode label is still CHARGE. Dwell and the
        # commitment cap below still apply — this is not a per-cycle power loop.
        resume_stalled = charge_stalled and desired is PhysicalMode.CHARGE
        if desired == current and not force and not resume_stalled:
            return ActionDecision(intent, desired, False, "idempotent", f"already in {desired}")
        # Active charge setpoint (#163): Indevolt often reports IDLE while a confirmed CHARGE
        # command is still in effect. Treating that as a full mode-revert caused the 09-26 write
        # storm (~26 applied charge commands in ~25 min, each from_mode=idle). While we still
        # desire CHARGE and have already requested+confirmed it, an observed IDLE is HOLD without
        # a re-write — outcome `idempotent` so the daily switch counter is not spent again.
        # Observed AUTO after a confirmed charge is NOT held here (may be genuine vendor drift and
        # still needs a dwell-gated retry). Unconfirmed charges are also excluded: dwell spaces
        # their retries. A measured stall (charge_stalled) is not this case: the pack has stopped,
        # so the resume is allowed through to dwell/cap.
        if (
            not force
            and not resume_stalled
            and desired is PhysicalMode.CHARGE
            and current is PhysicalMode.IDLE
            and self.last_requested_action is PhysicalMode.CHARGE
            and self.last_confirmed_action is PhysicalMode.CHARGE
        ):
            return ActionDecision(
                intent, desired, False, "idempotent",
                "holding active charge request (observed idle; not re-commanding)",
            )
        # A stalled charge resume is not the car-guard safety hold. Priority is set
        # whenever the car is drawing, and the car guard leaves GRID_CHARGE in place
        # (buy-through). Letting that skip dwell and the commitment cap re-commands
        # CHARGE every cycle while the pack is stopped. Manual and return-to-AUTO
        # still bypass.
        if manual or desired is PhysicalMode.AUTO or (priority and not resume_stalled):
            return None  # operator command / safety hold / return-to-safe: never gated
        if self.last_switch_at is not None and now - self.last_switch_at < self.min_dwell:
            return ActionDecision(intent, desired, False, "dwell", "min dwell not elapsed; holding")
        return self._cap_block(intent, desired, now, commitment=commitment)

    def preview(
        self, intent: BatteryIntent, now: datetime, *,
        target_soc: float | None = None, power_w: float | None = None,
        observed_mode: PhysicalMode | None = None, manual: bool = False,
        priority: bool = False, car_session: bool = False, commitment: bool = False,
        charge_stalled: bool = False,
    ) -> ActionDecision:
        """Read-only: what decide() WOULD do right now. Never writes or mutates state. Pass
        `observed_mode` (a recently-observed mode) to avoid a hardware mode-read per call;
        `manual` / `priority` so the preview matches decide()'s gate bypass (see _gate);
        `car_session` so the previewed mode matches the car-charging discharge mapping (DISCHARGE
        rather than AUTO), keeping the dashboard/audit honest about what would run; `commitment` so
        the previewed cap outcome matches decide()'s routine-vs-commitment budget. `now` is passed
        to `_desired` so an open Test-batterij probe maps EXPORT to DISCHARGE, same as decide()."""
        desired = self._desired(intent, car_session=car_session, now=now)
        blocked = self._gate(
            intent, now, desired, observed_mode=observed_mode, manual=manual,
            priority=priority, commitment=commitment, charge_stalled=charge_stalled,
        )
        if blocked is not None:
            return blocked
        suffix = (f" to {target_soc:.0f}%"
                  if target_soc is not None
                  and desired in (PhysicalMode.CHARGE, PhysicalMode.DISCHARGE) else "")
        return ActionDecision(intent, desired, False, "would_apply", f"would set {desired}{suffix}")

    def decide(
        self, intent: BatteryIntent, now: datetime, *,
        target_soc: float | None = None, power_w: float | None = None,
        observed_mode: PhysicalMode | None = None, manual: bool = False,
        priority: bool = False, car_session: bool = False, force: bool = False,
        count_toward_cap: bool = True, commitment: bool = False,
        charge_stalled: bool = False,
    ) -> ActionDecision:
        """Write path: applies at most one mode change. The ONLY caller of driver.apply. The plan's
        target SoC + power are passed through to the driver (which refuses a target-less charge).
        `observed_mode` (a recently-observed mode, e.g. from the shared coalesced cluster read) is
        used for the idempotency gate so the control loop needn't read the device every cycle; the
        post-write CONFIRM still re-reads fresh, so a stale observation can at worst cause one
        redundant (idempotent) write, never an unconfirmed change. `manual=True` (operator override)
        and `priority=True` (a safety action, e.g. the car-guard hold) bypass dwell + cap — see
        _gate. `car_session=True` maps DISCHARGE_FOR_LOAD to a real DISCHARGE at the bounded
        setpoint (feat/car-charge-modes); `force=True` lets a car-session setpoint re-command past
        the mode-only idempotency gate (also see _gate).

        `count_toward_cap=False` records a write WITHOUT advancing the daily switch counter or the
        dwell timer (F4). A car-session command is a priority write whose cadence is bounded by the
        car session's OWN gates (its 10-min dwell / reconciliation spacing / 6-command cap); making
        it also spend the planner's daily switch budget starved the ordinary planner of switches for
        the rest of the day. Ordinary planner writes leave it True and are unchanged.

        `commitment=True` marks a committed grid-charge: its write counts only against
        `commitment_switches_today` (see _cap_block); routine planner writes leave it False and
        count only against `switches_today`."""
        desired = self._desired(intent, car_session=car_session, now=now)
        blocked = self._gate(intent, now, desired, observed_mode=observed_mode, manual=manual,
                             priority=priority, force=force, commitment=commitment,
                             charge_stalled=charge_stalled)
        if blocked is not None:
            return blocked

        def _record_switch() -> None:
            # A write hit the device: start the dwell timer + spend a daily switch — UNLESS this is
            # a car-session command (count_toward_cap=False), whose cadence is bounded by the car
            # session's own gates and must not starve the planner's budget (F4). A committed
            # grid-charge also advances the commitment sub-count, so the routine budget it drew from
            # is tracked separately (07-12 starvation fix).
            #
            # Return-to-AUTO is always allowed (fail-safe) and must NOT burn the daily budget that
            # commitment_reserve holds for grid-charge (#163 / 09-27): overnight idle↔auto flaps
            # were each counting TWO switches (idle + auto), exhausting the cap before the cheap
            # window. Stamp last_switch_at so dwell still spaces flaps; only skip the counter.
            if count_toward_cap:
                if desired is not PhysicalMode.AUTO:
                    if commitment:
                        self.commitment_switches_today += 1
                    else:
                        self.switches_today += 1
                self.last_switch_at = now

        self._reset_counter_if_new_day(now)
        # Capture the mode the battery was in BEFORE EMS first took control (to hand it back later).
        if self.original_vendor_mode is None:
            try:
                self.original_vendor_mode = self.driver.current_mode()
            except Exception:
                pass
        self.last_requested_action = desired
        try:
            accepted = self.driver.apply(desired, target_soc=target_soc, power_w=power_w)
        except BatteryWriteUnconfirmed as exc:
            # The write TIMED OUT (device slow/unreachable) — NOT a rejection. Do NOT revert: the
            # AUTO revert would also time out, leaving a half-known cluster and an ALERT spiral (the
            # live failure mode). The device very likely received the command (it switches with
            # latency); hold the intent and let the NEXT cycle read the real mode and re-command.
            # Count it + start the dwell timer so automatic retries are spaced (a manual override
            # bypasses dwell and may retry sooner — what the operator wants).
            _record_switch()
            # I2: the write is UNCONFIRMED — the device likely received it (it switches with
            # latency) but we never confirmed, so the last command's true device state is unknown.
            # Block a refuse-when-busy restart even though last_confirmed_action is left stale.
            self.last_command_unconfirmed = True
            self.last_write_outcome = "unconfirmed"
            # F3: audit the FIRST unconfirmed of a stuck episode (and re-log after ~60 min);
            # suppress the duplicate rows in between. HOLD/retry behaviour above is untouched — only
            # the audit noise: one "charge isn't sticking because the device is slow" is one row.
            audit = self._note_unconfirmed_episode(intent, desired, now)
            self._persist()
            return ActionDecision(intent, desired, False, "unconfirmed",
                                  f"{desired} unconfirmed — device slow/unreachable ({exc}); "
                                  "holding (not reverting), will re-verify next cycle", audit=audit)
        if not accepted:
            # Genuine device REJECTION (result:false) -> revert to the safe vendor mode (SPEC §6.5).
            try:
                recovered = self.driver.apply(PhysicalMode.AUTO)
            except BatteryWriteUnconfirmed:
                recovered = False  # revert write also timed out
            outcome = "failed_recovered" if recovered else "failed_unrecovered"
            reason = (
                f"{desired} unconfirmed -> reverted to AUTO"
                if recovered
                else f"{desired} unconfirmed AND AUTO recovery unconfirmed — ALERT"
            )
            self.last_confirmed_action = PhysicalMode.AUTO if recovered else None
            # I2: a CONFIRMED AUTO recovery clears the unknown-state flag (the battery is provably
            # back in safe self-consumption); an unconfirmed AUTO recovery leaves it set (ALERT).
            self.last_command_unconfirmed = not recovered
            self.last_write_outcome = outcome
            # A failed/unconfirmed write still hit the device with SetData POSTs, so it MUST count
            # like a switch: start the dwell timer and the daily cap. Without this, a write that
            # never confirms (e.g. a flaky/half-offline tower) was retried every single control
            # cycle forever — write-amplification into already-struggling hardware. Now the dwell
            # gate spaces retries out and the daily cap stops them entirely after the budget.
            _record_switch()
            self._clear_unconfirmed_episode()  # F3: a rejection is a distinct terminal event
            self._persist()
            return ActionDecision(intent, PhysicalMode.AUTO, recovered, outcome, reason)
        _record_switch()
        self.last_confirmed_action = desired
        # I2: a confirmed SetData acceptance (incl. a confirmed AUTO) clears the unknown-state flag.
        self.last_command_unconfirmed = False
        self.last_write_outcome = None  # clear sticky failure banners for /api/alerts
        self._clear_unconfirmed_episode()  # F3: a confirmed write ends the episode → re-audit later
        self._persist()
        return ActionDecision(intent, desired, True, "applied", f"set {desired}")

    def note_confirmed_auto(self) -> None:
        """Record that the battery is CONFIRMED in safe AUTO out-of-band — e.g. the graceful
        shutdown-restore forced AUTO without going through decide(). Persist it so the NEXT process
        restores `last_confirmed_action=AUTO` instead of a stale non-AUTO value that would keep the
        refuse-when-busy restart gate at 409 forever (an AUTO-desired planner cycle is idempotent,
        never rewriting the field). Only call after a CONFIRMED AUTO write."""
        self.last_confirmed_action = PhysicalMode.AUTO
        self.last_command_unconfirmed = False
        self.last_write_outcome = None
        self._persist()

    def note_overrun_recovery(self) -> None:
        """The control-overrun forced-AUTO recovery ran — the control cycle exceeded its budget (a
        serious anomaly, possibly with a concurrent still-running tick that could apply a DIFFERENT
        mode after this AUTO write). This path writes AUTO straight through the driver, bypassing
        decide(), so it must reconcile the refuse-when-busy restart gate's state itself — but it
        must NEVER open the gate: it can't know the final physical command order vs a racing tick.
        So it unconditionally marks the last command UNCONFIRMED, blocking a restart until a NORMAL
        confirmed cycle re-establishes safe AUTO. Fail-safe (over-refuse), persisted, and never
        touches dwell/switch counters (this is an emergency recovery, not a planner switch)."""
        self.last_command_unconfirmed = True
        self._persist()

    def _reset_counter_if_new_day(self, now: datetime) -> None:
        today = now.astimezone(self.tz).date()
        if self._counter_date != today:
            self.switches_today = 0
            self.commitment_switches_today = 0  # the split budget rolls over with the total cap
            self._counter_date = today
