// End of saldering on 1 January 2027 (homeowner review, gap 1). Reads the additive
// `/api/dashboard.export_change` block (ems/saldering.py); an older server simply omits it.
import type { ReactNode } from "react";

import { eurDigits } from "./format";
import { localized, tr } from "./i18n";

export type ExportChange = {
  date: string;
  days_left: number;
  phase: "upcoming" | "switched" | "ended";
  will_switch: boolean;
  show_on_home: boolean;
  export_model: string;
  energy_tax_eur_per_kwh: number;
  export_fee_eur_per_kwh: number;
  fixed_feed_in_eur_per_kwh: number;
  battery_tax_refund: boolean;
  switched_at?: string;
};

const COPY = localized({
  nl: {
    titleUpcoming: (days: number) =>
      days <= 0 ? "Saldering stopt vandaag"
        : days === 1 ? "Saldering stopt morgen" : `Saldering stopt over ${days} dagen`,
    titleSwitched: "We rekenen nu zonder saldering",
    titleEnded: "Saldering is gestopt",
    dynamic: "Vanaf 1 januari 2027 gebruikt EMS de marktprijs min je terugleverkosten. Bij ontbrekende marktprijzen toont EMS een schatting.",
    detailsTitle: "Wat betekent dit voor mij?",
    fee: (v: string) => `Terugleverkosten van je leverancier: ${v} per kWh.`,
    noFee: "Er staan geen terugleverkosten ingesteld. Rekent je leverancier die wel? Vul ze in bij Instellingen.",
    refundOff:
      "Laadt je batterij stroom van het net om die later terug te leveren? Dan betaal je daar vanaf 2027 " +
      "twee keer energiebelasting over, tenzij je leverancier die terugbetaalt. Doet je leverancier " +
      "dat, zet het dan aan bij Instellingen → Energiecontract.",
    refundOn: "Je leverancier betaalt de energiebelasting terug op stroom die alleen in de batterij heeft gezeten.",
  },
  en: {
    titleUpcoming: (days: number) =>
      days <= 0 ? "Net metering ends today"
        : days === 1 ? "Net metering ends tomorrow" : `Net metering ends in ${days} days`,
    titleSwitched: "We now value export without net metering",
    titleEnded: "Net metering has ended",
    dynamic: "From 1 January 2027 EMS uses the market price less your export fee. Missing market prices are estimated.",
    detailsTitle: "What does this mean for me?",
    fee: (v: string) => `Your supplier's export fee: ${v} per kWh.`,
    noFee: "No export fee is set. Does your supplier charge one? Add it in Settings.",
    refundOff:
      "Does your battery buy grid power to export it later? From 2027 you then pay energy tax on it twice, " +
      "unless your supplier refunds it. If yours does, turn it on in Settings → Energy contract.",
    refundOn: "Your supplier refunds the energy tax on power that only passed through the battery.",
  },
});

function body(c: ExportChange): string {
  if (c.export_model === "fixed") return tr(
    "EMS rekent met een vaste terugleververgoeding. Controleer het bedrag bij Instellingen → Energiecontract.",
    "EMS uses a fixed export tariff. Check the amount in Settings → Energy contract.");
  if (c.will_switch) return tr(
    "Op 1 januari 2027 schakelt EMS vanzelf over naar de marktprijs min je terugleverkosten.",
    "On 1 January 2027 EMS automatically switches to the market price less your export fee.");
  return COPY.dynamic + tr(" Een vaste vergoeding stel je in bij Energiecontract.",
    " Set a fixed rate in Energy contract.");
}

export function salderingTitle(c: ExportChange): string {
  if (c.phase === "switched") return COPY.titleSwitched;
  if (c.phase === "ended") return COPY.titleEnded;
  return COPY.titleUpcoming(c.days_left);
}

/** True once the server says saldering can no longer be chosen. */
export function salderingEndedFrom(c: ExportChange | null | undefined): boolean | undefined {
  if (!c) return undefined;
  return c.phase !== "upcoming" || c.days_left <= 0;
}

/** Home card; `children` is the export-model choice when the household has not confirmed one. */
export function SalderingCard({ change, children }: { change: ExportChange | null | undefined;
  children?: ReactNode }) {
  if (!change || !change.show_on_home) return null;
  const fee = Number(change.export_fee_eur_per_kwh) || 0;
  return (
    <section className="card saldering-card" data-testid="saldering-card"
      aria-labelledby="saldering-card-title">
      <h2 id="saldering-card-title">{salderingTitle(change)}</h2>
      {children || <p>{body(change)}</p>}
      <details>
        <summary>{COPY.detailsTitle}</summary>
        <ul>
          {change.export_model !== "fixed" && <li>{tr("Energiebelasting in je afnametarief", "Energy tax in your import tariff")} · {eurDigits(change.energy_tax_eur_per_kwh, 4)}/kWh</li>}
          <li>{fee > 0 ? COPY.fee(eurDigits(fee, 3)) : COPY.noFee}</li>
          <li>{change.battery_tax_refund ? COPY.refundOn : COPY.refundOff}</li>
        </ul>
      </details>
    </section>
  );
}
