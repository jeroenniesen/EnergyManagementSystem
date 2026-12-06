import { describe, expect, it } from "vitest";

import { barScale, buildWaterfall } from "./financeWaterfall";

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

  it("scales bars against the larger bill and clamps", () => {
    const scale = barScale(buildWaterfall(base)!);
    expect(scale(60)).toBe(100);
    expect(scale(30)).toBe(50);
    expect(scale(-6)).toBe(10);
    expect(scale(1000)).toBe(100);
  });
});
