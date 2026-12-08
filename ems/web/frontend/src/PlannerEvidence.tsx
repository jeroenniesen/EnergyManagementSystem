// #481 (epic #482): evidence next to the planner choice — which planner acts now (and until when
// the trial runs), the winter backtest, and today's shadow comparison of both planners on the same
// inputs. Read-only: choosing still happens in the planner.mode field above.
import { useEffect, useState } from "react";

import { apiFetch } from "./auth";
import { eur } from "./format";
import { locale, localized } from "./i18n";

export type PlannerSelection = {
  selected: string;
  acting: string;
  trial_until: string | null;
  reason: "default" | "trial" | "live" | "not_available" | "no_store" | string;
};

type OptimizerResp = {
  selection?: PlannerSelection;
  available?: boolean;
  reason?: string;
  comparison?: {
    window_slots?: number;
    rule_based?: { adjusted_eur?: number };
    optimizer?: { adjusted_eur?: number };
    optimizer_saves_eur?: number;
  };
};

const T = localized({
  nl: {
    title: "Welke planner stuurt",
    name: (m: string) => (m === "dp_optimizer" ? "DP-optimizer" : m === "rule_based" ? "Rule-based" : m),
    default: "Rule-based stuurt (standaard).",
    trial: (sel: string, until: string) =>
      `Proefperiode: ${sel} draait mee in de schaduw tot ${until}. Tot dan blijft rule-based sturen.`,
    live: (sel: string) => `${sel} stuurt. In de zomer plant rule-based (nog geen zomerbewijs).`,
    notAvailable: (sel: string) => `${sel} is nog niet beschikbaar — rule-based stuurt.`,
    noStore: (sel: string) => `${sel} kan de proefperiode niet bijhouden (geen opslag) — rule-based blijft sturen.`,
    backtestTitle: "Backtest (51 winterdagen, okt–dec 2026)",
    backtest: "Rule-based €659 · DP-optimizer €660 · perfect achteraf €659. In de winter is het verschil verwaarloosbaar.",
    shadowTitle: "Vandaag, zelfde invoer",
    shadow: (rb: string, dp: string) => `Rule-based ${rb} · DP-optimizer ${dp}`,
    saves: (v: string) => `DP-optimizer is ${v} goedkoper over dit venster.`,
    costs: (v: string) => `Rule-based is ${v} goedkoper over dit venster.`,
    equal: "Beide plannen kosten vrijwel hetzelfde over dit venster.",
    unavailable: "Schaduwvergelijking nu niet beschikbaar.",
  },
  en: {
    title: "Which planner is in control",
    name: (m: string) => (m === "dp_optimizer" ? "DP optimiser" : m === "rule_based" ? "Rule-based" : m),
    default: "Rule-based is in control (default).",
    trial: (sel: string, until: string) =>
      `Trial: ${sel} runs in shadow until ${until}. Until then rule-based stays in control.`,
    live: (sel: string) => `${sel} is in control. In summer rule-based plans (no summer evidence yet).`,
    notAvailable: (sel: string) => `${sel} isn't available yet — rule-based is in control.`,
    noStore: (sel: string) => `${sel} can't track its trial (no storage) — rule-based stays in control.`,
    backtestTitle: "Backtest (51 winter days, Oct–Dec 2026)",
    backtest: "Rule-based €659 · DP optimiser €660 · hindsight optimum €659. In winter the difference is negligible.",
    shadowTitle: "Today, same inputs",
    shadow: (rb: string, dp: string) => `Rule-based ${rb} · DP optimiser ${dp}`,
    saves: (v: string) => `The DP optimiser is ${v} cheaper over this window.`,
    costs: (v: string) => `Rule-based is ${v} cheaper over this window.`,
    equal: "Both plans cost about the same over this window.",
    unavailable: "Shadow comparison not available right now.",
  },
});

/** One honest sentence about who is in control. */
export function selectionText(sel: PlannerSelection | undefined, fmtTime: (iso: string) => string): string {
  if (!sel || sel.reason === "default") return T.default;
  const name = T.name(sel.selected);
  if (sel.reason === "trial" && sel.trial_until) return T.trial(name, fmtTime(sel.trial_until));
  if (sel.reason === "live") return T.live(name);
  if (sel.reason === "no_store") return T.noStore(name);
  return T.notAvailable(name);
}

/** Verdict on the shadow comparison; differences under one cent count as equal. */
export function shadowVerdict(savesEur: number | undefined): string | null {
  if (typeof savesEur !== "number" || !Number.isFinite(savesEur)) return null;
  if (Math.abs(savesEur) < 0.01) return T.equal;
  return savesEur > 0 ? T.saves(eur(savesEur)) : T.costs(eur(-savesEur));
}

function fmtTime(iso: string): string {
  return new Date(iso).toLocaleString(locale(), { weekday: "short", hour: "2-digit", minute: "2-digit" });
}

export function PlannerEvidence() {
  const [data, setData] = useState<OptimizerResp | null>(null);
  useEffect(() => {
    let alive = true;
    apiFetch("/api/advisor/optimizer")
      .then((r) => (r.ok ? r.json() : null))
      .then((v: OptimizerResp | null) => {
        if (alive) setData(v);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, []);

  const c = data?.comparison;
  const rb = c?.rule_based?.adjusted_eur;
  const dp = c?.optimizer?.adjusted_eur;
  const verdict = shadowVerdict(c?.optimizer_saves_eur);
  return (
    <div className="advisor-hint" data-testid="planner-evidence">
      <p data-testid="planner-evidence-selection">
        <strong>{T.title}:</strong> {selectionText(data?.selection, fmtTime)}
      </p>
      <p data-testid="planner-evidence-backtest">
        <strong>{T.backtestTitle}:</strong> {T.backtest}
      </p>
      <p data-testid="planner-evidence-shadow">
        <strong>{T.shadowTitle}:</strong>{" "}
        {data?.available && typeof rb === "number" && typeof dp === "number"
          ? `${T.shadow(eur(rb), eur(dp))}. ${verdict ?? ""}`
          : T.unavailable}
      </p>
    </div>
  );
}
