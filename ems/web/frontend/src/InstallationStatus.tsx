import { useEffect, useState } from "react";
import { exportFee } from "./SupplierCard";
import { apiFetch } from "./auth";
import { locale, tr } from "./i18n";
import { SectionIcon } from "./icons";
import type { LiveWritingStatus } from "./topbarChips";

type Values = Record<string, string | number | boolean>;
type Signal = { state: string; updated_at?: string | null };
type Tower = { ip: string; online: boolean; soc_pct?: number; capacity_kwh?: number };
type Diagnostics = { towers?: Tower[]; version?: string; checked_at?: string; signals: Record<string, Signal> };
type Status = LiveWritingStatus & {
  grid_power_w?: number; solar_power_w?: number; house_load_w?: number;
  non_ev_load_w?: number; battery_reachable?: boolean; soc_pct?: number;
};

async function readDiagnostics(): Promise<Diagnostics> {
  const response = await apiFetch("/api/settings/diagnostics");
  if (response.status === 404) {
    const old = await apiFetch("/api/freshness");
    if (!old.ok) throw Error();
    const pairs = Object.entries(await old.json() as Record<string, string>);
    return { signals: Object.fromEntries(pairs.map(([k, state]) => [k, { state }])) };
  }
  if (!response.ok) throw Error();
  return response.json();
}

function stamp(date?: string | null) {
  if (!date || isNaN(Date.parse(date))) return "—";
  return new Date(date).toLocaleString(locale(), { dateStyle: "short", timeStyle: "short" });
}

export function deviceRows(values: Values, signals: Diagnostics["signals"], status: Status | null, measurements: Tower[] = []) {
  const addr = (key: string) => String(values[key] ?? "").trim();
  const towers = [...new Set([addr("battery.indevolt_ip"), ...addr("battery.indevolt_ips_extra").split(",")]
    .map(ip => ip.trim()).filter(Boolean))];
  const total = status?.house_load_w;
  const home = status?.non_ev_load_w;
  const batteryDown = status?.battery_reachable === false;
  const car = typeof total === "number" && typeof home === "number" && home >= 0 && home <= total &&
    !batteryDown && ["grid", "battery", "solar"].every(k => signals[k]?.state === "fresh")
    ? total - home : undefined;
  const device = (key: string, title: string, addresses: string[], value?: number, unit = " W", tower?: Tower) => {
    const signal = signals[key];
    const state = tower ? (tower.online ? "fresh" : "missing") :
      key === "battery" && batteryDown ? "missing" : key === "battery" && towers.length > 1 ? undefined : signal?.state;
    return { key, title, addresses: addresses.filter(Boolean), state, date: tower || (key === "battery" && towers.length > 1) ? null : stamp(signal?.updated_at), capacity: tower?.capacity_kwh,
      reading: state === "fresh" && typeof value === "number" && Number.isFinite(value)
        ? Math.round(value).toLocaleString(locale()) + unit : null };
  };
  return [
    ...towers.map((ip, index) => {
      const tower = measurements.find(t => t.ip === ip);
      const name = index === 0 ? tr("Hoofdtoren", "Main tower") : tr("Toren ", "Tower ") + (index + 1);
      return device("battery", name + " · Indevolt", [ip], tower ? tower.soc_pct : status?.soc_pct, "%", tower);
    }),
    device("grid", tr("Netmeter (P1)", "Grid meter (P1)"), [addr("meters.p1_ip")], status?.grid_power_w),
    device("solar", tr("Zonnemeter", "Solar meter"), [addr("meters.solar_ip")], status?.solar_power_w),
    device("ev", tr("Laadpaalmeter", "EV meter"), [addr("meters.car_ip")], car),
  ].filter(row => row.addresses.length);
}

export function InstallationStatus({ values, diagnostic, open, onStatus }: {
  values: Values; diagnostic: boolean; open: (section: string) => void; onStatus: (s: Status | null) => void;
}) {
  const [snapshot, setSnapshot] = useState<{ data: Diagnostics; status: Status | null }>();
  const [failed, setFailed] = useState(false);
  const [request, retry] = useState(0);
  useEffect(() => {
    let current = true;
    setSnapshot(undefined);
    onStatus(null);
    setFailed(false);
    const status = apiFetch("/api/status").then(r => r.ok ? r.json() : null).catch(() => null)
      .then(s => { if (current) onStatus(s); return s; });
    Promise.all([readDiagnostics(), status]).then(([data, status]) => {
      if (!current) return;
      if (!data?.signals) throw Error();
      setSnapshot({ data, status });

    }).catch(() => { if (current) setFailed(true); });
    return () => { current = false; };
  }, [request, onStatus]);
  const rows = snapshot ? deviceRows(values, snapshot.data.signals, snapshot.status, snapshot.data.towers) : [];
  const count = rows.filter(r => r.state === "fresh").length;
  const issue = count !== rows.length;
  const warning = rows.find(row => row.state !== "fresh");
  const labels: Record<string, string> = {
    fresh: tr("Actueel", "Up to date"), stale: tr("Verouderd", "Outdated"), missing: tr("Geen signaal", "No signal"),
  };
  const button = tr("Opnieuw controleren", "Check again");
  return <section className="install-status" data-testid="installation-status">
    <div className="install-hero" role="status">
      {rows.length > 0 && <strong className={issue ? "issue" : ""} style={{
        backgroundImage: "conic-gradient(currentColor " + (100 * count / rows.length) + "%, var(--line) 0)",
      }}><span>{count}/{rows.length}</span></strong>}
      <div><b>{failed ? tr("Controle mislukt", "Check failed") : !snapshot ? tr("Controleren…", "Checking…")
        : !rows.length ? tr("Geen apparaten ingesteld", "No devices configured")
        : issue ? tr("Controleer je metingen", "Check your readings")
        : tr("Alle metingen zijn actueel", "All readings are up to date")}</b>
        {warning && <small>{warning.title} · {labels[warning.state ?? ""] ?? tr("Onbekend", "Unknown")}</small>}
        {snapshot && <small>{snapshot.status?.dev_mode && snapshot.status.dev_mode !== "live" ? tr("Voorbeeldgegevens · ", "Sample data · ") : ""}
          {tr("Laatste controle", "Last check")} · {stamp(snapshot.data.checked_at)}</small>}
        {snapshot && !snapshot.status && <small>{tr("Vermogens niet beschikbaar", "Power readings unavailable")}</small>}
      </div>
    </div>
    {diagnostic && snapshot && <p>{tr("EMS bereikbaar", "EMS reachable")} · {snapshot.data.version ?? "—"}</p>}
    {rows.map(row => <details key={row.title} className="install-device"
      open={diagnostic && row.state !== "fresh"}>
      <summary>
        <SectionIcon group={row.key === "ev" ? "ev" : row.key === "solar" ? "site" : row.key === "grid" ? "meters" : "battery"}/>
        <span>{row.title}<small>{row.addresses.join(" · ")}</small></span>
        <span className={row.state === "fresh" ? "ok" : "issue"}>
          {row.reading && <b>{row.reading}</b>}<small>{labels[row.state ?? ""] ?? tr("Onbekend", "Unknown")}</small>
        </span>
      </summary>
      {row.date && <p>{tr("Laatste meting", "Last reading")} · {row.date}</p>}
      {row.capacity != null && <p>{tr("Capaciteit", "Capacity")} · {row.capacity.toLocaleString(locale())} kWh</p>}
      {row.state !== "fresh" && <p className="install-guidance">{tr("Controleer voeding, netwerk en het ingestelde adres.", "Check power, network and the configured address.")}</p>}
      <button type="button" className="btn-ghost" onClick={() => open(row.key === "battery" ? "battery" : "meters")}>
        {tr("Aansluiting bekijken", "View connection")}</button>
    </details>)}
    <div className="install-actions">
      <button type="button" className="btn-ghost" disabled={!snapshot && !failed} onClick={() => retry(n => n + 1)}>{button}</button>
      <button type="button" className="btn-ghost" onClick={() => open(diagnostic ? "overview" : "diagnostics")}>
        {diagnostic ? tr("Installatiestatus", "Installation status") : tr("Diagnose", "Diagnostics")}</button>
    </div>
  </section>;
}

export function ContractExample({ values }: { values: Values }) {
  // Example all-in prices, before the user's additional grid fees. A preset's export
  // fee already includes its markup. Never subtract that markup a second time.
  const fee = (key: string) => Number(values[key] ?? 0);
  const markup = values["prices.supplier"] && values["prices.supplier"] !== "tibber" ? fee("prices.supplier_markup_eur_per_kwh") : 0;
  const buy = .24 + markup + (values["grid_fees.price_includes_all_fees"] ? 0 : fee("grid_fees.import_fee_eur_per_kwh"));
  const model = values["prices.export_price_model"];
  const combined = fee("grid_fees.export_fee_eur_per_kwh");
  // Tibber's all-in price holds its purchase fee, also without a supplier preset (ems/feed_in.py).
  const tibber = !values["prices.supplier"] || values["prices.supplier"] === "tibber";
  const embedded = tibber ? .0248 : fee("prices.supplier_markup_eur_per_kwh");
  const deduction = exportFee(values);
  const market = (.24 + markup - fee("prices.energy_tax_eur_per_kwh") - embedded) / 1.21;
  const sell = model === "net_metering" ? .24 + markup - combined
    : (model === "fixed" ? fee("prices.fixed_feed_in_eur_per_kwh") : market) - deduction;
  const price = (x: number) => x.toLocaleString(locale(), { style: "currency", currency: "EUR", maximumFractionDigits: 5 });
  return <section className="install-note" data-testid="contract-example">
    <b>{tr("Rekenvoorbeeld per kWh", "Example per kWh")}</b>
    <p>{tr("Bij een voorbeeldprijs van", "At an example price of")} {price(.24)} {tr("vóór extra kosten", "before extra fees")}</p>
    <div>{tr("Afname", "Import")} <b>{price(buy)}</b></div>
    <div>{tr("Teruglevering", "Export")} <b>{price(sell)}</b></div>
  </section>;
}
