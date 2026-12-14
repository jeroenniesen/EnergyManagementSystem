// B-33 / #85: turn the /api/battery-plan DecisionReason into a 1–2 sentence Dutch "waarom"
// line. Slice 1 = laden / vasthouden / zelfconsumptie / volle-snelheid. Slice 2 = reserve,
// gepauzeerde staten, bekende vermogensoverschrijding, onbekende capability-grens.
// Facts come from the reason object (#84); dry-run says "zou" instead of claiming a live write.
// Slice 3 (EV) stays out of this module.
//
// Terminology (product language):
// - `discharge` (from discharge_for_load → vendor AUTO) = **zelfconsumptie**, not forced dump.
// - `full_speed_discharge` = true forced discharge = **op volle snelheid ontladen**.

import { eur } from "./format";
import { currentLang, tr } from "./i18n";

/** Literal #85 criterion 5 — known power exceedance pause. */
export const POWER_EXCEEDS_WHY =
  "Gepauzeerd. Het plan vroeg meer vermogen dan je batterij aankan, daarom houdt de batterij haar eigen stand aan.";

/** POWER_EXCEEDS_WHY in the active UI language. */
export function powerExceedsWhy(): string {
  return tr(
    POWER_EXCEEDS_WHY,
    "Paused. The plan asked for more power than your battery can handle, so the battery keeps its own mode.",
  );
}

/** Literal #85 criterion 6 — unknown capability, cautious continue (charge vs discharge). */
export function capabilityUnknownWhy(dryRun: boolean, action?: string): string {
  const charging =
    action == null
    || action === "grid_charge"
    || action === "solar_charge";
  if (charging) {
    return dryRun
      ? tr("Zou langzamer laden dan gepland. We weten nu niet zeker hoeveel je batterij aankan, dus zouden we voorzichtig laden.", "Would charge slower than planned. We're not sure right now how much your battery can handle, so we would charge carefully.")
      : tr("Laadt langzamer dan gepland. We weten nu niet zeker hoeveel je batterij aankan, dus laden we voorzichtig.", "Charging slower than planned. We're not sure right now how much your battery can handle, so we charge carefully.");
  }
  return dryRun
    ? tr("Zou langzamer ontladen dan gepland. We weten nu niet zeker hoeveel je batterij aankan, dus zouden we voorzichtig ontladen.", "Would discharge slower than planned. We're not sure right now how much your battery can handle, so we would discharge carefully.")
    : tr("Ontlaadt langzamer dan gepland. We weten nu niet zeker hoeveel je batterij aankan, dus ontladen we voorzichtig.", "Discharging slower than planned. We're not sure right now how much your battery can handle, so we discharge carefully.");
}

/** Slice-1 battery actions that get a Dutch waarom sentence. */
export const SLICE1_BATTERY_ACTIONS = [
  "grid_charge",
  "hold",
  "discharge",
  "full_speed_discharge",
] as const;
export type Slice1BatteryAction = (typeof SLICE1_BATTERY_ACTIONS)[number];

/** Slice-2 homeowner actions (reserve / pause) plus slice-1. */
export const WHY_BATTERY_ACTIONS = [
  ...SLICE1_BATTERY_ACTIONS,
  "paused",
  "self_consume",
] as const;
export type WhyBatteryAction = (typeof WHY_BATTERY_ACTIONS)[number];

export function isSlice1BatteryAction(action: string): action is Slice1BatteryAction {
  return (SLICE1_BATTERY_ACTIONS as readonly string[]).includes(action);
}

export function isWhyBatteryAction(action: string): action is WhyBatteryAction {
  return (WHY_BATTERY_ACTIONS as readonly string[]).includes(action);
}

export type DecisionReason = {
  chosen_window: {
    start: string | null;
    end: string | null;
    intent: string | null;
    label: string | null;
    eur_per_kwh_min: number | null;
    eur_per_kwh_max: number | null;
  } | null;
  rejected_alternative: {
    intent: string | null;
    reason: string;
    window_start: string | null;
    window_end: string | null;
  } | null;
  expected_benefit: { eur: number | null; summary: string } | null;
  risk: { margin_eur_per_kwh: number | null; summary: string } | null;
  safety_constraint: {
    code: string | null;
    message: string | null;
    action: "paused" | "proceed" | string;
  };
  gates: {
    validator_code: string | null;
    failsafe: boolean;
    dwell: boolean;
    cap_reached: boolean;
    unconfirmed: boolean;
  };
  summary: string;
  buy_pool?: {
    state: string;
    max_buy_eur_per_kwh: number;
    cheapest_slot: { start: string; eur_per_kwh: number } | null;
    shortfall_kwh: number;
    next_chance: { start: string } | null;
    pool_size: number;
    auto_max_buy_eur_per_kwh?: number;
    resident_cap_eur_per_kwh?: number;
  } | null;
};

/**
 * Homeowner "Nu: …" labels — English (ACTION_LABEL_EN) and Dutch (ACTION_LABEL_NL) below. `discharge` is self-consumption (Indevolt covering house load),
 * not a forced full-power dump — that is `full_speed_discharge`.
 */
const ACTION_LABEL_EN: Record<string, string> = {
  grid_charge: "Charging from the grid",
  hold: "Holding",
  discharge: "Self-consumption",
  full_speed_discharge: "Discharging at full speed",
  self_consume: "Self-consumption",
  self_consumption: "Self-consumption",
  solar_charge: "Charging from solar",
  paused: "Paused",
  idle: "Idle",
};

const ACTION_LABEL_NL: Record<string, string> = {
  grid_charge: "Laden van het net",
  hold: "Vasthouden",
  discharge: "Zelfconsumptie",
  full_speed_discharge: "Op volle snelheid ontladen",
  self_consume: "Zelfconsumptie",
  self_consumption: "Zelfconsumptie",
  solar_charge: "Laden van zonnepanelen",
  paused: "Gepauzeerd",
  idle: "Inactief",
};

/** Short Dutch label for the current action chip (slice-1 and beyond). */
export function batteryActionLabel(
  action: string | null | undefined,
  reason?: DecisionReason | null,
): string {
  if (!action) return "plan";
  // `hold` is only emitted for hold_reserve (_INTENT_ACTION) — always Reservebescherming,
  // even when chosen_window still points at a charge block in a mixed winter plan.
  void reason;
  if (action === "hold") {
    return tr("Reservebescherming", "Reserve protection");
  }
  const labels = currentLang() === "en" ? ACTION_LABEL_EN : ACTION_LABEL_NL;
  return labels[action] ?? action.replace(/_/g, " ");
}

/** @deprecated Prefer batteryActionLabel — kept for slice-1 call sites. */
export function slice1ActionLabel(action: Slice1BatteryAction): string {
  return batteryActionLabel(action);
}

/** The planner puts its hold cause in summary; hold_reserve alone does not identify it. */
function holdReasonSentence(summary: string, dryRun: boolean): string | null {
  const text = summary.trim();
  if (text.startsWith("Voorzichtig: meter verouderd") || text === "hold reserve while meter data is uncertain") {
    return dryRun
      ? tr("We zouden de batterij vasthouden omdat de metergegevens verouderd zijn.", "We would hold the battery because the meter data is out of date.")
      : tr("We houden de batterij vast omdat de metergegevens verouderd zijn.", "We're holding the battery because the meter data is out of date.");
  }
  if (text === "Ochtend ingehouden voor avondpiek") {
    return dryRun
      ? tr("We zouden energie voor de avondpiek bewaren door de batterij nu vast te houden.", "We would save energy for the evening peak by holding the battery now.")
      : tr("We bewaren energie voor de avondpiek door de batterij nu vast te houden.", "We're saving energy for the evening peak by holding the battery now.");
  }
  if (/^Op de batterijvloer \(\d+(?:[.,]\d+)?%\) — huis op net$/.test(text)) {
    return dryRun
      ? tr("We zouden de batterij op haar minimum houden; de woning zou stroom van het net krijgen.", "We would keep the battery at its minimum; the house would run on the grid.")
      : tr("We houden de batterij op haar minimum; de woning krijgt stroom van het net.", "We keep the battery at its minimum; the house runs on the grid.");
  }
  if (/^hold cheap energy for the coming peak \(now €\d+(?:\.\d+)?\/kWh\)/.test(text)) {
    return dryRun
      ? tr("We zouden goedkope energie in de batterij bewaren voor de komende piek.", "We would keep cheap energy in the battery for the coming peak.")
      : tr("We bewaren goedkope energie in de batterij voor de komende piek.", "We're keeping cheap energy in the battery for the coming peak.");
  }
  if (text === "hold reserve: serving this slot would cross the reserve floor") {
    return dryRun
      ? tr("We zouden de batterij vasthouden om boven de minimumreserve te blijven.", "We would hold the battery to stay above the minimum reserve.")
      : tr("We houden de batterij vast om boven de minimumreserve te blijven.", "We're holding the battery to stay above the minimum reserve.");
  }
  if (/^handelen: vasthouden voor exportpiek \(nu €\d+(?:\.\d+)?\/kWh\)$/.test(text)) {
    return dryRun
      ? tr("We zouden energie in de batterij bewaren voor de exportpiek.", "We would keep energy in the battery for the export peak.")
      : tr("We bewaren energie in de batterij voor de exportpiek.", "We're keeping energy in the battery for the export peak.");
  }
  return null;
}

function actionSentence(action: Slice1BatteryAction, dryRun: boolean, reason: DecisionReason): string {
  const window = reason.chosen_window;
  const priceHint =
    window?.eur_per_kwh_min != null && Number.isFinite(window.eur_per_kwh_min)
      ? ` (${tr("vanaf", "from")} ${eur(window.eur_per_kwh_min)}/kWh)`
      : "";
  if (dryRun) {
    switch (action) {
      case "grid_charge":
        return tr(`We zouden nu laden van het net${priceHint}.`, `We would charge from the grid now${priceHint}.`);
      case "hold":
        return holdReasonSentence(reason.summary, true)
          ?? tr("We zouden de reserve beschermen en de batterij niet verder ontladen.", "We would protect the reserve and not discharge the battery further.");
      case "discharge":
        return tr("De batterij zou in zelfconsumptie de woning voeden om dure netstroom te vermijden.", "The battery would power the house in self-consumption to avoid expensive grid power.");
      case "full_speed_discharge":
        return tr("De batterij zou nu op volle snelheid ontladen.", "The battery would discharge at full speed now.");
    }
  }
  switch (action) {
    case "grid_charge":
      return tr(`We laden nu van het net${priceHint}.`, `We're charging from the grid now${priceHint}.`);
    case "hold":
      return holdReasonSentence(reason.summary, false)
        ?? tr("We beschermen de reserve: de batterij blijft boven je minimumreserve.", "We're protecting the reserve: the battery stays above your minimum reserve.");
    case "discharge":
      return tr("De batterij voedt in zelfconsumptie de woning om dure netstroom te vermijden.", "The battery powers the house in self-consumption to avoid expensive grid power.");
    case "full_speed_discharge":
      return tr("De batterij ontlaadt nu op volle snelheid.", "The battery is discharging at full speed now.");
  }
}

function benefitOrSafetySentence(reason: DecisionReason): string {
  const safety = reason.safety_constraint;
  // Safety-first: paused / failsafe / explicit safety message without a positive € benefit.
  const benefitEur = reason.expected_benefit?.eur;
  const hasPositiveBenefit =
    typeof benefitEur === "number" && Number.isFinite(benefitEur) && benefitEur > 0;

  if (safety.action === "paused" || reason.gates.failsafe) {
    return tr("Dit gaat om veiligheid, niet om besparing.", "This is about safety, not savings.");
  }
  if (hasPositiveBenefit) {
    return tr(`Verwacht voordeel ≈ ${eur(benefitEur)}.`, `Expected benefit ≈ ${eur(benefitEur)}.`);
  }
  // Honest when the plan carries no positive arbitrage estimate.
  return tr("Dit gaat om veiligheid.", "This is about safety.");
}

function safetyCode(reason: DecisionReason): string | null {
  return reason.safety_constraint.code || reason.gates.validator_code || null;
}

/** Paused / degraded waarom sentences (#85 slice 2) — 1–2 sentences. */
function pausedWhy(reason: DecisionReason, dryRun: boolean): string {
  const code = safetyCode(reason);
  if (code === "power_exceeds_capability") {
    return powerExceedsWhy();
  }
  if (code === "stale_inputs" || code === "data_stale") {
    const first = dryRun
      ? tr("We zouden pauzeren omdat meetgegevens ontbreken of te oud zijn.", "We would pause because measurements are missing or too old.")
      : tr("We pauzeren omdat meetgegevens ontbreken of te oud zijn.", "We're pausing because measurements are missing or too old.");
    return `${first} ${tr("De batterij houdt haar eigen stand aan.", "The battery keeps its own mode.")}`;
  }
  // Generic validator-unsafe / failsafe pause.
  const first = dryRun
    ? tr("We zouden pauzeren omdat het plan niet veilig genoeg is.", "We would pause because the plan isn't safe enough.")
    : tr("We pauzeren omdat het plan niet veilig genoeg is.", "We're pausing because the plan isn't safe enough.");
  return `${first} ${tr("De batterij houdt haar eigen stand aan.", "The battery keeps its own mode.")}`;
}

function overrideWhy(dryRun: boolean): string {
  return dryRun
    ? tr("Je stuurt zelf bij. We zouden jouw keuze volgen in plaats van het automatische plan.", "Manual override is active. We would follow your choice instead of the automatic plan.")
    : tr("Je stuurt zelf bij. We volgen jouw keuze in plaats van het automatische plan.", "Manual override is active. We follow your choice instead of the automatic plan.");
}

/**
 * Build the homeowner "waarom" text for slice-1/2 battery actions.
 * Returns null when the action is out of scope or reason is missing.
 */
export function formatBatteryActionWhy(
  reason: DecisionReason | null | undefined,
  action: string,
  opts: { dryRun: boolean; overrideActive?: boolean },
): string | null {
  if (!reason) return null;

  const code = safetyCode(reason);

  // Criterion 5 — exact literal when known power exceedance paused the plan.
  if (code === "power_exceeds_capability" && reason.safety_constraint.action === "paused") {
    return powerExceedsWhy();
  }
  // Criterion 6 — charge-path literal only. Hold / zelfconsumptie keep their own waarom;
  // the warn is plan-scoped and must not rewrite every hour's sentence.
  if (
    code === "capability_unknown_conservative"
    && (action === "grid_charge" || action === "solar_charge")
  ) {
    return capabilityUnknownWhy(opts.dryRun, action);
  }
  // Override copy only when the override was accepted (not held by validation).
  // Checked before incomplete_prices: an accepted override still commands without a plan.
  if (
    opts.overrideActive
    && action !== "paused"
    && reason.safety_constraint.action !== "paused"
  ) {
    return overrideWhy(opts.dryRun);
  }

  // Incomplete prices: hold self-use; waarom even when action is not "paused".
  if (code === "incomplete_prices" || code === "prices_incomplete") {
    const first = opts.dryRun
      ? tr("We zouden pauzeren omdat de stroomprijzen onvolledig zijn.", "We would pause because the electricity prices are incomplete.")
      : tr("We pauzeren omdat de stroomprijzen onvolledig zijn.", "We're pausing because the electricity prices are incomplete.");
    return `${first} ${tr("Zonder actuele prijzen sturen we de batterij niet.", "Without current prices we don't steer the battery.")}`;
  }

  if (action === "paused" || reason.safety_constraint.action === "paused") {
    return pausedWhy(reason, opts.dryRun);
  }

  if (!isSlice1BatteryAction(action) && action !== "self_consume") {
    return null;
  }

  // self_consume uses the same zelfconsumptie sentence as discharge.
  const sliceAction: Slice1BatteryAction =
    action === "self_consume" ? "discharge" : (action as Slice1BatteryAction);

  const first = actionSentence(sliceAction, opts.dryRun, reason);
  const second = benefitOrSafetySentence(reason);
  return `${first} ${second}`;
}
