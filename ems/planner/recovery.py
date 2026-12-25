"""Charge-completion & missed-window recovery (SPEC §8.12, BACKLOG B-16).

Two pure pieces the control loop leans on when a committed grid-charge plan slips:

1. `check_charge_completion(plan, now, soc_pct)` — is the plan's charge on-pace, a little behind
   (tolerated), or genuinely MISSED? "Missed" is the costly one: the cheap window came and went
   (an outage, a run of held decisions, or prices that spiked so the arbitrage pool emptied) and
   the battery is still short of the target it committed to before the deadline — the "woke up
   short before the morning peak" failure.

2. `build_catch_up_plan(...)` — when a window was missed and the deadline is STILL ahead, reshape
   the plan to charge in the cheapest REMAINING slots before the deadline, sized to the energy
   still short. Not enough hours left to reach the full target ⇒ an honest PARTIAL target (never a
   fantasy), with a note the wiring can surface.

3. `honest_partial_from_projection(...)` — when remaining buy slots cannot climb to the committed
   target, lower the **buy setpoint** (`target_soc` / Indevolt P_SOC) to the max SoC during the
   GRID_CHARGE cluster — ``max(floor, measured, buy_peak)`` — not SoC-at-deadline after later
   drain. Keep charging while measured < buy peak; skip only when the buy window adds no kWh.
   Prevents B-22 AUTO death-spirals (#162) and the 2026-12-05 nepladen (deadline 24% vs pack 51%).

All are pure + deterministic (no I/O, no clock reads). Catch-up only ever ADDS charging toward an
already-committed target; honest-partial may lower the buy setpoint and skip noop charge slots
when measured SoC already meets the buy-window peak. The reshaped `Plan` goes back through the
SAME §8.11 validator (including the B-22 projection_short_of_target finding — severity **warn**,
not unsafe, when charge remains) and the SAME control-layer caps/dwell — it bypasses nothing. It
also never touches strategy selection, so the §8.4 seasonal hysteresis counter is untouched:
recovery reshapes the CURRENT strategy's charge slots, it never re-picks summer vs winter.

Sizing reuses `charge_need.stored_kwh_per_slot` — the per-slot charge quantum is defined once.

The grid-charge catch-up is scoped (in `recover_if_needed`) to the WINTER arbitrage strategy: only
there is `target_soc` a *committed* grid-charge target. A summer solar-first target is filled by the
day's PV, so grid-charging to "catch it up" would over-buy — recovery leaves summer plans untouched.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import cast
from zoneinfo import ZoneInfo

from ems.domain import BatteryIntent
from ems.planner import economics
from ems.planner.budgets import ac_grid_kwh_per_slot, clamp_grid_charge
from ems.planner.charge_need import stored_kwh_per_slot
from ems.planner.projection import ProjectedSlot
from ems.planner.schedule import SLOT, Plan, PlanSlot
from ems.sources.prices import PriceSlot

# Completion states. Only MISSED asks the wiring to act; BEHIND is a tolerated in-window lag.
ON_PACE = "on_pace"
BEHIND = "behind"
MISSED = "missed"
COMPLETE = "complete"
NOT_APPLICABLE = "not_applicable"

_CHARGE = BatteryIntent.GRID_CHARGE_TO_TARGET


@dataclass(frozen=True)
class CompletionStatus:
    """The verdict of `check_charge_completion`. `gap_pp` is target − current SoC (percentage
    points; 0 when at/above target). `reason` is plain, human-readable."""

    status: str
    gap_pp: float
    reason: str

    @property
    def needs_recovery(self) -> bool:
        """Only a MISSED window triggers a catch-up. on-pace / behind (within margin) / complete /
        not-applicable all pass untouched — recovery never fights a plan that is still on track."""
        return self.status == MISSED

    def to_dict(self) -> dict:
        return {"status": self.status, "gap_pp": round(self.gap_pp, 1), "reason": self.reason,
                "needs_recovery": self.needs_recovery}


def _charge_slots(plan: Plan) -> list[PlanSlot]:
    return [s for s in plan.slots if s.intent is _CHARGE]


def _window_label(plan: Plan, *, now: datetime | None = None) -> str:
    """Human window phrase for recovery notes.

    Timed labels are ``HH:MM–HH:MM charge window``. When ``now`` is set, prefer slots that have
    already ended (truly missed) so a still-future afternoon buy is never described as missed.
    Priced-out plans (no charge slots) use ``cheap charge window`` — note text says
    ``missed the {label}`` and must not prefix another ``the`` / ``charge window``.
    """
    charge = _charge_slots(plan)
    if not charge:
        return "cheap charge window"
    if now is not None:
        elapsed = [s for s in charge if s.slot_end <= now]
        if elapsed:
            charge = elapsed
        else:
            # Still-future buys only — never put their HH:MM into a "missed …" sentence.
            return "cheap charge window"
    return (f"{min(s.start for s in charge):%H:%M}–"
            f"{max(s.slot_end for s in charge):%H:%M} charge window")


def check_charge_completion(
    plan: Plan, now: datetime, soc_pct: float, *, margin_pp: float = 5.0
) -> CompletionStatus:
    """Classify the plan's committed charge as on-pace / behind / missed / complete (SPEC §8.12).

    Keys off the PLAN-LEVEL `target_soc` + `deadline` (a committed grid-charge target), not on
    charge slots existing — because the exact failure we care about is a plan that committed to a
    target but, priced out or knocked offline, has NO charge slots left before the deadline.

    MISSED (⇒ recovery) means: still short of target by more than `margin_pp`, and either the
    recovery horizon has arrived OR nothing is scheduled to charge before it OR we have clearly
    fallen off the pace ramp with little runway left. The horizon is
    ``effective_recovery_deadline`` (last discharge peak, else ``plan.deadline``) — same bound
    catch-up uses — so a still-future buy after an earlier morning deadline is NOT "missed".
    BEHIND is a short-but-tolerated in-window lag (there is still enough planned charging ahead)
    and passes."""
    target, deadline = plan.target_soc, plan.deadline
    if target is None or deadline is None:
        # No committed grid-charge target ⇒ nothing to recover (e.g. a no-trade or pure-solar plan
        # sets neither; only a plan that intends to charge toward a level by a time carries both).
        return CompletionStatus(NOT_APPLICABLE, 0.0, "no committed charge target to track")

    # Align with build_catch_up_plan / recover_if_needed: multi-peak winter plans keep afternoon
    # buys after the first (morning) deadline; those slots still count as scheduled charging.
    horizon = effective_recovery_deadline(plan) or deadline

    gap = target - soc_pct
    if gap <= 1e-9:
        return CompletionStatus(COMPLETE, 0.0,
                                f"reached the {target:.0f}% target — charge complete")
    if gap <= margin_pp:
        return CompletionStatus(ON_PACE, gap,
                                f"within {margin_pp:.0f} pp of the {target:.0f}% target")

    future_charge = [s for s in _charge_slots(plan) if s.slot_end > now and s.start < horizon]
    if now >= horizon:
        return CompletionStatus(
            MISSED, gap,
            f"deadline {horizon:%H:%M} passed still {gap:.0f} pp short of {target:.0f}%")
    if not future_charge:
        return CompletionStatus(
            MISSED, gap,
            f"{gap:.0f} pp short of {target:.0f}% with nothing scheduled to charge before "
            f"{horizon:%H:%M}")

    # Charge slots remain and the horizon is ahead — judge the pace. The tolerated gap ramps from
    # the full target (window start: any level is fine, charging hasn't happened) down to the margin
    # (horizon: must be there). Falling below that ramp with little runway left ⇒ MISSED.
    window_start = min(s.start for s in _charge_slots(plan))
    span = (horizon - window_start).total_seconds()
    frac = 0.0 if span <= 0 else max(0.0, min(1.0, (now - window_start).total_seconds() / span))
    tolerated = margin_pp + (1.0 - frac) * (target - margin_pp)
    if gap > tolerated:
        return CompletionStatus(
            MISSED, gap,
            f"{gap:.0f} pp short of {target:.0f}% and off pace for {horizon:%H:%M}")
    return CompletionStatus(BEHIND, gap,
                            f"{gap:.0f} pp short of {target:.0f}%, still on the ramp to "
                            f"{horizon:%H:%M}")


@dataclass(frozen=True)
class CatchUpResult:
    """The outcome of `build_catch_up_plan`. `plan` is the reshaped, still-to-be-validated Plan.
    `feasible` is True when the full committed target is reachable in the remaining slots; False
    ⇒ an honest partial (`target_soc` lowered to what's achievable, `kwh_short` names the gap).
    `reason` is the audit line; `note` is the plain, calm sentence for the notification."""

    plan: Plan
    feasible: bool
    target_soc: float
    kwh_short: float
    slots_used: int
    reason: str
    note: str


def build_catch_up_plan(
    plan: Plan,
    now: datetime,
    *,
    soc_pct: float,
    prices: list[PriceSlot],
    usable_kwh: float,
    reserve_soc_pct: float,
    max_charge_w: float,
    round_trip_efficiency: float,
    max_daily_grid_charge_kwh: float = 12.0,
    already_bought_today_kwh: float | None = 0.0,
    site_tz: ZoneInfo | None = None,
    degradation_eur_per_kwh: float = 0.0,
    risk_margin_eur_per_kwh: float = 0.0,
    max_buy_eur_per_kwh: float = 0.0,
) -> CatchUpResult:
    """Reshape `plan` to catch up a missed charge window (SPEC §8.12).

    Buys the CHEAPEST remaining price slots before the plan's `deadline`, sized to the DC energy
    still short of the committed `target_soc` (per-slot quantum from
    `charge_need.stored_kwh_per_slot` — the sizing math is not duplicated here). Slots the plan is
    discharging into (an evening/morning peak) are never overwritten with a charge. Not enough
    cheap slots before the deadline ⇒ a partial: use all of them and lower `target_soc` to the
    achievable level so the returned
    plan stays self-consistent and PASSES the §8.11 projection gate (an honest partial, not a
    target it cannot hit).

    `plan.target_soc` and `plan.deadline` MUST be set (guaranteed by `check_charge_completion`
    returning MISSED). Pure — the caller validates, audits and installs the result."""
    assert plan.target_soc is not None and plan.deadline is not None
    target, deadline = plan.target_soc, plan.deadline
    deadline = effective_recovery_deadline(plan) or deadline
    reserve = max(0.0, reserve_soc_pct)

    slot_kwh = stored_kwh_per_slot(max_charge_w, round_trip_efficiency)
    remaining_dc = max(0.0, (target - soc_pct) / 100.0 * usable_kwh)
    n_needed = math.ceil(remaining_dc / slot_kwh) if slot_kwh > 0 and remaining_dc > 1e-9 else 0

    # Candidate slots: still ahead (slot_end > now), before the deadline, and NOT a peak the plan is
    # discharging into. Cheapest first, ties by earliest start (deterministic).
    discharging = {s.start for s in plan.slots if s.intent is BatteryIntent.DISCHARGE_FOR_LOAD}
    # Same buy ceiling as winter: undercut the cheapest peak still being shaved, after
    # losses, wear and risk. Defaults of 0 reproduce the previous `peak * RTE` ceiling
    # for callers that do not pass the planner settings (api preview stays on that path).
    discharge_prices = [p.eur_per_kwh for p in prices if p.start in discharging]
    if discharge_prices:
        max_buy = economics.max_buy_for_peak(
            min(discharge_prices),
            rte=round_trip_efficiency,
            deg=degradation_eur_per_kwh,
            risk=risk_margin_eur_per_kwh,
        )
    else:
        max_buy = float("inf")
    max_buy = economics.apply_max_buy_cap(max_buy, max_buy_eur_per_kwh)
    executable_starts = {s.start for s in plan.slots}
    candidates = sorted(
        (p for p in prices
         if p.start + SLOT > now and p.start < deadline and p.start not in discharging
         and p.start in executable_starts
         and p.eur_per_kwh <= max_buy),
        key=lambda p: (p.eur_per_kwh, p.start),
    )

    # Prefer already-elapsed charge slots in the "missed …" phrase so a still-future buy is never
    # named as the missed window (completion uses the same effective horizon as catch-up).
    label = _window_label(plan, now=now)
    remaining_kwh = round(remaining_dc, 1)
    if len(candidates) >= n_needed:
        chosen = candidates[:n_needed]
        feasible, recovered_target, kwh_short = True, target, 0.0
        reason = (f"catch-up: missed {label} ({remaining_kwh:.1f} kWh short), using "
                  f"{n_needed} remaining cheap slot(s) to reach {target:.0f}% by {deadline:%H:%M}")
        note = (f"EMS missed the {label}, so it will top up in the cheapest "
                f"{n_needed} slot(s) before {deadline:%H:%M}. Your battery is safe; nothing to do.")
    else:
        chosen = candidates
        achievable_dc = len(chosen) * slot_kwh
        recovered_target = min(target, max(reserve, soc_pct + achievable_dc / usable_kwh * 100.0)) \
            if usable_kwh > 0 else reserve
        feasible = False
        kwh_short = round(max(0.0, remaining_dc - achievable_dc), 1)
        # slots_used == 0: no target percentage in the resident-facing lines (#316 / F-50).
        # The plan itself (slots, target_soc) is unchanged — only the note and reason.
        if not chosen:
            reason = (f"catch-up: missed {label} ({remaining_kwh:.1f} kWh short) but no remaining "
                      f"slot under the max buy price before {deadline:%H:%M}")
            note = ("EMS missed the charge window and there is no buy slot left under your "
                    "max price. Your battery is safe; nothing to do.")
        else:
            reason = (
                f"catch-up (partial): missed {label} ({remaining_kwh:.1f} kWh short) but only "
                f"{len(chosen)} cheap slot(s) before {deadline:%H:%M} — targeting "
                f"{recovered_target:.0f}% (not {target:.0f}%), {kwh_short:.1f} kWh short"
            )
            note = (
                f"EMS missed the {label} and can only partly catch up before "
                f"{deadline:%H:%M} (about {kwh_short:.1f} kWh short of the {target:.0f}% "
                f"target). Your battery is safe; it will charge as much as it economically can."
            )

    chosen_starts = {p.start for p in chosen}
    per_slot_kwh = round(slot_kwh, 3)
    out: list[PlanSlot] = []
    for s in plan.slots:
        if s.start in chosen_starts:
            out.append(PlanSlot(
                s.start, _CHARGE,
                f"catch-up charge: cheapest remaining slot before {deadline:%H:%M}",
                target_soc=recovered_target, target_kwh=per_slot_kwh, power_w=max_charge_w,
                floor_soc=reserve, deadline=deadline, end=s.end,
            ))
        elif s.intent is _CHARGE and _later_commitment(s, plan):
            # A split winter plan (V5) refills for a later peak in its own window with its own
            # setpoint; catching up the first window must not wipe that refill.
            out.append(s)
        elif s.intent is _CHARGE:
            # The plan's ORIGINAL charge slots are superseded by the catch-up set (they were the
            # missed/priced-out window, or a slot we didn't re-pick) — drop them to self-consumption
            # so the recovered plan charges in EXACTLY the chosen slots, nothing double-counted.
            out.append(PlanSlot(s.start, BatteryIntent.ALLOW_SELF_CONSUMPTION,
                                "self-consumption: superseded by catch-up window",
                                floor_soc=s.floor_soc, end=s.end))
        else:
            out.append(s)

    # Preserve identity/audit fields from the committed plan (B-47 snapshot); bump version so a
    # catch-up reshape is distinguishable from the original without dropping the input snapshot.
    recovered = replace(
        plan, created_at=now, slots=tuple(out),
        target_soc=recovered_target, deadline=deadline,
        version=int(plan.version) + 1,
    )
    recovered = clamp_grid_charge(
        recovered, already_bought_today_kwh, max_daily_grid_charge_kwh,
        ac_grid_kwh_per_slot(max_charge_w),
        tz=site_tz or ZoneInfo("Europe/Amsterdam"),
    )
    return CatchUpResult(
        plan=recovered, feasible=feasible, target_soc=recovered_target, kwh_short=kwh_short,
        slots_used=len(chosen), reason=reason, note=note,
    )


def _buy_window_peak_soc(
    projection: list[ProjectedSlot],
    charge_slots: list[PlanSlot],
) -> float | None:
    """Max end-of-slot SoC across the GRID_CHARGE buy cluster (Indevolt write setpoint basis).

    Deliberately ignores SoC after later ALLOW/DISCHARGE toward the deadline — that value is a
    deadline-commitment honesty signal, not a safe P_SOC while buy slots remain (#437 energy fix).
    """
    starts = {s.start for s in charge_slots}
    values = [p.soc_pct for p in projection if p.start in starts]
    return max(values) if values else None


def honest_partial_from_projection(
    plan: Plan,
    projection: list[ProjectedSlot] | None,
    *,
    min_reserve_soc: float,
    min_target_soc: float = 0.0,
    margin_pp: float = 5.0,
    soc_pct: float | None = None,
) -> Plan:
    """Lower unreachable winter grid-charge *buy setpoints* to the buy-window peak (#162 / #437).

    When remaining ``GRID_CHARGE_TO_TARGET`` slots cannot climb to the committed target (projection
    end-of-charge peak more than ``margin_pp`` short), keep those buy slots but rewrite plan- and
    slot-level ``target_soc`` to the **max SoC during the buy cluster** — floored at reserve/device
    and at measured pack SoC — so Indevolt ``P_SOC`` is a real charge ceiling (≥ measured), not the
    SoC-at-deadline after further drain (2026-12-05 nepladen: deadline ~24% while pack ~51%).

    Skip a buy slot only when that buy-window setpoint is already ≤ measured (no kWh left to add).
    Deadline shortfall after later discharge may still warn via the §8.11 validator; it must not
    collapse the live charge setpoint below measured while buy slots remain.

    Returns `plan` unchanged when there is nothing to resize (no projection, non-winter, no charge
    commitment, or buy-window peak already within the margin of target).

    Pure — the caller still runs the §8.11 validator. A residual short-of-target finding is
    severity **warn** (not unsafe). #245: ``min_target_soc`` folds into the commit floor.
    """
    if (projection is None or plan.nightly_full or plan.strategy != "winter"
            or plan.target_soc is None or plan.deadline is None):
        return plan
    charge = _charge_slots(plan)
    if not charge:
        return plan

    from ems.battery_limits import soc_control_floor
    from ems.planner.budgets import hold_or_allow_after_buy

    floor = soc_control_floor(min_reserve_soc, min_target_soc=min_target_soc)
    measured = float(soc_pct) if soc_pct is not None else None
    # Per-commitment buy cluster (same grouping as validator check #6).
    commitments = {(s.deadline or plan.deadline,
                    s.target_soc if s.target_soc is not None else plan.target_soc)
                   for s in charge}
    # deadline → (buy_setpoint, buy_peak, deadline_soc) for notes / skip decisions.
    lowered: dict[datetime, tuple[float, float, float | None]] = {}
    for deadline, target in commitments:
        cluster = [s for s in charge if (s.deadline or plan.deadline) == deadline]
        buy_peak = _buy_window_peak_soc(projection, cluster)
        if buy_peak is None:
            continue
        if buy_peak >= target - margin_pp:
            continue
        # Charge write target: buy-window peak, never below measured / device floor.
        floor_parts = [floor, min(target, buy_peak)]
        if measured is not None:
            floor_parts.append(measured)
        buy_setpoint = max(floor_parts)
        deadline_values = [p.soc_pct for p in projection
                           if p.start + timedelta(minutes=15) <= deadline]
        deadline_soc = deadline_values[-1] if deadline_values else None
        lowered[deadline] = (buy_setpoint, buy_peak, deadline_soc)

    if not lowered:
        return plan

    out: list[PlanSlot] = []
    for s in plan.slots:
        if s.intent is _CHARGE:
            dl = s.deadline or plan.deadline
            if dl in lowered:
                new_t, buy_peak, deadline_soc = lowered[dl]
                orig = s.target_soc if s.target_soc is not None else plan.target_soc
                # No headroom left in this buy window — skip noop CHARGE (P_SOC ≤ measured).
                if measured is not None and measured + 1e-9 >= new_t:
                    next_intent = hold_or_allow_after_buy(plan, after=s.start)
                    dl_note = (f", deadline projects {deadline_soc:.0f}%"
                               if deadline_soc is not None else "")
                    skip_note = (
                        f"{s.reason} — honest partial: skip charge "
                        f"(SoC {measured:.0f}% ≥ buy peak {buy_peak:.0f}%{dl_note}; "
                        f"was aiming for {orig:.0f}%)"
                    )
                    out.append(PlanSlot(
                        s.start, next_intent, skip_note,
                        target_soc=None, target_kwh=None, power_w=None,
                        floor_soc=s.floor_soc, deadline=s.deadline, end=s.end,
                    ))
                    continue
                dl_note = (f", deadline projects {deadline_soc:.0f}%"
                           if deadline_soc is not None else "")
                note = (f"{s.reason} — honest partial: buy target {new_t:.0f}% "
                        f"(buy peak {buy_peak:.0f}%{dl_note}; was {orig:.0f}%)")
                out.append(PlanSlot(
                    s.start, s.intent, note,
                    target_soc=new_t, target_kwh=s.target_kwh, power_w=s.power_w,
                    floor_soc=s.floor_soc, deadline=s.deadline, end=s.end,
                ))
                continue
        out.append(s)

    plan_target = plan.target_soc
    if plan.deadline in lowered:
        plan_target = lowered[plan.deadline][0]
    else:
        # Multi-peak without a plan-level deadline match: most conservative buy setpoint.
        plan_target = min(t for t, _, _ in lowered.values())

    return replace(
        plan, slots=tuple(out), target_soc=plan_target,
        version=int(plan.version) + 1,
    )


def _later_commitment(slot: PlanSlot, plan: Plan) -> bool:
    """A grid-charge slot that feeds a peak after the plan's own deadline (split window)."""
    return (
        slot.deadline is not None and plan.deadline is not None
        and slot.deadline > plan.deadline
    )


def effective_recovery_deadline(plan: Plan) -> datetime | None:
    """Last moment recovery may still top up before the peaks this plan discharges into.

    Only ``DISCHARGE_FOR_LOAD`` starts on the **same local calendar day** as ``plan.deadline``
    extend the horizon. Same-day afternoon buys after a morning deadline still count; next-night
    overnight buys / next-day peaks are a later commitment and must not suppress catch-up for
    today's target (winter plans often already schedule tomorrow's cheap window in the same Plan).
    """
    deadline = plan.deadline
    if deadline is None:
        return None

    def _local_date(dt: datetime):
        if deadline.tzinfo is not None and dt.tzinfo is not None:
            return dt.astimezone(deadline.tzinfo).date()
        return dt.date()

    deadline_day = _local_date(deadline)
    # Split winter plan (V5): a later same-day window carries the later peaks' commitment, so
    # catch-up for the first window must finish before the first peak, not top up afterwards
    # for energy the morning can no longer use.
    if any(
        s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET and _later_commitment(s, plan)
        and _local_date(cast(datetime, s.deadline)) == deadline_day
        for s in plan.slots
    ):
        return deadline
    peak_starts = [
        s.start for s in plan.slots
        if s.intent is BatteryIntent.DISCHARGE_FOR_LOAD and _local_date(s.start) == deadline_day
    ]
    if peak_starts:
        return max(deadline, max(peak_starts))
    return deadline


def warrant_car_session_catchup(
    plan: Plan,
    now: datetime,
    soc_pct: float,
    *,
    margin_pp: float = 5.0,
) -> bool:
    """True when a car-charging session likely blocked a winter charge and we should replan now.

    Used once per session end: still short of the plan target, and at least one expensive peak is
    still ahead (incl. multi-peak evenings after a missed midday buy window).
    """
    if plan.strategy != "winter" or plan.target_soc is None:
        return False
    gap = plan.target_soc - soc_pct
    if gap <= margin_pp:
        return False
    effective = effective_recovery_deadline(plan)
    return effective is not None and now < effective


def recover_if_needed(
    plan: Plan,
    now: datetime,
    *,
    soc_pct: float,
    prices: list[PriceSlot],
    usable_kwh: float,
    reserve_soc_pct: float,
    max_charge_w: float,
    round_trip_efficiency: float,
    enabled: bool = True,
    margin_pp: float = 5.0,
    max_daily_grid_charge_kwh: float = 12.0,
    already_bought_today_kwh: float | None = 0.0,
    site_tz: ZoneInfo | None = None,
    degradation_eur_per_kwh: float = 0.0,
    risk_margin_eur_per_kwh: float = 0.0,
    max_buy_eur_per_kwh: float = 0.0,
    car_session_catchup: bool = False,
) -> tuple[Plan, CompletionStatus, CatchUpResult | None]:
    """Pure control-loop entry point: return the plan to act on this cycle plus the diagnosis.

    When recovery is enabled and the charge is MISSED, returns the catch-up plan (which still flows
    through the caller's §8.11 validator + control caps — it is not applied here); otherwise returns
    the plan unchanged. Deterministic, so `_current_plan` can call it every cycle and the UI, the
    validator and the controller all see the SAME plan. Side effects (audit, notify, KV dedupe) are
    the caller's — this only decides.

    Scoped to the WINTER (arbitrage) strategy: only there is `target_soc` a *committed* grid-charge
    target worth topping up from the grid. A summer solar-first plan's target is weather-hoped
    (filled by the day's PV, not the grid), so grid-charging to "catch it up" would over-buy —
    exactly the failure the §8.11 B-22 gate also declines to touch for summer plans. Recovery never
    re-picks the season, so the §8.4 hysteresis counter is untouched."""
    status = check_charge_completion(plan, now, soc_pct, margin_pp=margin_pp)
    if plan.nightly_full:
        return plan, status, None
    effective_deadline = effective_recovery_deadline(plan)
    if (car_session_catchup and enabled and plan.strategy == "winter"
            and warrant_car_session_catchup(plan, now, soc_pct, margin_pp=margin_pp)
            and not status.needs_recovery and effective_deadline is not None
            and now < effective_deadline):
        gap = plan.target_soc - soc_pct  # type: ignore[operator]
        status = CompletionStatus(
            MISSED, gap,
            "car session ended — topping up in the cheapest remaining slots before the next peak",
        )
    # A missed diagnosis is still useful for audit, but there is no safe recovery
    # once the applicable (latest, for multi-peak plans) deadline has passed.
    if (not enabled or not status.needs_recovery or plan.strategy != "winter"
            or effective_deadline is None or now >= effective_deadline):
        return plan, status, None
    catch_up = build_catch_up_plan(
        plan, now, soc_pct=soc_pct, prices=prices, usable_kwh=usable_kwh,
        reserve_soc_pct=reserve_soc_pct, max_charge_w=max_charge_w,
        round_trip_efficiency=round_trip_efficiency,
        max_daily_grid_charge_kwh=max_daily_grid_charge_kwh,
        already_bought_today_kwh=already_bought_today_kwh,
        site_tz=site_tz,
        degradation_eur_per_kwh=degradation_eur_per_kwh,
        risk_margin_eur_per_kwh=risk_margin_eur_per_kwh,
        max_buy_eur_per_kwh=max_buy_eur_per_kwh,
    )
    return catch_up.plan, status, catch_up
