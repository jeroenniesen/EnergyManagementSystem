// "Live gaan" (UX review PR 7): a guided, READ-ONLY path from watch-only to live control.
// CLAUDE.md: new control logic ships behind dry-run for a multi-day acceptance period. This module
// only classifies status and evidence — it never arms anything; every floor is still changed in
// Settings (or config.yaml). The evidence is a REPLAY of the current settings over recorded days
// (/api/counterfactual), not a log of dry-run decisions — the copy must say so, and it is a
// supporting signal next to the dry-run period, never a replacement for it.
import { localized } from "./i18n";
import type { LiveWritingStatus } from "./topbarChips";

// unknown  — status not loaded / unreachable: assert nothing.
// watching — Watch only (dry_run) is on.
// blocked  — Watch only is off but the server still doesn't write (safety not ready, restart
//            pending, …): the server's dry_run_reason says why.
export type GoLiveStage = "unknown" | "demo" | "watching" | "blocked" | "starting" | "live";

/** Days of replayed comparison we want before suggesting the switch (multi-day acceptance). */
export const ACCEPTANCE_DAYS = 7;

/** Below a cent the plan is "about the same" as AUTO — never a gain, never a loss. */
export const MIN_GAIN_EUR = 0.005;

export type Direction = "more" | "less" | "same";

export function direction(v: number): Direction {
  if (v >= MIN_GAIN_EUR) return "more";
  if (v <= -MIN_GAIN_EUR) return "less";
  return "same";
}

/** Causes a resident can clear from the UI (Settings) — only these get a Home nudge. */
const UI_CAUSES = new Set(["settings_dry_run", "unarmed"]);

export function goLiveStage(status: LiveWritingStatus | null | undefined): GoLiveStage {
  if (!status) return "unknown";
  const mode = status.dev_mode ?? "";
  if (mode === "mock" || mode === "replay" || status.dry_run_cause === "mock") return "demo";
  if (status.live_writing_state === "yes" && status.live_writing === true) return "live";
  if (status.live_writing_state === "starting") return "starting";
  if (status.dry_run === true || UI_CAUSES.has(status.dry_run_cause ?? "")) return "watching";
  return "blocked";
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
  /** Enough days replayed AND the plan clearly beat AUTO (≥ €0.01). */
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
    supportsLive: cf.days_used >= ACCEPTANCE_DAYS && vsAuto != null && vsAuto >= MIN_GAIN_EUR,
    forecastGap,
  };
}

// In-app go-live gate (GET /api/control/go-live). The SERVER enforces these checks when an admin
// turns Watch only off or control on — this page only shows them. Order and ids come from
// ems/control/go_live.py; unknown ids are shown with the server's own (English) detail.
export type GoLiveServerCheck = { id: string; ok: boolean; detail: string };

export type GoLiveServerReadiness = {
  ready: boolean;
  checks: GoLiveServerCheck[];
  blocking: string[];
  watched_hours: number;
  min_watch_hours: number;
  recommended_watch_days: number;
  host_locked: boolean;
};

export type GoLiveCheckRow = { id: string; ok: boolean; text: string };

type CheckCopy = { ok: string; fail: string };

const CHECK_COPY = localized<Record<string, CheckCopy>>({
  nl: {
    host_unlocked: {
      ok: "config.yaml vergrendelt deze computer niet.",
      fail: "config.yaml vergrendelt deze computer op alleen kijken (dev.mode mock/replay of control.dry_run: true). Haal die regels weg en herstart.",
    },
    live_devices: {
      ok: "EMS draait op je eigen meters en batterij.",
      fail: "EMS draait nog niet op je eigen meters en batterij. Rond de installatie af en herstart.",
    },
    live_prices: {
      ok: "EMS gebruikt live stroomprijzen.",
      fail: "EMS gebruikt nog geen live stroomprijzen. Kies je leverancier (bij Tibber: vul je token in) en herstart.",
    },
    battery_reachable: {
      ok: "De batterij reageert.",
      fail: "De batterij reageert nu niet.",
    },
    data_ok: {
      ok: "De meetgegevens zijn bruikbaar.",
      fail: "Er ontbreken meetgegevens of ze zijn te oud.",
    },
  },
  en: {
    host_unlocked: {
      ok: "config.yaml doesn't lock this computer.",
      fail: "config.yaml locks this computer in watch-only (dev.mode mock/replay or control.dry_run: true). Remove those lines and restart.",
    },
    live_devices: {
      ok: "EMS runs on your own meters and battery.",
      fail: "EMS isn't running on your own meters and battery yet. Finish setup and restart.",
    },
    live_prices: {
      ok: "EMS uses live power prices.",
      fail: "EMS isn't using live power prices yet. Pick your supplier (Tibber: add your token) and restart.",
    },
    battery_reachable: {
      ok: "The battery answers.",
      fail: "The battery doesn't answer right now.",
    },
    data_ok: {
      ok: "Meter data is usable.",
      fail: "Meter data is missing or too old.",
    },
  },
});

const WATCHED = localized({
  nl: {
    text: (h: number, min: number) =>
      `${Math.floor(h)} van minstens ${min} uur meegekeken op je eigen gegevens.`,
  },
  en: {
    text: (h: number, min: number) =>
      `Watched your own data for ${Math.floor(h)} of at least ${min} hours.`,
  },
});

export function goLiveCheckRows(r: GoLiveServerReadiness | null | undefined): GoLiveCheckRow[] {
  if (!r) return [];
  return r.checks.map((c) => {
    if (c.id === "watched_long_enough") {
      return { id: c.id, ok: c.ok, text: WATCHED.text(r.watched_hours, r.min_watch_hours) };
    }
    const copy = CHECK_COPY[c.id];
    return { id: c.id, ok: c.ok, text: copy ? (c.ok ? copy.ok : copy.fail) : c.detail };
  });
}
