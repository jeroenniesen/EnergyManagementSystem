// B-96: hero synthesis is one plain-language sentence + the act-line.
// Planner jargon (break-even, raw self-consumption:…, EV-load operator prose) stays under
// Waarom? / DecisionReasonDetails — never in the hero body.
// B-98: Dutch-first calm fallback via labels.ts.
// B-98 fix: raw English story/reason text stays out of the hero the same way jargon does —
// prefer Dutch HOME_HERO on-track / behind / fallback phrasing.

import { currentLang } from "./i18n";
import { eur } from "./format";
import { HOME_ACT, HOME_HERO } from "./labels";

/** The backend's own fail-safe text (DecisionReason.safety_constraint.message) — fixed Dutch,
 * independent of the UI language; matched here, then shown as the localized HOME_ACT label. */
const BACKEND_PRICE_FALLBACK = "Geen live Tibber — inkopen uit (fail-safe)";

/** Operator / planner-internal copy that must not appear in the hero synthesis. */
export function isPlannerJargon(text: string): boolean {
  const t = text.trim();
  if (!t) return false;
  if (/\bbreak-even\b/i.test(t)) return true;
  if (/\bself-consumption\s*:/i.test(t)) return true;
  if (/\bdischarge\s*:/i.test(t)) return true;
  if (/\bno-trade\s*:/i.test(t)) return true;
  if (/\bEV load expected\b/i.test(t)) return true;
  // Price-comparison operator form: "€0.45/kWh > …" / "< break-even"
  if (/€\s*[\d.]+\s*\/\s*kWh\s*[<>]/i.test(t)) return true;
  return false;
}

/** Strip trailing punctuation the same way pickPlain always has. */
function stripTrail(text: string): string {
  return text.replace(/[.\s]+$/, "").trim();
}

/**
 * Map known English API / story phrases to Dutch hero lines.
 * Unmapped English returns null so the caller falls through to HOME_HERO.fallback.
 */
export function localizeHeroPhrase(candidate: string | null | undefined): string | null {
  if (!candidate) return null;
  const trimmed = stripTrail(candidate);
  if (!trimmed || isPlannerJargon(trimmed)) return null;

  const lower = trimmed.toLowerCase();

  // Already the Dutch calm fallback (with or without period).
  if (lower === stripTrail(HOME_HERO.fallback).toLowerCase()) {
    return stripTrail(HOME_HERO.fallback);
  }
  if (lower === stripTrail(HOME_HERO.onTrack).toLowerCase()) {
    return stripTrail(HOME_HERO.onTrack);
  }
  if (lower === stripTrail(HOME_HERO.behind).toLowerCase()) {
    return stripTrail(HOME_HERO.behind);
  }
  if (lower === stripTrail(HOME_HERO.runningTonight).toLowerCase()) {
    return stripTrail(HOME_HERO.runningTonight);
  }

  // English on-track / behind story messages from energy-story.
  if (/^on track\b/i.test(trimmed)) return stripTrail(HOME_HERO.onTrack);
  if (/^short of\b/i.test(trimmed)) return stripTrail(HOME_HERO.behind);
  // Behind + grid top-up planned (api.py on_track when grid_charge_kwh > 0).
  if (/^behind the\b/i.test(trimmed)) return stripTrail(HOME_HERO.behind);

  // Plain battery-plan current_reason (EN) → Dutch fallback.
  if (/^battery is following the current plan\b/i.test(trimmed)) {
    return stripTrail(HOME_HERO.fallback);
  }
  if (/^running the house on your battery\b/i.test(trimmed)) {
    return stripTrail(HOME_HERO.runningTonight);
  }

  if (lower === BACKEND_PRICE_FALLBACK.toLowerCase() || lower === HOME_ACT.priceFallback.toLowerCase()) {
    return HOME_ACT.priceFallback;
  }

  // English UI: the API's own English copy is already in the right language — pass it through
  // (planner jargon was filtered above). Dutch UI keeps failing closed below.
  if (currentLang() === "en") return trimmed;

  // Fail closed: unmapped English (and unknown copy) never enters the hero fold.
  // Do not treat unknown strings as "already Dutch" — fall through to HOME_HERO.fallback.
  return null;
}

/**
 * One human sentence for the merged hero.
 * Preference: Dutch on-track → Dutch live reason → Dutch score → calm fallback.
 * Never joins fragments with middots — that rebuilt the pre-B-96 text wall.
 * Never surfaces raw English API story/reason text in the fold (B-98 fix).
 */
export function buildHeroSynthesis(opts: {
  currentReason?: string | null;
  onTrackMessage?: string | null;
  scoreSummary?: string | null;
  priceFallback?: boolean;
  /** Plan estimate for today (money-first Home); only enriches the calm fallback. */
  expectedTodayEur?: number | null;
}): string {
  if (opts.priceFallback) {
    return HOME_ACT.priceFallback;
  }
  const line =
    localizeHeroPhrase(opts.onTrackMessage) ??
    localizeHeroPhrase(opts.currentReason) ??
    localizeHeroPhrase(opts.scoreSummary) ??
    HOME_HERO.fallback;
  const est = opts.expectedTodayEur;
  if (
    stripTrail(line) === stripTrail(HOME_HERO.fallback) &&
    est != null && Number.isFinite(est) && est > 0
  ) {
    return HOME_HERO.fallbackWithBenefit(eur(est));
  }
  return line;
}
