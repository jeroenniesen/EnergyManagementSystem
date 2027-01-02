import { useEffect, useRef, useState } from "react";
import { openAddDevice } from "./addDeviceFlow";
import { apiFetch } from "./auth";
import { locale, tr } from "./i18n";
import { Icon, type IconName } from "./icons";
import { pollVisible } from "./pollVisible";
import { DevicePage, type Values } from "./DevicePage";
import { deviceFromHash, deviceHash } from "./devicePageRules";
import { DeviceRoles } from "./DeviceRoles";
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
  actions: { key: string; name: Text; confirm: boolean; allowed: boolean }[];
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
  alerts?: { offline: boolean; done?: boolean };
};
type Overview = { demo: boolean; editable: boolean; manage?: boolean; appliances_pending: boolean; devices: HomeDevice[] };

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

export function DeviceRow({ device: d, open }: { device: HomeDevice; open?: () => void }) {
  const purpose = d.purpose === "solar" ? tr("Zonnepanelen", "Solar panels")
    : d.purpose === "car" ? tr("Auto", "Car")
    : d.measures === "pump" ? tr("Warmtepomp", "Heat pump") : d.measures === "boiler" ? "Boiler" : "";
  const trouble = d.access_lost || d.state !== "fresh";
  return (
    <button type="button" className="sp-line" onClick={open} data-device={d.id}>
      {d.kind === "plug" ? <PlugIcon /> : <Icon name={symbols[d.kind] ?? "insights"} />}
      <span>
        <b>{say(d.name)}</b>
        <small>{[d.brand, d.room, purpose !== say(d.name) && purpose].filter(Boolean).join(" · ")}</small>
        {trouble && <small className="sp-warn">{since(d)}</small>}
        {partTrouble(d) && <small className="sp-warn">{partTrouble(d)}</small>}
      </span>
      <b className="sp-now">{summary(d)}</b>
      <Icon name="next" />
    </button>
  );
}

export function AllDevices({ routed = false, onSaved }: {
  /** The open device is part of the address, so back and a copied link work. */
  routed?: boolean;
  onSaved?: (values: Values, configured?: string[]) => void;
} = {}) {
  const [data, set] = useState<Overview>(),
    [failed, fail] = useState(false),
    [open, show] = useState(() => routed ? deviceFromHash(window.location.hash) : ""),
    [saved, notice] = useState(""),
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
  useEffect(() => {
    if (!routed) return;
    const follow = () => show(deviceFromHash(window.location.hash));
    window.addEventListener("hashchange", follow);
    window.addEventListener("popstate", follow);
    return () => {
      window.removeEventListener("hashchange", follow);
      window.removeEventListener("popstate", follow);
    };
  }, [routed]);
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
    if (routed) window.location.hash = deviceHash(id);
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
          again((n) => n + 1);
        }}
        reload={() => again((n) => n + 1)}
        onSaved={onSaved}
      />
    );
  const small = (d: HomeDevice) => ["plug", "appliance", "meter"].includes(d.kind);
  const groups = [
    { name: tr("Energie in huis", "Home energy"), devices: data.devices.filter((d) => !small(d)) },
    { name: tr("Stekkers en meters", "Plugs and meters"), devices: data.devices.filter(small) },
  ].filter((g) => g.devices.length);
  return (
    <>
      <section className="sp sp-flat" aria-label={tr("Alle apparaten", "All devices")} data-testid="all-devices">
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
        {data.editable && (
          <button type="button" className="sp-primary" onClick={() => openAddDevice()}>
            ＋ {tr("Apparaat toevoegen", "Add device")}
          </button>
        )}
        {data.appliances_pending && (
          <small>
            {tr(
              "Je slimme apparaten verschijnen zodra EMS ze heeft uitgelezen.",
              "Your smart appliances appear once EMS has read them.",
            )}
          </small>
        )}
      </section>
      <DeviceRoles />
    </>
  );
}
