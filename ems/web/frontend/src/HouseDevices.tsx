import { SmartPlugs, PlugIcon } from "./SmartPlugs";
import { useEffect, useState } from "react";
import { Icon, type IconName } from "./icons";
import { apiFetch } from "./auth";
import { tr } from "./i18n";
import { PeblarSetup } from "./PeblarSetup";
import { persistSetupStep } from "./setupFlow";
import type { Snapshot } from "./HouseSettings";

type Props = {
  initial?:Found;
  snapshot: Snapshot;
  dirty: boolean;
  wait: (pending: boolean) => void;
  reload: () => void;
  onCapacity?: (value: number) => void;
  setup?: () => void;
  add: (kind: string) => void;
  close: () => void;
  categories: { key: string; label: string; icon: IconName }[];
};
type Meter = { model: string; source: string; watts: number };
export type Found = {
  needs_local_api?:boolean;
  ip: string;
  kind: string;
  brand: string;
  model: string;
  detail: string;
};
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
export function BatteryPreview({
  onCapacity,
  addresses,
  onVerified,
}: Pick<Props, "onCapacity"> & {
  addresses?: string;
  onVerified?: (addresses: string) => void;
}) {
  const [usable, confirm] = useState(false);
  const [battery, set] = useState<Battery>(),
    [attempt, retry] = useState(0),
    [failed, fail] = useState(false);
  useEffect(() => {
    let active = true;
    fail(false);
    read<Battery>({
      action: "battery_preview",
      addresses: addresses
        ?.split(",")
        .map((ip) => ip.trim())
        .filter(Boolean),
    })
      .then((b) => {
        if (active) {
          set(b);
          if (addresses && b.total_kwh != null) onVerified?.(addresses);
        }
      })
      .catch(() => {
        if (active) fail(true);
      });
    return () => {
      active = false;
    };
  }, [attempt, addresses, onVerified]);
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
          {!addresses && total !== ems.usable_kwh && (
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
function Submeter({
  snapshot,
  wait,
  reload,
  initial,
}: { initial: string } & Pick<Props, "snapshot" | "wait" | "reload">) {
  const [ip, address] = useState(initial),
    [meter, result] = useState<Meter>(),
    [error, fail] = useState(""),
    [name, setName] = useState(""),
    [parent, select] = useState("grid");
  async function submit() {
    wait(true);
    fail("");
    try {
      const m = await read<Meter>({
        action: meter ? "meter_pair" : "meter_preview",
        ip: ip.trim(),
        source: meter?.source,
        name,
        parent,
        revision: snapshot.revision,
      });
      if (meter) reload();
      else result(m);
    } catch (e) {
      result(undefined);
      fail(
        String(e).includes("424")
          ? tr(
              "Controleer of de bestaande meters bereikbaar zijn.",
              "Check that existing meters are reachable.",
            )
          : String(e).includes("403")
            ? tr("Log thuis in als beheerder.", "Sign in at home as admin.")
            : String(e).includes("409")
              ? tr(
                  "Meter al in gebruik of indeling gewijzigd. Vernieuw Mijn huis.",
                  "Meter already in use or layout changed. Refresh My home.",
                )
              : tr(
                  "Controleer het adres en de lokale API van je kWh-meter.",
                  "Check your kWh meter address and local API.",
                ),
      );
    } finally {
      wait(false);
    }
  }
  return (
    <>
      <h4>HomeWizard kWh</h4>
      <label className="hh-line">
        {tr("Lokaal IP-adres", "Local IP address")}
        <input
          type="text"
          maxLength={15}
          value={ip}
          onChange={(e) => {
            result(undefined);
            address(e.target.value);
          }}
        />
      </label>
      {meter && (
        <>
          <p className="hh-note" role="status">
            {meter.model} · {meter.watts} W
          </p>
          <label className="hh-line">
            {tr("Naam", "Name")}
            <input
              type="text"
              value={name}
              maxLength={60}
              onChange={(e) => setName(e.target.value)}
            />
          </label>
          <label className="hh-line">
            {tr("Aangesloten achter", "Connected behind")}
            <select value={parent} onChange={(e) => select(e.target.value)}>
              {snapshot.layout.nodes
                .filter((n) => ["meter", "grid"].includes(n.kind))
                .map((n) => (
                  <option key={n.id} value={n.id}>
                    {n.name || n.id}
                  </option>
                ))}
            </select>
          </label>
        </>
      )}
      {error && (
        <p role="alert" className="hh-warning">
          {error}
        </p>
      )}
      <button
        type="button"
        className="hh-primary"
        disabled={!ip.trim()}
        onClick={submit}
      >
        {meter
          ? tr("Aan concept toevoegen", "Add to draft")
          : tr("Meter uitlezen", "Read meter")}
      </button>
    </>
  );
}
export function AddDevice(props: Props) {
  const {
    snapshot,
    dirty,
    wait,
    reload,
    onCapacity,
    setup,
    close,
    add,
    categories,
  } = props;
  const selected=props.initial?.kind;
  const [kind, pick] = useState(selected==="kwh"?"meter":selected??""),
    [ip, setIP] = useState(props.initial?.ip??""),
    [devices, set] = useState<Found[]>(),
    [busy, searching] = useState(false);
  const config = snapshot.peblar,
    live = snapshot.commissioning ?? (config && config.source !== "demo");
  const hints: Record<string, string> = {
    charger: "Peblar Business",
    meter: "HomeWizard kWh",
    battery: tr("Indevolt · torens", "Indevolt · towers"),
    solar: tr("Productiemeter", "Production meter"),
    heat: tr("Warmtepomp of boiler", "Heat pump or boiler"),
    load: tr("Overige verbruikers", "Other loads"),
  };
  const [brand, plugBrand] = useState<"shelly" | "homewizard">();
  async function discover() {
    searching(true);
    try {
      const r = await apiFetch("/api/setup/discover?house=true&plugs=true", {
        method: "POST",
      });
      if (!r.ok) throw Error();
      set(
        (await r.json()).devices.filter((d: Found) =>
          ["charger", "kwh", "battery", "p1", "plug"].includes(d.kind),
        ),
      );
    } catch {
      set([]);
    } finally {
      searching(false);
    }
  }
  function select(key: string, ip = "") {
    setIP(ip);
    if (
      (live && ["charger", "meter", "battery"].includes(key)) ||
      (key === "battery" &&
        snapshot.layout.nodes.some((n) => n.kind === "battery"))
    )
      pick(key);
    else add(key);
  }
  if (kind === "plug")
    return <SmartPlugs mode="add" platform={brand} close={() => pick("")} />;
  const hasCharger = snapshot.layout.nodes.some((n) => n.kind === "charger");
  const hasBattery = snapshot.layout.nodes.some((n) => n.kind === "battery");
  return (
    <div className="hh-devices">
      <div className="hh-line">
        {kind && (
          <button type="button" className="hh-link" onClick={() => pick("")}>
            ‹ {tr("Terug", "Back")}
          </button>
        )}
        <h3>
          {categories.find((c) => c.key === kind)?.label ??
            tr("Wat wil je toevoegen?", "What would you like to add?")}
        </h3>
        <button
          type="button"
          className="hh-link"
          aria-label={tr("Sluiten", "Close")}
          onClick={close}
        >
          ✕
        </button>
      </div>
      {!kind ? (
        <>
          {live && (
            <>
              <button
                type="button"
                className="hh-link"
                disabled={busy}
                onClick={discover}
              >
                {busy
                  ? tr("Zoeken…", "Searching…")
                  : tr("Zoek op je netwerk", "Search your network")}
              </button>
              {devices?.length === 0 && (
                <p role="status">
                  {tr(
                    "Geen resultaten. Kies hieronder een categorie.",
                    "No results. Choose a category below.",
                  )}
                </p>
              )}
              {devices?.map((d) => (
                <button
                  type="button"
                  className="hh-node"
                  data-found="true"
                  key={d.ip + d.kind} disabled={d.needs_local_api}
                  onClick={() =>
                    d.kind === "p1" && setup
                      ? (persistSetupStep("p1"), setup())
                      : d.kind === "plug"
                        ? (plugBrand(d.brand === "Shelly" ? "shelly" : "homewizard"), pick("plug"))
                      : select(
                          d.kind === "kwh" || d.kind === "p1"
                            ? "meter"
                            : d.kind,
                          d.kind === "p1" ? "" : d.ip,
                        )
                  }
                >
                  <Icon
                    name={
                      d.kind === "charger"
                        ? "bolt"
                        : d.kind === "battery"
                          ? "battery-level"
                          : "insights"
                    }
                  />
                  <span>
                    {d.brand} {d.model}
                    <small>
                      {d.ip} · {d.needs_local_api?tr("Zet de lokale API aan in HomeWizard","Enable Local API in HomeWizard"):d.detail}
                    </small>
                  </span>
                  ›
                </button>
              ))}
            </>
          )}
          <div className="hh-options">
            <button type="button" className="hh-node" disabled={dirty} onClick={()=>{ plugBrand(undefined); pick("plug"); }}>
              <PlugIcon/><span>{tr("Slimme stekker", "Smart plug")}<small>Shelly · HomeWizard · Matter · Home Assistant</small></span>
            </button>
            {categories.map((c) => (
              <button
                type="button"
                key={c.key}
                data-device={c.key}
                className="hh-node"
                onClick={() => select(c.key)}
              >
                <Icon name={c.icon} />
                <span>
                  {c.label}
                  <small>{hints[c.key]}</small>
                </span>
              </button>
            ))}
          </div>
        </>
      ) : (
        <>
          {dirty ? (
            <p className="hh-note">
              {tr(
                "Bewaar eerst je indeling als concept.",
                "Save your layout as a draft first.",
              )}
            </p>
          ) : (
            <>
              {kind === "charger" && config && (
                <PeblarSetup
                  config={config}
                  revision={snapshot.revision}
                  wait={wait}
                  reload={reload}
                  dirty={dirty}
                  startIP={ip}
                />
              )}
              {kind === "meter" && (
                <Submeter
                  snapshot={snapshot}
                  wait={wait}
                  reload={reload}
                  initial={ip}
                />
              )}
              {kind === "battery" && live && (
                <BatteryPreview
                  key={ip}
                  addresses={ip || undefined}
                  onCapacity={onCapacity}
                />
              )}
              {setup && kind !== "charger" && (
                <button
                  type="button"
                  className="hh-link"
                  onClick={() => {
                    persistSetupStep(
                      kind === "battery" ? "house-battery" : "p1",
                    );
                    setup();
                  }}
                >
                  {kind === "battery"
                    ? tr("Torens koppelen via Setup", "Connect towers in Setup")
                    : tr("P1 koppelen via Setup", "Connect P1 in Setup")}
                </button>
              )}
            </>
          )}
          {kind === "charger" && hasCharger ? null : kind === "battery" &&
            hasBattery ? (
            <p>
              {tr(
                "Alle torens vormen samen één thuisaccu.",
                "All towers form one home battery.",
              )}
            </p>
          ) : (
            <button type="button" className="hh-link" onClick={() => add(kind)}>
              {tr("Alleen in de indeling toevoegen", "Add to layout only")}
            </button>
          )}
        </>
      )}
    </div>
  );
}
