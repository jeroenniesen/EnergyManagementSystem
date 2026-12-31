// What the window cost and saved (spec 2026-07-03 B / B-36 #80 / #131): measured grid cost,
// battery wear, and the € saved vs the no-battery baseline — from /api/finance (recorded samples +
// stored prices, never the plan). #131 adds a per-request "gesimuleerd" tile: EMS vs the battery's
// own AUTO default over the last 90 days (never stored). Honest by construction: totals are absent
// until price history exists, days without figures are chart gaps (never €0), and a coverage caveat
// names price/sample holes. Negative vs-AUTO outcomes stay visible.
// UX review PR 4: the section leads Insights with ONE headline (saved vs the same home without a
// battery) and a bill waterfall (without battery → savings parts → what you paid); other
// comparisons (vs the battery's own default) sit under "More comparisons". Bilingual (nl/en).
import { useEffect, useState } from "react";

import type { Outlook } from "./ResidentViews";
import { apiFetch } from "./auth";
import { buildWaterfall, waterfallBars, type Waterfall, type WaterfallStepKey } from "./financeWaterfall";
import { eur } from "./format";
import { locale, localized, tr } from "./i18n";

type DayFin = {
  export_basis?: string;
  day: string;
  has_data: boolean;
  price_coverage: number;
  sample_coverage?: number;
  grid_cost_eur: number | null;
  battery_cost_eur: number | null;
  baseline_cost_eur: number | null;
  saved_eur: number | null;
  solar_self_use_eur?: number | null;
  avoided_expensive_eur?: number | null;
  battery_contribution_eur?: number | null;
  grid_import_kwh: number;
  grid_export_kwh: number;
  /** F-48: no rollup yet, or sample coverage below 95%. */
  provisional?: boolean;
};

type VsAuto = {
  saved_eur: number;
  auto_cost_eur?: number | null;
  days_simulated?: number;
  days_window?: number;
  label: string;
  note?: string;
};

export type FinResp = {
  outlook?: Outlook;
  period: string;
  label: string;
  partial: boolean;
  days: DayFin[];
  totals: {
    grid_cost_eur: number | null;
    battery_cost_eur: number | null;
    saved_eur: number | null;
    baseline_cost_eur?: number | null;
    solar_self_use_eur?: number | null;
    avoided_expensive_eur?: number | null;
    battery_contribution_eur?: number | null;
    days_with_prices: number;
    days_with_data: number;
    days_with_coverage_gap?: number;
    days_without_data?: number;
  };
  vs_auto?: VsAuto | null;
};

const T = localized({
  nl: {
    title: (soFar: boolean) => `Wat het kostte en opleverde${soFar ? " (tot nu toe)" : ""}`,
    loadError: "Geldhistorie kon niet worden geladen. De energiescores hieronder zijn nog beschikbaar.",
    noPrices:
      "Nog geen prijshistorie vastgelegd — bedragen verschijnen zodra de app een dag prijzen naast je meterdata heeft opgeslagen.",
    saved: "bespaard — gemeten, na slijtage",
    baseline: "Vergeleken met hetzelfde huis zonder batterij.",
    gridCost: "stroomkosten (netto)",
    wear: "batterijslijtage",
    wfTitle: "Zo is je besparing opgebouwd",
    wfAria: "Van wat je zonder batterij had betaald naar wat je betaalde",
    wfBaseline: "Zonder batterij had je betaald",
    wfStep: {
      solar: "Eigen zonnestroom later gebruikt",
      shifted: "Niet ingekocht in dure uren",
      other: "Overige batterijbijdrage",
    } as Record<WaterfallStepKey, string>,
    wfPaid: "Wat je betaalde",
    wfPower: (v: string) => `stroom ${v}`,
    wfWear: (v: string) => `slijtage ${v}`,
    more: "Meer vergelijkingen",
    vsAuto: (label: string, window: string) => `t.o.v. de standaardstand van de batterij — ${label}${window}`,
    lastDays: (n: number) => ` · laatste ${n} dagen`,
    days: (n: number) => ` · ${n} dagen`,
    chartAria: "Besparing per dag",
    tipSaved: "Bespaard",
    tipNoData: "geen data",
    tipGrid: "Net",
    tipWear: "Slijtage",
    tipStatus: "Status",
    provisional: "voorlopig",
    provisionalAria: (listed: string) =>
      `Voorlopig: ${listed}. Nog geen rollup of minder dan 95 procent meetpunten.`,
    pricesPart: (p: number, d: number) =>
      `Prijzen bekend voor ${p} van ${d} gemeten dagen — de bedragen gaan over dat deel.`,
    gapDays: (n: number) => `${n} ${n === 1 ? "dag" : "dagen"} met onvolledige prijzen of meetpunten`,
    someGaps: "sommige dagen hebben onvolledige prijzen of meetpunten",
    missingDays: (n: number) => `${n} ${n === 1 ? "dag" : "dagen"} zonder meterdata (getoond als gat)`,
    incomplete: "Sommige dagen zijn onvolledig — die bedragen gaan alleen over het gemeten deel.",
    coverageGap: (bits: string) => `Dekking onvolledig: ${bits}. Ontbrekende dagen zijn gaten, geen €0.`,
    missingOnly: (n: number) => `${n} ${n === 1 ? "dag had" : "dagen hadden"} geen meterdata — getoond als gat, geen €0.`,
  },
  en: {
    title: (soFar: boolean) => `What it cost & saved${soFar ? " (so far)" : ""}`,
    loadError: "Money history could not be loaded. The energy scores below are still available.",
    noPrices:
      "No price history recorded yet — money figures start appearing after the app has stored a day of prices alongside your meter data.",
    saved: "saved — measured, after wear",
    baseline: "Compared with the same home without a battery.",
    gridCost: "power cost (net)",
    wear: "battery wear",
    wfTitle: "How your saving adds up",
    wfAria: "From what you would have paid without a battery to what you paid",
    wfBaseline: "Without a battery you would have paid",
    wfStep: {
      solar: "Your own solar used later",
      shifted: "Not bought at expensive hours",
      other: "Other battery contribution",
    } as Record<WaterfallStepKey, string>,
    wfPaid: "What you paid",
    wfPower: (v: string) => `power ${v}`,
    wfWear: (v: string) => `wear ${v}`,
    more: "More comparisons",
    vsAuto: (label: string, window: string) => `vs battery default — ${label}${window}`,
    lastDays: (n: number) => ` · last ${n} days`,
    days: (n: number) => ` · ${n} days`,
    chartAria: "Money saved per day",
    tipSaved: "Saved",
    tipNoData: "no data",
    tipGrid: "Grid",
    tipWear: "Battery wear",
    tipStatus: "Status",
    provisional: "provisional",
    provisionalAria: (listed: string) =>
      `Provisional: ${listed}. No rollup yet or fewer than 95 percent of meter samples.`,
    pricesPart: (p: number, d: number) =>
      `Prices are known for ${p} of ${d} recorded days — the € figures cover that part.`,
    gapDays: (n: number) => `${n} day${n === 1 ? "" : "s"} with incomplete prices or meter samples`,
    someGaps: "some days have incomplete prices or meter samples",
    missingDays: (n: number) => `${n} day${n === 1 ? "" : "s"} with no meter data (shown as gaps)`,
    incomplete: "Some days have incomplete coverage — those € figures cover only the measured part.",
    coverageGap: (bits: string) => `Coverage gap: ${bits}. Missing days are gaps, not €0.`,
    missingOnly: (n: number) => `${n} day${n === 1 ? "" : "s"} had no meter data — shown as gaps, not €0.`,
  },
});

const STEP_TESTID: Record<WaterfallStepKey, string> = {
  solar: "fin-solar-self-use",
  shifted: "fin-avoided-expensive",
  other: "fin-battery-contribution",
};

const BW = 720;
const BH = 150;
const BPAD = { l: 46, r: 10, t: 12, b: 20 };

function SavedBars({ days }: { days: DayFin[] }) {
  const [hover, setHover] = useState<number | null>(null);
  // Gaps stay gaps: never treat missing saved_eur as €0 when scaling the chart.
  const known = days.map((d) => d.saved_eur).filter((v): v is number => v != null);
  const maxAbs = Math.max(0.5, ...known.map(Math.abs));
  const plotW = BW - BPAD.l - BPAD.r;
  const plotH = BH - BPAD.t - BPAD.b;
  const y0 = BPAD.t + plotH / 2;
  const scale = plotH / 2 / maxAbs;
  const bw = plotW / days.length;
  const colW = Math.min(18, bw - 2);
  const label = (d: DayFin) =>
    new Date(`${d.day}T00:00:00`).toLocaleDateString(locale(), { day: "numeric", month: "short" });

  return (
    <div className="behavior-wrap">
      <svg viewBox={`0 0 ${BW} ${BH}`} className="behavior-svg" role="img"
        aria-label={T.chartAria} data-testid="fin-bars"
        onMouseLeave={() => setHover(null)}>
        <line x1={BPAD.l} x2={BW - BPAD.r} y1={y0} y2={y0} stroke="var(--line)" strokeWidth={1.4} />
        <text x={BPAD.l - 6} y={BPAD.t + 4} textAnchor="end" className="behavior-tick">
          {eur(maxAbs)}
        </text>
        <text x={BPAD.l - 6} y={BH - BPAD.b} textAnchor="end" className="behavior-tick">
          {eur(-maxAbs)}
        </text>
        {days.map((d, i) => {
          const v = d.saved_eur;
          const cx = BPAD.l + i * bw + (bw - colW) / 2;
          const h = v == null ? 0 : Math.abs(v) * scale;
          const isGap = v == null;
          return (
            <g key={d.day}
              onMouseEnter={() => setHover(i)}>
              <rect x={BPAD.l + i * bw} y={BPAD.t} width={bw} height={plotH} fill="transparent" />
              {isGap ? (
                // Explicit gap marker — not a €0 bar.
                <line
                  x1={cx + colW / 2} x2={cx + colW / 2}
                  y1={y0 - 6} y2={y0 + 6}
                  stroke="var(--muted)" strokeWidth={1.5} strokeDasharray="2 2"
                  data-testid={`fin-bar-gap-${d.day}`}
                />
              ) : h > 0.5 ? (
                <rect x={cx} y={v! >= 0 ? y0 - h : y0 + 2} width={colW}
                  height={Math.max(1, v! >= 0 ? h : h - 2)} rx={2}
                  fill={v! >= 0 ? "var(--green)" : "var(--amber)"} />
              ) : null}
              {(days.length <= 12 || i % 7 === 0) && (
                <text x={BPAD.l + i * bw + bw / 2} y={BH - 5} textAnchor="middle"
                  className="behavior-tick">
                  {label(d)}
                </text>
              )}
            </g>
          );
        })}
      </svg>
      {hover != null && days[hover] && (
        <div className="chart-tip" style={{ left: `${((BPAD.l + hover * bw + bw / 2) / BW) * 100}%` }}>
          <div className="chart-tip-title">{label(days[hover])}</div>
          <div className="chart-tip-row">{T.tipSaved}
            <span className="chart-tip-val">
              {days[hover].saved_eur == null ? T.tipNoData : eur(days[hover].saved_eur!)}
            </span>
          </div>
          {days[hover].grid_cost_eur != null && (
            <div className="chart-tip-row">{T.tipGrid}
              <span className="chart-tip-val">{eur(days[hover].grid_cost_eur!)}</span>
            </div>
          )}
          {days[hover].battery_cost_eur != null && (
            <div className="chart-tip-row">{T.tipWear}
              <span className="chart-tip-val">{eur(days[hover].battery_cost_eur!)}</span>
            </div>
          )}
          {days[hover].provisional && (
            <div className="chart-tip-row">{T.tipStatus}
              <span className="chart-tip-val">{T.provisional}</span>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function coverageCaveat(fin: FinResp): string | null {
  const t = fin.totals;
  const gapDays = t.days_with_coverage_gap ?? 0;
  const missingDays = t.days_without_data ?? 0;
  const partialPrices = t.days_with_prices > 0 && t.days_with_prices < t.days_with_data;
  // Also catch per-day partial coverage the totals counter may already include.
  const dayGap = fin.days.some(
    (d) =>
      d.has_data &&
      (d.price_coverage < 1 - 1e-9 || (d.sample_coverage != null && d.sample_coverage < 1 - 1e-9)),
  );

  if (t.saved_eur == null) return null;
  if (gapDays > 0 || dayGap || partialPrices) {
    if (partialPrices && !dayGap) return T.pricesPart(t.days_with_prices, t.days_with_data);
    const bits: string[] = [];
    if (gapDays > 0 || dayGap) bits.push(gapDays > 0 ? T.gapDays(gapDays) : T.someGaps);
    if (missingDays > 0) bits.push(T.missingDays(missingDays));
    if (bits.length === 0) return T.incomplete;
    return T.coverageGap(bits.join("; "));
  }
  if (missingDays > 0) return T.missingOnly(missingDays);
  return null;
}

/** F-48 / #342: 'voorlopig' / 'provisional' when a day has no rollup yet or under 95% samples. */
export function ProvisionalMark({ days }: { days: { day: string; provisional?: boolean }[] }) {
  const flagged = days.filter((d) => d.provisional);
  if (flagged.length === 0) return null;
  const listed = flagged.map((d) => d.day).join(", ");
  return (
    <p className="fin-provisional" data-testid="fin-provisional">
      <span
        className="badge badge-provisional"
        role="status"
        data-testid="fin-provisional-badge"
        aria-label={T.provisionalAria(listed)}
      >
        {T.provisional}
      </span>
      <span className="fin-caveat">{listed}</span>
    </p>
  );
}

// The summary, daily explorer and breakdown must describe the same response.
// Ignore late results and never label a previous response with a new period.
export function useFinance(period: string, anchor: string, enabled: boolean) {
  const url = enabled ? `/api/finance?period=${period}&date=${anchor}` : null;
  const [result, setResult] = useState<{ url: string; data: FinResp | null }>();
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    setResult(undefined);
    if (!url) return;
    let alive = true;
    apiFetch(url)
      .then((r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return r.json();
      })
      .then((data: FinResp) => { if (alive) setResult({ url, data }); })
      .catch(() => { if (alive) setResult({ url, data: null }); });
    return () => { alive = false; };
  }, [url, revision]);

  const current = result?.url === url ? result?.data : undefined;
  return { fin: current ?? null, error: current === null, retry: () => setRevision(n => n + 1) };
}

export function FinanceSection({ fin, error, retry }: ReturnType<typeof useFinance>) {
  if (error) {
    return (
      <div className="fin" data-testid="finance-section">
        <h3 className="card-title flow-title">{T.title(false)}</h3>
        <p className="fin-caveat" data-testid="fin-error">{T.loadError}</p>
        <button type="button" className="btn-ghost" onClick={retry}>{tr("Opnieuw proberen", "Retry")}</button>
      </div>
    );
  }
  if (!fin) return null;
  const t = fin.totals;
  if (t.days_with_data === 0) return null;
  const multiDay = fin.days.length > 1;
  const caveat = coverageCaveat(fin);
  const waterfall = t.saved_eur == null ? null : buildWaterfall(t);
  const vsAuto = fin.vs_auto != null && fin.vs_auto.saved_eur != null ? fin.vs_auto : null;

  return (
    <div className="fin" data-testid="finance-section">
      <h3 className="card-title flow-title">{T.title(fin.partial)}</h3>
      <ProvisionalMark days={fin.days} />
      {t.saved_eur == null ? (
        <p className="fin-caveat" data-testid="fin-caveat">{T.noPrices}</p>
      ) : (
        <>
          {/* One headline: measured saving vs the same home without a battery. */}
          <div className="fin-headline" data-testid="fin-saved">
            <div className={`fin-val fin-val-lg${t.saved_eur >= 0 ? " fin-good" : ""}`}>{eur(t.saved_eur)}</div>
            <div className="fin-name">{T.saved}</div>
          </div>
          <p className="fin-caveat" data-testid="fin-baseline">{T.baseline}</p>

          {waterfall ? (
            <WaterfallView w={waterfall} />
          ) : (
            <div className="fin-tiles">
              <div className="fin-tile" data-testid="fin-grid">
                <div className="fin-val">{eur(t.grid_cost_eur ?? 0)}</div>
                <div className="fin-name">{T.gridCost}</div>
              </div>
              <div className="fin-tile" data-testid="fin-wear">
                <div className="fin-val">{eur(t.battery_cost_eur ?? 0)}</div>
                <div className="fin-name">{T.wear}</div>
              </div>
            </div>
          )}

          {caveat && <p className="fin-caveat" data-testid="fin-caveat">{caveat}</p>}
          {/* BillHero already exposes interactive daily savings on servers with outlook. */}
          {multiDay && !fin.outlook && <SavedBars days={fin.days} />}

          {vsAuto && (
            <details className="fin-more" data-testid="fin-more">
              <summary>{T.more}</summary>
              <div className="fin-tiles" data-testid="fin-vs-auto">
                <div className="fin-tile" data-testid="fin-vs-auto-saved">
                  <div className={`fin-val${vsAuto.saved_eur >= 0 ? " fin-good" : " fin-amber"}`}>
                    {eur(vsAuto.saved_eur)}
                  </div>
                  <div className="fin-name">
                    {T.vsAuto(
                      vsAuto.label,
                      vsAuto.days_window != null
                        ? T.lastDays(vsAuto.days_window)
                        : vsAuto.days_simulated != null
                          ? T.days(vsAuto.days_simulated)
                          : "",
                    )}
                  </div>
                </div>
              </div>
              {vsAuto.note && (
                <p className="fin-caveat" data-testid="fin-vs-auto-note">{vsAuto.note}</p>
              )}
            </details>
          )}
        </>
      )}
    </div>
  );
}

/** Bill waterfall: baseline bar, one floating bar per savings part, then what you paid.
 * Text carries every figure (bars are decorative, aria-hidden). */
function WaterfallView({ w }: { w: Waterfall }) {
  const bars = waterfallBars(w);
  const paid = w.gridCost + w.wear;
  const zeroLine =
    bars.zero > 0 ? <span className="fin-wf-zero" style={{ left: `${bars.zero}%` }} /> : null;
  return (
    <div className="fin-waterfall" data-testid="fin-waterfall">
      <h4 className="fin-wf-title">{T.wfTitle}</h4>
      <ol className="fin-wf-list" aria-label={T.wfAria}>
        <li className="fin-wf-row" data-testid="fin-wf-baseline">
          <span className="fin-wf-label">{T.wfBaseline}</span>
          <span className="fin-wf-val">{eur(w.baseline)}</span>
          <span className="fin-wf-track" aria-hidden="true">
            {zeroLine}
            <span className="fin-wf-bar is-total" style={{ left: `${bars.baseline.left}%`, width: `${bars.baseline.width}%` }} />
          </span>
        </li>
        {w.steps.map((step, i) => {
          const bar = bars.steps[i];
          return (
            <li className="fin-wf-row" data-testid={STEP_TESTID[step.key]} key={step.key}>
              <span className="fin-wf-label">{T.wfStep[step.key]}</span>
              <span className={`fin-wf-val${step.eur >= 0 ? " fin-good" : " fin-amber"}`}>
                {step.eur >= 0 ? `−${eur(step.eur)}` : `+${eur(-step.eur)}`}
              </span>
              <span className="fin-wf-track" aria-hidden="true">
                {zeroLine}
                <span
                  className={`fin-wf-bar ${step.eur >= 0 ? "is-saving" : "is-cost"}`}
                  style={{ left: `${bar.left}%`, width: `${bar.width}%` }}
                />
              </span>
            </li>
          );
        })}
        <li className="fin-wf-row is-result" data-testid="fin-wf-paid">
          <span className="fin-wf-label">
            {T.wfPaid}
            <span className="fin-wf-detail">
              <span data-testid="fin-grid">{T.wfPower(eur(w.gridCost))}</span>
              {" + "}
              <span data-testid="fin-wear">{T.wfWear(eur(w.wear))}</span>
            </span>
          </span>
          <span className="fin-wf-val">{eur(paid)}</span>
          <span className="fin-wf-track" aria-hidden="true">
            {zeroLine}
            {/* A net credit (paid < €0) reads as money back, not as a bill. */}
            <span
              className={`fin-wf-bar ${paid < 0 ? "is-saving" : "is-total"}`}
              style={{ left: `${bars.paid.left}%`, width: `${bars.paid.width}%` }}
            />
          </span>
        </li>
      </ol>
    </div>
  );
}
