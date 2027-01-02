import { useEffect, useRef, useState, type ReactNode } from "react";
import { openAddDevice } from "./addDeviceFlow";
import { Rows, isOn, partTrouble, say, shown, since, type HomeDevice } from "./AllDevices";
import { apiFetch } from "./auth";
import { choices, deviceHash, expectedLimits, headline, typed } from "./devicePageRules";
import { CarPicker, parseScheduleClient, type CarModel } from "./ev";
import { locale, tr } from "./i18n";
import { nightReserveUiActive } from "./labels";
import { SmartPlugs } from "./SmartPlugs";
import { fuseLabel } from "./tibberHome";

export type Values = Record<string, string | number | boolean>;
type Field = { key: string; min?: number | null; max?: number | null; options?: string[] | null };
type Config = { values: Values; schema: Field[]; configured_limits?: string[] };
type PlugInfo = { parents: { id: string; name: string }[]; kinds: { id: string; nl: string; en: string }[] };
/** Returns false when it was not saved, so the field shows the old value again. */
type Save = (value: string) => Promise<boolean>;

const number = (n: number, unit: string) =>
  n.toLocaleString(locale(), { maximumFractionDigits: 2 }) + (unit === "%" || unit === "°" ? unit : unit && "\u00a0" + unit);

function Row({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="dp-row">
      <span>{label}{hint && <small>{hint}</small>}</span>
      {children}
    </label>
  );
}

function Switch({ label, hint, on, save }: { label: string; hint?: string; on: boolean; save: (on: boolean) => void }) {
  return (
    <Row label={label} hint={hint}>
      <input type="checkbox" role="switch" checked={on} onChange={(e) => save(e.target.checked)} />
    </Row>
  );
}

function Pick({ label, hint, value, options, disabled, save }: {
  label: string; hint?: string; value: string; options: [string, string][]; disabled?: boolean; save: Save;
}) {
  return (
    <Row label={label} hint={hint}>
      <select value={value} disabled={disabled} onChange={(e) => void save(e.target.value)}>
        {options.map(([key, text]) => <option key={key} value={key}>{text}</option>)}
      </select>
    </Row>
  );
}

/** Saves when the resident leaves the field or presses Enter. */
function Entry({ label, hint, value, unit = "", numeric = false, max = 40, empty, save }: {
  label: string; hint?: string; value: string; unit?: string; numeric?: boolean; max?: number; empty?: string; save: Save;
}) {
  const [text, type] = useState(value);
  useEffect(() => type(value), [value]);
  async function leave() {
    if (text.trim() === value) return type(value);
    if (!(await save(text.trim()))) type(value);
  }
  return (
    <Row label={unit ? `${label} (${unit})` : label} hint={hint}>
      <input
        type="text" inputMode={numeric ? "decimal" : undefined} value={text} maxLength={max} placeholder={empty}
        onChange={(e) => type(e.target.value)} onBlur={() => void leave()}
        onKeyDown={(e) => { if (e.key === "Enter") e.currentTarget.blur(); }}
      />
    </Row>
  );
}

const problems: Record<string, () => string> = {
  local_admin_required: () => tr("Dit kan alleen thuis als beheerder.", "Only at home as an administrator."),
  admin_required: () => tr("Dit kan alleen thuis als beheerder.", "Only at home as an administrator."),
  access_denied: () => tr("De stekker weigert de toegang. Koppel opnieuw.", "The plug refused access. Link it again."),
  relink_required: () => tr("Koppel de stekker eerst opnieuw.", "Link the plug again first."),
  locked: () => tr("De stekker is vergrendeld op aan.", "The plug is locked on."),
  switching_off: () => tr("Schakelen staat uit voor deze stekker.", "Switching is off for this plug."),
  in_role: () => tr("EMS rekent met deze stekker. Kies eerst een andere bron bij Alle apparaten.",
    "EMS calculates with this plug. First choose another source under All devices."),
  in_use: () => tr("De laadpaal hangt aan deze meter. Pas dat eerst aan in Mijn huis.",
    "The charger depends on this meter. Change that in My home first."),
  already_used: () => tr("Deze meter is al gekoppeld.", "This meter is already linked."),
  meter_unavailable: () => tr("Geen energiemeter gevonden op dit adres.", "No energy meter found at this address."),
  limits_changed: () => tr("Elders gewijzigd. Je ziet nu de juiste waarde.", "Changed elsewhere. You now see the right value."),
  changed_elsewhere: () => tr("Elders gewijzigd. Probeer opnieuw.", "Changed elsewhere. Try again."),
  busy: () => tr("Even wachten en opnieuw proberen.", "Wait a moment and try again."),
};

const DIRECTIONS: [number, string, string][] = [
  [-180, "Noord", "North"], [-135, "Noordoost", "North-east"], [-90, "Oost", "East"], [-45, "Zuidoost", "South-east"],
  [0, "Zuid", "South"], [45, "Zuidwest", "South-west"], [90, "West", "West"], [135, "Noordwest", "North-west"],
];

export function DevicePage({ device, editable, manage, back, reload, onSaved }: {
  device: HomeDevice;
  /** Plugs may be changed here. */
  editable: boolean;
  /** Everything else may be changed here. */
  manage: boolean;
  back: (message?: string) => void;
  reload: () => void;
  onSaved?: (values: Values, configured?: string[]) => void;
}) {
  // What was just saved counts at once, also before the list has been read again.
  const [changed, remember] = useState<Partial<HomeDevice>>({});
  const d = { ...device, ...changed };
  const now = useRef(d);
  now.current = d;
  const keep = (part: Partial<HomeDevice>) => {
    now.current = { ...now.current, ...part };
    remember((old) => ({ ...old, ...part }));
  };
  // One change after the other. Fields stay usable meanwhile, so no tap gets lost.
  // A local rejection can happen while an earlier save is still in flight.
  // Only the next edit submitted by the resident may dismiss it.
  const [validation, setValidation] = useState<string>();
  const queue = useRef<Promise<unknown>>(Promise.resolve());
  const inOrder = <T,>(run: () => Promise<T>): Promise<T> => {
    setValidation(undefined);
    const next = queue.current.then(run);
    queue.current = next.catch(() => undefined);
    return next;
  };
  const [config, configure] = useState<Config>();
  const known = useRef<Config>(undefined);
  const [failed, fail] = useState(false);
  const [plugs, know] = useState<PlugInfo>();
  const [cars, list] = useState<CarModel[]>([]);
  const [winter, season] = useState(false);
  const [busy, wait] = useState(false);
  const [note, tell] = useState<{ text: string; bad?: boolean }>();
  const [relinking, relink] = useState(false);
  const [asking, ask] = useState<"" | "remove" | "address">("");
  const title = useRef<HTMLHeadingElement>(null);
  const isPlug = !!d.plug;
  const may = isPlug ? editable : manage;

  useEffect(() => {
    title.current?.focus();
  }, [d.id, relinking]);
  async function load() {
    try {
      const r = await apiFetch("/api/settings");
      const body = r.ok ? await r.json() : null;
      if (!body?.values) throw Error();
      known.current = body;
      configure(body);
      fail(false);
      return body as Config;
    } catch {
      fail(true);
    }
  }
  useEffect(() => {
    if (!may) return;
    let active = true;
    const get = async (url: string, use: (body: never) => void) => {
      try {
        const r = await apiFetch(url);
        if (r.ok && active) use((await r.json()) as never);
      } catch {
        /* this choice stays hidden */
      }
    };
    if (isPlug) void get("/api/plugs?period=now", (b: PlugInfo) => Array.isArray(b.kinds) && know(b));
    else if (d.kind !== "meter") void load();
    if (d.kind === "car") void get("/api/cars", (b: { cars: CarModel[] }) => list(b.cars ?? []));
    if (d.kind === "battery")
      void get("/api/strategy", (b: { active?: string }) => season(!nightReserveUiActive(b.active)));
    return () => {
      active = false;
    };
  }, [d.id, d.kind, isPlug, may]);

  /** One request. The result is what the server said, or null when it was refused. */
  async function post(url: string, body: unknown, headers: Record<string, string> = {}, said = tr("Opgeslagen", "Saved")) {
    wait(true);
    tell(undefined);
    try {
      const r = await apiFetch(url, {
        method: "POST", headers: { "Content-Type": "application/json", ...headers }, body: JSON.stringify(body),
      });
      const answer = await r.json().catch(() => ({}));
      if (r.ok) {
        tell({ text: said });
        return answer;
      }
      tell({
        bad: true,
        text: problems[String(answer.detail)]?.() ?? (r.status === 403 ? problems.admin_required()
          : tr("Niet opgeslagen. Probeer opnieuw.", "Not saved. Try again.")),
      });
    } catch {
      tell({ bad: true, text: tr("Geen verbinding met EMS.", "Unable to reach EMS.") });
    } finally {
      wait(false);
    }
    return null;
  }
  const own = (change: Record<string, unknown>, part: Partial<HomeDevice> = {}) => inOrder(async () => {
    const ok = await post("/api/settings/devices", { id: d.id, ...change });
    if (ok) {
      keep(part);
      reload();
    }
    return !!ok;
  });
  const set = (patch: Values) => inOrder(async () => {
    const keys = Object.keys(patch);
    const limits = expectedLimits(keys[0], known.current?.values ?? {}, known.current?.configured_limits);
    const ok = await post("/api/settings", patch, limits ? { "X-EMS-Expected-Limits": limits } : {});
    if (ok?.restart_required) window.dispatchEvent(new Event("ems:restart-needed"));
    const fresh = await load();
    if (fresh) onSaved?.(fresh.values, fresh.configured_limits);
    if (ok) reload();
    return !!ok;
  });
  const plugEdit = (part: Partial<HomeDevice>) => inOrder(async () => {
    const to = { ...now.current, ...part };
    const ok = await post("/api/settings/plugs", {
      action: "edit", platform: d.platform, id: d.plug, name: say(to.name), room: to.room, kind: to.appliance ?? "other",
      parent: plugs?.parents.some((p) => p.id === to.parent) ? to.parent : "", purpose: to.purpose, switching: to.switching,
    });
    if (ok) {
      keep(part);
      window.dispatchEvent(new Event("ems-plugs-updated"));
      reload();
    }
    return !!ok;
  });
  const command = (change: Record<string, unknown>) => inOrder(async () => {
    const ok = await post("/api/settings/plugs/command", { id: d.plug, ...change }, {}, change.action ? "" : undefined);
    if (ok) reload();
    return !!ok;
  });

  if (relinking && d.plug)
    return (
      <SmartPlugs
        mode="manage" plug={d.plug} relinking
        done={(message) => {
          relink(false);
          if (message) tell({ text: message });
          reload();
        }}
      />
    );

  const values = config?.values ?? {};
  const bounds = (key: string): [number, number] => {
    const f = config?.schema.find((x) => x.key === key);
    return [f?.min ?? -Infinity, f?.max ?? Infinity];
  };
  const pick = (key: string, label: string, usual: number[], unit: string, more: {
    hint?: string; disabled?: boolean; name?: (n: number) => string | undefined;
  } = {}) => (
    <Pick
      label={label} hint={more.hint} disabled={more.disabled} value={String(Number(values[key]))}
      options={choices(usual, values[key], ...bounds(key)).map((n) => [String(n), more.name?.(n) ?? number(n, unit)])}
      save={(v) => set({ [key]: Number(v) })}
    />
  );
  const amount = (key: string, label: string, unit: string, empty?: string) => {
    const now = Number(values[key]);
    return (
      <Entry
        label={label} unit={unit} numeric empty={empty}
        value={empty && !now ? "" : now.toLocaleString(locale(), { maximumFractionDigits: 2, useGrouping: false })}
        save={async (text) => {
          const value = empty && !text ? 0 : typed(text, ...bounds(key));
          if (value === undefined) {
            setValidation(tr(
              `${label} is niet gewijzigd. Vul een geldig getal in.`,
              `${label} was not changed. Enter a valid number.`,
            ));
            return false;
          }
          return set({ [key]: value });
        }}
      />
    );
  };
  const text = (what: "name" | "room") => (
    <Entry
      label={what === "name" ? tr("Naam", "Name") : tr("Ruimte", "Room")}
      value={what === "name" ? say(d.name) : d.room} empty={what === "room" ? tr("Niet ingevuld", "Not set") : undefined}
      save={async (value) => {
        if (what === "name" && !value) return false;
        const part = what === "name" ? { name: { nl: value, en: value } } : { room: value };
        return isPlug ? plugEdit(part) : own({ action: "label", [what]: value }, part);
      }}
    />
  );
  const alert = (what: "offline" | "done", label: string, hint?: string) => d.alerts?.[what] !== undefined && (
    <Switch label={label} hint={hint} on={d.alerts[what]!} save={(on) => void own({ action: "alert", alert: what, on }, { alerts: { ...now.current.alerts!, [what]: on } })} />
  );
  const link = (label: string, hash: string, value = "") => (
    <button type="button" className="dp-row" onClick={() => { window.location.hash = hash; }}>
      <span>{label}</span><span>{value} ›</span>
    </button>
  );
  const add = (label: string) => (
    <button type="button" className="dp-row" onClick={() => openAddDevice(deviceHash(d.id))}>
      <span>{label}</span><span>›</span>
    </button>
  );
  async function unlink(question: string, patch: Values) {
    if (window.confirm(question) && (await set(patch))) back(tr("Ontkoppeld", "Unlinked"));
  }
  const danger = (label: string, run: () => void) => (
    <button type="button" className="dp-row sp-danger" onClick={run}>{label}</button>
  );
  async function unlinkCharger() {
    if (!window.confirm(tr("Laadpaal ontkoppelen? EMS stopt met uitlezen. Laden blijft gewoon werken.",
      "Unlink the charger? EMS stops reading it. Charging keeps working."))) return;
    let revision: unknown, source = "";
    try {
      const body = await (await apiFetch("/api/settings/house")).json();
      ({ revision, source } = body.peblar ?? {});
    } catch {
      /* answered below */
    }
    if (source !== "local")
      return tell({ bad: true, text: tr("Deze koppeling beheer je op de computer van EMS.",
        "This connection is managed on the EMS computer.") });
    if (await post("/api/settings/house/peblar", { action: "disconnect", revision })) back(tr("Ontkoppeld", "Unlinked"));
  }

  const main = d.entities.find((e) => e.key === headline(d)) ?? d.entities[0];
  const status = d.entities.filter((e) => e !== main && !e.extra && e.state !== "missing" &&
    ["state", "power"].includes(e.key)).map((e) => shown(d, e));
  const on = isOn(d);
  const offline = tr("Bericht als hij wegvalt", "Message when it drops out");
  const extra = (section: string) => link(tr("Meer instellingen", "More settings"), "manage/settings/" + section);

  let settings: ReactNode = null, connection: ReactNode = null;
  if (isPlug) {
    settings = plugs && (
      <>
        {text("name")}
        {text("room")}
        {d.purpose === "appliance" && (
          <Pick label={tr("Soort apparaat", "Kind of appliance")} value={d.appliance ?? "other"}
            options={plugs.kinds.map((k) => [k.id, say(k)])} save={(appliance) => plugEdit({ appliance })} />
        )}
        {alert("done", tr("Bericht als hij klaar is", "Message when it is done"))}
        {alert("offline", offline)}
        <Pick label={tr("Wat meet deze stekker?", "What does this plug measure?")} value={d.purpose ?? "appliance"}
          options={[["appliance", tr("Een apparaat", "An appliance")], ["car", tr("Het laden van de auto", "Charging the car")],
            ["solar", tr("Zonnepanelen", "Solar panels")]]} save={async (purpose) =>
              window.confirm(tr("Iets anders laten meten? De geschiedenis tot nu toe wordt apart bewaard.",
                "Measure something else? The history so far is kept separately.")) && plugEdit({ purpose })} />
        {plugs.parents.length > 0 && (
          <Pick label={tr("Gemeten door", "Measured by")} value={plugs.parents.some((p) => p.id === d.parent) ? d.parent! : ""}
            options={[["", tr("Huis", "Home")], ...plugs.parents.map((p): [string, string] => [p.id, p.name])]}
            save={(parent) => plugEdit({ parent })} />
        )}
        {(d.switching || d.actions.length + d.settings.length > 0) && (
          <Switch label={tr("Aan en uit zetten in EMS", "Turn on and off in EMS")} on={!!d.switching}
            save={(switching) => void plugEdit({ switching })} />
        )}
        {d.settings.filter((s) => s.allowed).map((s) => (
          <Pick key={s.key} label={say(s.name)} value={s.value} options={s.options.map((o) => [o.key, say(o.name)])}
            save={async (value) => {
              const risky = s.confirm === value;
              const question = s.key === "switch_lock"
                ? tr("De stekker gaat dan aan en kan niet meer uit. Doorgaan?",
                     "The plug then turns on and cannot be turned off. Continue?")
                : tr("Na een stroomstoring blijft dit apparaat dan uit. Doorgaan?",
                     "After a power cut this device then stays off. Continue?");
              return (!risky || window.confirm(question)) && command({ setting: s.key, value, confirm: risky });
            }} />
        ))}
      </>
    );
    const remove = async (keep_history: boolean) => {
      if (await post("/api/settings/plugs", { action: "remove", id: d.plug, keep_history })) {
        window.dispatchEvent(new Event("ems-plugs-updated"));
        back(tr("Stekker verwijderd", "Plug removed"));
      }
    };
    connection = asking === "remove" ? (
      <div className="sp-form dp-ask" role="group" aria-label={tr("Verwijderen", "Remove")}>
        <b>{tr("Wat doen we met de meetgeschiedenis?", "What about the measurement history?")}</b>
        <button type="button" onClick={() => void remove(true)}>
          {tr("Stekker weg, geschiedenis houden", "Remove plug, keep history")}
        </button>
        <button type="button" className="sp-danger" onClick={() => void remove(false)}>
          {tr("Alles verwijderen", "Remove everything")}
        </button>
        <button type="button" onClick={() => ask("")}>{tr("Toch niet", "Never mind")}</button>
      </div>
    ) : (
      <>
        <button type="button" className="dp-row" onClick={() => relink(true)}>
          <span>{tr("Opnieuw koppelen of vervangen", "Link again or replace")}</span><span>›</span>
        </button>
        {danger(tr("Verwijderen", "Remove"), () => ask("remove"))}
      </>
    );
  } else if (d.kind === "meter") {
    settings = (
      <>
        {text("name")}
        {text("room")}
        <Pick label={tr("Wat meet hij?", "What does it measure?")} value={d.measures ?? ""}
          options={[["", tr("Nog kiezen", "Not chosen")], ["pump", tr("Warmtepomp", "Heat pump")],
            ["boiler", "Boiler"], ["other", tr("Iets anders", "Something else")]]}
          save={(measures) => own({ action: "measures", measures }, { measures })} />
        {alert("offline", offline)}
      </>
    );
    connection = asking === "address" ? (
      <form className="sp-form dp-ask" onSubmit={(e) => {
        e.preventDefault();
        const ip = String(new FormData(e.currentTarget).get("ip") ?? "").trim();
        void own({ action: "replace", ip }).then((ok) => { if (ok) ask(""); });
      }}>
        <label>
          {tr("IP-adres uit de HomeWizard-app", "IP address from the HomeWizard app")}
          <input name="ip" inputMode="decimal" maxLength={15} required placeholder="192.168.1.20" />
        </label>
        <button className="sp-primary" type="submit">{tr("Koppelen", "Link")}</button>
        <button type="button" onClick={() => ask("")}>{tr("Toch niet", "Never mind")}</button>
      </form>
    ) : (
      <>
        <button type="button" className="dp-row" onClick={() => ask("address")}>
          <span>{tr("Meter vervangen of adres wijzigen", "Replace meter or change address")}</span><span>›</span>
        </button>
        {danger(tr("Verwijderen", "Remove"), () => {
          if (window.confirm(tr(`${say(d.name)} verwijderen uit EMS?`, `Remove ${say(d.name)} from EMS?`)))
            void own({ action: "remove" }).then((ok) => { if (ok) back(tr("Meter verwijderd", "Meter removed")); });
        })}
      </>
    );
  } else if (config) {
    const replace = tr("Meter vervangen", "Replace meter");
    const off = tr("Ontkoppelen", "Unlink");
    switch (d.kind) {
      case "battery":
        settings = (
          <>
            {pick("battery.min_reserve_soc", tr("Altijd bewaren", "Always keep"), [5, 10, 15, 20, 30, 40, 50], "%")}
            {pick("battery.night_reserve_kwh", tr("Extra voor de nacht", "Extra for the night"), [0, 0.5, 1, 1.5, 2, 3, 4, 5], "kWh",
              winter ? { disabled: true, hint: tr("Geldt alleen in de zomer", "Summer only") } : {})}
            {pick("battery.usable_kwh", tr("Bruikbare capaciteit", "Usable capacity"), [5.4, 10.8, 16.2, 21.6], "kWh")}
            {amount("battery.purchase_eur", tr("Aankoopprijs", "Purchase price"), "€", tr("Niet ingevuld", "Not set"))}
            {alert("offline", offline)}
            {extra("battery")}
          </>
        );
        connection = (
          <>
            {add(tr("Toren toevoegen of adres wijzigen", "Add a tower or change the address"))}
            {danger(off, () => void unlink(
              tr("Thuisaccu ontkoppelen? Na een herstart stuurt EMS de accu niet meer aan.",
                 "Unlink the home battery? After a restart EMS no longer controls it."),
              { "battery.indevolt_ip": "", "battery.indevolt_ips_extra": "" }))}
          </>
        );
        break;
      case "grid": {
        const fuse = String(values["control.grid_fuse"] ?? "unset");
        const name = (o: string) => o === "unset" ? tr("Nog kiezen", "Not chosen")
          : o === "custom" ? tr("Eigen limiet", "Custom limit") : fuseLabel(o);
        const options = (config.schema.find((f) => f.key === "control.grid_fuse")?.options ?? [fuse])
          .filter((o) => o !== "custom" || o === fuse);
        settings = (
          <>
            <Pick label={tr("Hoofdzekering", "Main fuse")} hint={tr("Staat in de meterkast", "Shown in the meter cupboard")}
              value={fuse} options={options.map((o) => [o, name(o)])}
              save={async (o) => window.confirm(o === "unset"
                ? tr("Zonder hoofdzekering bewaakt EMS je aansluiting niet. Doorgaan?",
                     "Without a main fuse EMS does not guard your connection. Continue?")
                : tr(`Klopt ${name(o)} met je meterkast? EMS blijft met laden onder deze grens.`,
                     `Does ${name(o)} match your meter cupboard? EMS keeps charging below this limit.`))
                && set({ "control.grid_fuse": o })} />
            {alert("offline", offline)}
          </>
        );
        connection = add(replace);
        break;
      }
      case "solar":
        settings = (
          <>
            {text("name")}
            {amount("site.kwp", tr("Vermogen panelen", "Panel power"), "kWp")}
            {pick("site.azimuth", tr("Richting", "Direction"),
              DIRECTIONS.map(([n]) => n).filter((n) => n !== -180 || Number(values["site.azimuth"]) !== 180), "°",
              { name: (n) => { const x = DIRECTIONS.find(([v]) => v === n || (v === -180 && n === 180)); return x && tr(x[1], x[2]); } })}
            {pick("site.tilt", tr("Helling", "Slope"), [0, 15, 25, 35, 45, 60, 90], "°", { name: (n) => n === 0 ? tr("Plat", "Flat") : undefined })}
            {alert("offline", offline)}
            {extra("site")}
          </>
        );
        connection = (
          <>
            {add(replace)}
            {danger(off, () => void unlink(
              tr("Zonnepanelen ontkoppelen? Na een herstart meet EMS de opwek niet meer.",
                 "Unlink the solar panels? After a restart EMS no longer measures production."), { "meters.solar_ip": "" }))}
          </>
        );
        break;
      case "charger":
      case "car-meter":
        settings = (
          <>
            {text("name")}
            {pick("ev.charger_kw", tr("Laadvermogen", "Charging power"), [3.7, 7.4, 11, 22], "kW")}
            {pick("ev.circuit_a", tr("Laadgroep", "Charging circuit"), [0, 16, 20, 25, 32, 40], "A",
              { name: (n) => n === 0 ? tr("Onbekend", "Unknown") : undefined })}
            <Switch label={tr("Past zich zelf aan je huis aan", "Adapts to your home by itself")}
              hint={tr("De laadpaal doet dit, niet EMS", "The charger does this, not EMS")}
              on={values["house.charger_load_balancing"] === true}
              save={(on) => void set({ "house.charger_load_balancing": on })} />
            {alert("offline", offline)}
            {extra("charger")}
          </>
        );
        connection = d.kind === "charger" ? (
          <>
            {link(tr("Koppeling wijzigen", "Change the connection"), "manage/settings/house")}
            {danger(off, () => void unlinkCharger())}
          </>
        ) : (
          <>
            {add(replace)}
            {danger(off, () => void unlink(
              tr("Meter ontkoppelen? Na een herstart meet EMS het laden niet meer.",
                 "Unlink the meter? After a restart EMS no longer measures charging."), { "meters.car_ip": "" }))}
          </>
        );
        break;
      case "car": {
        const source = String(values["ev.soc_source"] ?? "manual");
        const days = Object.values(parseScheduleClient(String(values["ev.schedule"] ?? ""))).filter((x) => x.enabled).length;
        settings = (
          <>
            <div className="dp-car">
              <span>{tr("Auto", "Car")}</span>
              <CarPicker carId={String(values["ev.car_id"] ?? "")} cars={cars} disabled={busy}
                onPick={(car) => void set(car ? { "ev.car_id": car.id, "ev.battery_kwh": car.battery_net_kwh } : { "ev.car_id": "" })} />
            </div>
            {link(tr("Accustand via", "Charge level from"), "manage/settings/ev",
              source === "tibber" ? "Tibber" : source === "home_assistant" ? "Home Assistant" : tr("Zelf invullen", "Typed in"))}
            <Switch label={tr("Laadadvies", "Charging advice")} on={values["ev.advice_enabled"] === true}
              save={(on) => void (async () => {
                if (on || window.confirm(tr("Zonder laadadvies verdwijnt de auto uit EMS. Je zet het weer aan bij Auto en laden. Doorgaan?",
                  "Without charging advice the car disappears from EMS. Turn it on again under Car and charging. Continue?")))
                  if ((await set({ "ev.advice_enabled": on })) && !on) back(tr("Opgeslagen", "Saved"));
              })()} />
            {link(tr("Weekplanning", "Weekly schedule"), "car", days ? tr(`${days} dagen`, `${days} days`) : "")}
          </>
        );
        connection = danger(tr("Auto verwijderen", "Remove car"), () => void unlink(
          tr("Auto verwijderen? Je weekplanning blijft bewaard.", "Remove the car? Your weekly schedule is kept."),
          { "ev.car_id": "", "ev.advice_enabled": false }));
        break;
      }
    }
  }

  return (
    <section className="sp sp-flat dp" aria-label={say(d.name)} data-testid="device-page">
      <button type="button" className="dp-back" onClick={() => back()}>‹ {tr("Alle apparaten", "All devices")}</button>
      <h3 ref={title} tabIndex={-1}>{say(d.name)}</h3>
      <small>{[d.brand, d.room].filter(Boolean).join(" · ")}</small>
      <div className="dp-live">
        <div>
          <b>{main ? shown(d, main) : "—"}</b>
          <span>{[on === undefined ? "" : on ? tr("Staat aan", "Is on") : tr("Staat uit", "Is off"), ...status]
            .filter(Boolean).join(" · ")}</span>
          {(d.access_lost || d.state !== "fresh") && <span className="sp-warn">{since(d)}</span>}
          {partTrouble(d) && <span className="sp-warn">{partTrouble(d)}</span>}
        </div>
        {may && d.actions.filter((a) => a.allowed && !(on === true && a.key === "turn_on") &&
          !(on === false && a.key === "turn_off")).map((a) => (
          <button type="button" key={a.key} disabled={busy} onClick={() => {
            const question = tr(`${say(d.name)} uitzetten? Alles op deze stekker valt uit.`,
              `Turn off ${say(d.name)}? Everything on this plug loses power.`);
            if (!a.confirm || window.confirm(question)) void command({ action: a.key, confirm: a.confirm });
          }}>{say(a.name)}</button>
        ))}
      </div>
      {d.access_lost && (
        <>
          <p>{tr("Het wachtwoord of token klopt niet meer. Je geschiedenis blijft.",
                 "The password or token no longer works. Your history stays.")}</p>
          {may && <button type="button" className="sp-primary" onClick={() => relink(true)}>
            {tr("Opnieuw koppelen", "Link again")}
          </button>}
        </>
      )}
      {validation && <p className="dp-note sp-warn" role="alert">{validation}</p>}
      {(!validation || note?.bad) && (
        <p className={"dp-note" + (note?.bad ? " sp-warn" : "")} role={note?.bad ? "alert" : "status"}>
          {busy ? tr("Even geduld…", "One moment…") : note?.text}
        </p>
      )}
      {may && settings && (
        <>
          <h4>{tr("Instellen", "Settings")}</h4>
          <fieldset className="dp-card">{settings}</fieldset>
        </>
      )}
      {may && !settings && !isPlug && d.kind !== "appliance" && (
        <p role="status">{failed ? tr("Instellingen niet bereikbaar.", "Settings unavailable.")
          : tr("Instellingen ophalen…", "Loading settings…")}</p>
      )}
      {may && connection && (
        <>
          <h4>{tr("Verbinding", "Connection")}</h4>
          <fieldset className="dp-card">{connection}</fieldset>
        </>
      )}
      <details className="dp-card">
        <summary>{tr("Alle metingen", "All readings")}</summary>
        {d.model && <p>{d.model}</p>}
        <Rows device={d} rows={d.entities} />
        {d.parts.map((p) => (
          <div key={p.id}>
            <b>{say(p.name)}</b>
            <Rows device={p} rows={p.entities} />
          </div>
        ))}
      </details>
      {!may && !isPlug && d.alerts && (
        <small>{tr("Een beheerder kan dit apparaat instellen.", "An administrator can set up this device.")}</small>
      )}
    </section>
  );
}
