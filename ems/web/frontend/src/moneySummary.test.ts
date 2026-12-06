import { describe, expect, it } from "vitest";

import { buildMoneySummary, daysInMonth } from "./moneySummary";

const now = new Date(2026, 11, 6, 12, 0); // 6 Dec 2026

describe("buildMoneySummary", () => {
  it("projects the month pace from measured days", () => {
    const s = buildMoneySummary({
      month: { saved_eur: 6.7, days_with_data: 5 },
      yesterday: { saved_eur: 1.12, days_with_data: 1 },
      expectedToday: 0.92,
      now,
    });
    expect(daysInMonth(now)).toBe(31);
    expect(s.monthToDate).toBe(6.7);
    expect(s.projection).toBeCloseTo((6.7 / 5) * 31, 6);
    expect(s.yesterday).toBe(1.12);
    expect(s.expectedToday).toBe(0.92);
  });

  it("omits the projection with too few measured days", () => {
    const s = buildMoneySummary({ month: { saved_eur: 1, days_with_data: 2 }, yesterday: null, expectedToday: null, now });
    expect(s.projection).toBeNull();
  });

  it("never projects below the measured total (negative pace)", () => {
    const s = buildMoneySummary({ month: { saved_eur: -0.5, days_with_data: 4 }, yesterday: null, expectedToday: null, now });
    expect(s.projection).toBe(-0.5);
  });

  it("is honest when nothing is measured yet", () => {
    const s = buildMoneySummary({ month: { saved_eur: null, days_with_data: 0 }, yesterday: null, expectedToday: Number.NaN, now });
    expect(s.monthToDate).toBeNull();
    expect(s.projection).toBeNull();
    expect(s.expectedToday).toBeNull();
  });
});
