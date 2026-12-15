import { describe, expect, it } from "vitest";

import { buildMoneySummary, daysInMonth, savingsTrend, type FinanceDay } from "./moneySummary";

const now = new Date(2026, 11, 6, 12, 0); // 6 Dec 2026

const days = (vals: (number | null)[]): FinanceDay[] =>
  vals.map((v, i) => ({ day: `2026-12-0${i + 1}`, saved_eur: v }));

describe("savingsTrend", () => {
  it("uses measured days, preserving losses and ignoring future dates", () => {
    expect(savingsTrend(days([1, 2, -1, 0, 3, 1, null]), now)).toEqual([0, 1, 3, 2, 2, 5, 6]);
  });

  it("does not imply a continuous saving when a day or its price is missing", () => {
    expect(savingsTrend(days([2, null, 2]), now)).toBeUndefined();
    expect(savingsTrend(days([1, 2, 3]).filter((_, i) => i !== 1), now)).toBeUndefined();
  });
});

describe("buildMoneySummary", () => {
  it("projects the month pace from completed priced days only", () => {
    // 1–5 Dec complete (one without prices), 6 Dec is today (partial).
    const monthDays = [...days([1.5, 1.5, null, 1.5, 1.5]), { day: "2026-12-06", saved_eur: 0.1 }];
    const s = buildMoneySummary({
      month: { saved_eur: 6.1, days_with_data: 6 },
      monthDays,
      yesterday: { saved_eur: 1.12, days_with_data: 1 },
      expectedToday: 0.92,
      now,
    });
    expect(daysInMonth(now)).toBe(31);
    expect(s.monthToDate).toBe(6.1);
    expect(s.daysMeasured).toBe(4);
    expect(s.projection).toBeCloseTo(1.5 * 31, 6);
    expect(s.yesterday).toBe(1.12);
    expect(s.expectedToday).toBe(0.92);
  });

  it("does not let today's partial day count toward the minimum", () => {
    const monthDays = [...days([1, 1]), { day: "2026-12-06", saved_eur: 0.01 }];
    const s = buildMoneySummary({ month: { saved_eur: 2.01, days_with_data: 3 }, monthDays, yesterday: null, expectedToday: null, now });
    expect(s.daysMeasured).toBe(2);
    expect(s.projection).toBeNull();
  });

  it("hides a pace that is not positive", () => {
    const s = buildMoneySummary({
      month: { saved_eur: -0.5, days_with_data: 4 },
      monthDays: days([-0.2, -0.1, -0.1, -0.1]),
      yesterday: null,
      expectedToday: null,
      now,
    });
    expect(s.projection).toBeNull();
  });

  it("is honest when nothing is measured yet", () => {
    const s = buildMoneySummary({ month: { saved_eur: null, days_with_data: 0 }, yesterday: null, expectedToday: Number.NaN, now });
    expect(s.monthToDate).toBeNull();
    expect(s.projection).toBeNull();
    expect(s.expectedToday).toBeNull();
  });
});
