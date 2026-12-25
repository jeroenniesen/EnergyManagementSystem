import { useEffect, useState } from "react";

import { apiFetch } from "./auth";
import { locale, tr } from "./i18n";

type Amounts = {
  grid_import_kwh: number;
  grid_export_kwh: number;
  grid_cost_eur: number | null;
  saved_eur: number | null;
};
type Day = {
  day: string;
  ok: boolean;
  samples: Amounts;
  meter: Amounts;
};
type Check = { active: boolean; ready: boolean; days: Day[] };

/** Money from power samples next to money from the meter readings, for the last seven days. */
export function MeterCheck() {
  const [check, setCheck] = useState<Check | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    apiFetch("/api/diagnostics/meter-check", { signal: controller.signal })
      .then((r) => (r.ok ? r.json() : null))
      .then((body: Check | null) => setCheck(body))
      .catch(() => undefined);
    return () => controller.abort();
  }, []);

  if (!check || !check.days.length) return null;
  const eur = (value: number | null) =>
    value === null ? "–" : new Intl.NumberFormat(locale(), { style: "currency", currency: "EUR" }).format(value);
  const kwh = (value: number) =>
    `${new Intl.NumberFormat(locale(), { minimumFractionDigits: 1, maximumFractionDigits: 1 }).format(value)} kWh`;
  const date = (day: string) =>
    new Date(`${day}T12:00:00`).toLocaleDateString(locale(), { weekday: "short", day: "numeric", month: "short" });
  const good = check.days.filter((d) => d.ok).length;

  return (
    <div className="model-health" data-testid="meter-check">
      <span className="metric-label">{tr("Bedragen uit meterstanden", "Money from meter readings")}</span>
      <p className="settings-group-hint">
        {check.active
          ? tr("EMS rekent nieuwe dagen met de stand van je netmeter.", "EMS calculates new days with the readings of your grid meter.")
          : check.ready
            ? tr(
                "De meterstanden kloppen al zeven dagen. Je kunt ze aanzetten bij Instellingen, met Money from meter readings.",
                "The meter readings have been right for seven days. You can switch them on in Settings, under Money from meter readings.",
              )
            : tr(
                `EMS rekent nu met een vermogensmeting om de paar minuten. De meterstanden kloppen op ${good} van de 7 dagen. Zet ze pas aan als dat 7 is.`,
                `EMS now uses a power sample every few minutes. The meter readings are right on ${good} of 7 days. Switch them on once that is 7.`,
              )}
      </p>
      <details>
        <summary>{tr("Vergelijk per dag", "Compare per day")}</summary>
        <div className="chart-table-scroll" tabIndex={0} role="region" aria-label={tr("Vergelijking per dag", "Comparison per day")}>
          <table className="meter-check-table">
            <thead>
              <tr>
                <th>{tr("Dag", "Day")}</th>
                <th>{tr("Afname, metingen", "Import, samples")}</th>
                <th>{tr("Afname, meterstand", "Import, meter")}</th>
                <th>{tr("Kosten, metingen", "Cost, samples")}</th>
                <th>{tr("Kosten, meterstand", "Cost, meter")}</th>
                <th>{tr("Klopt", "Right")}</th>
              </tr>
            </thead>
            <tbody>
              {check.days.map((d) => (
                <tr key={d.day}>
                  <td>{date(d.day)}</td>
                  <td>{kwh(d.samples.grid_import_kwh)}</td>
                  <td>{kwh(d.meter.grid_import_kwh)}</td>
                  <td>{eur(d.samples.grid_cost_eur)}</td>
                  <td>{eur(d.meter.grid_cost_eur)}</td>
                  <td>{d.ok ? tr("Ja", "Yes") : tr("Nee", "No")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </div>
  );
}
