// Money-first Home card (UX review PR 3): "this month so far" as the first number, with the pace,
// yesterday as an anchor and today's plan estimate. Fetches its own data on a slow cadence
// (finance is rolled up per day — no need to follow the 10 s dashboard poll).
import { useEffect, useState } from "react";

import { apiFetch } from "./auth";
import { eur } from "./format";
import { localized } from "./i18n";
import { buildMoneySummary, type FinanceTotals, type MoneySummary } from "./moneySummary";

const REFRESH_MS = 5 * 60 * 1000;

const T = localized({
  nl: {
    aria: "Wat het je oplevert",
    label: "Deze maand tot nu",
    saved: (v: string) => `${v} bespaard`,
    noneYet: "Bedragen verschijnen zodra er een dag met prijzen is vastgelegd.",
    pace: (v: string) => `Op koers voor ±${v} deze maand`,
    yesterday: (v: string) => `Gisteren ${v}`,
    expected: (v: string) => `Vandaag verwacht ≈ ${v}`,
    estimate: "schatting",
    days: (n: number) => `${n} ${n === 1 ? "dag" : "dagen"} gemeten`,
    open: "Bekijk wat het kostte en opleverde",
    title: "Gemeten besparing ten opzichte van hetzelfde huis zonder batterij, na slijtage.",
  },
  en: {
    aria: "What it earns you",
    label: "This month so far",
    saved: (v: string) => `${v} saved`,
    noneYet: "Amounts appear once a day of prices has been recorded.",
    pace: (v: string) => `On pace for ±${v} this month`,
    yesterday: (v: string) => `Yesterday ${v}`,
    expected: (v: string) => `Expected today ≈ ${v}`,
    estimate: "estimate",
    days: (n: number) => `${n} ${n === 1 ? "day" : "days"} measured`,
    open: "See what it cost and saved",
    title: "Measured savings compared with the same home without a battery, after wear.",
  },
});

function ymd(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

async function getTotals(url: string): Promise<FinanceTotals | null> {
  const r = await apiFetch(url);
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  const v = (await r.json()) as { totals?: FinanceTotals };
  return v?.totals ?? null;
}

export function useMoneySummary(): MoneySummary | null {
  const [summary, setSummary] = useState<MoneySummary | null>(null);
  useEffect(() => {
    let alive = true;
    async function load() {
      const now = new Date();
      const yesterday = new Date(now);
      yesterday.setDate(now.getDate() - 1);
      try {
        const [month, yday, savings] = await Promise.all([
          getTotals(`/api/finance?period=month&date=${ymd(now)}`),
          getTotals(`/api/finance?period=day&date=${ymd(yesterday)}`).catch(() => null),
          apiFetch("/api/savings")
            .then((r) => (r.ok ? r.json() : null))
            .catch(() => null) as Promise<{ today_eur?: number | null } | null>,
        ]);
        if (alive) {
          setSummary(buildMoneySummary({ month, yesterday: yday, expectedToday: savings?.today_eur, now }));
        }
      } catch {
        /* keep the last known summary; a first-load failure simply hides the card */
      }
    }
    void load();
    const id = window.setInterval(load, REFRESH_MS);
    return () => {
      alive = false;
      window.clearInterval(id);
    };
  }, []);
  return summary;
}

export function MoneyCard({ summary, onOpen }: { summary: MoneySummary | null; onOpen: () => void }) {
  if (!summary) return null;
  const { monthToDate, projection, yesterday, expectedToday, daysMeasured } = summary;
  return (
    <section className="money-card" data-testid="money-card" aria-label={T.aria}>
      {/* No aria-label: the visible text is the accessible name (WCAG 2.5.3); the action hint is
          appended for screen readers only. */}
      <button type="button" className="money-card-main" onClick={onOpen} title={T.title}
        data-testid="money-card-open">
        <span className="money-card-label">{T.label}</span>
        {monthToDate == null ? (
          <span className="money-card-none" data-testid="money-card-none">{T.noneYet}</span>
        ) : (
          <span className={`money-card-value${monthToDate >= 0 ? " is-good" : ""}`} data-testid="money-card-mtd">
            {T.saved(eur(monthToDate))}
          </span>
        )}
        {monthToDate != null && daysMeasured > 0 && (
          <span className="money-card-days">{T.days(daysMeasured)}</span>
        )}
        <span className="sr-only">{T.open}</span>
      </button>
      <ul className="money-card-facts">
        {projection != null && (
          <li data-testid="money-card-pace">{T.pace(eur(Math.round(projection)))}</li>
        )}
        {yesterday != null && <li data-testid="money-card-yesterday">{T.yesterday(eur(yesterday))}</li>}
        {expectedToday != null && expectedToday > 0 && (
          <li data-testid="money-card-expected">
            {T.expected(eur(expectedToday))} <span className="badge badge-muted">{T.estimate}</span>
          </li>
        )}
      </ul>
    </section>
  );
}
