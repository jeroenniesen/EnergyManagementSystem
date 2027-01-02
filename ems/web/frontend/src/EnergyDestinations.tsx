// "Waar gaat de energie heen?" on Vandaag: sources on one side, every device, the car, the battery
// and the grid on the other. A wide block draws the flows; a narrow one shows the same numbers as
// a list, because ten names in a flow diagram cannot be read on a phone.
// Reads recorded history and cached plug readings only, never on the dashboard poll.
import { useEffect, useMemo, useRef, useState, type CSSProperties } from "react";

import { isOn, say, useDevices } from "./AllDevices";
import { apiFetch } from "./auth";
import {
  biggest, COLUMN, destinationsModel, layout,
  type Destination, type DestinationPeriod, type DestinationsModel, type Flows, type PlugReport,
} from "./energyDestinationsModel";
import { eur } from "./format";
import { locale, localized } from "./i18n";
import { Icon } from "./icons";
import { pollVisible } from "./pollVisible";
import { watts } from "./power";
import { houseHash } from "./homeList";
import { PlugSwitch, switchable } from "./PlugSwitch";
import { PlugIcon } from "./SmartPlugs";
import "./energyDestinations.css";

const WIDE = 720;
const RETRY = 60_000;
const REFRESH = { now: 60_000, day: 10 * 60_000, week: 10 * 60_000 };

export const DESTINATIONS_COPY = localized({
  nl: {
    title: "Waar gaat de energie heen?",
    period: "Periode",
    tabs: { now: "Nu", day: "Vandaag", week: "Week" },
    from: "Komt van",
    to: "Gaat naar",
    source: { solar: "Zon", battery: "Batterij", grid: "Net" },
    home: "In huis",
    car: "Auto",
    battery: "Batterij laden",
    grid: "Terug naar net",
    rest: "Overig in huis",
    restPartial: "Overig en niet gemeten",
    more: (n: number) => `Nog ${n} apparaten`,
    less: "Minder apparaten tonen",
    groups: { home: "In huis", car: "Voor onderweg", away: "Bewaard en teruggeleverd" },
    used: {
      now: (v: string, car: boolean) => `Nu ${car ? "gebruiken huis en auto samen" : "gebruikt het huis"} ${v}.`,
      day: (v: string, car: boolean) => `Vandaag ${car ? "gebruikten huis en auto samen" : "gebruikte het huis"} tot nu toe ${v}.`,
      week: (v: string, car: boolean) => `Deze week ${car ? "gebruikten huis en auto samen" : "gebruikte het huis"} tot nu toe ${v}.`,
    },
    biggest: (name: string, v: string) => `Grootste verbruiker: ${name}, ${v}.`,
    removed: " (verwijderd)",
    atLeast: (v: string) => `minstens ${v}`,
    device: (v: string, pct: string) => `${v}, ${pct} van het verbruik in huis.`,
    cost: (v: string) => `Dat is ongeveer ${v} tegen de inkoopprijs van dat moment.`,
    estimated: "Dit is deels een schatting.",
    partial: "Een deel van deze periode is niet gemeten.",
    restText: (v: string) => `${v}. Hieronder valt alles zonder eigen meting, zoals verlichting en koken.`,
    homeText: (v: string) => `${v}. Met een slimme stekker zie je welk apparaat dat gebruikt.`,
    homePlain: (v: string) => `${v}.`,
    carText: (v: string, grid: string, solar: string, battery: string | null) =>
      `${v}, waarvan ${grid} van het net${battery ? `, ${battery} uit de batterij` : ""} en ${solar} van de zon.`,
    batteryText: (v: string, solar: string) => `${v}, waarvan ${solar} van de zon. Die stroom gebruik je later.`,
    gridText: (v: string, solar: string) => `${v}. Dat is ${solar} van je zonnestroom.`,
    gridPlain: (v: string) => `${v}.`,
    open: { device: "Bekijk apparaten", car: "Bekijk laadplan", battery: "Bekijk batterijplan", grid: "Bekijk in Inzichten" },
    coverage: (n: number, pct: string) => n === 1
      ? `1 apparaat heeft een eigen meting: ${pct} van het verbruik in huis.`
      : `${n} apparaten hebben een eigen meting. Samen zijn ze ${pct} van het verbruik in huis.`,
    none: "Met een slimme stekker zie je hier wat één apparaat gebruikt.",
    silent: (names: string) => `Geen meting van: ${names}.`,
    notes: {
      partial: "Sommige stekkers hebben een deel van deze periode niet gemeten. Dat deel zit in de laatste regel van het huis.",
      loose: "De metingen van het huis en de stekkers vallen niet overal op dezelfde tijd. Overig is daarom een benadering.",
      apart: "Het huis en de stekkers zijn net op een ander moment gemeten. Over een paar minuten kunnen we het huis weer splitsen.",
      over: "De stekkers meten samen meer dan het hele huis. Daarom splitsen we het huis nu niet. Controleer de stekkers.",
    },
    add: "Stekker toevoegen",
    plugs: "Stekkers",
    off: "Uit",
    empty: { now: "Er is nu geen recente meting.", day: "Vandaag is er nog te weinig gemeten.", week: "Deze week is er nog te weinig gemeten." },
    loading: "Energie ophalen…",
    failed: "De energieverdeling is nu niet op te halen.",
    stale: "Bijwerken mislukt. Je ziet de laatste meting.",
    plugsFailed: "De apparaten zijn nu niet op te halen.",
  },
  en: {
    title: "Where does the energy go?",
    period: "Period",
    tabs: { now: "Now", day: "Today", week: "Week" },
    from: "Comes from",
    to: "Goes to",
    source: { solar: "Solar", battery: "Battery", grid: "Grid" },
    home: "In the home",
    car: "Car",
    battery: "Charging the battery",
    grid: "Back to the grid",
    rest: "Other home use",
    restPartial: "Other and not measured",
    more: (n: number) => `${n} more devices`,
    less: "Show fewer devices",
    groups: { home: "In the home", car: "For the road", away: "Stored and sent back" },
    used: {
      now: (v: string, car: boolean) => `${car ? "The home and car together use" : "The home uses"} ${v} now.`,
      day: (v: string, car: boolean) => `${car ? "The home and car together have used" : "The home has used"} ${v} so far today.`,
      week: (v: string, car: boolean) => `${car ? "The home and car together have used" : "The home has used"} ${v} so far this week.`,
    },
    biggest: (name: string, v: string) => `Biggest user: ${name}, ${v}.`,
    removed: " (removed)",
    atLeast: (v: string) => `at least ${v}`,
    device: (v: string, pct: string) => `${v}, ${pct} of home use.`,
    cost: (v: string) => `That is about ${v} at the import price of that moment.`,
    estimated: "Part of this is an estimate.",
    partial: "Part of this period was not measured.",
    restText: (v: string) => `${v}. This is everything without its own meter, such as lighting and cooking.`,
    homeText: (v: string) => `${v}. A smart plug shows which device uses it.`,
    homePlain: (v: string) => `${v}.`,
    carText: (v: string, grid: string, solar: string, battery: string | null) =>
      `${v}, of which ${grid} from the grid${battery ? `, ${battery} from the battery` : ""} and ${solar} from solar.`,
    batteryText: (v: string, solar: string) => `${v}, of which ${solar} from solar. You use it later.`,
    gridText: (v: string, solar: string) => `${v}. That is ${solar} of your solar energy.`,
    gridPlain: (v: string) => `${v}.`,
    open: { device: "View devices", car: "View charging plan", battery: "View battery plan", grid: "View in Insights" },
    coverage: (n: number, pct: string) => n === 1
      ? `1 device has its own meter: ${pct} of home use.`
      : `${n} devices have their own meter. Together they are ${pct} of home use.`,
    none: "With a smart plug you see here what one device uses.",
    silent: (names: string) => `No reading from: ${names}.`,
    notes: {
      partial: "Some plugs did not measure part of this period. That part is in the last line of the home.",
      loose: "The home and plug readings do not line up everywhere. Other home use is therefore approximate.",
      apart: "The home and the plugs were read at different moments. We can split the home again in a few minutes.",
      over: "The plugs together measure more than the whole home, so the home is not split now. Check the plugs.",
    },
    add: "Add a plug",
    plugs: "Plugs",
    off: "Off",
    empty: { now: "There is no recent reading.", day: "Too little has been measured today.", week: "Too little has been measured this week." },
    loading: "Loading energy…",
    failed: "The energy breakdown is unavailable right now.",
    stale: "Refresh failed. Showing the last reading.",
    plugsFailed: "The devices are unavailable right now.",
  },
});

type Loaded = { period: DestinationPeriod; flows: Flows; plugs: PlugReport | null };

function useDestinations(period: DestinationPeriod) {
  const [data, setData] = useState<Loaded | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let alive = true;
    let turn = 0;
    let retry: number | undefined;
    let day = new Date().toDateString();
    setFailed(false);
    const json = async (url: string) => {
      const r = await apiFetch(url);
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      return r.json();
    };
    const load = async () => {
      const mine = ++turn;
      window.clearTimeout(retry);
      const today = new Date().toDateString();
      // Yesterday's total must not sit under "today".
      if (today !== day) { day = today; setData(null); }
      try {
        const [flows, plugs] = await Promise.all([
          json("/api/energy-distribution" + (period === "day" ? "" : `?period=${period}`)),
          // Without the plugs the rest of the picture still holds.
          json(`/api/plugs?period=${period}`)
            .then((r) => (Array.isArray(r?.devices) ? r as PlugReport : null)).catch(() => null),
        ]);
        if (!flows || (period !== "day" && flows.period !== period)) throw new Error("other period");
        if (alive && mine === turn) { setData({ period, flows, plugs }); setFailed(false); }
      } catch {
        if (!alive || mine !== turn) return;
        setFailed(true);
        // Ten minutes is too long to keep saying that something failed.
        retry = window.setTimeout(() => { if (document.visibilityState !== "hidden") void load(); }, RETRY);
      }
    };
    const stop = pollVisible(load, REFRESH[period]);
    const midnight = new Date();
    midnight.setHours(24, 0, 30, 0);
    const atMidnight = window.setTimeout(() => {
      if (document.visibilityState !== "hidden") void load(); // else it loads when shown
    }, midnight.getTime() - Date.now());
    window.addEventListener("ems-plugs-updated", load);
    return () => {
      alive = false;
      stop();
      window.clearTimeout(atMidnight);
      window.clearTimeout(retry);
      window.removeEventListener("ems-plugs-updated", load);
    };
  }, [period]);
  return { data: data?.period === period ? data : null, failed };
}

export function amount(value: number, unit: "W" | "kWh"): string {
  if (unit === "W") return watts(value);
  const digits = value > 0 && value < 0.095 ? 2 : 1;
  return value.toLocaleString(locale(), { minimumFractionDigits: digits, maximumFractionDigits: digits }) + "\u00a0kWh";
}
const percent = (part: number, whole: number) => {
  const p = whole > 0 ? (part / whole) * 100 : 0;
  return p > 0 && p < 1 ? "<1%" : `${Math.round(p)}%`;
};

function nameOf(d: Destination, m: DestinationsModel): string {
  const T = DESTINATIONS_COPY;
  switch (d.kind) {
    case "device": return (d.name ?? "") + (d.archived ? T.removed : "");
    case "more": return T.more(d.count ?? 0);
    case "rest": return m.note === "partial" ? T.restPartial : T.rest;
    default: return T[d.kind];
  }
}

function valueOf(d: Destination, m: DestinationsModel): string {
  const v = amount(d.value, m.unit);
  if (d.atLeast) return DESTINATIONS_COPY.atLeast(v);
  return d.estimated || (d.kind === "rest" && m.note === "loose") ? `≈ ${v}` : v;
}

function explain(d: Destination, m: DestinationsModel): string {
  const T = DESTINATIONS_COPY;
  const v = valueOf(d, m);
  const from = (key: string, sink: "car" | "battery" | "grid") =>
    percent(m.sources.find((s) => s.key === key)?.to[sink] ?? 0, d.value);
  switch (d.kind) {
    case "device":
      return [T.device(v, percent(Math.min(d.value, m.sinks.home), m.sinks.home)), d.cost != null && d.cost >= 0.005 && T.cost(eur(d.cost)),
        d.estimated && T.estimated, d.atLeast && T.partial].filter(Boolean).join(" ");
    case "rest": return T.restText(v);
    case "home": return m.devices ? T.homePlain(v) : T.homeText(v);
    case "car": return T.carText(v, from("grid", "car"), from("solar", "car"),
      m.sources.some((s) => s.key === "battery" && s.to.car > 0) ? from("battery", "car") : null);
    case "battery": return T.batteryText(v, from("solar", "battery"));
    case "grid": {
      const solar = m.sources.find((s) => s.key === "solar");
      // Energy the battery sent back is not a share of the solar panels.
      return solar && solar.to.grid >= d.value * 0.995
        ? T.gridText(v, percent(solar.to.grid, solar.value)) : T.gridPlain(v);
    }
    default: return v;
  }
}

export type Open = Partial<Record<"device" | "car" | "battery" | "grid", () => void>>;

function Detail({ d, m, open }: { d: Destination; m: DestinationsModel; open: Open }) {
  const target = d.kind === "device" || d.kind === "car" || d.kind === "battery" || d.kind === "grid" ? d.kind : null;
  const go = target && open[target];
  return (
    <div className="ed-detail" data-testid="destination-detail">
      <p><strong>{nameOf(d, m)}:</strong> {explain(d, m)}</p>
      {go && <button type="button" onClick={go}>{DESTINATIONS_COPY.open[target]}<Icon name="next" /></button>}
    </div>
  );
}

type ViewProps = {
  model: DestinationsModel;
  wide: boolean;
  picked: string | null;
  pick: (id: string | null) => void;
  expanded: boolean;
  expand: (value: boolean) => void;
  open: Open;
};

function Diagram({ model, picked, pick, expand, open }: ViewProps) {
  const T = DESTINATIONS_COPY;
  const placed = useMemo(() => layout(model), [model]);
  const chosen = model.destinations.find((d) => d.id === picked && d.kind !== "more")
    ?? biggest(model) ?? model.destinations[0];
  const at = (top: number, height: number): CSSProperties => ({ top: top + height / 2 - 22 });
  return (
    <>
      <div className="ed-heads" aria-hidden="true"><span>{T.from}</span><span>{T.to}</span></div>
      <div className="ed-stage" style={{ height: placed.height }} data-testid="destinations-diagram">
        <svg viewBox={`0 0 1000 ${placed.height}`} preserveAspectRatio="none" aria-hidden="true">
          {placed.ribbons.map((r) => (
            <path key={r.id} d={r.path} className={`ed-ribbon ed-${r.source ?? r.kind}`}
              data-on={r.source ? r.sink === chosen.sink : r.id === chosen.id} />
          ))}
          {placed.sources.map((s) => (
            <rect key={s.key} x={COLUMN.source} y={s.top} width={COLUMN.width} height={s.height} className={`ed-${s.key}`} />
          ))}
          {placed.home && <rect x={COLUMN.home} y={placed.home.top} width={COLUMN.width} height={placed.home.height} className="ed-home" />}
          {placed.rows.map((r) => (
            <rect key={r.id} x={COLUMN.end} y={r.top} width={COLUMN.width} height={r.height} className={`ed-${r.kind}`} />
          ))}
        </svg>
        <ul className="ed-sources" aria-label={T.from}>
          {placed.sources.map((s) => (
            <li key={s.key} style={at(s.top, s.height)}><b>{T.source[s.key]}</b><span>{amount(s.value, model.unit)}</span></li>
          ))}
        </ul>
        {placed.home && model.destinations.some((d) => d.kind !== "home" && d.sink === "home") && (
          <p className="ed-middle" style={at(placed.home.top, placed.home.height)}>
            <b>{T.home}</b><span>{amount(model.sinks.home, model.unit)}</span>
          </p>
        )}
        <ul className="ed-ends" aria-label={T.to}>
          {placed.rows.map((r) => (
            <li key={r.id} style={at(r.slotTop, r.slot)}>
              <button type="button" aria-pressed={r.kind === "more" ? undefined : r.id === chosen.id}
                aria-expanded={r.kind === "more" ? false : undefined}
                onClick={() => (r.kind === "more" ? expand(true) : pick(r.id))}>
                <b>{nameOf(r, model)}</b><span>{valueOf(r, model)}</span>
              </button>
            </li>
          ))}
        </ul>
      </div>
      <div aria-live="polite"><Detail d={chosen} m={model} open={open} /></div>
    </>
  );
}

function List({ model, picked, pick, expand, open }: ViewProps) {
  const T = DESTINATIONS_COPY;
  const max = Math.max(...model.destinations.map((d) => d.value));
  const groups = ([
    ["home", ["home"]], ["car", ["car"]], ["away", ["battery", "grid"]],
  ] as const).map(([key, sinks]) => ({
    key,
    rows: model.destinations.filter((d) => (sinks as readonly string[]).includes(d.sink)),
    value: sinks.reduce((sum, sink) => sum + model.sinks[sink], 0),
  })).filter((g) => g.rows.length);
  return (
    <>
      <div className="ed-group">
        <h3>{T.from}</h3>
        <div className="ed-bar" aria-hidden="true">
          {model.sources.map((s) => <i key={s.key} className={`ed-${s.key}`} style={{ flexGrow: (s.value / model.total) * 100 }} />)}
        </div>
        <ul className="ed-legend">
          {model.sources.map((s) => (
            <li key={s.key}><b><i className={`ed-${s.key}`} aria-hidden="true" />{T.source[s.key]}</b><span>{amount(s.value, model.unit)}</span></li>
          ))}
        </ul>
      </div>
      {groups.map((g) => (
        <div className="ed-group" key={g.key}>
          <h3>{T.groups[g.key]}<span>{amount(g.value, model.unit)}</span></h3>
          <ul>
            {g.rows.map((d) => (
              <li key={d.id}>
                <button type="button" className="ed-row" aria-expanded={d.kind === "more" ? false : picked === d.id}
                  onClick={() => (d.kind === "more" ? expand(true) : pick(picked === d.id ? null : d.id))}>
                  <span><b>{nameOf(d, model)}</b><span>{valueOf(d, model)}</span></span>
                  <i className={`ed-${d.kind}`} style={{ width: `${(d.value / max) * 100}%` }} aria-hidden="true" />
                </button>
                {picked === d.id && <Detail d={d} m={model} open={open} />}
              </li>
            ))}
          </ul>
        </div>
      ))}
    </>
  );
}

export function DestinationsView(props: ViewProps) {
  return props.wide ? <Diagram {...props} /> : <List {...props} />;
}

export function summary(model: DestinationsModel, period: DestinationPeriod): string {
  const T = DESTINATIONS_COPY;
  const top = biggest(model);
  return T.used[period](amount(model.sinks.home + model.sinks.car, model.unit), model.sinks.car > 0)
    + (top ? " " + T.biggest(nameOf(top, model), valueOf(top, model)) : "");
}

/** Every plug that can be switched, also the ones that are off and use nothing. */
function Plugs() {
  const { data, reload } = useDevices();
  useEffect(() => {
    window.addEventListener("ems-plugs-updated", reload);
    return () => window.removeEventListener("ems-plugs-updated", reload);
  }, [reload]);
  const plugs = data?.editable ? data.devices.filter((d) => d.plug && Array.isArray(d.actions) && switchable(d)) : [];
  if (!plugs.length) return null;
  return (
    <section className="ed-plugs" aria-label={DESTINATIONS_COPY.plugs} data-testid="destinations-plugs">
      <h3>{DESTINATIONS_COPY.plugs}</h3>
      <ul>
        {plugs.map((d) => {
          const power = d.entities.find((e) => e.key === "power" && e.state === "fresh")?.value;
          return (
            <li key={d.id}>
              <a href={"#" + houseHash(d.id)}><b>{say(d.name)}</b>
                <small>{!isOn(d) ? DESTINATIONS_COPY.off : typeof power === "number" ? watts(power) : ""}</small></a>
              <PlugSwitch device={d} reload={reload} />
            </li>
          );
        })}
      </ul>
    </section>
  );
}

export function EnergyDestinations({ open = {}, addPlug }: { open?: Open; addPlug?: () => void }) {
  const T = DESTINATIONS_COPY;
  const [period, setPeriod] = useState<DestinationPeriod>("day");
  const [picked, pick] = useState<string | null>(null);
  const [expanded, expand] = useState(false);
  const [wide, setWide] = useState(false);
  const box = useRef<HTMLElement>(null);
  useEffect(() => {
    const el = box.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const watch = new ResizeObserver(([entry]) => setWide(entry.contentRect.width >= WIDE));
    watch.observe(el);
    return () => watch.disconnect();
  }, []);
  const { data, failed } = useDestinations(period);
  const model = useMemo(
    () => data && destinationsModel(data.flows, data.plugs, expanded), [data, expanded]);
  return (
    <section ref={box} className="ed" data-testid="energy-destinations" aria-labelledby="ed-title">
      <div className="ed-top">
        <div>
          <h2 id="ed-title">{T.title}</h2>
          <p data-testid="destinations-summary" role="status">
            {model ? summary(model, period)
              : data ? T.empty[period]
              : failed ? T.failed : T.loading}
          </p>
        </div>
        <div className="ed-tabs" role="group" aria-label={T.period}>
          {(["now", "day", "week"] as const).map((p) => (
            <button type="button" key={p} aria-pressed={p === period}
              onClick={() => { setPeriod(p); pick(null); }}>{T.tabs[p]}</button>
          ))}
        </div>
      </div>
      {failed && data && <p className="ed-note" role="status">{T.stale}</p>}
      {model && (
        <>
          <DestinationsView model={model} wide={wide} picked={picked} pick={pick}
            expanded={expanded} expand={expand} open={open} />
          {expanded && model.destinations.filter((d) => d.kind === "device").length > 7 &&
            <button type="button" className="ed-link" onClick={() => expand(false)}>{T.less}</button>}
          {model.note && <p className="ed-note">{T.notes[model.note]}</p>}
        </>
      )}
      <Plugs />
      {data && (
        <div className="ed-foot">
          <p>
            {!data.plugs ? T.plugsFailed
              : !data.plugs.devices.length ? T.none
              : model && model.share > 0 ? T.coverage(model.devices, percent(model.share, 1)) : ""}
            {model && model.silent.length > 0 && " " + T.silent(model.silent.join(", "))}
          </p>
          {addPlug && data.plugs?.editable &&
            <button type="button" className="ed-add" onClick={addPlug}><PlugIcon />{T.add}</button>}
        </div>
      )}
    </section>
  );
}
