# Control model — intent, plan & runtime lifecycle

> Companion to `../SPEC.md` §7 (modes/intent), §8 (decision logic) and §13 (internal structure). This is the implementer-level reference for the **control plane**: the intent layer, target-SoC math, deadline planning, the Plan domain object, plan validation, and the runtime state machine. The spec carries the decisions and key tables; this doc carries the detail.

> **Deployment context ([#182](https://github.com/jeroenniesen/EnergyManagementSystem/issues/182)).** **Current:** Mac Mini (Apple Silicon) · LaunchAgent · **direct-device** battery writes via `ems/sources/battery.py` → Indevolt OpenData RPC — HA / `entity_map` / MQTT discovery are **not** on the live path ([B-18 / #107](https://github.com/jeroenniesen/EnergyManagementSystem/issues/107)). **Target:** Pi (+ HA hub) or Jetson (ML sidecar). Control invariants below (mode-switching, one writer, fail-safe `AUTO`, dry-run floors) apply on **both** paths — they do not depend on HA.

## 1. The cardinal contract — Indevolt owns P1 zeroing

The Indevolt, when paired with the P1/CT meter, runs its **own fast self-consumption controller** that modulates power to keep net grid flow near zero ("P1 zeroing"). The EMS is a **mode/intent switcher, not a power-tracking loop** — it must **never fight that controller**:

- In `ALLOW_SELF_CONSUMPTION` the vendor controller runs; the EMS does **nothing per-cycle** beyond confirming the mode.
- The EMS only *overrides* vendor behaviour for an explicit reason (grid-charge to a target, hold reserve, serve load in an expensive window) and reverts to letting the vendor run as soon as the reason lapses.
- The EMS **does not repeatedly correct minor live-power deviations** (`SPEC §2`, "don't fight vendor control"). No proportional/PID-style nudging.

**Whether P1 zeroing remains active in each mode is hardware behaviour we VERIFY and STORE at M1**, not assume. It lives in the `CapabilityReport` (§6) and the §2 compatibility matrix's "P1-zeroing active?" column.

## 2. BatteryIntent (planner vocabulary) → physical mode → vendor action

The planner emits **`BatteryIntent`**, never a raw vendor command. The mode controller maps intent → physical mode → the probe-resolved vendor action.

| `BatteryIntent` | Carries | Physical mode | Vendor action (probe-resolved) | P1-zeroing active? (CONFIRM@M1) |
|---|---|---|---|---|
| `ALLOW_SELF_CONSUMPTION` | — | `AUTO` | energy-mode select → self-consumption | **YES** (vendor tracks P1) |
| `GRID_CHARGE_TO_TARGET` | `target_soc`, `deadline`, `power` | `CHARGE` | `indevolt.charge {power, target_soc}` | **NO** (forced charge) |
| `HOLD_RESERVE` | `allow_solar_charge` | `IDLE` | standby button / discharge-floor = current SoC + AUTO | **N/A / partial** |
| `DISCHARGE_FOR_LOAD` | `floor_soc`, `deadline` | `AUTO` | vendor self-consumption (house-serve) | **YES** |
| `EXPORT_FOR_PROFIT` | `floor_soc`, `deadline`, `power_w`, optional `target_export_kwh` | `DISCHARGE` when `control.allow_export_discharge` | `indevolt.discharge {…}` ≤ `max_discharge_w`; else do not emit / degrade to AUTO | **NO** (forced export) |

Notes:
- **Winter solar soak (B3, opt-in `planner.winter_solar_aware`).** The shipped `HOLD_RESERVE` is a pure freeze (`IDLE`/standby) — there is no verified Indevolt write for "AUTO with a discharge floor". Instead the winter planner itself emits `ALLOW_SELF_CONSUMPTION` (reason prefix `Zon laadt de batterij`) for at most one contiguous run per day of HOLD slots where the **P10** surplus is ≥ 250 W, and `resolve_peak_hold_anti_flap(solar_soak=True)` passes that ALLOW through without dropping the latch.
- **`HOLD_RESERVE.allow_solar_charge`** (an intent field; set from the config key **`hold_reserve_blocks_solar_charge`** — note the **inverse polarity**) decides whether holding reserve still lets *solar* top the battery up (summer "build toward sunset") or blocks all charge (pure freeze). See `SPEC §7`.
- **Standby vs. self-consumption-disabled:** if the probe finds the battery exposes *both* a true standby/hold *and* a "self-consumption off" state, prefer the one that holds SoC without exporting; record which in the `CapabilityReport`.
- **IDLE-emulation caveats** (when no true standby — `SPEC §7.2`): the *discharge-floor = current SoC + AUTO* emulation only **blocks discharge** — with `allow_solar_charge` true, solar can still drift SoC *up* (fine for "build toward sunset", wrong for a pure freeze → then also block charging). The *charge-to-current-SoC* emulation may **not latch** (a charge that's "already complete" can revert to the prior mode), so prefer the standby button when the probe confirms it holds.
- **`DISCHARGE_FOR_LOAD` is not a power-tracking loop** and is **never** armed by `allow_export_discharge`. Serving "exactly the load" is done by the vendor's self-consumption controller (P1-zeroing — **CONFIRM@M1**), not by the EMS rewriting power each cycle (which `SPEC §2` forbids).
- **`EXPORT_FOR_PROFIT` (E-11 / Optie A)** is the only planner intent that force-discharges for grid export / trading. `control.allow_export_discharge` arms **this intent alone**. Planner emits it only from the trading T-vs-Z path (`SPEC §8.3a`) when armed + capable; otherwise degrade with a reason. Clamp `power_w` to probed `max_discharge_w`. **Trading UI arming (#339):** `POST /api/settings` with `control.allow_export_discharge: true` is refused (409) on a false→true transition until `trading.dry_run_reviewed_at` is set (operate-only `POST /api/trading/dry-run-reviewed`); Watch-only/dry-run floors win first. Disarm is never gated.
- **Floor anti-flap (#165 / SPEC §8.8):** when SoC is **at or below `min_reserve_soc`**, the runtime **must not** oscillate `HOLD_RESERVE` ↔ `ALLOW_SELF_CONSUMPTION` (idle↔AUTO) every control cycle — that pattern burned the daily switch budget overnight on live data. Behaviour (`resolve_floor_anti_flap` in `ems/control/safety.py`):
  1. If the device is already in **AUTO or IDLE**, **stay** in that mode (remap the planner intent to match) — zero writes, clear "why not acting" reason (`floor_anti_flap`).
  2. If entering from a non-safe mode (e.g. charge just ended while still at the floor), prefer **`ALLOW_SELF_CONSUMPTION` → AUTO** over `HOLD_RESERVE` → IDLE: at the floor both are discharge-safe, AUTO matches the fail-safe ("never worse than vendor self-consumption") and still lets solar fill, and forcing IDLE would spend a switch for no SoC-protection gain. (SPEC §7.1 still maps `HOLD_RESERVE`→IDLE *above* the floor / when not latched.)
  3. Latch holds with **+3 pp hysteresis** above `min_reserve_soc` before normal hold↔AUTO planning resumes. Manual overrides and `GRID_CHARGE_TO_TARGET` are not remapped (charge clears the latch).
- **Peak-hold anti-flap (EMS-38 / SPEC §8.8):** the **inverse** band — SoC **above** the floor latch. Morning `HOLD`↔`ALLOW` thrash after an overnight buy drained the pack in vendor AUTO and re-fired catch-up `GRID_CHARGE` until `commitment_switches_today` hit the daily cap (Mini 2026-12-06: 4/4 by midday). Behaviour (`resolve_peak_hold_anti_flap`) — **winter latch, not a blanket ALLOW→HOLD**:
  1. **Arm only** when the planner already emits `HOLD_RESERVE` with a later `DISCHARGE_FOR_LOAD` / `EXPORT_FOR_PROFIT`. Fresh `ALLOW_SELF_CONSUMPTION` is **never** remapped — summer adaptive solar-first / house-on-battery stay AUTO, and fail-safe / unsafe-plan ALLOW must stay vendor self-consumption.
  2. **While latched**, remap `ALLOW` → `HOLD` (including a one-cycle no-trade plan blip). Sustained no-peak for `control.intent_persistence_cycles` consecutive cycles **releases** so #442 no-trade / flat-day preserve is not frozen into IDLE. Fail-safe / unsafe validation clears immediately.
  3. Real winter transitions stay open: `GRID_CHARGE_TO_TARGET`, `DISCHARGE_FOR_LOAD`, and `EXPORT_FOR_PROFIT` clear the latch and pass through.
  4. **Commitment re-entry persistence:** the first `GRID_CHARGE` of the **local** day still commands immediately (use the date-aware commitment counter so yesterday's count cannot delay today's first charge); later catch-up CHARGE writes (when today's commitment count `> 0` and the device is not already charging) must persist `control.intent_persistence_cycles` like routine switches. Keep this dampening even with `max_commitment_switches_per_day` default 6 (buffer, not a substitute for fewer flaps). **Exception — stalled commitment (Mini 2026-12-07):** if the stored commitment is still open (deadline ahead, SoC below target) and the power register is at or below 100 W, the pack has stopped charging. That is not a flap and not the #163 idle-during-charge hold. A static state that still reports a larger magnitude is a live charge the vendor labelled idle (signed power is 0 W) and stays on that hold. When the reader has no magnitude, signed `battery_power_w` above −100 W is the stop. Skip the confirmation delay and send one resume `CHARGE`, still subject to min dwell and the commitment switch cap. Unknown power does not resume. Do not track power every cycle.
  5. **Measured charge beats a wrong label (#480, Mini 03/04/06-12):** in real-time charge the master's state register often reads *discharging* or static while the cluster demonstrably charges (−4.4 kW, SoC rising). When we want `CHARGE`, the observed label is `discharge`/`idle` and signed `battery_power_w` is ≤ −100 W, treat the battery as charging: no re-command, no commitment switch spent. One audit row per episode (`event: measured_charge_label`, with the tower labels and power) explains it. An `auto` label is never overridden (genuine vendor drift keeps its dwell-gated retry), and a real stop still goes through the stall resume above. This only removes redundant writes; it never adds one.

## 3. Preconditions (checked before every overriding action)

A `GRID_CHARGE_TO_TARGET` / `DISCHARGE_FOR_LOAD` / `EXPORT_FOR_PROFIT` / `HOLD_RESERVE` action is only issued if **all** hold (else fall back to `ALLOW_SELF_CONSUMPTION` and raise the relevant alert):

- battery **online** and reachable;
- local API / HA control path **enabled** (probe succeeded);
- **grid charging allowed** (for charge intents — the "Allow grid charging" switch / config);
- **P1 linked to Indevolt** (paired-meter check, §6 / `SPEC §6.5`);
- **SoC valid** (plausible, fresh — §5 plausibility);
- inside the **startup grace period?** → defer (§7).

## 4. Target-SoC planning (not just mode planning)

**Energy-unit definitions (pinned — these were ambiguous; fix them here once):**
- **`usable_kwh`** = the energy delivered across the **full 0→100% *reported* SoC range** (the vendor's own top/bottom buffers are already excluded — this is the ~9.7 of 10.8 kWh). So **1% SoC = `usable_kwh`/100 kWh** everywhere.
- **Two distinct "reserve" quantities — they are independent and *stack*:**
  - **`min_reserve_soc`** (%, e.g. 10) — a **floor**: discharge never goes below it. Used in `usable_now_kwh`. Settings **minimum is 5%** so it cannot undercut Indevolt `CapabilityReport.min_target_soc` (#245). Product choice: the §8.11 validator still marks charge targets below `min_target_soc` as **unsafe** (no silent clamp-to-floor in the validator); honest-partial / recovery fold the device floor into their commit floor so they never emit those targets.
  - **`night_reserve_kwh`** (e.g. 2.0) — a **comfort buffer added to *demand*** (summer overnight need, `SPEC §8.2`), *not* a SoC floor. (Consider reading it as `comfort_buffer_kwh`.) Mapping one onto the other would over-charge or discharge into the buffer — keep them separate.
- **Round-trip efficiency is consumed in *exactly one* place — the economics (`SPEC §8.3`, `charge_price / round_trip_efficiency`).** The **projected-SoC curve (`SPEC §8.5`) applies the loss once more there only for the SoC trajectory** — it must not re-apply the round-trip factor to the *price* math. Don't let losses bite the same energy twice.
- **`evening_reserve_kwh`** (DC) = the deficit in the **next** evening `DISCHARGE_FOR_LOAD` cluster (runs starting at or after 15:00 local on the day of the first such run; tomorrow's evening is not added), capped at usable kWh above `min_reserve_soc`. Grid-charge slots between a morning slot and the evening count toward it (up to their `target_soc` and power), so a planned midday refill does not hold the morning peak. The winter planner converts a pre-evening discharge slot to `HOLD_RESERVE` (reason `Ochtend ingehouden voor avondpiek`) when projected energy after that slot would fall below the floor + this reserve, then re-spends each contiguous run's own DC budget on the dearest stretch inside that run (highest slot price, then the sum of slot prices, not price × kWh; equal price keeps the earlier stretch) so a rising morning peak is not cut off in the middle. Energy is not moved across a grid-charge onto a later run. It does not add grid charge or export, and it does not change the buy window. The §8.11 check is finding `evening_reserve` at **warn** when projected SoC at the cluster start is below floor + `evening_reserve_kwh` − 1 pp; the plan stays applicable. (Replaces any magic "reserve ≥40%".)
- **Equivalent full cycle** (for `max_cycles_per_day`/`_month`) = **(kWh charged + kWh discharged) / (2 × `usable_kwh`)**. One counter per local calendar day (site timezone, so a 23 h spring day and a 25 h autumn day are each one day) is shared by winter load-arbitrage, the adaptive charger and trading. There is no second cycle budget: `planner.max_cycles_per_day` (default **1.5**) is the only limit. The counter is battery kWh already charged and discharged today (history) plus the energy still in the plan (`GRID_CHARGE_TO_TARGET`, `EXPORT_FOR_PROFIT`, and any `DISCHARGE_FOR_LOAD` slot that names a power). When adding a new grid-charge or export slot would take that day past the limit, the planner rewrites that slot to `ALLOW_SELF_CONSUMPTION` with reason `Cycle-budget op (1,5 EFC)` — the number is the configured limit, with a Dutch decimal comma. The rewrite only removes those slots; it never adds charge or export and never raises another cap. If today's history cannot be read, only the in-plan energy counts and a warning is logged; a missing read does not by itself block the day. The next local midnight starts again at zero.
- **Resident must-charge override (#322, audit F-41).** `POST /api/override/must-charge` stores `{target_soc, deadline, created, expires}` in the existing override KV (no new table). While it is active the planner adds `GRID_CHARGE_TO_TARGET` in the cheapest slots before the deadline via the same must-charge packer as #323, even when the arbitrage pool is empty. The target must be between the effective floor + 5 percentage points and 100, and the deadline must be in the future and at most 24 h ahead (`HH:MM` = next occurrence in the site timezone, or ISO-8601 with an offset). Slots stay inside `planner.must_charge_max_price_eur_per_kwh`, the daily grid-charge ceiling (#317), the EFC budget (#318) and the probed battery limits. The override ends at the deadline or when SoC reaches the target; `DELETE /api/override/must-charge` cancels it. Audit categories: `must_charge_override_start`, `must_charge_override_end`, `must_charge_override_cancel`. Missing prices or an unknown capability report refuses the request with `geen sturing` and leaves the battery on AUTO. Watch-only and dry-run do not write; the UI shows `alleen kijken — niet uitgevoerd`.
- **Optional must-charge before the evening peak (#323, audit F-02).** `planner.must_charge_enabled` (default **off**) can add `GRID_CHARGE_TO_TARGET` slots when arbitrage finds no buy pool but shortfall remains, SoC is below the effective floor plus `planner.must_charge_buffer_pp`, and a discharge peak is within 12 h. Slots use reason `Voorzorgslading: batterij staat laag voor de avondpiek`, a separate `planner.must_charge_max_price_eur_per_kwh` ceiling, and target `planner.must_charge_target_soc` (clamped to reserve/device limits). They still pass the daily grid cap (#317), cycle budget (#318), validator, and dwell; they are exempt from the savings floor (#319). No capability probe ⇒ no must-charge.
- **Daily savings floor (#319, audit F-04; W-B2 load-shaped).** `planner.daily_min_savings_eur` (default €0.20; `0` turns the floor off) also covers winter and adaptive grid charging, not only trading. After `strategy.build_plan`, `estimate_plan_savings` (the same € figure as `ems/savings.py`, plus export slots when the plan has them) is compared with that threshold. Discharge energy for that figure is house load capped by `max_discharge_w` when a load profile is present (same basis as winter peak sizing / evening reserve); without a profile it falls back to the legacy fixed 1.5 kW × 15 min. A known projection below the threshold drops every `GRID_CHARGE_TO_TARGET` slot with reason `Geen laden: verwachte besparing €0,10 < minimum €0,20 (daily_min)` — rewritten to `HOLD_RESERVE` when a later peak discharge/export remains, else `ALLOW_SELF_CONSUMPTION` (same `#435` rule as daily-cap / cycle-budget leftovers). When no `GRID_CHARGE_TO_TARGET` slots remain, plan-level `target_soc` is cleared so missed-window recovery cannot put buys back. A slot priced below €0 (negative-price soak) stays. An unknown estimate leaves the plan unchanged. The rewrite only removes grid charge: it does not add charge or export, and it does not lower the reserve, the night reserve, or the SoC floor. Trading keeps its path-T gate and also consults the helper: a known lower figure **skips trading only** and **keeps seasonal Z** (winter/summer HOLD/DISCHARGE) — it must not wipe the day to whole-day AUTO (that spent valley energy on daytime load and missed evening peaks).
- **Winter midday preserve of already-bought energy (EMS-37 / EMS-39 / EMS-47).** The winter buy-arbitrage gate prices a *new* cycle against remaining valleys. After an overnight fill, a midday replan can find no peak that beats that break-even and used to collapse to whole-horizon `ALLOW_SELF_CONSUMPTION` (`no-trade: spread below break-even`) even with SoC well above reserve — draining the pack in vendor AUTO before the evening peak (live Mini 2026-12-06 ~13:00). When SoC is above reserve, keep **today's** local-day peak cluster when that day still has a meaningful peak *spread* (day max beats the cheapest of **all** remaining loaded slots today by more than risk — not vs *now*, and not vs the truncated dearest-N band — so an already-started peak still discharges and a long uneconomic plateau with cheaper shoulder load still preserves) as HOLD→`DISCHARGE_FOR_LOAD` with a peak-preserving `target_soc` (typically no new `GRID_CHARGE` when shortfall is already covered; a still-cheap valley under `max_buy` may top up). **Prefer-today discharge selection (EMS-47):** seat today's remaining peak cluster in the `discharge_slots` budget *before* filling from later days, so a dearer/longer tomorrow morning cannot HOLD through tonight's peak (live Mini 2026-12-06 evening offline rebuild). When later days remain in the set, **commitment `target_soc` / `plan.deadline` size from today's cluster only** and pack later-peak valley buys *after* today's last peak — so `recover_if_needed` cannot afternoon GRID_CHARGE for tomorrow while tonight's deadline is still open. Tomorrow's dearer peak must not IDLE today's cluster; uneconomic next-day preserve alone must not extend overnight HOLD. Flat / empty-pack days stay no-trade. Uneconomic *future* buys may still be dropped by the savings floor (W-A2 → HOLD when a peak remains).
- **One buy ceiling (#327, audit F-08, F-10).** Every path that decides "up to which price buying pays" calls `economics.max_buy_for_peak` (adapter `max_buy_for_planner_config` reads RTE, wear and risk off the planner config). One formula, the inverse of `breakeven`:

```text
max_buy = (peak_price − degradation_eur_per_kwh − risk_margin_eur_per_kwh) × round_trip_efficiency
```

  A slot is buyable only at `price ≤ max_buy`. `peak_price` is the cheapest profitable discharge slot (winter and adaptive) or, for summer grid top-up, the dearest slot after the charge deadline — and the configured `strategy.summer_max_topup_price` then becomes `min(cap, max_buy)`. No deadline and nothing after it: there is no separate night to undercut, so the configured cap stays. Missed-window recovery uses the same helper on the cheapest discharge slot still in the plan. Wear and risk default to 0 on that call so older callers keep `peak × RTE`; the live loop passes `planner.degradation_eur_per_kwh` and `planner.risk_margin_eur_per_kwh`. The ceiling only removes buys. It does not add grid charge or export, and it does not move the reserve floor.

Every charge window has a **target SoC derived from required energy**, and the planner reasons in kWh:

```text
usable_now_kwh = usable_kwh * (soc - reserve_soc) / 100            # energy available above reserve
required_kwh   = max(0, needed_kwh - usable_now_kwh)               # extra energy to acquire for the window(s)
target_soc     = soc + (required_kwh / usable_kwh) * 100
target_soc     = clamp(target_soc, reserve_soc, season_ceiling_soc)  # never above the season/longevity ceiling
```

- **`needed_kwh`** = energy the upcoming committed windows must serve (overnight need in summer; profitable discharge windows in winter), each sized off **P10** when it's a commitment (`SPEC §8`).
- **Season ceilings** (`target_soc_ceiling` per season, e.g. 90–95%): don't charge above the ceiling unless explicitly needed — preserves cell life. Configurable (`SPEC §9`).
  > **Status (2026-07):** *not yet enforced in code, by design.* The demand-aware planners already size the target to the committed **need** and never charge above it (they don't gratuitously fill to 100%), and the "unless explicitly needed" rule means a real overnight/peak requirement must be allowed to breach any ceiling — so a planner-side clamp is a no-op in normal operation. The remaining high-SoC exposure is **solar self-consumption** filling the pack on sunny days, which the vendor controls in self-consumption mode; capping *that* for cell health would need an active HOLD-at-ceiling control behaviour. The SolidFlex uses **semi-solid cells**, which the vendor rates as low-degradation and stable at high SoC, and its own BMS / self-consumption controller owns cell protection (SPEC §2, "set intent, don't fight vendor control"). So an EMS-side SoC ceiling is **not planned** — it would cost usable overnight capacity for negligible health gain.
- **Minimum top-up** (`min_grid_charge_kwh`, e.g. 0.5 kWh): don't schedule tiny inefficient grid charges; if `required_kwh` is below it, either skip or wait for solar.
- **Maximum daily grid charge** (`max_daily_grid_charge_kwh`): hard cap so a bad forecast/config can't over-buy.
- **Partial charge is normal:** a window need not fill the battery — it charges to `target_soc` and no more.

**Worked example (winter):** capacity 9.7 kWh usable, SoC 30%, reserve 10%, two profitable peaks need 6 kWh.
`usable_now = 9.7*(30-10)/100 = 1.94 kWh` → `required = 6 - 1.94 = 4.06 kWh` → `target_soc = 30 + (4.06/9.7)*100 = 72%` (≤ 90% winter ceiling ✓). Schedule cheapest pre-peak slots to reach **72%**, not the ceiling.

## 5. Deadline-driven planning

Charge is scheduled to **complete by a deadline**, not by an arbitrary replan time:

- **Summer:** `target_soc` (overnight need) must be reached **by sunset** (`astral`). Schedule charge/solar accumulation to finish before sunset; if solar alone reaches target before the deadline, **don't grid-charge** (rec: "charge only if target can't be reached by solar before deadline").
- **Winter:** `target_soc` must be available **before the first expensive period** (morning peak). Charge windows are the cheapest slots *before* that deadline.
- **Remaining-day solar estimate** (separate from the full-day forecast): on intraday replans, use forecast solar **from now → deadline** to decide whether grid charging is still needed. A sunny afternoon ahead can cancel a planned grid charge.
- **"Don't grid-charge if surplus arrives soon"**: if the remaining-day solar estimate will reach `target_soc` before the deadline, skip grid charging.

## 6. CapabilityReport (from the battery adapter)

The M1a probe produces a stored `CapabilityReport`:

```text
CapabilityReport:
  services_available:    [charge, discharge]          # what indevolt.* exposes
  charge_params:         {power: bool, target_soc: bool}
  energy_mode_options:   [self_consumption, ...]       # select entity options
  has_standby_button:    bool
  has_self_consumption_off: bool                       # distinct from standby?
  discharge_floor_number: entity_id | null
  grid_charge_switch:    entity_id | null
  observed_power_min_w / max_w: int
  p1_paired:             bool                           # is Indevolt reading the P1 meter?
  p1_zeroing_active_by_mode: {AUTO: bool, CHARGE: bool, DISCHARGE: bool, IDLE: bool}  # VERIFIED at M1
  probed_at:             tz-aware datetime
```

`battery.py` builds its intent→action mapping (§2) from this; `null`/missing capabilities push that intent to the RPC fallback or to emulation (`SPEC §7.1` IDLE emulation).

## 7. Runtime lifecycle & ownership state machine

```
            ┌─────────────┐  boot
            │  INACTIVE   │
            └──────┬──────┘
                   │ start
                   ▼
            ┌─────────────┐  validate sensors + capability probe
            │  OBSERVING  │  (read-only; build/restore plan; NO commands)
            └──────┬──────┘
        grace ok + │ valid plan
        dry_run?   ▼
        ┌──────────┴───────────┐
        │                      │
   dry_run=true           dry_run=false
        │                      │
        ▼                      ▼
  ┌───────────┐          ┌─────────────┐
  │  DRY_RUN  │          │ CONTROLLING │
  │ (log only)│          │  (commands) │
  └───────────┘          └──────┬──────┘
                                │ manual override (UI/HA) / pause-until-tomorrow
                                ▼
                        ┌──────────────────┐
                        │ MANUAL_OVERRIDE  │ (respect, with expiry)
                        └──────────────────┘
```

- **Boot sequence (33):** `INACTIVE → OBSERVING`: validate HA entities (`SPEC §11.5`), run the capability probe, load the last persisted plan (or build a fresh one), **capture the battery's original vendor mode** (for restore, §8). Only then consider acting.
- **Startup grace period (34, `startup_grace_seconds`):** while inside it, stay in `OBSERVING` and issue **no** commands — lets HA entities settle after a restart so the EMS doesn't act on half-populated state.
- **Persistent per-day switch counter (31):** stored, keyed by **local date**; survives restarts so `max_mode_switches_per_day` isn't reset by a reboot.
- **Persistent unresolved warnings (32):** alerts survive restarts until cleared.
- **`last_action_requested` / `last_action_confirmed` (29):** persisted so a restart mid-action knows what was in flight.

## 8. Restore original vendor mode

At boot the EMS records the battery's **original energy-mode/state**. On `Return to Indevolt default` (UI button, rec 40), on `Pause EMS until tomorrow`, or on graceful shutdown, the EMS restores that original mode (or plain `AUTO` self-consumption if unknown) so manual EMS testing never leaves the battery in a surprise state.

## 9. The Plan domain object & validation

```text
Plan:
  id / version:        monotonic; every ActionDecision references the plan that produced it
  created_at:          tz-aware
  strategy:            SUMMER_SOLAR | WINTER_ARBITRAGE | MANUAL
  input_snapshot:      PlannerInputSnapshot (saved for audit)
  slots:               [ {start, end, intent, target_soc?, reason} ]   # 15-min, non-overlapping
  projected_soc:       [ {t, soc} ]                                    # efficiency-aware
  confidence:          0..1
  data_quality:        complete | degraded | forecast_only | price_fallback | unsafe
  deadlines:           {summer_sunset?, winter_first_peak?}

PlannerInputSnapshot:   prices(+resolution+provenance), forecast(+issue time+provider+percentiles),
                        baseline, soc, capability_report_ref, config_hash, taken_at

ActionDecision:         plan_id/version, desired_intent, mapped_command, reason,
                        preconditions_checked, outcome (requested/confirmed/failed)
```

**Plan validator (35) — a plan is rejected (→ keep prior / fail safe) unless ALL hold** (must match `SPEC §8.11` exactly; runs identically whether the plan came from the rule-based or the ML planner):
- slots are **non-overlapping** and cover the horizon;
- every slot duration **≥ `min_mode_dwell_seconds`** (no sub-dwell flapping);
- every `target_soc` is within `[reserve_soc, ceiling_soc]`;
- each charge window's **energy is feasible** within its slots at `max_charge_w` (and reaches `target_soc` by its deadline);
- projected SoC never **< reserve** or **> capacity** (`unsafe` when it drops below the floor). A shortfall against the evening peak (below floor + `evening_reserve_kwh` − 1 pp, §4) is finding `evening_reserve` at **warn**; the plan stays applicable;
- **no action is scheduled off stale inputs** (data_quality ≠ `unsafe`);
- the plan's mode switches fit the **remaining same-day budget** (`max_mode_switches_per_day` − the persisted `switches_today`, §7) — not just the per-day total, so a mid-day replan can't schedule switches the runtime will then refuse;
- **grid fuse / netlimiet (#133 / #197):** for each `GRID_CHARGE_TO_TARGET` slot, `charge_power_w + expected_house_load_w` ≤ `control.grid_limit_w` (schema default 5750 W ≈ 1×25 A @ 230 V while `control.grid_fuse` is `unset`; 0 disables). User must confirm fuse in Settings (`1x25` / `1x35` / `3x25` / `3x35` / `custom`) — System CHECK until set. Conservative (no solar credit); `unsafe` ⇒ hold `ALLOW_SELF_CONSUMPTION`. Mode-switch gate only — never continuous power tracking.

**Plan confidence & data-quality badge (36, 50):** derived from forecast age, price completeness, per-signal sensor freshness, and forecast spread (P90−P10). Low confidence downgrades the badge; `unsafe` blocks all overriding actions (→ `ALLOW_SELF_CONSUMPTION`).

**Fixed-tariff price backup (#118, display-only):** when Tibber live and last-good cache are both empty and `prices.backup_fixed_eur_per_kwh` > 0, `TibberPriceSource` may serve a flat `origin=fixed_backup` curve for the UI/chart. That curve is **not** a control input: `validate_price_horizon` rejects it, `Recorder` does not upsert it into `price_slots` or stamp prices fresh, `data_quality` is `price_fallback`, charge commitments abort (no `GRID_CHARGE` resume), and the plan memo is invalidated when Tibber recovers. Control stays in self-use until a real Tibber (or last-good) horizon returns — never worse than “no EMS”.

**Plan invalidation reasons (37) → trigger a replan:** new prices, new forecast, SoC deviation beyond threshold, manual override, missed/failed command, **leaving fixed-tariff backup (#118)**. **Max replan frequency (38, `min_replan_interval_seconds`)** prevents churn.

**Planned-vs-actual SoC deviation (39):** each cycle compares actual SoC to `projected_soc(now)`; if `|Δ| > soc_deviation_replan_pct`, invalidate and replan.

## 10. Missed-window recovery & charge completion

- **Charge completion (5):** if actual SoC reaches the **buy setpoint** `target_soc` before the charge window ends → transition `GRID_CHARGE_TO_TARGET → HOLD_RESERVE` (peak still ahead) or `ALLOW_SELF_CONSUMPTION` (otherwise). Don't keep forcing charge when the write-target is already met. Honest-partial (#162 / #437) sizes that setpoint from the **buy-window peak** (≥ measured), never from SoC-at-deadline after further drain.
- **Missed-window recovery (6)** — charge command failed or the Pi was down during the cheap window. On recovery, decide:
  1. **Deadline still reachable?** Compute remaining cheapest slots before the deadline.
  2. **Catch up** if the still-available slots clear the economics (winter) / a strong-solar morning won't cover it (summer).
  3. **Partial catch-up** if only part of `required_kwh` is still affordable/feasible — charge to a reduced `target_soc`.
  4. **Skip** if catching up no longer beats `ALLOW_SELF_CONSUMPTION` (e.g. prices have risen, or solar will cover it).
  Log the decision + reason on the `ActionDecision`.

## 11. Data quality (per-signal, with plausibility)

- **Per-signal staleness (46):** each input (`grid`, `solar`, `ev`, `soc`, `price`, `forecast`) has its **own** freshness state — not one global flag.
- **Stale EV/grid meter → cautious plan (F-23 / #332):** when `ev` or `grid` is stale (latched until **two consecutive fresh control cycles**; a **missing** signal counts as stale only after it was fresh at least once), the rule-based planner adds `planner.stale_reserve_buffer_pp` (default 5 pp) to the **discharge floor only** (not on `GRID_CHARGE_TO_TARGET` slots), adds no new `EXPORT_FOR_PROFIT` or aggressive discharge slots, and turns an existing discharge/export/self-consumption slot into `HOLD_RESERVE` only when serving it would end SoC below reserve+buffer. Slot reasons are prefixed with `Voorzichtig: meter verouderd`. It never raises a charge target or enlarges grid-charge slots. A stale **grid** meter still makes `data_quality` `unsafe` first (fail-safe `AUTO` wins before the plan acts); the main effect is **`ev_stale`**.
- **Source priority per metric (49):** **HA sensor → direct device API → cached value (display only, never for control)**.
- **Plausibility checks (47):** reject/flag implausible readings — SoC can't jump > `soc_max_jump_pct_per_5min` (e.g. 20%/5 min), solar can't be negative, prices must be **chronological** and within sane bounds.
- **Timestamp hygiene (48):** handle duplicate/missing 15-min slots — dedupe by `startsAt`, fill or flag gaps; never silently shift slots.
- **Timezone-aware slots (62):** all slot math uses tz-aware datetimes via shared utilities; **naive datetimes never enter planner code** (DST correctness, `SPEC §14`).

## 12. Testing hooks

- **Fake Indevolt adapter (56):** a `CapabilityReport`-driven in-memory battery for tests — no HA, no hardware. Lets restart/missed-window/deviation tests run deterministically.
- **Scenario runner (51):** CLI that takes `{soc, prices, forecast, expected_load}` and prints the `Plan` — for eyeballing and golden tests.
- **Golden fixtures (52):** `cloudy_summer_topup`, `sunny_no_topup`, `cheap_night_before_expensive_morning`, `missed_charge_window`, plus `actual_soc_below_planned` (55) and `restart_during_charge_window` (54).
- **Target-SoC & feasibility math (53):** unit tests for §4/§9 formulas and window feasibility.

## 13. Optional / later (documented, not core scope)

- **Time-of-day forecast correction (63):** per-hour correction factors (still clamped) instead of one daily `k`.
- **Away/vacation mode (64):** prioritise low cost + high reserve differently while away.
- **Storm / outage reserve mode (65):** on a weather alert or manual flag, hold a high reserve.
- **Learning freeze (66):** exclude flagged unusual days from the consumption baseline so they don't distort it.
- **Weekly export report (67):** one week of plans, actions, savings, and warnings.
