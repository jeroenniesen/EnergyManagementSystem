// "Live gaan" (UX review PR 7): a guided, READ-ONLY path from watch-only to live control.
// CLAUDE.md: new control logic ships behind dry-run for a multi-day acceptance period, and only
// goes live after comparing plan vs. actual. This module only classifies status and evidence —
// it never arms anything; every floor is still changed in Settings (or config.yaml).
import type { LiveWritingStatus } from "./topbarChips";

export type GoLiveStage = "demo" | "watching" | "starting" | "live";

/** Days of replayed comparison we want before suggesting the switch (multi-day acceptance). */
export const ACCEPTANCE_DAYS = 7;

/** Causes a resident can clear from the UI (Settings) — only these get a Home nudge. */
const UI_CAUSES = new Set(["settings_dry_run", "unarmed"]);

export function goLiveStage(status: LiveWritingStatus | null | undefined): GoLiveStage {
  if (!status) return "watching";
  const mode = status.dev_mode ?? "";
  if (mode === "mock" || mode === "replay" || status.dry_run_cause === "mock") return "demo";
  if (status.live_writing_state === "yes" && status.live_writing === true) return "live";
  if (status.live_writing_state === "starting") return "starting";
  return "watching";
}

export function shouldNudgeGoLive(status: LiveWritingStatus | null | undefined): boolean {
  return goLiveStage(status) === "watching" && UI_CAUSES.has(status?.dry_run_cause ?? "");
}

export type Counterfactual = {
  days_used: number;
  days_missing_forecast?: number;
  deltas: { planner_vs_no_battery: number | null; planner_vs_auto: number | null };
};

export type DryRunEvidence = {
  daysUsed: number;
  /** € the plan would have saved vs the battery's own AUTO mode (simulation). */
  vsAuto: number | null;
  /** € vs the same home without a battery (simulation). */
  vsNone: number | null;
  /** Enough days compared AND the plan beat (or matched) AUTO: the evidence supports going live. */
  supportsLive: boolean;
  forecastGap: boolean;
};

export function dryRunEvidence(cf: Counterfactual | null | undefined): DryRunEvidence | null {
  if (!cf) return null;
  const forecastGap = cf.days_used === 0 && (cf.days_missing_forecast ?? 0) > 0;
  const vsAuto = cf.days_used > 0 ? cf.deltas.planner_vs_auto : null;
  const vsNone = cf.days_used > 0 ? cf.deltas.planner_vs_no_battery : null;
  return {
    daysUsed: cf.days_used,
    vsAuto,
    vsNone,
    supportsLive: cf.days_used >= ACCEPTANCE_DAYS && vsAuto != null && vsAuto >= 0,
    forecastGap,
  };
}
