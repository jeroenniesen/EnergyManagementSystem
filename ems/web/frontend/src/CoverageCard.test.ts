import { describe, expect, it } from "vitest";

import { coverageBar, shouldShowCoverage, type CoverageResp } from "./CoverageCard";

const ok: CoverageResp = {
  available: true,
  kind: "evening_peak",
  window_start: "2026-12-08T16:00:00Z",
  window_end: "2026-12-08T21:00:00Z",
  expected: { available: true, load_kwh: 6, battery_kwh: 4.5, grid_kwh: 1.5 },
};

describe("shouldShowCoverage", () => {
  it("shows a usable payload", () => {
    expect(shouldShowCoverage(ok)).toBe(true);
  });
  it("hides unavailable, empty or malformed payloads", () => {
    expect(shouldShowCoverage(null)).toBe(false);
    expect(shouldShowCoverage({ available: false, reason: "no_plan" })).toBe(false);
    expect(shouldShowCoverage({ ...ok, expected: { available: true, load_kwh: 0 } })).toBe(false);
    expect(shouldShowCoverage({ ...ok, expected: { available: true, load_kwh: Number.NaN } })).toBe(false);
  });
});

describe("coverageBar", () => {
  it("splits the expected load into battery and grid shares", () => {
    expect(coverageBar(ok.expected!)).toEqual({ battery: 75, grid: 25 });
  });
  it("never exceeds 100% together", () => {
    const b = coverageBar({ available: true, load_kwh: 2, battery_kwh: 1.8, grid_kwh: 1 });
    expect(b.battery + b.grid).toBeLessThanOrEqual(100);
  });
});
