import { useEffect, useState } from "react";
import { Icon, type IconName } from "./icons";
import { apiFetch } from "./auth";
import { tr } from "./i18n";

type Battery = {
  towers: {
    ip: string;
    role: string | null;
    capacity_kwh: number | null;
    soc_pct: number | null;
    charge_w: number | null;
    ac_limit_w: number | null;
    output_w: number | null;
    backup_soc: number | null;
    meter_connected: boolean | null;
  }[];
  total_kwh: number | null;
  ems: {
    usable_kwh: number;
    max_charge_w: number;
    max_discharge_w: number;
    min_reserve_soc: number;
  };
};
async function read<T>(body: object): Promise<T> {
  const response = await apiFetch("/api/settings/house", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) throw Error(String(response.status));
  return response.json();
}
function BatteryPreview({ onCapacity }: { onCapacity?: (value: number) => void }) {
  const [usable, confirm] = useState(false);
  const [battery, set] = useState<Battery>(),
    [attempt, retry] = useState(0),
    [failed, fail] = useState(false);
  useEffect(() => {
    let active = true;
    fail(false);
    read<Battery>({ action: "battery_preview" })
      .then((b) => {
        if (active) {
          set(b);
        }
      })
      .catch(() => {
        if (active) fail(true);
      });
    return () => {
      active = false;
    };
  }, [attempt]);
  if (failed)
    return (
      <p role="alert">
        {tr(
          "Geen thuisaccu uitgelezen. Controleer de torens in Setup.",
          "No home battery data. Check towers in Setup.",
        )}{" "}
        <button
          type="button"
          className="hh-link"
          onClick={() => retry(attempt + 1)}
        >
          {tr("Opnieuw", "Retry")}
        </button>
      </p>
    );
  if (!battery)
    return <p role="status">{tr("Torens uitlezen…", "Reading towers…")}</p>;
  const { towers, total_kwh: total, ems } = battery;
  const unit = (n: number | null, u: string) => (n == null ? "—" : n + " " + u);
  return (
    <>
      <p className="hh-note">
        Indevolt · {tr("Alleen uitlezen", "Monitoring only")}
      </p>
      {towers.map((t, i) => (
        <div key={i}>
          <div className="hh-line">
            <b>
              {t.ip} ·{" "}
              {t.role === "none"
                ? tr("Zelfstandig", "Standalone")
                : t.role === "master"
                  ? tr("Hoofdtoren", "Main tower")
                  : t.role === "slave"
                    ? tr("Extra toren", "Additional tower")
                    : "—"}
            </b>
            <span>
              {unit(t.capacity_kwh, "kWh")} · {unit(t.soc_pct, "%")}
            </span>
          </div>
          <details>
            <summary>{tr("Apparaatinstellingen", "Device settings")}</summary>
            <div className="hh-line">
              {tr("Maximaal laden", "Maximum charge")}
              <b>{unit(t.charge_w, "W")}</b>
            </div>
            <div className="hh-line">
              {tr("AC-laadlimiet", "AC charge limit")}
              <b>{unit(t.ac_limit_w, "W")}</b>
            </div>
            <div className="hh-line">
              {tr("Nominaal uitgangsvermogen", "Rated output")}
              <b>{unit(t.output_w, "W")}</b>
            </div>
            <div className="hh-line">
              {tr("Back-upreserve", "Backup reserve")}
              <b>{unit(t.backup_soc, "%")}</b>
            </div>
            <div className="hh-line">
              {tr("Meter verbonden", "Meter connected")}
              <b>
                {t.meter_connected == null
                  ? "—"
                  : t.meter_connected
                    ? tr("Ja", "Yes")
                    : tr("Nee", "No")}
              </b>
            </div>
          </details>
        </div>
      ))}
      <h4>{tr("Nu in EMS", "Currently in EMS")}</h4>
      <div className="hh-line">
        {tr("Bruikbaar", "Usable")}
        <b>{unit(ems.usable_kwh, "kWh")}</b>
      </div>
      <div className="hh-line">
        {tr("Laden / ontladen", "Charge / discharge")}
        <b>
          {unit(ems.max_charge_w, "W")} / {unit(ems.max_discharge_w, "W")}
        </b>
      </div>
      <div className="hh-line">
        {tr("Reserve", "Reserve")}
        <b>{unit(ems.min_reserve_soc, "%")}</b>
      </div>
      {total == null ? (
        <p className="hh-warning">
          {tr(
            "Geen betrouwbaar totaal. Controleer de verbinding en de rol van elke toren.",
            "No reliable total. Check each tower’s connection and role.",
          )}
        </p>
      ) : (
        <>
          <p>
            {tr("Nominale capaciteit", "Rated capacity")} · <b>{total} kWh</b>
          </p>
          <p>
            {tr(
              "Neem dit alleen over als de volledige capaciteit bruikbaar is. Controleer de waarde vóór het opslaan. Vermogen en reserve blijven gelijk.",
              "Use this only if the full capacity is usable. Review before saving. Power limits and reserve stay unchanged.",
            )}
          </p>
          {total !== ems.usable_kwh && (
            <>
              <label>
                <input
                  type="checkbox"
                  checked={usable}
                  onChange={(e) => confirm(e.target.checked)}
                />
                {tr(
                  "Ik heb alle torens gecontroleerd en de volledige capaciteit is bruikbaar.",
                  "I checked all towers and the full capacity is usable.",
                )}
              </label>
              <button
                type="button"
                className="hh-primary"
                disabled={!onCapacity || !usable}
                onClick={() => onCapacity?.(total)}
              >
                {tr("Capaciteit invullen", "Fill in capacity")}
              </button>
            </>
          )}
        </>
      )}
    </>
  );
}
/** Draw a part of the home without linking it, such as a heat pump or another brand. */
export function DrawDevice({ battery, taken, onCapacity, add, close, categories }: {
  /** The battery is already in the layout: show what its towers report. */
  battery: boolean;
  /** Only one of these fits in a layout and it is there already. */
  taken: string[];
  onCapacity?: (value: number) => void;
  add: (kind: string) => void;
  close: () => void;
  categories: { key: string; label: string; icon: IconName }[];
}) {
  const [towers, show] = useState(false);
  const hints: Record<string, string> = {
    battery: battery ? tr("Capaciteit en torens bekijken", "View capacity and towers") : "",
    heat: tr("Warmtepomp of boiler", "Heat pump or boiler"),
    load: tr("Overige verbruikers", "Other loads"),
  };
  return (
    <div className="hh-devices">
      <div className="hh-line">
        {towers && (
          <button type="button" className="hh-link" onClick={() => show(false)}>
            ‹ {tr("Terug", "Back")}
          </button>
        )}
        <h3>{towers ? tr("Thuisaccu", "Home battery") : tr("Wat wil je tekenen?", "What do you want to draw?")}</h3>
        <button type="button" className="hh-link" aria-label={tr("Sluiten", "Close")} onClick={close}>
          ✕
        </button>
      </div>
      {towers ? (
        <BatteryPreview onCapacity={onCapacity} />
      ) : (
        <>
          <p>
            {tr(
              "Dit zet een onderdeel in je indeling, zonder het te koppelen. Wil je metingen zien? Kies dan Apparaat toevoegen.",
              "This puts a part in your layout without linking it. To see readings, choose Add device.",
            )}
          </p>
          <div className="hh-options">
            {categories.map((c) => (
              <button type="button" key={c.key} data-device={c.key} className="hh-node" disabled={taken.includes(c.key)}
                onClick={() => (c.key === "battery" && battery ? show(true) : add(c.key))}>
                <Icon name={c.icon} />
                <span>
                  {c.label}
                  <small>{taken.includes(c.key) ? tr("Staat al in je indeling", "Already in your layout") : hints[c.key]}</small>
                </span>
              </button>
            ))}
          </div>
        </>
      )}
    </div>
  );
}
