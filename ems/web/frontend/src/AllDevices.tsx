import { useCallback, useEffect, useRef, useState } from "react";
import { apiFetch } from "./auth";
import { locale, tr } from "./i18n";
import { Icon, type IconName } from "./icons";
import { pollVisible } from "./pollVisible";
import { DeviceRoles } from "./DeviceRoles";
import { DevicePage } from "./DevicePage";
import { PlugIcon } from "./SmartPlugs";
import { watts } from "./power";
import "./smartPlugs.css";

type Text = { nl: string; en: string };
export type Entity = {
  key: string;
  name: Text;
  unit: string;
  extra: boolean;
  value: number | null;
  text: Text | null;
  estimated: boolean;
  state: "fresh" | "stale" | "missing";
  at: string | null;
};
type Option = { key: string; name: Text };
export type HomeDevice = {
  id: string;
  kind: string;
  name: Text;
  brand: string;
  model: string;
  room: string;
  state: Entity["state"];
  entities: Entity[];
  parts: HomeDevice[];
  settings: { key: string; name: Text; value: string; confirm: string; options: Option[]; allowed: boolean }[];
  actions: { key: string; name: Text; confirm: boolean; allowed: boolean; ask?: boolean }[];
  plug?: string;
  purpose?: string;
  switching?: boolean;
  access_lost?: boolean;
  /** A plug: the kind of appliance, the meter above it and how EMS reads it. */
  appliance?: string;
  parent?: string;
  platform?: string;
  /** An extra energy meter: what it measures. */
  measures?: string;
  /** How careful the switch of a plug is. */
  guard?: "direct" | "ask" | "locked";
  alerts?: { offline: boolean; done?: boolean };
};
export type Overview = { demo: boolean; editable: boolean; manage?: boolean; appliances_pending: boolean; devices: HomeDevice[] };

export const say = (t: Text) => tr(t.nl, t.en);

/** A missing reading is a dash, never a zero. */
export function reading(e: Entity): string {
  if (e.text) return say(e.text);
  if (e.value == null) return "—";
  if (e.unit === "W" && Math.abs(e.value) >= 1000)
    return (e.estimated ? "≈ " : "") + watts(e.value);
  const digits = ["W", "V", "%", "var", "VA", "dBm", "h", "km"].includes(e.unit) ? 0 : 2;
  const number = e.value.toLocaleString(locale(), { maximumFractionDigits: digits });
  return (e.estimated ? "≈ " : "") + number + (e.unit === "%" ? "%" : e.unit && "\u00a0" + e.unit);
}

/** Direction in words, because a minus sign means something else per device. */
export function flow(kind: string, watts: number | null): string {
  if (watts == null || Math.abs(watts) < 1) return "";
  if (kind === "grid") return watts > 0 ? tr("Afname", "Importing") : tr("Teruglevering", "Exporting");
  if (kind === "battery" || kind === "tower")
    return watts > 0 ? tr("Ontlaadt", "Discharging") : tr("Laadt", "Charging");
  return "";
}

export function shown(d: HomeDevice, e: Entity): string {
  const way = e.key === "power" ? flow(d.kind, e.value) : "";
  return way ? way + " " + reading({ ...e, value: Math.abs(e.value!) }) : reading(e);
}

/** What matters now. Totals and today's use have no room for their name here, so they stay inside. */
export function summary(d: HomeDevice): string {
  return d.entities
    .filter((e) => ["soc", "state", "power"].includes(e.key) && !e.extra && e.state !== "missing")
    .map((e) => shown(d, e))
    .join(" · ") || "—";
}

const symbols: Record<string, IconName> = {
  grid: "grid", solar: "solar", battery: "battery-level", charger: "bolt", car: "car",
  "car-meter": "insights", appliance: "bulb",
};

/** Is the plug on? Unknown when it does not say. */
export function isOn(d: HomeDevice): boolean | undefined {
  const text = d.entities.find((e) => e.key === "switch" && e.state === "fresh")?.text;
  return text?.en === "On" ? true : text?.en === "Off" ? false : undefined;
}

export function since(d: HomeDevice): string {
  if (d.access_lost) return tr("Toegang ontbreekt", "Access unavailable");
  if (d.state === "missing") return tr("Geen meting", "No reading");
  if (d.state === "fresh") return "";
  const at = d.entities.map((e) => e.at).filter(Boolean).sort().pop();
  return at
    ? tr("Laatste meting ", "Last reading ") +
        new Date(at).toLocaleString(locale(), { weekday: "short", hour: "2-digit", minute: "2-digit" })
    : tr("Verouderd", "Outdated");
}

/** The meter inside a charger can fail while the charger itself still answers. */
export function partTrouble(d: HomeDevice): string {
  const bad = d.parts.find((p) => p.id === "car-meter" && p.state !== "fresh");
  return bad ? say(bad.name) + ": " + since(bad).toLowerCase() : "";
}

export function Rows({ device, rows }: { device: HomeDevice; rows: Entity[] }) {
  return (
    <dl className="sp-rows">
      {rows.map((e) => (
        <div key={e.key}>
          <dt>{say(e.name)}</dt>
          <dd>{shown(device, e)}</dd>
        </div>
      ))}
    </dl>
  );
}

export function DeviceIcon({ kind }: { kind: string }) {
  return kind === "plug" ? <PlugIcon /> : <Icon name={symbols[kind] ?? "insights"} />;
}

/** Brand, room and what it is for. */
export function about(d: HomeDevice): string {
  const purpose = d.purpose === "solar" ? tr("Zonnepanelen", "Solar panels")
    : d.purpose === "car" ? tr("Auto", "Car")
    : d.measures === "pump" ? tr("Warmtepomp", "Heat pump") : d.measures === "boiler" ? "Boiler" : "";
  return [d.brand, d.room, purpose !== say(d.name) && purpose].filter(Boolean).join(" · ");
}

export function DeviceRow({ device: d, open }: { device: HomeDevice; open?: () => void }) {
  const trouble = d.access_lost || d.state !== "fresh";
  return (
    <button type="button" className="sp-line" onClick={open} data-device={d.id}>
      <DeviceIcon kind={d.kind} />
      <span>
        <b>{say(d.name)}</b>
        <small>{about(d)}</small>
        {trouble && <small className="sp-warn">{since(d)}</small>}
        {partTrouble(d) && <small className="sp-warn">{partTrouble(d)}</small>}
      </span>
      <b className="sp-now">{summary(d)}</b>
      <Icon name="next" />
    </button>
  );
}

/** The devices EMS reads. Costs no request to a device. */
export function useDevices() {
  const [data, set] = useState<Overview>(),
    [failed, fail] = useState(false),
    [revision, again] = useState(0);
  useEffect(() => {
    let active = true;
    const stop = pollVisible(async () => {
      try {
        const r = await apiFetch("/api/devices");
        const body = r.ok ? await r.json() : null;
        if (!Array.isArray(body?.devices)) throw Error();
        if (active) {
          set(body);
          fail(false);
        }
      } catch {
        if (active) fail(true);
      }
    }, 30_000);
    return () => {
      active = false;
      stop();
    };
  }, [revision]);
  const reload = useCallback(() => again((n) => n + 1), []);
  return { data, failed, reload };
}

/** Readings only, for someone who cannot open the settings of the home. */
export function AllDevices() {
  const { data, failed, reload } = useDevices();
  const [open, show] = useState(""),
    [saved, notice] = useState("");
  const last = useRef(""); // the row that gets the focus back
  useEffect(() => {
    if (open) last.current = open;
    else if (last.current) {
      document.querySelector<HTMLElement>(`[data-device="${CSS.escape(last.current)}"]`)?.focus();
      last.current = "";
    }
  }, [open]);
  function go(id: string, message = "") {
    notice(message);
    show(id);
  }
  if (!data)
    return (
      <p role="status">
        {failed ? tr("Apparaten niet bereikbaar", "Devices unavailable") : tr("Apparaten ophalen…", "Loading devices…")}
      </p>
    );
  const current = data.devices.find((d) => d.id === open);
  if (current)
    return (
      <DevicePage
        key={current.id}
        device={current}
        editable={data.editable}
        manage={!!data.manage && !data.demo}
        back={(message) => {
          go("", message);
          reload();
        }}
        reload={reload}
      />
    );
  const small = (d: HomeDevice) => ["plug", "appliance", "meter"].includes(d.kind);
  const groups = [
    { name: tr("Energie in huis", "Home energy"), devices: data.devices.filter((d) => !small(d)) },
    { name: tr("Stekkers en meters", "Plugs and meters"), devices: data.devices.filter(small) },
  ].filter((g) => g.devices.length);
  return (
      <section className="sp sp-flat" aria-label={tr("Apparaten", "Devices")} data-testid="all-devices">
        {failed && (
          <p role="status">
            {tr("Bijwerken mislukt. Je ziet de laatste meting.", "Refresh failed. Showing the last reading.")}
          </p>
        )}
        {data.demo && <p>{tr("Dit zijn voorbeeldgegevens.", "This is sample data.")}</p>}
        {saved && <p role="status">{saved}</p>}
        {groups.map((g) => (
          <div key={g.name} className="sp-group">
            {groups.length > 1 && <h3>{g.name}</h3>}
            {g.devices.map((d) => (
              <DeviceRow key={d.id} device={d} open={() => go(d.id)} />
            ))}
          </div>
        ))}
        {data.appliances_pending && (
          <small>
            {tr(
              "Je slimme apparaten verschijnen zodra EMS ze heeft uitgelezen.",
              "Your smart appliances appear once EMS has read them.",
            )}
          </small>
        )}
        <DeviceRoles />
      </section>
  );
}
