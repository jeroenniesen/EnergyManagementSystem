// Insights redesign (2026-12-13, artifact "Inzichten app en web herontwerpen"): the money blocks
// that lead the tab, in the order of the household's journey to a lower bill —
//   1. Je rekening        — what you paid for power, vs the previous period, and what solar +
//                           battery saved (/api/finance, current + previous window);
//   2. Waar je geld heen ging — cost per consumer (car, always-on, rest of the house) + gas
//                           (/api/report `costs` + `gas`);
//   3. Dure momenten      — up to three runs in the day's dearest quarter, with the cheaper
//                           alternative (/api/report `costs.expensive_moments`);
//   4. Wat je kunt doen   — yearly tips from `costs.tips` (the full Kansen list and heating advice
//                           are rendered by Insights itself, below these).
// The iOS app renders the same blocks with the same words (InsightsView.swift).
// Read-only: nothing here writes settings or touches the battery.
import { useEffect, useState } from "react";
import { apiFetch } from "./auth";
import { useFinance, type FinResp } from "./FinanceSection";
import { SavingsExplorer } from "./ResidentViews";
import { eur, eurPerKwh, eurWhole } from "./format";
import { locale, localized } from "./i18n";

export type ConsumerCost = { key: "car" | "base" | "house"; kwh: number; eur: number | null };
export type ExpensiveMoment = {
  source: "car" | "house";
  start: string;
  end: string;
  kwh: number;
  eur: number;
  eur_per_kwh: number;
  alt_start: string | null;
  alt_eur: number;
  alt_eur_per_kwh: number;
  delta_eur: number;
};
export type CostTip = { id: string; year_eur?: number; base_load_w?: number; per_10w_year_eur?: number };
export type CostInsights = {
  has_prices: boolean;
  price_coverage: number;
  used_kwh: number;
  used_eur: number | null;
  eur_per_kwh: number | null;
  base_load_w: number | null;
  by_consumer: ConsumerCost[];
  expensive_moments: ExpensiveMoment[];
  tips: CostTip[];
};
export type GasLine = { m3: number; eur: number };
type Period = "day" | "week" | "month" | "year";

const NL_PREV: Record<Period, string> = { day: "gisteren", week: "vorige week", month: "vorige maand", year: "vorig jaar" };
const EN_PREV: Record<Period, string> = { day: "yesterday", week: "last week", month: "last month", year: "last year" };

export const MONEY_T = localized({
  nl: {
    billTitle: "Je rekening",
    paid: (soFar: boolean) => `Je betaalde voor stroom${soFar ? " (tot nu toe)" : ""}`,
    saved: "Zon en batterij bespaarden",
    wear: (v: string) => `na ${v} slijtage`,
    less: (v: string, p: Period) => `${v} minder dan ${NL_PREV[p]}`,
    more: (v: string, p: Period) => `${v} meer dan ${NL_PREV[p]}`,
    same: (p: Period) => `even veel als ${NL_PREV[p]}`,
    prevTotal: (v: string, p: Period) => `${NL_PREV[p][0].toUpperCase()}${NL_PREV[p].slice(1)} in totaal: ${v}`,
    noPrices: "Bedragen verschijnen zodra er een dag prijzen naast je meterdata is opgeslagen.",
    whereTitle: "Waar je geld heen ging",
    consumer: { car: "Auto laden", base: "Altijd aan", house: "Overig huis", gas: "Gas (verwarming)" } as Record<string, string>,
    baseHint: (w: number) => `${w} W`,
    whereNote: "Zonnestroom telt als gratis; batterijstroom tegen de prijs waarvoor hij is ingeladen.",
    whereYear: "Kosten per verbruiker zie je bij dag, week of maand.",
    whereNoPrices: "Nog geen prijzen voor deze periode — je ziet hieronder alleen kWh.",
    momentsTitle: "Dure momenten",
    momentsNone: "Geen dure momenten: de auto en grote verbruikers draaiden buiten de duurste uren.",
    momentWhat: (src: "car" | "house", kwh: string) =>
      src === "car" ? `auto laadde ${kwh}` : `huis gebruikte ${kwh} extra`,
    momentCost: (cost: string, per: string) => `${cost} tegen ${per}.`,
    momentAlt: (when: string, alt: string) => ` Om ${when} was het ${alt} geweest.`,
    actTitle: "Wat je kunt doen",
    tipCarLater: "Auto laden in de goedkoopste uren",
    tipBase: (w: number) => `Altijd aan (${w} W) kost je`,
    tipBaseHint: (v: string) => `Elke 10 W minder scheelt ${v} per jaar.`,
    tipCarHint: "Geschat uit de dure laadmomenten van deze periode.",
    perYear: (v: string) => `≈ ${v} per jaar`,
    tibberTitle: "Volgens Tibber",
    tibberNet: (v: string) => `${v} netto`,
    tibberDays: (n: number, of: number, through: string) =>
      `${n} van ${of} ${of === 1 ? "dag" : "dagen"}, t/m ${through}`,
    tibberLines: (impKwh: string, cost: string, expKwh: string, profit: string) =>
      `Verbruik ${impKwh} (${cost}) · teruglevering ${expKwh} (${profit}).`,
    tibberNote: "Tibbers eigen cijfers, zonder vaste kosten. Ze lopen ongeveer een dag achter.",
  },
  en: {
    billTitle: "Your bill",
    paid: (soFar: boolean) => `You paid for power${soFar ? " (so far)" : ""}`,
    saved: "Solar and battery saved",
    wear: (v: string) => `after ${v} wear`,
    less: (v: string, p: Period) => `${v} less than ${EN_PREV[p]}`,
    more: (v: string, p: Period) => `${v} more than ${EN_PREV[p]}`,
    same: (p: Period) => `the same as ${EN_PREV[p]}`,
    prevTotal: (v: string, p: Period) => `${EN_PREV[p][0].toUpperCase()}${EN_PREV[p].slice(1)} in total: ${v}`,
    noPrices: "Amounts appear once a day of prices is stored next to your meter data.",
    whereTitle: "Where your money went",
    consumer: { car: "Car charging", base: "Always on", house: "Rest of the house", gas: "Gas (heating)" } as Record<string, string>,
    baseHint: (w: number) => `${w} W`,
    whereNote: "Solar counts as free; battery energy at the price it was charged at.",
    whereYear: "Cost per consumer is shown for a day, week or month.",
    whereNoPrices: "No prices for this period yet — only kWh are shown below.",
    momentsTitle: "Expensive moments",
    momentsNone: "No expensive moments: the car and large loads ran outside the dearest hours.",
    momentWhat: (src: "car" | "house", kwh: string) =>
      src === "car" ? `car charged ${kwh}` : `house used ${kwh} extra`,
    momentCost: (cost: string, per: string) => `${cost} at ${per}.`,
    momentAlt: (when: string, alt: string) => ` At ${when} it would have been ${alt}.`,
    actTitle: "What you can do",
    tipCarLater: "Charge the car in the cheapest hours",
    tipBase: (w: number) => `Always on (${w} W) costs you`,
    tipBaseHint: (v: string) => `Every 10 W less saves ${v} a year.`,
    tipCarHint: "Estimated from this period's expensive charging moments.",
    perYear: (v: string) => `≈ ${v} a year`,
    tibberTitle: "According to Tibber",
    tibberNet: (v: string) => `${v} net`,
    tibberDays: (n: number, of: number, through: string) =>
      `${n} of ${of} ${of === 1 ? "day" : "days"}, through ${through}`,
    tibberLines: (impKwh: string, cost: string, expKwh: string, profit: string) =>
      `Used ${impKwh} (${cost}) · fed in ${expKwh} (${profit}).`,
    tibberNote: "Tibber's own figures, without fixed fees. They run about a day behind.",
  },
});

const kwh = (n: number) => `${n.toLocaleString(locale(), { maximumFractionDigits: 1 })} kWh`;
const COLOR: Record<string, string> = {
  car: "var(--car)", base: "var(--house)", house: "var(--text)", gas: "var(--gas)",
};

function hhmm(iso: string): string {
  return new Date(iso).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
}

function momentWhen(m: ExpensiveMoment, period: Period): string {
  const start = new Date(m.start);
  const day = period === "day" ? "" :
    `${start.toLocaleDateString(locale(), { weekday: "short" })} `;
  return `${day}${hhmm(m.start)} – ${hhmm(m.end)}`;
}

/** The cheaper block's start; with its weekday when it falls on another day than the moment. */
function altWhen(m: ExpensiveMoment): string {
  const alt = new Date(m.alt_start as string);
  const sameDay = alt.toDateString() === new Date(m.start).toDateString();
  return sameDay
    ? hhmm(m.alt_start as string)
    : `${alt.toLocaleDateString(locale(), { weekday: "short" })} ${hhmm(m.alt_start as string)}`;
}

export function shiftAnchor(anchor: string, period: Period): string {
  const dt = new Date(`${anchor}T00:00:00`);
  if (period === "day") dt.setDate(dt.getDate() - 1);
  else if (period === "week") dt.setDate(dt.getDate() - 7);
  else {
    // Clamp to the last day of the target month (Dec 31 → Nov 30, Mar 29 → Feb 28/29), never
    // roll over into the current month.
    const day = dt.getDate();
    dt.setDate(1);
    if (period === "month") dt.setMonth(dt.getMonth() - 1);
    else dt.setFullYear(dt.getFullYear() - 1);
    const last = new Date(dt.getFullYear(), dt.getMonth() + 1, 0).getDate();
    dt.setDate(Math.min(day, last));
  }
  const p = (n: number) => String(n).padStart(2, "0");
  return `${dt.getFullYear()}-${p(dt.getMonth() + 1)}-${p(dt.getDate())}`;
}

type BillAmounts = {
  import_kwh: number; export_kwh: number; cost_eur: number; profit_eur: number; net_eur: number;
};

type BillCheck = {
  matched: number; excluded: Record<string, number>; difference_eur?: number;
  export_days?: number; ems?: BillAmounts; tibber?: BillAmounts;
};

export type TibberBill = {
  comparison?: BillCheck;
  available: boolean;
  days_in_window?: number;
  days_with_data?: number;
  through?: string | null;
  import_kwh?: number | null;
  cost_eur?: number | null;
  export_kwh?: number | null;
  profit_eur?: number | null;
  net_eur?: number | null;
};

/** Tibber's billed figures for the same period (GET /api/tibber/bill); null when not on Tibber. */
export function useTibberBill(period: Period, anchor: string): TibberBill | null {
  const [bill, setBill] = useState<TibberBill | null>(null);
  useEffect(() => {
    let alive = true;
    setBill(null);
    apiFetch(`/api/tibber/bill?period=${period}&date=${encodeURIComponent(anchor)}`)
      .then((r) => (r.ok ? r.json() : null))
      .then((b) => {
        if (alive && b?.available) setBill(b as TibberBill);
      })
      .catch(() => {
        /* EMS's own numbers stay; the Tibber line stays hidden */
      });
    return () => {
      alive = false;
    };
  }, [period, anchor]);
  return bill;
}

function shortDate(day: string): string {
  return new Date(`${day}T12:00:00`).toLocaleDateString(locale(), { day: "numeric", month: "short" });
}

function BillComparison({ check }: { check: BillCheck }) {
  const nl = locale().startsWith("nl");
  const { matched, difference_eur: diff, ems, tibber } = check;
  const comparable = matched > 0 && diff != null && ems && tibber;
  const reasons: Record<string, string> = nl ? {
    open: "Dag loopt nog", supplier: "Tibber mist daggegevens",
    coverage: "Onvoldoende metingen of prijzen", tariff: "Terugleverprijs niet bevestigd",
  } : {
    open: "Day still in progress", supplier: "Incomplete Tibber figures",
    coverage: "Missing readings or prices", tariff: "Unconfirmed export price",
  };
  const title = !comparable ? (nl ? "Nog geen vergelijkbare dagen" : "No comparable days yet")
    : diff === 0 ? (nl ? "EMS en Tibber komen overeen" : "EMS and Tibber agree")
    : nl ? `EMS schat ${eur(Math.abs(diff))} ${diff < 0 ? "lager" : "hoger"} dan Tibber`
         : `EMS estimates ${eur(Math.abs(diff))} ${diff < 0 ? "less" : "more"} than Tibber`;
  const line = (name: string, value: string) => <div><span>{name}</span><span>{value}</span></div>;
  const amounts = (name: string, a: BillAmounts) => (
    <section aria-label={name}>
      {line(name, eur(a.net_eur))}
      {line(`${nl ? "Afname" : "Import"} · ${kwh(a.import_kwh)}`, eur(a.cost_eur))}
      {line(`${nl ? "Teruglevering" : "Export"} · ${kwh(a.export_kwh)}`, eur(a.profit_eur))}
    </section>
  );
  return <details className="bill-check">
    <summary>{title}
      {comparable && <span>{nl ? `${matched} ${matched === 1 ? "dag" : "dagen"} vergeleken`
        : `${matched} ${matched === 1 ? "day" : "days"} compared`}</span>}
    </summary>
    {comparable && <>
      <div className="bill-pair">{amounts("EMS", ems)}{amounts("Tibber", tibber)}</div>
      <p className="bill-note">{nl
        ? "Alleen variabele kosten. Verschillen kunnen komen door meetmomenten of tarieven."
        : "Variable costs only. Meter timing or tariffs can explain differences."}</p>
      {check.export_days === 0 && <p className="bill-note">{nl
        ? "Nog geen dag met teruglevering bij beide bronnen." : "No day with export recorded by both sources yet."}</p>}
    </>}
    {Object.entries(check.excluded).map(([key, n]) => <p className="bill-note" key={key}>
      {n} · {reasons[key] ?? (nl ? "Vergelijking tijdelijk niet beschikbaar" : "Comparison temporarily unavailable")}
    </p>)}
  </details>;
}

export function TibberBillLine({ bill }: { bill: TibberBill | null }) {
  if (!bill || !bill.available) return null;
  const comparison = bill.comparison && <BillComparison check={bill.comparison} />;
  if (!bill.days_with_data || bill.net_eur == null || !bill.through) return comparison ?? null;
  return (
    <div className="bill-tibber" data-testid="bill-tibber">
      <div className="bill-label">{MONEY_T.tibberTitle}</div>
      <div className="bill-mid" data-testid="bill-tibber-net">{MONEY_T.tibberNet(eur(bill.net_eur))}</div>
      <p className="bill-note">
        {MONEY_T.tibberDays(bill.days_with_data, bill.days_in_window ?? bill.days_with_data, shortDate(bill.through))}
      </p>
      <p className="bill-note">
        {MONEY_T.tibberLines(
          bill.import_kwh == null ? "—" : kwh(bill.import_kwh), bill.cost_eur == null ? "—" : eur(bill.cost_eur),
          bill.export_kwh == null ? "—" : kwh(bill.export_kwh), bill.profit_eur == null ? "—" : eur(bill.profit_eur),
        )}{" "}
        {MONEY_T.tibberNote}
      </p>
      {comparison}
    </div>
  );
}

/** Block 1 — what you paid, how it compares, what solar + battery saved. */
export function BillHero({ period, anchor, cur }: { period: Period; anchor: string; cur: FinResp | null }) {
  const { fin: prev } = useFinance(period, shiftAnchor(anchor, period), true);
  const tibber = useTibberBill(period, anchor);

  if (!cur || cur.totals.days_with_data === 0) return null;
  const paid = cur.totals.grid_cost_eur;
  const saved = cur.totals.saved_eur;
  const prevPaid = prev && prev.totals.days_with_data > 0 ? prev.totals.grid_cost_eur : null;
  let compare: { text: string; tone: "up" | "down" | "same" } | null = null;
  if (paid != null && prevPaid != null) {
    if (cur.partial) {
      compare = { text: MONEY_T.prevTotal(eur(prevPaid), period), tone: "same" };
    } else {
      const d = Math.round((paid - prevPaid) * 100) / 100;
      compare = d < 0
        ? { text: MONEY_T.less(eur(-d), period), tone: "up" }
        : d > 0
          ? { text: MONEY_T.more(eur(d), period), tone: "down" }
          : { text: MONEY_T.same(period), tone: "same" };
    }
  }
  return (
    <section className="bill-hero" data-testid="bill-hero" aria-label={MONEY_T.billTitle}>
      <h3 className="card-title">{MONEY_T.billTitle}</h3>
      {paid == null ? (
        <p className="bill-note" data-testid="bill-no-prices">{MONEY_T.noPrices}</p>
      ) : (
        <div className="bill-grid">
          <div>
            <div className="bill-label">{MONEY_T.paid(cur.partial)}</div>
            <div className="bill-big" data-testid="bill-paid">{eur(paid)}</div>
            {compare && (
              <span className={`score-trend score-trend-${compare.tone}`} data-testid="bill-compare">
                {compare.text}
              </span>
            )}
          </div>
          {saved != null && (
            <div>
              <div className="bill-label">{MONEY_T.saved}</div>
              <div className={saved > 0 ? "bill-big bill-positive" : "bill-big"} data-testid="bill-saved">{eur(saved)}</div>
              {cur.totals.battery_cost_eur != null && (
                <span className="bill-note">{MONEY_T.wear(eur(cur.totals.battery_cost_eur))}</span>
              )}
            </div>
          )}
        </div>
      )}
      {cur.days?.some(d => d.export_basis === "estimate") && (
        <p className="bill-note">{locale().startsWith("nl")
          ? "Een deel van de teruglevering is geschat omdat marktprijzen ontbreken."
          : "Some export credits are estimated because market prices are missing."}</p>
      )}
      <TibberBillLine bill={tibber} />
      {saved != null && cur.outlook && cur.days && (
        <SavingsExplorer key={period + anchor} days={cur.days} period={period} outlook={cur.outlook} />
      )}
    </section>
  );
}

/** Block 2 — what each consumer cost, plus gas when a gas meter is configured. */
export function MoneyWhere({ costs, gas, period }: {
  costs: CostInsights | null | undefined; gas: GasLine | null | undefined; period: Period;
}) {
  if (costs === undefined && !gas) return null; // old server without the costs block
  const rows = (costs?.by_consumer ?? []).filter((c) => c.kwh > 0.05);
  const priced = !!costs?.has_prices;
  const total = rows.reduce((s, c) => s + (c.eur ?? 0), 0);
  return (
    <section className="w-card money-where" data-testid="money-where" aria-labelledby="money-where-title">
      <h3 className="card-title flow-title" id="money-where-title">{MONEY_T.whereTitle}</h3>
      {costs === null && period === "year" && <p className="bill-note">{MONEY_T.whereYear}</p>}
      {costs && !priced && <p className="bill-note">{MONEY_T.whereNoPrices}</p>}
      {priced && total > 0 && (
        <div className="cost-stack" aria-hidden="true">
          {rows.map((c) => (
            <i key={c.key} style={{ width: `${((c.eur ?? 0) / total) * 100}%`, background: COLOR[c.key] }} />
          ))}
        </div>
      )}
      {rows.map((c) => (
        <div className="flow-row" key={c.key} data-testid={`cost-${c.key}`}>
          <span className="flow-dot" style={{ background: COLOR[c.key] }} />
          <span className="flow-name">
            {MONEY_T.consumer[c.key]}
            <span className="cost-sub">
              {" · "}
              {c.key === "base" && costs?.base_load_w != null ? MONEY_T.baseHint(costs.base_load_w) : kwh(c.kwh)}
            </span>
          </span>
          <span className="flow-kwh">{c.eur != null ? eur(c.eur) : kwh(c.kwh)}</span>
        </div>
      ))}
      {gas && (
        <div className="flow-row" data-testid="cost-gas">
          <span className="flow-dot" style={{ background: COLOR.gas }} />
          <span className="flow-name">
            {MONEY_T.consumer.gas}
            <span className="cost-sub"> · {gas.m3.toLocaleString(locale(), { maximumFractionDigits: 1 })} m³</span>
          </span>
          <span className="flow-kwh">{eur(gas.eur)}</span>
        </div>
      )}
      {priced && <p className="bill-note">{MONEY_T.whereNote}</p>}
    </section>
  );
}

/** Block 3 — the expensive moments of the window, with what it could have cost. */
export function ExpensiveMoments({ costs, period }: { costs: CostInsights | null | undefined; period: Period }) {
  if (!costs?.has_prices) return null;
  const list = costs.expensive_moments ?? [];
  return (
    <section className="w-card" data-testid="expensive-moments" aria-labelledby="moments-title">
      <h3 className="card-title flow-title" id="moments-title">{MONEY_T.momentsTitle}</h3>
      {list.length === 0 && <p className="bill-note" data-testid="moments-none">{MONEY_T.momentsNone}</p>}
      {list.map((m) => (
        <div className={`moment moment-${m.source}`} key={`${m.source}-${m.start}`} data-testid="moment">
          <b>
            {momentWhen(m, period)} · {MONEY_T.momentWhat(m.source, kwh(m.kwh))}
          </b>
          <p className="bill-note">
            {MONEY_T.momentCost(eur(m.eur), eurPerKwh(m.eur_per_kwh))}
            {m.alt_start ? MONEY_T.momentAlt(altWhen(m), eur(m.alt_eur)) : ""}
          </p>
        </div>
      ))}
    </section>
  );
}

/** Block 4 (top) — tips with a yearly amount. The full Kansen list follows in Insights. */
export function CostTips({ costs }: { costs: CostInsights | null | undefined }) {
  const tips = (costs?.tips ?? []).filter((t) => (t.year_eur ?? 0) >= 1);
  if (tips.length === 0) return null;
  return (
    <div className="cost-tips" data-testid="cost-tips">
      {tips.map((t) => (
        <div className="flow-row" key={t.id} data-testid={`tip-${t.id}`}>
          <span className="flow-name">
            {t.id === "car_later" ? MONEY_T.tipCarLater : MONEY_T.tipBase(t.base_load_w ?? 0)}
            <span className="cost-sub tip-hint">
              {t.id === "base_load" && t.per_10w_year_eur != null
                ? MONEY_T.tipBaseHint(eur(t.per_10w_year_eur))
                : MONEY_T.tipCarHint}
            </span>
          </span>
          <span className="flow-kwh tip-eur">{MONEY_T.perYear(eurWhole(t.year_eur ?? 0))}</span>
        </div>
      ))}
    </div>
  );
}
