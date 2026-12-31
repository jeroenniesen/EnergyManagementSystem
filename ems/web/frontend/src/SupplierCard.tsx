// Homeowner review gap 7: pick your dynamic-contract supplier. A preset fills in the markup, the
// export cost and (once known) the battery energy-tax refund; "Andere leverancier" takes your own
// markup. The choice goes into the normal Settings save bar (restart applies the price source).
import { useEffect, useState } from "react";

import { apiFetch } from "./auth";
import { eurDigits } from "./format";
import { locale, localized } from "./i18n";

export type SupplierPreset = {
  id: string;
  name: string;
  price_source: "tibber" | "dayahead";
  markup_eur_per_kwh: number;
  export_fee_eur_per_kwh: number;
  battery_tax_refund: boolean | null;
  name_en?: string;
  note_nl?: string;
  note_en?: string;
};

export type SupplierList = {
  last_checked: string;
  origin: "relay" | "bundled";
  suppliers: SupplierPreset[];
  current?: { live_provider: string | null; supplier: string };
};

/** Rendered by this card, so the generic Settings field list skips them. */
export const SUPPLIER_CARD_KEYS: ReadonlySet<string> = new Set([
  "prices.supplier",
  "prices.supplier_markup_eur_per_kwh",
]);

type Values = Record<string, string | number | boolean>;

const T = localized({
  nl: {
    title: "Je energieleverancier",
    intro: "Kies je leverancier met een dynamisch contract. EMS vult de opslag en terugleverkosten in.",
    pick: "Leverancier",
    none: "Tibber (zoals tot nu toe)",
    markup: "Opslag per kWh (incl. btw)",
    exportFee: (v: string) => `Terugleverkosten: ${v} per kWh`,
    tibber: "Prijzen komen rechtstreeks van Tibber. Daarvoor is je Tibber-token nodig.",
    dayahead: "EMS rekent met de beursprijs per kwartier + btw + deze opslag + energiebelasting.",
    refund: "Deze leverancier betaalt de dubbele energiebelasting op batterijstroom terug.",
    checked: (d: string, relay: boolean) =>
      `Bedragen gecontroleerd op ${d}${relay ? "" : " (lijst uit deze versie van EMS)"}. Controleer ze in je contract.`,
    restart: "Na opslaan herstart EMS om de nieuwe prijzen te gebruiken.",
    notLive: "EMS rekent nu nog met voorbeeldprijzen. Sla op en herstart om je leverancier te gebruiken.",
    unavailable: "De lijst met leveranciers is nu niet te laden. Je huidige keuze blijft staan.",
  },
  en: {
    title: "Your energy supplier",
    intro: "Pick your dynamic-contract supplier. EMS fills in the markup and export cost.",
    pick: "Supplier",
    none: "Tibber (as before)",
    markup: "Markup per kWh (incl. VAT)",
    exportFee: (v: string) => `Export cost: ${v} per kWh`,
    tibber: "Prices come straight from Tibber. This needs your Tibber token.",
    dayahead: "EMS uses the quarter-hour market price + VAT + this markup + energy tax.",
    refund: "This supplier refunds the double energy tax on battery power.",
    checked: (d: string, relay: boolean) =>
      `Amounts checked on ${d}${relay ? "" : " (list shipped with this EMS version)"}. Check them against your contract.`,
    restart: "After saving, EMS restarts to use the new prices.",
    notLive: "EMS still uses example prices. Save and restart to use your supplier.",
    unavailable: "The supplier list can't be loaded right now. Your current choice stays.",
  },
});

function fmtDate(iso: string): string {
  const d = new Date(`${iso}T12:00:00`);
  return Number.isNaN(d.getTime())
    ? iso
    : d.toLocaleDateString(locale(), { day: "numeric", month: "long", year: "numeric" });
}

const round5 = (v: number) => Math.round(v * 1e5) / 1e5;

// Keep the combined setting on the wire for older clients. Display only the export fee.
export const exportFeeKey = "grid_fees.export_fee_eur_per_kwh";
export function exportFee(values: Values, fallback = 0) {
  if (values[exportFeeKey] == null) return fallback;
  const combined = Number(values[exportFeeKey]);
  const markup = values["prices.supplier"] ? Number(values["prices.supplier_markup_eur_per_kwh"] ?? 0) : 0;
  return round5(combined >= markup ? combined - markup : combined);
}

export function wireFee(values: Values, fee: number) {
  const markup = values["prices.supplier"] ? Number(values["prices.supplier_markup_eur_per_kwh"] ?? 0) : 0;
  return round5(fee + markup);
}

export function presetPatch(p: SupplierPreset, markup?: number): Values {
  const m = markup ?? p.markup_eur_per_kwh;
  const out: Values = {
    "prices.supplier": p.id,
    "prices.supplier_markup_eur_per_kwh": m,
    "grid_fees.export_fee_eur_per_kwh": round5(m + p.export_fee_eur_per_kwh),
    "grid_fees.price_includes_all_fees": true,
  };
  if (p.price_source === "dayahead") out["connection.use_live_prices"] = true;
  if (p.battery_tax_refund !== null) out["prices.battery_tax_refund"] = p.battery_tax_refund;
  return out;
}

/** "Tibber (as before)": restore what a preset overwrote (mirrors LEGACY_SETTINGS). */
export const LEGACY_PATCH: Values = {
  "prices.supplier": "",
  "grid_fees.export_fee_eur_per_kwh": 0,
  "grid_fees.price_includes_all_fees": false,
};

function displayName(p: SupplierPreset): string {
  return locale().startsWith("en") && p.name_en ? p.name_en : p.name;
}

function displayNote(p: SupplierPreset): string {
  return (locale().startsWith("en") ? p.note_en : p.note_nl) ?? "";
}

export function SupplierCardView({ list, values, canOperate, onPatch }: {
  list: SupplierList;
  values: Values;
  canOperate: boolean;
  onPatch: (patch: Values) => void;
}) {
  const current = String(values["prices.supplier"] ?? "");
  const preset = list.suppliers.find((s) => s.id === current) ?? null;
  const markup = Number(values["prices.supplier_markup_eur_per_kwh"] ?? 0);
  const editable = current === "other";
  return (
    <div className="w-card" data-testid="supplier-card">
      <h3 className="settings-group-title">{T.title}</h3>
      <p className="settings-group-hint">{T.intro}</p>
      <label className="field-label" htmlFor="supplier-pick">{T.pick}</label>
      <select
        id="supplier-pick"
        data-testid="supplier-pick"
        value={current}
        disabled={!canOperate}
        onChange={(e) => {
          const next = list.suppliers.find((s) => s.id === e.target.value);
          onPatch(next ? presetPatch(next) : LEGACY_PATCH);
        }}
      >
        <option value="">{T.none}</option>
        {list.suppliers.filter((s) => s.id !== "tibber").map((s) => (
          <option key={s.id} value={s.id}>{displayName(s)}</option>
        ))}
        {list.suppliers.some((s) => s.id === "tibber") && <option value="tibber">Tibber</option>}
      </select>
      {preset && preset.price_source === "dayahead" && (
        <>
          <label className="field-label" htmlFor="supplier-markup">{T.markup}</label>
          <input
            id="supplier-markup"
            data-testid="supplier-markup"
            type="number"
            step="0.0005"
            min={0}
            max={0.5}
            value={markup}
            readOnly={!editable || !canOperate}
            onChange={(e) => preset && onPatch(presetPatch({
              ...preset, export_fee_eur_per_kwh: exportFee(values, preset.export_fee_eur_per_kwh),
            }, Number(e.target.value)))}
          />
          <p className="settings-group-hint">{T.dayahead}</p>
        </>
      )}
      {preset && preset.price_source === "tibber" && <p className="settings-group-hint">{T.tibber}</p>}
      {preset && (
        <p className="settings-group-hint" data-testid="supplier-export-fee">
          {T.exportFee(eurDigits(exportFee(values, preset.export_fee_eur_per_kwh), 3))}
          {displayNote(preset) ? ` ${displayNote(preset)}` : ""}
        </p>
      )}
      {preset?.battery_tax_refund && <p className="settings-group-hint">{T.refund}</p>}
      {list.last_checked ? (
        <p className="settings-group-hint" data-testid="supplier-checked">
          {T.checked(fmtDate(list.last_checked), list.origin === "relay")}
        </p>
      ) : (
        <p className="settings-group-hint" data-testid="supplier-unavailable">{T.unavailable}</p>
      )}
      {preset && preset.price_source === "dayahead" && list.current
        && list.current.supplier === current && list.current.live_provider === null && (
        <p className="settings-group-hint" data-testid="supplier-not-live">{T.notLive}</p>
      )}
      {preset && <p className="settings-group-hint">{T.restart}</p>}
    </div>
  );
}

export function SupplierCard(props: {
  values: Values;
  canOperate: boolean;
  onPatch: (patch: Values) => void;
}) {
  const [list, setList] = useState<SupplierList | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let alive = true;
    apiFetch("/api/suppliers")
      .then((r) => (r.ok ? (r.json() as Promise<SupplierList>) : null))
      .then((v) => {
        if (!alive) return;
        if (v) setList(v);
        else setFailed(true);
      })
      .catch(() => alive && setFailed(true));
    return () => {
      alive = false;
    };
  }, []);
  if (list) return <SupplierCardView list={list} {...props} />;
  if (!failed) return null;
  // The generic fields are hidden in favour of this card: never leave the choice unreachable.
  const current = String(props.values["prices.supplier"] ?? "");
  const fallback: SupplierList = {
    last_checked: "", origin: "bundled",
    suppliers: current ? [{
      id: current, name: current, price_source: current === "tibber" ? "tibber" : "dayahead",
      markup_eur_per_kwh: Number(props.values["prices.supplier_markup_eur_per_kwh"] ?? 0),
      export_fee_eur_per_kwh: 0, battery_tax_refund: null,
    }] : [],
  };
  return <SupplierCardView list={fallback} {...props} />;
}
