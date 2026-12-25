// Money-first Home card (UX review PR 3): "this month so far" as the first number, with the pace,
// yesterday as an anchor and today's plan estimate. Fetches its own data on a slow cadence
// (finance is rolled up per day — no need to follow the 10 s dashboard poll).
import { useEffect, useState } from "react";

import { apiFetch } from "./auth";
import { eur } from "./format";
import { localized } from "./i18n";
import { buildMoneySummary, savingsTrend, type FinanceDay, type FinanceTotals, type MoneySummary } from "./moneySummary";
import { pollVisible } from "./pollVisible";

const REFRESH_MS = 5 * 60 * 1000;

const T = localized({
  nl: {
    aria: "Wat het je oplevert",
    label: "Deze maand tot nu",
    saved: (v: string) => `${v} bespaard`,
    noBenefit: "Nog geen voordeel deze maand",
    noBenefitTitle: (v: string) => `Gemeten tot nu: ${v} — slijtage en inkoop wegen nog zwaarder dan de besparing.`,
    yesterdayNone: "Gisteren geen voordeel",
    noneYet: "Bedragen verschijnen zodra er een dag met prijzen is vastgelegd.",
    pace: (v: string) => `Op koers voor ±${v} deze maand`,
    yesterday: (v: string) => `Gisteren ${v}`,
    expected: (v: string) => `Geschat prijsvoordeel ≈ ${v}`,
    estimate: "schatting",
    days: (n: number) => `${n} ${n === 1 ? "dag" : "dagen"} gemeten`,
    open: "Bekijk wat het kostte en opleverde",
    title: "Gemeten besparing ten opzichte van hetzelfde huis zonder batterij, na slijtage.",
  },
  en: {
    aria: "What it earns you",
    label: "This month so far",
    saved: (v: string) => `${v} saved`,
    noBenefit: "No benefit yet this month",
    noBenefitTitle: (v: string) => `Measured so far: ${v} — wear and purchases still outweigh the savings.`,
    yesterdayNone: "No benefit yesterday",
    noneYet: "Amounts appear once a day of prices has been recorded.",
    pace: (v: string) => `On pace for ±${v} this month`,
    yesterday: (v: string) => `Yesterday ${v}`,
    expected: (v: string) => `Estimated price benefit ≈ ${v}`,
    estimate: "estimate",
    days: (n: number) => `${n} ${n === 1 ? "day" : "days"} measured`,
    open: "See what it cost and saved",
    title: "Measured savings compared with the same home without a battery, after wear.",
  },
});

function ymd(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

type FinanceResp = { outlook?: { projection_eur: number | null; days_used: number }; totals?: FinanceTotals; days?: FinanceDay[] };

async function getFinance(url: string): Promise<FinanceResp> {
  const r = await apiFetch(url);
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return (await r.json()) as FinanceResp;
}

export type MoneyState = MoneySummary & { monthKnown: boolean; trend?: number[] };

function SavingsTrend({ points }: { points: number[] }) {
  const min = Math.min(...points);
  const span = Math.max(.01, Math.max(...points) - min);
  const line = points.map((value, i) =>
    `${i * 100 / (points.length - 1)},${38 - 36 * (value - min) / span}`).join(" ");
  return (
    <svg className="savings-trend" viewBox="0 0 100 40" aria-hidden="true" focusable="false">
      <polygon points={`0,40 ${line} 100,40`} fill="currentColor" opacity=".14" />
      <polyline points={line} fill="none" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" />
    </svg>
  );
}

export function useMoneySummary(enabled: boolean): MoneyState | null {
  const [summary, setSummary] = useState<MoneyState | null>(null);
  useEffect(() => {
    if (!enabled) {
      setSummary(null);
      return;
    }
    let alive = true;
    async function load() {
      const now = new Date();
      const yesterday = new Date(now);
      yesterday.setDate(now.getDate() - 1);
      // Each source settles on its own: a failed month call must not throw away the plan
      // estimate (hero + savings tile use it) or yesterday's figure.
      const [month, yday, savings] = await Promise.allSettled([
        getFinance(`/api/finance?period=month&date=${ymd(now)}`),
        getFinance(`/api/finance?period=day&date=${ymd(yesterday)}`),
        apiFetch("/api/savings").then((r) => (r.ok ? r.json() : null)) as Promise<
          { today_eur?: number | null } | null
        >,
      ]);
      if (!alive) return;
      const ok = <T,>(r: PromiseSettledResult<T>): T | null => (r.status === "fulfilled" ? r.value : null);
      setSummary((prev) => {
        const m = ok(month);
        // Month failed on a refresh: keep the last known month figures rather than blanking.
        const next = buildMoneySummary({
          month: m?.totals ?? null,
          monthDays: m?.days ?? null,
          yesterday: ok(yday)?.totals ?? null,
          expectedToday: ok(savings)?.today_eur,
          now,
        });
        if (m?.outlook) {
          const pace = m.outlook.projection_eur;
          next.projection = pace != null && pace > 0 ? pace : null;
          next.daysMeasured = m.outlook.days_used;
        }
        if (m == null && prev) {
          return { ...next, monthToDate: prev.monthToDate, daysMeasured: prev.daysMeasured, projection: prev.projection, monthKnown: prev.monthKnown, trend: prev.trend };
        }
        return { ...next, monthKnown: m != null, trend: savingsTrend(m?.days, now) };
      });
    }
    const stop = pollVisible(load, REFRESH_MS);
    return () => {
      alive = false;
      stop();
    };
  }, [enabled]);
  return summary;
}

export function MoneyCard({ summary, onOpen }: { summary: MoneyState | null; onOpen: () => void }) {
  // The card needs the measured month; the plan estimate alone is shown by the hero/tile instead.
  if (!summary || !summary.monthKnown) return null;
  const { monthToDate, projection, yesterday, expectedToday, daysMeasured } = summary;
  // B-100 calm framing: ≤ €0 is "no benefit yet", never "−€0.40 saved".
  const noBenefit = monthToDate != null && monthToDate <= 0;
  return (
    <section className="money-card" data-testid="money-card" aria-label={T.aria}>
      {/* No aria-label: the visible text is the accessible name (WCAG 2.5.3); the action hint is
          appended for screen readers only. */}
      <button type="button" className="money-card-main" onClick={onOpen} title={T.title}
        data-testid="money-card-open">
        <span className="money-card-label">{T.label}</span>
        {monthToDate == null ? (
          <span className="money-card-none" data-testid="money-card-none">{T.noneYet}</span>
        ) : noBenefit ? (
          <span className="money-card-value is-calm" data-testid="money-card-mtd" title={T.noBenefitTitle(eur(monthToDate))}>
            {T.noBenefit}
          </span>
        ) : (
          <span className="money-card-value" data-testid="money-card-mtd">
            {T.saved(eur(monthToDate))}
          </span>
        )}
        {monthToDate != null && daysMeasured > 0 && (
          <span className="money-card-days">{T.days(daysMeasured)}</span>
        )}
        {summary.trend && monthToDate != null && !noBenefit && <SavingsTrend points={summary.trend} />}
        <span className="sr-only">{T.open}</span>
      </button>
      <ul className="money-card-facts">
        {projection != null && (
          <li data-testid="money-card-pace">{T.pace(eur(Math.round(projection)))}</li>
        )}
        {yesterday != null && (
          <li data-testid="money-card-yesterday" title={yesterday <= 0 ? eur(yesterday) : undefined}>
            {yesterday > 0 ? T.yesterday(eur(yesterday)) : T.yesterdayNone}
          </li>
        )}
        {expectedToday != null && expectedToday > 0 && (
          <li data-testid="money-card-expected">
            {T.expected(eur(expectedToday))} <span className="badge badge-muted">{T.estimate}</span>
          </li>
        )}
      </ul>
    </section>
  );
}
