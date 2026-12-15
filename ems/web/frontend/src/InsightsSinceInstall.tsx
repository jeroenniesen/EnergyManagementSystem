// Homeowner review gap 5: what the battery saved since it was installed (or since EMS started
// counting), and, when the owner entered the purchase price, a payback RANGE — never one date,
// because savings move with the season and prices. Read-only (/api/savings/since-install).
import { useEffect, useState } from "react";

import { apiFetch } from "./auth";
import { eur, eurPerKwh } from "./format";
import { locale, localized } from "./i18n";

export type Payback =
  | { status: "too_early"; days_needed: number }
  | { status: "paid_back"; per_year_eur: number }
  | { status: "not_saving"; per_year_eur: number }
  | { status: "beyond_lifetime"; per_year_eur: number }
  | { status: "estimate"; per_year_eur: number; remaining_eur: number; share_paid: number;
      earliest: string; latest: string; earliest_year: number; latest_year: number };

export type SinceInstall = {
  saved_eur: number;
  days_counted: number;
  since: string | null;
  install_date: string | null;
  since_install: boolean;
  purchase_eur: number | null;
  /** Newer servers; remote phones get no price, only this flag. */
  purchase_known?: boolean;
  payback: Payback | null;
  wear_cost?: {
    configured_eur_per_kwh: number;
    suggested: { eur_per_kwh: number | null } | null;
  };
};

const T = localized({
  nl: {
    title: "Sinds de start",
    savedSince: (d: string) => `Bespaard sinds ${d}`,
    savedSinceEms: (d: string) => `Bespaard sinds we meekijken (${d})`,
    range: (a: number, b: number) => (a === b ? `Terugverdiend rond ${a}` : `Terugverdiend tussen ${a} en ${b}`),
    share: (pct: number, price: string) => `${pct}% van ${price} is terug`,
    perYear: (v: string) => `Nu ongeveer ${v} per jaar`,
    tooEarly: (n: number) => `Over ${n} ${n === 1 ? "dag" : "dagen"} kunnen we schatten wanneer je batterij is terugverdiend.`,
    paidBack: "Je batterij is terugverdiend.",
    notSaving: "Er is nog geen besparing om een terugverdientijd mee te schatten.",
    beyond: "Met de besparing van nu verdient de batterij zich binnen 25 jaar niet terug.",
    noPrice: "Vul de aankoopprijs in bij Instellingen → Batterij om te zien wanneer je batterij is terugverdiend.",
    wear: (s: string, c: string) => `Slijtage volgens je aankoopprijs: ${s} per kWh (ingesteld: ${c}).`,
  },
  en: {
    title: "Since the start",
    savedSince: (d: string) => `Saved since ${d}`,
    savedSinceEms: (d: string) => `Saved since we started counting (${d})`,
    range: (a: number, b: number) => (a === b ? `Paid back around ${a}` : `Paid back between ${a} and ${b}`),
    share: (pct: number, price: string) => `${pct}% of ${price} is back`,
    perYear: (v: string) => `Currently about ${v} a year`,
    tooEarly: (n: number) => `In ${n} ${n === 1 ? "day" : "days"} we can estimate when the battery has paid for itself.`,
    paidBack: "Your battery has paid for itself.",
    notSaving: "There are no savings yet to estimate a payback from.",
    beyond: "At today's savings the battery does not pay for itself within 25 years.",
    noPrice: "Enter the purchase price under Settings → Battery to see when the battery pays for itself.",
    wear: (s: string, c: string) => `Wear by your purchase price: ${s} per kWh (set: ${c}).`,
  },
});

function fmtDate(iso: string): string {
  const d = new Date(`${iso}T12:00:00`);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString(locale(), { day: "numeric", month: "long", year: "numeric" });
}

export function paybackLine(p: Payback | null): string | null {
  if (!p) return null;
  switch (p.status) {
    case "too_early": return T.tooEarly(p.days_needed);
    case "paid_back": return T.paidBack;
    case "not_saving": return T.notSaving;
    case "beyond_lifetime": return T.beyond;
    case "estimate": return T.range(p.earliest_year, p.latest_year);
  }
}

export function SinceInstallView({ data }: { data: SinceInstall }) {
  if (!data.since || data.days_counted === 0) return null;
  const est = data.payback?.status === "estimate" ? data.payback : null;
  const hasPrice = data.purchase_known ?? data.purchase_eur != null;
  const wear = data.wear_cost?.suggested?.eur_per_kwh;
  const configured = data.wear_cost?.configured_eur_per_kwh;
  const wearDiffers = wear != null && configured != null
    && Math.abs(wear - configured) > Math.max(0.01, configured * 0.2);
  return (
    <section className="bill-hero" data-testid="since-install" aria-label={T.title}>
      <div className="bill-grid">
        <div>
          <div className="bill-label">
            {data.since_install && data.install_date
              ? T.savedSince(fmtDate(data.install_date)) : T.savedSinceEms(fmtDate(data.since))}
          </div>
          <div className="bill-big" data-testid="since-install-saved">{eur(data.saved_eur)}</div>
        </div>
        {hasPrice && (
          <div>
            <div className="bill-label">{paybackLine(data.payback)}</div>
            {est && data.purchase_eur != null && est.share_paid != null && (
              <>
                <div className="bill-note">
                  {T.share(Math.round(est.share_paid * 100), eur(data.purchase_eur))}
                </div>
                <div className="bill-note">{T.perYear(eur(est.per_year_eur))}</div>
              </>
            )}
          </div>
        )}
      </div>
      {!hasPrice && <p className="bill-note">{T.noPrice}</p>}
      {wearDiffers && wear != null && configured != null && (
        <p className="bill-note" data-testid="since-install-wear">
          {T.wear(eurPerKwh(wear), eurPerKwh(configured))}
        </p>
      )}
    </section>
  );
}

export function SinceInstallCard() {
  const [data, setData] = useState<SinceInstall | null>(null);
  useEffect(() => {
    let alive = true;
    apiFetch("/api/savings/since-install")
      .then((r) => (r.ok ? (r.json() as Promise<SinceInstall>) : null))
      .then((v) => alive && setData(v))
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, []);
  return data ? <SinceInstallView data={data} /> : null;
}
