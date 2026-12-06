// Bill waterfall for the Insights money section (UX review PR 4): one honest story from
// "the same home without a battery" to "what you actually paid", using only measured
// /api/finance totals. The three savings parts sum to `saved_eur` by construction
// (ems/finance.py — wear is already inside each part), so:
//   baseline − solar − shifted − other = grid cost + wear.

export type WaterfallTotals = {
  baseline_cost_eur?: number | null;
  grid_cost_eur: number | null;
  battery_cost_eur: number | null;
  saved_eur: number | null;
  solar_self_use_eur?: number | null;
  avoided_expensive_eur?: number | null;
  battery_contribution_eur?: number | null;
};

export type WaterfallStepKey = "solar" | "shifted" | "other";

export type Waterfall = {
  /** What the same home would have paid without a battery. */
  baseline: number;
  /** Savings parts, in display order; zero-ish parts are dropped. Positive = saved. */
  steps: { key: WaterfallStepKey; eur: number }[];
  /** Grid energy cost actually paid. */
  gridCost: number;
  /** Battery wear charged against the savings. */
  wear: number;
  /** Measured saving after wear (baseline − gridCost − wear). */
  saved: number;
};

const EPS = 0.005;

/** Null when the totals can't tell the full story (no prices yet, or no baseline/parts). */
export function buildWaterfall(t: WaterfallTotals): Waterfall | null {
  if (t.saved_eur == null || t.baseline_cost_eur == null || t.grid_cost_eur == null) return null;
  const parts: { key: WaterfallStepKey; eur: number | null | undefined }[] = [
    { key: "solar", eur: t.solar_self_use_eur },
    { key: "shifted", eur: t.avoided_expensive_eur },
    { key: "other", eur: t.battery_contribution_eur },
  ];
  if (parts.every((p) => p.eur == null)) return null;
  const steps = parts
    .filter((p): p is { key: WaterfallStepKey; eur: number } => p.eur != null && Math.abs(p.eur) >= EPS)
    .map((p) => ({ key: p.key, eur: p.eur }));
  return {
    baseline: t.baseline_cost_eur,
    steps,
    gridCost: t.grid_cost_eur,
    wear: t.battery_cost_eur ?? 0,
    saved: t.saved_eur,
  };
}

/** Bar geometry as % of the largest bill (baseline or actual), for a CSS-only waterfall. */
export function barScale(w: Waterfall): (eur: number) => number {
  const max = Math.max(w.baseline, w.gridCost + w.wear, 0.01);
  return (eur: number) => Math.max(0, Math.min(100, (Math.abs(eur) / max) * 100));
}
