import { describe, expect, it } from "vitest";

import { adoptBody, parseTonight, shouldOfferAdopt } from "./ReserveTonight";

describe("parseTonight", () => {
  it("accepts a valid adoption", () => {
    expect(parseTonight({ soc_pct: 62, until: "2026-12-09T07:40:00+00:00", set_at: "x" })).toEqual({
      soc_pct: 62,
      until: "2026-12-09T07:40:00+00:00",
      set_at: "x",
    });
  });
  it("treats null and malformed values as none", () => {
    expect(parseTonight(null)).toBeNull();
    expect(parseTonight({ soc_pct: "62", until: "2026-12-09T07:40:00Z" })).toBeNull();
    expect(parseTonight({ soc_pct: Number.NaN, until: "2026-12-09T07:40:00Z" })).toBeNull();
    expect(parseTonight({ soc_pct: 62, until: "not a date" })).toBeNull();
  });
});

describe("shouldOfferAdopt", () => {
  it("offers only when the advice changes tonight's plan and nothing is adopted yet", () => {
    expect(shouldOfferAdopt(62, 80, null)).toBe(true);
    expect(shouldOfferAdopt(80.2, 79.9, null)).toBe(false);
    expect(shouldOfferAdopt(62, 80, { soc_pct: 62, until: "2026-12-09T07:40:00Z" })).toBe(false);
  });
});

describe("adoptBody", () => {
  it("sends the advised SoC rounded to one decimal", () => {
    expect(adoptBody(61.94)).toEqual({ soc_pct: 61.9 });
  });
});
