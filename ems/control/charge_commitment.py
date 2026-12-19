"""Restart-/deploy-safe GRID_CHARGE commitment (#177).

When EMS applies a deliberate `GRID_CHARGE_TO_TARGET`, the active contract (target SoC +
deadline + reason) is persisted with control state so a graceful `shutdown_restore` → AUTO
(#127) cannot *silently* erase the cheap-window commitment. On the next boot the runtime
either **resumes** the charge (still valid, armed, not dry-run, data not unsafe) or
**aborts with an explicit audited reason** (expired / target reached / dry_run / unarmed /
unsafe). Fail-safe never worsens "no EMS": uncertain or unarmed ⇒ no write + clear reason.

Pure data + evaluation — persistence lives in `ModeController` / `ControlStateStore`;
writes still go only through `decide()` / the battery writer.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from ems.domain import BatteryIntent
from ems.planner.reason import is_resident_must_charge_reason

# Outcomes for evaluate():
#   none   — no stored commitment
#   resume — still valid; re-apply CHARGE after restart
#   abort  — clear the commitment; reason is operator-visible
#   hold   — keep stored; not ready to resume yet (e.g. still in startup grace)
CommitmentAction = Literal["none", "resume", "abort", "hold"]

# Battery power at or above this (SPEC §4.1: negative = charging) is not a real charge.
# −100 W ignores meter noise; a ~2 kW charge stays "actually charging".
# A pack drawing more than this toward the grid is actually charging. The same
# threshold on the unsigned power register: at or below it, the pack has stopped.
_CHARGE_IDLE_W = 100.0

# Indevolt SoC is often whole percent (sometimes ~0.5 pp steps). A fractional plan
# target (e.g. 80.807%) with measured 80.0% is practically met — treat within this
# band as complete so stall-resume does not spam CHARGE and burn the commitment cap.
CHARGE_TARGET_TOLERANCE_PP = 1.0

# Explicit abort/complete codes — never silent wipe (issue #177).
ABORT_EXPIRED = "commitment_aborted: expired"
ABORT_TARGET_REACHED = "commitment_completed: target_soc_reached"
ABORT_DRY_RUN = "commitment_aborted: dry_run"
ABORT_UNARMED = "commitment_aborted: unarmed"
ABORT_UNSAFE = "commitment_aborted: unsafe"
ABORT_PRICE_FALLBACK = "commitment_aborted: price_fallback"
ABORT_SHUTDOWN_PRESERVED = "commitment_preserved: shutdown_restore"  # audit-only on stop


def charge_tolerance_pp(target_soc: float, reason: str | None) -> float:
    """An explicit whole-percent goal is writable exactly. Preserve the vendor band
    for calculated or fractional setpoints, including honest-partial reductions."""
    if is_resident_must_charge_reason(reason) and float(target_soc).is_integer():
        return 0.0
    return CHARGE_TARGET_TOLERANCE_PP


def charge_target_met(
    soc_pct: float,
    target_soc: float,
    *,
    tolerance_pp: float = CHARGE_TARGET_TOLERANCE_PP,
) -> bool:
    """True when measured SoC is at/above target, or within the vendor SoC band of it."""
    return float(soc_pct) + float(tolerance_pp) >= float(target_soc)


@dataclass(frozen=True)
class ChargeCommitment:
    """An applied GRID_CHARGE contract that must survive restart."""

    target_soc: float
    deadline: datetime  # tz-aware UTC (or any aware tz)
    reason: str
    applied_at: datetime
    power_w: float | None = None
    intent: str = BatteryIntent.GRID_CHARGE_TO_TARGET.value

    def to_dict(self) -> dict:
        return {
            "intent": self.intent,
            "target_soc": self.target_soc,
            "deadline": self.deadline.isoformat(),
            "reason": self.reason,
            "applied_at": self.applied_at.isoformat(),
            "power_w": self.power_w,
        }

    @staticmethod
    def from_dict(raw: object) -> ChargeCommitment | None:
        """Rebuild from persisted JSON; corrupt/legacy → None (caller treats as absent)."""
        if not isinstance(raw, dict) or not raw:
            return None
        try:
            intent = str(raw.get("intent") or BatteryIntent.GRID_CHARGE_TO_TARGET.value)
            if intent != BatteryIntent.GRID_CHARGE_TO_TARGET.value:
                return None
            target = float(raw["target_soc"])
            deadline = datetime.fromisoformat(str(raw["deadline"]))
            applied_at = datetime.fromisoformat(str(raw["applied_at"]))
            reason = str(raw.get("reason") or "grid charge commitment")
            power_raw = raw.get("power_w")
            power_w = float(power_raw) if power_raw is not None else None
        except (KeyError, TypeError, ValueError):
            return None
        if deadline.tzinfo is None or applied_at.tzinfo is None:
            return None
        if not (0.0 < target <= 100.0):
            return None
        return ChargeCommitment(
            target_soc=target,
            deadline=deadline,
            reason=reason,
            applied_at=applied_at,
            power_w=power_w,
            intent=intent,
        )


@dataclass(frozen=True)
class CommitmentVerdict:
    action: CommitmentAction
    reason: str
    commitment: ChargeCommitment | None = None


def evaluate_commitment(
    commitment: ChargeCommitment | None,
    *,
    now: datetime,
    soc_pct: float | None,
    dry_run: bool,
    armed: bool,
    data_quality: str,
    grace_elapsed: bool,
) -> CommitmentVerdict:
    """Decide resume / abort / hold for a persisted charge commitment.

    Fail-safe order: dry_run / unarmed / unsafe abort without writing; expired or target
    reached clear the contract; only a fully valid, post-grace, live+armed path resumes.
    """
    if commitment is None:
        return CommitmentVerdict("none", "no active charge commitment")

    if now >= commitment.deadline:
        return CommitmentVerdict(
            "abort",
            f"{ABORT_EXPIRED} — deadline {commitment.deadline.isoformat()} passed",
            commitment,
        )

    tolerance = charge_tolerance_pp(commitment.target_soc, commitment.reason)
    if soc_pct is not None and charge_target_met(
        soc_pct, commitment.target_soc, tolerance_pp=tolerance,
    ):
        return CommitmentVerdict(
            "abort",
            (f"{ABORT_TARGET_REACHED} — SoC {soc_pct:.0f}% within "
             f"{tolerance:.0f} pp of target {commitment.target_soc:.0f}%"),
            commitment,
        )

    if dry_run:
        return CommitmentVerdict(
            "abort",
            (f"{ABORT_DRY_RUN} — would have resumed GRID_CHARGE to "
             f"{commitment.target_soc:.0f}% by {commitment.deadline.isoformat()}"),
            commitment,
        )

    if not armed:
        return CommitmentVerdict(
            "abort",
            f"{ABORT_UNARMED} — driver not armed; cannot resume GRID_CHARGE",
            commitment,
        )

    if data_quality == "unsafe":
        return CommitmentVerdict(
            "abort",
            f"{ABORT_UNSAFE} — data quality unsafe; fail-safe AUTO (commitment cleared)",
            commitment,
        )

    # #118: fixed-tariff / price_fallback is reporting-only — never resume GRID_CHARGE on it.
    if data_quality == "price_fallback":
        return CommitmentVerdict(
            "abort",
            (f"{ABORT_PRICE_FALLBACK} — backup/display prices only; "
             "cannot resume GRID_CHARGE (commitment cleared)"),
            commitment,
        )

    if not grace_elapsed:
        return CommitmentVerdict(
            "hold",
            "charge commitment held during startup grace (observe only)",
            commitment,
        )

    return CommitmentVerdict(
        "resume",
        (f"resuming GRID_CHARGE commitment to {commitment.target_soc:.0f}% "
         f"by {commitment.deadline.isoformat()} — {commitment.reason}"),
        commitment,
    )


def grid_charge_stalled(
    *,
    soc_pct: float | None,
    target_soc: float | None,
    deadline: datetime | None,
    now: datetime,
    battery_power_w: float | None,
    power_magnitude_w: float | None = None,
    reason: str | None = None,
) -> bool:
    """True when an open GRID_CHARGE commitment is not actually charging.

    Unknown power, a met target, or a passed deadline is not a stall — those must
    not grow a resume write. Prefer the raw power-register magnitude when the
    reader has it: a static state signs that register to 0 W even while it still
    shows hundreds of watts, and that pair is a live charge labelled idle, not a
    stop. Magnitude at or below 100 W is a real stop. Without a magnitude, signed
    power above −100 W is the stop (a flowing charge is ≤ −100 W).
    """
    if soc_pct is None or target_soc is None or deadline is None:
        return False
    # Use the same threshold as completion and restart. A resident target of
    # 80% is still open at 79%, even when the vendor reports CHARGE at 0 W.
    tolerance = charge_tolerance_pp(target_soc, reason)
    if now >= deadline or charge_target_met(soc_pct, float(target_soc), tolerance_pp=tolerance):
        return False
    if power_magnitude_w is not None:
        try:
            return abs(float(power_magnitude_w)) <= _CHARGE_IDLE_W
        except (TypeError, ValueError):
            return False
    if battery_power_w is None:
        return False
    try:
        return float(battery_power_w) > -_CHARGE_IDLE_W
    except (TypeError, ValueError):
        return False


def measured_charge_overrides_label(
    *,
    desired_charge: bool,
    observed_label: str | None,
    battery_power_w: float | None,
) -> bool:
    """True when the measured battery power proves a CHARGE that the mode label denies (#480).

    In real-time charge the master tower's state register often reads "discharging" (or static)
    while the cluster demonstrably charges — Mini 03/04/06-12: −4.4 kW and SoC rising, labelled
    discharge. The idempotency gate then re-commanded CHARGE after every dwell, each write
    spending a commitment switch, until the daily commitment cap blocked the charge (4/4).

    Only DISCHARGE/IDLE labels are corrected, only while we WANT charge, and only on clear
    measured charging (≤ −100 W, the stall threshold). An AUTO label is never overridden — the
    battery may genuinely have dropped back to self-consumption (and charge from solar). This
    can only remove a redundant write, never add one.
    """
    if not desired_charge or observed_label not in ("discharge", "idle"):
        return False
    if battery_power_w is None:
        return False
    try:
        return float(battery_power_w) <= -_CHARGE_IDLE_W
    except (TypeError, ValueError):
        return False


def shutdown_preserve_reason(commitment: ChargeCommitment | None) -> str | None:
    """Human-readable audit line when #127 shutdown_restore runs while a commitment is active."""
    if commitment is None:
        return None
    return (
        f"{ABORT_SHUTDOWN_PRESERVED} — battery restored to AUTO; "
        f"GRID_CHARGE to {commitment.target_soc:.0f}% by "
        f"{commitment.deadline.isoformat()} kept for resume on next boot"
    )
