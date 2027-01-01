import { useEffect, useState } from "react";
import { openAddDevice } from "./addDeviceFlow";
import { apiFetch } from "./auth";
import { locale, tr } from "./i18n";
import { Icon, type IconName } from "./icons";
import { pollVisible } from "./pollVisible";
import { DeviceRoles } from "./DeviceRoles";
import { PlugIcon, SmartPlugs } from "./SmartPlugs";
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
};
type Overview = { demo: boolean; editable: boolean; appliances_pending: boolean; devices: HomeDevice[] };

const say = (t: Text) => tr(t.nl, t.en);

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

function shown(d: HomeDevice, e: Entity): string {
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
function isOn(d: HomeDevice): boolean | undefined {
  const text = d.entities.find((e) => e.key === "switch" && e.state === "fresh")?.text;
  return text?.en === "On" ? true : text?.en === "Off" ? false : undefined;
}

function since(d: HomeDevice): string {
  if (d.access_lost) return tr("Toegang ontbreekt", "Access unavailable");
  if (d.state === "missing") return tr("Geen meting", "No reading");
  if (d.state === "fresh") return "";
  const at = d.entities.map((e) => e.at).filter(Boolean).sort().pop();
  return at
    ? tr("Laatste meting ", "Last reading ") +
        new Date(at).toLocaleString(locale(), { weekday: "short", hour: "2-digit", minute: "2-digit" })
    : tr("Verouderd", "Outdated");
}

function Rows({ device, rows }: { device: HomeDevice; rows: Entity[] }) {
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

const refusals: Record<string, () => string> = {
  access_denied: () => tr("De stekker weigert de toegang. Koppel opnieuw.", "The plug refused access. Link it again."),
  locked: () => tr("De stekker is vergrendeld op aan.", "The plug is locked on."),
  switching_off: () => tr("Schakelen staat uit voor deze stekker.", "Switching is off for this plug."),
  local_admin_required: () => tr("Dit kan alleen thuis als beheerder.", "Only at home as an administrator."),
};

function Controls({ device, reload }: { device: HomeDevice; reload: () => void }) {
  const [busy, wait] = useState(false),
    [note, tell] = useState("");
  async function send(change: Record<string, unknown>) {
    wait(true);
    tell("");
    try {
      const r = await apiFetch("/api/settings/plugs/command", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: device.plug, ...change }),
      });
      if (!r.ok) {
        const code = (await r.json().catch(() => ({}))).detail;
        tell(refusals[code]?.() ?? tr("Niet gelukt. Probeer opnieuw.", "That did not work. Try again."));
      } else reload();
    } catch {
      tell(tr("Geen verbinding met EMS.", "Unable to reach EMS."));
    } finally {
      wait(false);
    }
  }
  const off = tr(
    `${say(device.name)} uitzetten? Alles op deze stekker valt uit.`,
    `Turn off ${say(device.name)}? Everything on this plug loses power.`,
  );
  const on = isOn(device);
  // Only the action that changes something. Without a known position both stay.
  const actions = device.actions.filter((a) => a.allowed &&
    !(on === true && a.key === "turn_on") && !(on === false && a.key === "turn_off"));
  return (
    <fieldset className="sp-form" disabled={busy}>
      {on !== undefined && (
        <p className="sp-state" role="status">{on ? tr("Staat aan", "Is on") : tr("Staat uit", "Is off")}</p>
      )}
      {actions.length > 0 && (
        <div className="sp-actions">
          {actions.map((a) => (
            <button
              type="button"
              key={a.key}
              onClick={() => {
                if (!a.confirm || window.confirm(off)) void send({ action: a.key, confirm: a.confirm });
              }}
            >
              {say(a.name)}
            </button>
          ))}
        </div>
      )}
      {(device.actions.some((a) => !a.allowed) || device.settings.some((s) => !s.allowed)) && (
        <small>
          {tr("Schakelen staat uit. Je zet het aan bij Stekker beheren.",
              "Switching is off. Turn it on under Manage plug.")}
        </small>
      )}
      {device.settings.length > 0 && <b>{tr("Instellingen in het apparaat", "Settings in the device")}</b>}
      {device.settings.map((s) => (
        <label key={s.key}>
          {say(s.name)}
          <select
            value={s.value}
            disabled={!s.allowed}
            onChange={(e) => {
              const value = e.target.value;
              const risky = s.confirm === value;
              const question = s.key === "switch_lock"
                ? tr("De stekker gaat dan aan en kan niet meer uit. Doorgaan?",
                     "The plug then turns on and cannot be turned off. Continue?")
                : tr("Na een stroomstoring blijft dit apparaat dan uit. Doorgaan?",
                     "After a power cut this device then stays off. Continue?");
              if (risky && !window.confirm(question)) return;
              void send({ setting: s.key, value, confirm: risky });
            }}
          >
            {s.options.map((o) => <option key={o.key} value={o.key}>{say(o.name)}</option>)}
          </select>
        </label>
      ))}
      {busy && <p role="status">{tr("Even geduld…", "One moment…")}</p>}
      {note && <p role="alert">{note}</p>}
    </fieldset>
  );
}

export function DeviceRow({ device: d, editable = false, open = false, toggle, reload = () => undefined, manage }: {
  device: HomeDevice;
  editable?: boolean;
  open?: boolean;
  toggle?: () => void;
  reload?: () => void;
  manage?: (relink: boolean) => void;
}) {
  const main = d.entities.filter((e) => !e.extra);
  const more = d.entities.filter((e) => e.extra);
  const purpose = d.purpose === "solar" ? tr("Zonnepanelen", "Solar panels")
    : d.purpose === "car" ? tr("Auto", "Car") : "";
  const trouble = d.access_lost || d.state !== "fresh";
  return (
    <div>
      <button type="button" className="sp-line" aria-expanded={open} onClick={toggle} data-device={d.id}>
        {d.kind === "plug" ? <PlugIcon /> : <Icon name={symbols[d.kind] ?? "insights"} />}
        <span>
          <b>{say(d.name)}</b>
          <small>{[d.brand, d.room, purpose].filter(Boolean).join(" · ")}</small>
          {trouble && <small className="sp-warn">{since(d)}</small>}
        </span>
        <b className="sp-now">{summary(d)}</b>
        <Icon name="next" />
      </button>
      {open && (
        <div className="sp-detail">
          {d.access_lost && (
            <p>{tr("Het wachtwoord of token klopt niet meer. Koppel de stekker opnieuw. Je geschiedenis blijft.",
                   "The password or token no longer works. Link the plug again. Your history stays.")}</p>
          )}
          {d.access_lost && editable && manage && (
            <button type="button" className="sp-primary" onClick={() => manage(true)}>
              {tr("Opnieuw koppelen", "Link again")}
            </button>
          )}
          <Rows device={d} rows={main} />
          {d.parts.map((p) => (
            <div key={p.id}>
              <b>{say(p.name)}</b>
              <Rows device={p} rows={p.entities} />
            </div>
          ))}
          {editable && d.plug && d.settings.length + d.actions.length > 0 && (
            <Controls device={d} reload={reload} />
          )}
          {(more.length > 0 || d.model) && (
            <details>
              <summary>{tr("Meer gegevens", "More data")}</summary>
              {d.model && <p>{d.model}</p>}
              <Rows device={d} rows={more} />
              {more.length > 0 && <small>{tr("EMS rekent hier niet mee.", "EMS does not calculate with these.")}</small>}
            </details>
          )}
          {editable && d.plug && manage && (
            <button type="button" onClick={() => manage(false)}>
              {tr("Stekker beheren", "Manage plug")} ›
            </button>
          )}
        </div>
      )}
    </div>
  );
}

export function AllDevices() {
  const [data, set] = useState<Overview>(),
    [failed, fail] = useState(false),
    [open, show] = useState(""),
    [panel, go] = useState<{ plug: string; relink?: boolean }>(),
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
  if (!data)
    return (
      <p role="status">
        {failed ? tr("Apparaten niet bereikbaar", "Devices unavailable") : tr("Apparaten ophalen…", "Loading devices…")}
      </p>
    );
  if (panel)
    return (
      <SmartPlugs
        mode="manage"
        plug={panel.plug}
        relinking={panel.relink}
        done={(message) => {
          notice(message);
          go(undefined);
          again((n) => n + 1);
        }}
      />
    );
  const small = (d: HomeDevice) => d.kind === "plug" || d.kind === "appliance";
  const groups = [
    { name: tr("Energie in huis", "Home energy"), devices: data.devices.filter((d) => !small(d)) },
    { name: tr("Stekkers en apparaten", "Plugs and appliances"), devices: data.devices.filter(small) },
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
              <DeviceRow
                key={d.id}
                device={d}
                editable={data.editable}
                open={open === d.id}
                toggle={() => show(open === d.id ? "" : d.id)}
                reload={() => again((n) => n + 1)}
                manage={d.plug ? (relink) => go({ plug: d.plug!, relink }) : undefined}
              />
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
