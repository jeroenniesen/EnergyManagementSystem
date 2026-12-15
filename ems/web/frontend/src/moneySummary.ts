// Money-first Home (UX review "Van inzicht naar lagere rekening", PR 3): the month-to-date figure,
// a pace projection, yesterday as an anchor and today's PLAN estimate — so the first number a
// resident sees is what the system earns them, not a battery percentage.
//
// Honesty rules (B-03b / B-100): measured and estimated figures are never mixed. Month-to-date and
// yesterday come from /api/finance (measured); "expected today" comes from /api/savings (a plan
// estimate) and is always labelled as such. The pace uses only COMPLETED days that carry a €
// figure (today's partial day and price-less days would drag it down); it needs at least
// MIN_DAYS_FOR_PACE of them and is only shown when positive.

export const MIN_DAYS_FOR_PACE = 3;

export type FinanceTotals = {
  saved_eur: number | null;
  grid_cost_eur?: number | null;
  days_with_data: number;
};

/** Per-day rows from /api/finance (only what the pace needs). */
export type FinanceDay = { day: string; saved_eur: number | null };

export type MoneySummary = {
  /** Measured € saved this month so far; null until a day of prices exists. */
  monthToDate: number | null;
  /** Completed days with a € figure this month (today's partial day excluded). */
  daysMeasured: number;
  /** Linear pace to the end of the month; null when too few completed days or not positive. */
  projection: number | null;
  /** Measured € saved yesterday (null when unknown). */
  yesterday: number | null;
  /** Plan estimate for today (null when no plan / estimate). Never measured. */
  expectedToday: number | null;
};

export function daysInMonth(d: Date): number {
  return new Date(d.getFullYear(), d.getMonth() + 1, 0).getDate();
}

function ymd(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

// Only draw a cumulative line for a continuous series. A missing day is not zero.
export function savingsTrend(days: FinanceDay[] | undefined, now: Date) {
  const today = ymd(now);
  const rows = days?.filter(row => row.day <= today);
  if (!rows || rows.length < 2) return;
  const points = [0];
  for (const [index, row] of rows.entries()) {
    if (row.saved_eur == null || !Number.isFinite(row.saved_eur)
      || row.day !== ymd(new Date(now.getFullYear(), now.getMonth(), index + 1))) return;
    points.push(points[points.length - 1] + row.saved_eur);
  }
  return points;
}

export function buildMoneySummary(input: {
  month: FinanceTotals | null;
  monthDays?: FinanceDay[] | null;
  yesterday: FinanceTotals | null;
  expectedToday: number | null | undefined;
  now: Date;
}): MoneySummary {
  const mtd = input.month?.saved_eur ?? null;
  const today = ymd(input.now);
  const full = (input.monthDays ?? []).filter(
    (d): d is { day: string; saved_eur: number } => d.day < today && d.saved_eur != null,
  );
  const days = full.length;
  let projection: number | null = null;
  if (mtd != null && days >= MIN_DAYS_FOR_PACE) {
    const perDay = full.reduce((a, d) => a + d.saved_eur, 0) / days;
    // Never project below what is already measured; a pace is only a promise when positive.
    const p = Math.max(mtd, perDay * daysInMonth(input.now));
    projection = p > 0 ? p : null;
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
