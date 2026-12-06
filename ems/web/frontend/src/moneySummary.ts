// Money-first Home (UX review "Van inzicht naar lagere rekening", PR 3): the month-to-date figure,
// a pace projection, yesterday as an anchor and today's PLAN estimate — so the first number a
// resident sees is what the system earns them, not a battery percentage.
//
// Honesty rules (B-03b / B-100): measured and estimated figures are never mixed. Month-to-date and
// yesterday come from /api/finance (measured); "expected today" comes from /api/savings (a plan
// estimate) and is always labelled as such. A projection needs at least MIN_DAYS_FOR_PACE measured
// days, otherwise it is omitted rather than extrapolated from a single day.

export const MIN_DAYS_FOR_PACE = 3;

export type FinanceTotals = {
  saved_eur: number | null;
  grid_cost_eur?: number | null;
  days_with_data: number;
};

export type MoneySummary = {
  /** Measured € saved this month so far; null until a day of prices exists. */
  monthToDate: number | null;
  /** Measured days behind monthToDate. */
  daysMeasured: number;
  /** Linear pace to the end of the month; null when too few measured days. */
  projection: number | null;
  /** Measured € saved yesterday (null when unknown). */
  yesterday: number | null;
  /** Plan estimate for today (null when no plan / estimate). Never measured. */
  expectedToday: number | null;
};

export function daysInMonth(d: Date): number {
  return new Date(d.getFullYear(), d.getMonth() + 1, 0).getDate();
}

export function buildMoneySummary(input: {
  month: FinanceTotals | null;
  yesterday: FinanceTotals | null;
  expectedToday: number | null | undefined;
  now: Date;
}): MoneySummary {
  const mtd = input.month?.saved_eur ?? null;
  const days = input.month?.days_with_data ?? 0;
  let projection: number | null = null;
  if (mtd != null && days >= MIN_DAYS_FOR_PACE) {
    const total = daysInMonth(input.now);
    // Never project below what is already measured, and never beyond the month length.
    projection = Math.max(mtd, (mtd / days) * total);
  }
  const yesterday = input.yesterday?.saved_eur ?? null;
  const est = input.expectedToday;
  return {
    monthToDate: mtd,
    daysMeasured: days,
    projection,
    yesterday,
    expectedToday: typeof est === "number" && Number.isFinite(est) ? est : null,
  };
}
