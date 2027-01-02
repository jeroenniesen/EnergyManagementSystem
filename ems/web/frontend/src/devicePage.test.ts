import { describe, expect, it } from "vitest";
import { choices, expectedLimits, typed } from "./devicePageRules";

describe("the page of one device", () => {
  it("keeps a value that is not among the usual ones", () => {
    expect(choices([5, 10, 20], 12)).toEqual([5, 10, 12, 20]);
    expect(choices([5, 10, 20], 10, 8, 15)).toEqual([10]);
    expect(choices([1, 2], undefined)).toEqual([1, 2]);
  });
  it("reads a comma and refuses nonsense", () => {
    expect(typed("3,2", 0.5, 30)).toBe(3.2);
    expect(typed("40", 0.5, 30)).toBeUndefined();
    expect(typed("")).toBeUndefined();
    expect(typed("5.400")).toBe(5400);
    expect(typed("12.400,50")).toBe(12400.5);
    expect(typed("10,8")).toBe(10.8);
    expect(typed("0,125")).toBe(0.125);
    expect(typed("3 kWp")).toBeUndefined();
  });
  it("sends what it knew about the limits, and null for one nobody chose", () => {
    const values = { "control.grid_fuse": "3x25", "control.grid_limit_w": 17250, "ev.circuit_a": 0 };
    expect(JSON.parse(expectedLimits("control.grid_fuse", values, ["control.grid_fuse", "control.grid_limit_w"])!))
      .toEqual({ "control.grid_fuse": "3x25", "control.grid_limit_w": 17250, "ev.circuit_a": null });
    expect(expectedLimits("site.kwp", values, [])).toBeUndefined();
  });
});
