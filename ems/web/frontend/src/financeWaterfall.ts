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

export type Bar = { left: number; width: number };

export type WaterfallBars = {
  baseline: Bar;
  steps: Bar[];
  paid: Bar;
  /** Position of €0 on the axis (%), > 0 when any value runs below zero (net export credit). */
  zero: number;
};

/** Bar geometry (% of the track) on ONE signed axis covering every running total, so negative
 * bills (net export credit) sit left of €0 and no bar can leave its track. */
export function waterfallBars(w: Waterfall): WaterfallBars {
  const points = [0, w.baseline, w.gridCost + w.wear];
  let running = w.baseline;
  for (const s of w.steps) {
    running -= s.eur;
    points.push(running);
  }
  const lo = Math.min(...points);
  const hi = Math.max(...points);
  const span = Math.max(hi - lo, 0.01);
  const pos = (v: number) => ((v - lo) / span) * 100;
  const between = (a: number, b: number): Bar => {
    const left = pos(Math.min(a, b));
    const width = Math.max(1, pos(Math.max(a, b)) - left);
    return { left: Math.min(left, 100 - width), width };
  };
  running = w.baseline;
  const steps = w.steps.map((s) => {
    const before = running;
    running -= s.eur;
    return between(before, running);
  });
  return {
    baseline: between(0, w.baseline),
    steps,
    paid: between(0, w.gridCost + w.wear),
    zero: pos(0),
  };
}
