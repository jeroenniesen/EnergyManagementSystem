import { describe, expect, it } from "vitest";

import { buildWaterfall, waterfallBars } from "./financeWaterfall";

const base = {
  baseline_cost_eur: 60,
  grid_cost_eur: 45,
  battery_cost_eur: 2,
  saved_eur: 13,
  solar_self_use_eur: 8,
  avoided_expensive_eur: 4.5,
  battery_contribution_eur: 0.5,
};

describe("buildWaterfall", () => {
  it("tells baseline → parts → paid, and the identity holds", () => {
    const w = buildWaterfall(base)!;
    expect(w.baseline).toBe(60);
    expect(w.steps.map((s) => s.key)).toEqual(["solar", "shifted", "other"]);
    const partsSum = w.steps.reduce((a, s) => a + s.eur, 0);
    expect(partsSum).toBeCloseTo(w.saved, 6);
    expect(w.baseline - w.saved).toBeCloseTo(w.gridCost + w.wear, 6);
  });

  it("drops near-zero parts but keeps negative ones visible", () => {
    const w = buildWaterfall({ ...base, battery_contribution_eur: 0.001, avoided_expensive_eur: -1 })!;
    expect(w.steps.map((s) => s.key)).toEqual(["solar", "shifted"]);
    expect(w.steps[1].eur).toBe(-1);
  });

  it("returns null when the story can't be told honestly", () => {
    expect(buildWaterfall({ ...base, saved_eur: null })).toBeNull();
    expect(buildWaterfall({ ...base, baseline_cost_eur: null })).toBeNull();
    expect(buildWaterfall({ ...base, baseline_cost_eur: undefined })).toBeNull();
    expect(
      buildWaterfall({
        ...base,
        solar_self_use_eur: null,
        avoided_expensive_eur: null,
        battery_contribution_eur: null,
      }),
    ).toBeNull();
  });

  it("lays bars out on one axis for a normal (positive) bill", () => {
    const b = waterfallBars(buildWaterfall(base)!);
    expect(b.zero).toBe(0);
    expect(b.baseline).toEqual({ left: 0, width: 100 });
    // First saving runs from 60 down to 52.
    expect(b.steps[0].left).toBeCloseTo((52 / 60) * 100, 6);
    expect(b.steps[0].width).toBeCloseTo((8 / 60) * 100, 6);
    expect(b.paid.width).toBeCloseTo((47 / 60) * 100, 6);
  });

  const inside = (bar: { left: number; width: number }) =>
    bar.left >= -1e-9 && bar.left + bar.width <= 100 + 1e-9;

  it("keeps every bar inside the track with negative bills and a negative first step", () => {
    // Net export: both bills negative (credit), solar part slightly negative under net metering.
    const w = buildWaterfall({
      baseline_cost_eur: -10, grid_cost_eur: -14, battery_cost_eur: 1, saved_eur: 3,
      solar_self_use_eur: -0.5, avoided_expensive_eur: 3, battery_contribution_eur: 0.5,
    })!;
    const b = waterfallBars(w);
    expect(b.zero).toBeGreaterThan(90); // €0 at the right: everything is credit
    for (const bar of [b.baseline, b.paid, ...b.steps]) expect(inside(bar)).toBe(true);
    // A credit is drawn LEFT of €0, not as a positive bill from the left edge.
    expect(b.paid.left + b.paid.width).toBeCloseTo(b.zero, 6);
  });

  it("draws a bill that turns into a credit across €0", () => {
    const w = buildWaterfall({
      baseline_cost_eur: 2, grid_cost_eur: -3.2, battery_cost_eur: 0.2, saved_eur: 5,
      solar_self_use_eur: 1, avoided_expensive_eur: 4, battery_contribution_eur: 0,
    })!;
    const b = waterfallBars(w);
    expect(b.zero).toBeCloseTo(60, 6); // axis −3 … +2
    expect(b.baseline.left).toBeCloseTo(60, 6);
    expect(b.paid.left).toBeCloseTo(0, 6);
    expect(b.paid.width).toBeCloseTo(60, 6);
    for (const bar of [b.baseline, b.paid, ...b.steps]) expect(inside(bar)).toBe(true);
  });
});
