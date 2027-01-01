import { SmartPlugs } from "./SmartPlugs";
import { useState, useEffect, type ReactNode } from "react";
import { apiFetch } from "./auth";
import { Icon, type IconName } from "./icons";
import { tr, locale } from "./i18n";
import { receiveArt, type Appearance, ArtEditor, PersonalHouse, artValues, useArt } from "./PersonalArt";
import house from "./assets/home/day.webp";
import "./HouseSettings.css";
import { HouseJourney, type Journey } from "./HouseJourney";
import { persistSetupStep } from "./setupFlow";
import { AddDevice, type Found } from "./HouseDevices";
import { PeblarSetup, type PeblarStatus } from "./PeblarSetup";

const endpoint = "/api/settings/house";
type Unit = {
  id: string;
  kind: string;
  name: string;
  location: string;
  phase: string;
  limits: Record<string, number>;
  parent: string;
  source: string;
  witness: string;
  scope: string;
  balancing: boolean;
  external: boolean;
  group: boolean;
};
type Layout = {
  nodes: Unit[];
  heating: string;
  water: string;
  comfort: string;
};
export type Snapshot = {
  layout: Layout;
  active: Layout | null;
  draft: boolean;
  revision: number;
  fuse: string;
  editable: boolean;
  power: Record<string, number>;
  labels: Record<string, string>;
  at: string | null;
  charger: string | null;
  peblar?: PeblarStatus;
  commissioning?: boolean;
  journey?:Journey|null;
  appearance?: Appearance | null;
  report: {
    total: number | null;
    suggestion?: { node: string; parent: string };
    residual: Record<string, number>;
    issues: { node: string; code: string }[];
  };
};
type Action = "preview" | "draft" | "activate" | "discard";
const symbols: Record<string, IconName> = {
  grid: "grid",
  meter: "insights",
  battery: "battery-level",
  solar: "solar",
  heat: "winter",
  load: "bulb",
  charger: "car",
};
const watts = (w?: number | null) =>
  w == null
    ? "—"
    : (w / 1000).toLocaleString(locale(), { maximumFractionDigits: 2 }) + " kW";
function names(): Record<string, string> {
  return {
    grid: tr("P1-hoofdmeter", "P1 grid meter"),
    meter: tr("Tussenmeter", "Submeter"),
    charger: tr("Laadpaal", "Charger"),
    heat: tr("Verwarming", "Heating"),
    battery: tr("Thuisaccu", "Home battery"),
    solar: tr("Zonnepanelen", "Solar panels"),
    load: tr("Apparaat", "Appliance"),
  };
}
const title = (n: Unit) => n.name || names()[n.kind];
function line(label: string, value: ReactNode) {
  return (
    <div className="hh-line">
      <span>{label}</span>
      <b>{value}</b>
    </div>
  );
}
function picker(
  label: string,
  value: string,
  values: Record<string, string>,
  onChange: (s: string) => void,
) {
  return (
    <label className="hh-line">
      <span>{label}</span>
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        {Object.entries(values).map(([v, name]) => (
          <option key={v} value={v}>
            {name}
          </option>
        ))}
        {!Object.hasOwn(values, value) && (
          <option value={value}>{tr("Niet beschikbaar", "Unavailable")}</option>
        )}
      </select>
    </label>
  );
}
function field(label: string, value: string, fn: (v: string) => void) {
  return (
    <label className="hh-line">
      <span>{label}</span>
      <input
        type="text"
        maxLength={60}
        value={value}
        onChange={(e) => fn(e.target.value)}
      />
    </label>
  );
}
function toggle(label: string, value: boolean, fn: (v: boolean) => void) {
  return (
    <label className="hh-line">
      <span>{label}</span>
      <input
        className="switch-input"
        type="checkbox"
        role="switch"
        checked={value}
        onChange={(e) => fn(e.target.checked)}
      />
    </label>
  );
}
function note(text: string) {
  return <p className="hh-note">{text}</p>;
}
function Heating({
  layout,
  update,
}: {
  layout: Layout;
  update: (x: Partial<Layout>) => void;
}) {
  const options = {
    unknown: tr("Onbekend", "Unknown"),
    pump: tr("Warmtepomp", "Heat pump"),
    hybrid: tr("Hybride warmtepomp", "Hybrid heat pump"),
    gas: tr("Cv-ketel", "Gas boiler"),
    electric: tr("Elektrisch", "Electric"),
    district: tr("Stadswarmte", "District heating"),
    boiler: tr("Boiler", "Water heater"),
    none: tr("Geen", "None"),
  };
  return (
    <>
      {picker(tr("Verwarming", "Heating"), layout.heating, options, (heating) =>
        update({ heating }),
      )}
      {picker(tr("Warm water", "Hot water"), layout.water, options, (water) =>
        update({ water }),
      )}
      {field(tr("Comforturen", "Comfort hours"), layout.comfort, (comfort) =>
        update({ comfort }),
      )}
      {note(
        tr(
          "Zonder eigen meter blijft verwarming onderdeel van het huisverbruik. De thermostaat verandert niet.",
          "Without a separate meter, heating stays in home use. Thermostat settings stay unchanged.",
        ),
      )}
    </>
  );
}
function sources(
  n: Unit,
  s: Snapshot,
  optional = false,
): Record<string, string> {
  const map: Record<string, string> = {
    "":
      optional || ["load", "heat"].includes(n.kind)
        ? tr("Geen eigen meting", "No separate reading")
        : tr("Kies een meetbron", "Choose a meter"),
  };
  if (["grid", "solar", "battery"].includes(n.kind))
    map[n.kind] = names()[n.kind];
  else {
    if (n.kind === "charger") {
      map.ev = "HomeWizard EV";
      map.charger = s.charger || tr("Laadpaalmeter", "Charger meter");
    }
    Object.assign(map, s.labels);
  }
  return map;
}
function reviewText(k: string) {
  return (
    (
      {
        missing: tr("Geen actuele meting", "No current measurement"),
        duplicate: tr("Deze bron is al gekoppeld", "Source already linked"),
        scope: tr("Kies het meetgebied", "Choose monitoring area"),
        source: tr("Controleer de bron", "Check the source"),
        generation: tr("Controleer batterij en zon", "Check battery and solar"),
        overlap: tr(
          "De onderliggende meters tellen op tot meer dan het totaal. Meet een meter de andere al mee?",
          "Child readings exceed the total. Does one meter include another?",
        ),
      } as Record<string, string>
    )[k] || k
  );
}
export function HousePreview(){
  const value=useArt()
  return artValues(value)?<PersonalHouse value={value}/>:<img src={house} alt="" />
}

function Household({
  snapshot: s,
  savedFuse,
  canEdit,
  onBalance,
  setup,
  onCapacity,
  reload,
  onDirty,
}: {
  snapshot: Snapshot;
  canEdit: boolean;
  savedFuse?: string;
  onBalance: (v: boolean) => void;
  setup?: () => void;
  onCapacity?: (value: number) => void;
  reload: () => void;
  onDirty: (v: boolean) => void;
}) {
  const [saved, setSaved] = useState(s);
  const [layout, setLayout] = useState(s.layout);
  const [report, setReport] = useState(s);
  const [selected, select] = useState(
    s.layout.nodes.find((n) => n.kind === "charger")?.id || "grid",
  );
  const [choice,chooseDevice]=useState<Found>();
  const [deep, show] = useState(false),
    [tab, setTab] = useState(false),
    [screen, setScreen] = useState("detail");
  const [busy, wait] = useState(false),
    [message, say] = useState(""),
    [dirty, mark] = useState(false);
  const editable = saved.editable && canEdit;
  const nodes = layout.nodes;
  const get = (id: string) => nodes.find((x) => x.id === id);
  const item = get(selected) ?? nodes[0];
  const children = (id: string) => nodes.filter((x) => x.parent === id);
  function ancestors(x: Unit, list = nodes) {
    const chain: Unit[] = [];
    let p = list.find((n) => n.id === x.parent);
    while (p && !chain.includes(p)) {
      chain.push(p);
      p = list.find((n) => n.id === p?.parent);
    }
    return chain;
  }
  useEffect(() => {
    if (!dirty) return;
    function warn(e: BeforeUnloadEvent) {
      e.preventDefault();
      e.returnValue = true;
    }
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);
  function edit(changes: Partial<Layout>) {
    mark(true);
    onDirty(true);
    say("");
    setLayout({ ...layout, ...changes });
  }
  function patch(v: Partial<Unit>, target = item.id) {
    const next = nodes.map((n) => (n.id === target ? { ...n, ...v } : n));
    edit({
      nodes: next.map((n) =>
        n.scope && !ancestors(n, next).some((p) => p.id === n.scope)
          ? { ...n, scope: "" }
          : n,
      ),
    });
  }
  function go(id: string) {
    select(id);
    show(true);
    setScreen("detail");
    setTab(false);
  }
  function add(kind: string) {
    const id = "d" + crypto.getRandomValues(new Uint32Array(2)).join("-");
    edit({
      nodes: [
        ...nodes,
        {
          id,
          kind,
          name: "",
          location: "",
          phase: "unknown",
          limits: {},
          source: ["solar", "battery"].includes(kind) ? kind : "",
          parent: item.kind === "meter" ? item.id : "grid",
          witness: "",
          balancing: false,
          scope: "",
          external: false,
          group: false,
        },
      ],
    });
    go(id);
  }
  async function refreshGuide(){
    const response=await apiFetch(endpoint);
    if(!response.ok)throw Error();
    const fresh:Snapshot=await response.json();
    if(fresh.revision!==saved.revision || !fresh.editable || !("journey" in fresh)){
      reload();
      return;
    }
    setSaved(fresh);
    setReport(fresh);
    receiveArt(fresh.appearance);
    return fresh.journey;
  }
  async function run(action: Action) {
    if (busy) return;
    if (
      action === "activate" &&
      !window.confirm(
        tr(
          "Deze indeling bevestigen? De live regeling blijft hetzelfde.",
          "Confirm this layout? Live control will stay unchanged.",
        ),
      )
    )
      return;
    if (
      action === "discard" &&
      !window.confirm(
        tr(
          "Concept en lokale wijzigingen verwijderen?",
          "Discard draft and local changes?",
        ),
      )
    )
      return;
    wait(true);
    say("");
    try {
      const r = await apiFetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ revision: saved.revision, action, layout }),
      });
      if (!r.ok) {
        say(
          r.status === 409
            ? tr(
                "Er is elders iets gewijzigd. Laad opnieuw voor je verdergaat.",
                "Changed on another device. Reload before continuing.",
              )
            : tr(
                "Controleer de indeling en je rechten. Er is niets opgeslagen.",
                "Check your layout and permissions. Nothing saved.",
              ),
        );
        return;
      }
      const data: Snapshot = await r.json();
      setReport(data);
      if (action === "preview") {
        show(true);
        setScreen("review");
        return;
      }
      setLayout(data.layout);
      setSaved(data);
      mark(false);
      onDirty(false);
      show(false);
      setScreen("detail");
      select("grid");
      if (action === "activate") {
        const cars = data.layout.nodes.filter((n) => n.kind === "charger");
        if (cars.length === 1)
          onBalance(cars[0].balancing && cars[0].scope === "grid");
      }
      say(
        action === "draft"
          ? tr("Concept bewaard", "Draft saved")
          : action === "activate"
            ? tr("Indeling bevestigd", "Layout confirmed")
            : tr("Concept verwijderd", "Draft discarded"),
      );
    } catch {
      say(
        tr(
          "Geen verbinding. Controleer de opgeslagen versie.",
          "Connection lost. Check the saved version.",
        ),
      );
    } finally {
      wait(false);
    }
  }
  function tree(n: Unit, level = 0): ReactNode {
    const path = ancestors(n).reverse().map(title).join(" › ");
    return (
      <li key={n.id}>
        <button
          className="hh-node"
          data-current={screen === "detail" && item.id === n.id}
          data-testid={"house-node-" + n.id}
          onClick={() => go(n.id)}
          aria-label={[path, title(n), watts(report.power[n.source])]
            .filter(Boolean)
            .join(" › ")}
        >
          <Icon name={symbols[n.kind]} />
          <span>
            <b>{title(n)}</b>
            <small>
              {n.location ||
                (level > 2
                  ? path
                  : n.kind === "grid"
                    ? (savedFuse ?? report.fuse)
                    : sourceName(n))}
            </small>
          </span>
          <strong>{watts(report.power[n.source])}</strong>›
        </button>
        {!!children(n.id).length && (
          <ul className={level > 3 ? "hh-flat" : ""}>
            {children(n.id).map((c) => tree(c, level + 1))}
          </ul>
        )}
      </li>
    );
  }
  function sourceName(n: Unit) {
    return (
      sources(n, report)[n.source] ?? tr("Niet beschikbaar", "Unavailable")
    );
  }
  function choose(id: string) {
    const n = get(id);
    return n ? (
      <button className="hh-link" onClick={() => go(id)}>
        {title(n)} ›
      </button>
    ) : null;
  }
  function review() {
    const { issues, residual, total, suggestion } = report.report;
    const move = suggestion && get(suggestion.node),
      to = suggestion && get(suggestion.parent);
    return (
      <>
        <h3>{tr("Controleer je indeling", "Check your layout")}</h3>
        {line(
          tr("Netto van het net", "Net grid import"),
          watts(report.power.grid),
        )}
        {total != null &&
          line(tr("Huis inclusief auto", "Home including car"), watts(total))}
        {nodes.some(
          (n) => n.kind === "charger" && report.power[n.source] === 0,
        ) &&
          note(
            tr(
              "De auto laadt nu niet. Controleer de aansluiting opnieuw tijdens het laden.",
              "The car is idle. Check its connection again during charging.",
            ),
          )}
        {issues.map(({ node, code }, i) => (
          <div className="hh-warning" key={i}>
            {choose(node)} {reviewText(code)}
          </div>
        ))}
        {editable && move && to && (
          <button
            className="hh-link"
            onClick={() => {
              patch({ parent: to.id }, move.id);
              go(move.id);
            }}
          >
            {tr("Plaats", "Move")} {title(move)} {tr("onder", "under")}{" "}
            {title(to)} ›
          </button>
        )}
        {nodes
          .filter((n) => !["solar", "battery"].includes(n.kind))
          .map((n) => {
            const group = ["grid", "meter"].includes(n.kind);
            const value = group ? residual[n.id] : report.power[n.source];
            return value == null ? null : (
              <div key={n.id}>
                {line(
                  (group ? tr("Overig · ", "Other · ") : "") + title(n),
                  watts(value),
                )}
                {total != null && total > 0 && value > 0 && (
                  <div className="hh-bar">
                    <i
                      style={{
                        width: Math.min(100, (100 * value) / total) + "%",
                      }}
                    />
                  </div>
                )}
              </div>
            );
          })}
        {note(
          issues.length
            ? tr(
                "Bewaar het concept of pas de koppeling aan. De bestaande indeling blijft behouden.",
                "Save a draft or edit the connection. The existing layout is kept.",
              )
            : tr(
                "De metingen passen op dit moment bij de indeling. Bevestigen verandert de bediening niet.",
                "The current readings fit this layout. Confirming does not change device control.",
              ),
        )}
        {nodes.filter((n) => n.kind === "charger").length === 1 &&
          line(
            tr("Load balancing hele woning", "Whole-home balancing"),
            nodes.some(
              (n) => n.kind === "charger" && n.balancing && n.scope === "grid",
            )
              ? tr("Ja", "Yes")
              : tr("Nee", "No"),
          )}
        {editable && !issues.length && (
          <button className="hh-primary" onClick={() => run("activate")}>
            {tr("Indeling bevestigen", "Confirm layout")}
          </button>
        )}
        <button className="hh-link" onClick={() => go(item.id)}>
          {tr("Terug naar indeling", "Back to layout")}
        </button>
      </>
    );
  }
  const groups = nodes.filter(
    (n) =>
      ["grid", "meter"].includes(n.kind) &&
      n !== item &&
      !ancestors(n).includes(item),
  );
  const toOptions = (list: Unit[]) =>
    Object.fromEntries(list.map((n) => [n.id, title(n)]));
  const car = item.kind === "charger";
  const scope = ancestors(item);
  const actions = (
    <div className="hh-actions">
      {editable && (dirty || saved.draft) && (
        <button className="hh-link" onClick={() => run("discard")}>
          {tr("Verwerp", "Discard")}
        </button>
      )}
      {editable && dirty && (
        <button className="hh-link" onClick={() => run("draft")}>
          {tr("Concept bewaren", "Save draft")}
        </button>
      )}
      {screen !== "review" && (
        <button
          className="hh-primary"
          onClick={() =>
            editable ? run("preview") : (setScreen("review"), show(true))
          }
        >
          {tr("Controleer indeling", "Check layout")} ›
        </button>
      )}
    </div>
  );
  return (
    <fieldset className="hh-wrap" disabled={busy} data-testid="house-editor">
      <div className="hh-state" role="status">
        {message ||
          (dirty
            ? tr("Niet opgeslagen", "Unsaved")
            : saved.draft
              ? tr("Bewaard concept", "Saved draft")
              : saved.active
                ? tr("Bevestigde indeling", "Confirmed layout")
                : tr("Voorgestelde indeling", "Suggested layout"))}
        <button
          className="hh-link"
          onClick={() => {
            if (
              !dirty ||
              window.confirm(
                tr("Lokale wijzigingen verwijderen?", "Discard local changes?"),
              )
            )
              reload();
          }}
        >
          {tr("Vernieuwen", "Refresh")}
        </button>
      </div>
      <div className="hh-grid" data-deep={deep}>
        <section className="hh-panel hh-tree">
          <div className="hh-hero">
            <div>
              {(report.power.grid ?? 0) < 0
                ? tr("Teruglevering", "Grid export")
                : tr("Netafname", "Net import")}
              <strong>
                {watts(
                  report.power.grid == null
                    ? null
                    : Math.abs(report.power.grid),
                )}
              </strong>
              <small>
                {report.at
                  ? new Date(report.at).toLocaleTimeString(locale())
                  : tr("Geen meting", "No reading")}
              </small>
            </div>
            <HousePreview/>
          </div>
          <ArtEditor source={house} editable={editable && "journey" in saved}/>
          {editable&&"journey" in saved&&<HouseJourney inspect={go} home={saved} dirty={dirty} review={()=>run("preview")} reload={refreshGuide} open={d=>{
            if(d?.kind==="p1"){
              if(setup){persistSetupStep("p1");setup()}
              else go("grid");
              return;
            }
            chooseDevice(saved.commissioning ? d : undefined);show(true);setScreen("add");
          }}/>}
          {editable &&
            screen !== "add" &&
            saved.peblar &&
            (saved.peblar.ip || saved.peblar.source === "environment") && (
              <PeblarSetup
                revision={saved.revision}
                config={saved.peblar}
                dirty={dirty}
                wait={wait}
                reload={reload}
              />
            )}
          <ul>{tree(get("grid")!)}</ul>
          {screen !== "add" && <SmartPlugs mode="setup" />}
          {editable && nodes.length < 48 && (
            <button
              className="hh-link hh-add"
              onClick={() => {
                chooseDevice(undefined);show(true);
                setScreen("add");
              }}
            >
              ＋ {tr("Meter of apparaat toevoegen", "Add meter or device")}
            </button>
          )}
          <div className="hh-compact">{actions}</div>
        </section>
        <section className="hh-panel hh-editor">
          <button
            className="hh-link hh-compact"
            onClick={() => {
              show(false);
              setScreen("detail");
            }}
          >
            ‹ {tr("Mijn huis", "My home")}
          </button>
          {screen === "review" ? (
            review()
          ) : screen === "add" ? (
            <AddDevice key={String(choice?.ip)+String(choice?.kind)} initial={choice}
              snapshot={saved}
              dirty={dirty}
              wait={wait}
              reload={reload}
              onCapacity={onCapacity}
              setup={setup}
              add={add}
              close={() => {
                show(false);
                setScreen("detail");
              }}
              categories={[
                "charger",
                "meter",
                "battery",
                "solar",
                "heat",
                "load",
              ].map((key) => ({
                key,
                label: names()[key],
                icon: symbols[key],
              }))}
            />
          ) : (
            <>
              <h3>
                <Icon name={symbols[item.kind]} /> {title(item)}
              </h3>
              {car && (
                <div className="hh-tabs">
                  {[tr("Aansluiting", "Connection"), "Load balancing"].map(
                    (t, j) => (
                      <button
                        key={t}
                        aria-pressed={tab === !!j}
                        onClick={() => setTab(!!j)}
                      >
                        {t}
                      </button>
                    ),
                  )}
                </div>
              )}
              <fieldset disabled={!editable}>
                {car && tab ? (
                  <>
                    {toggle(
                      tr("Dynamische load balancing", "Dynamic load balancing"),
                      item.balancing,
                      (balancing) =>
                        patch({
                          balancing,
                          scope: balancing ? item.scope : "",
                        }),
                    )}
                    {item.balancing &&
                      picker(
                        tr("Bewaakt", "Monitors"),
                        item.scope,
                        { "": tr("Onbekend", "Unknown"), ...toOptions(scope) },
                        (scope) => patch({ scope }),
                      )}
                    {toggle(
                      tr("Groep laadpalen", "Charger group"),
                      item.group,
                      (group) => patch({ group }),
                    )}
                    {toggle(
                      tr("Externe beheerder", "External operator"),
                      item.external,
                      (external) => patch({ external }),
                    )}
                    {note(
                      item.balancing && item.scope === "grid"
                        ? tr(
                            "De laadpaal volgt de hele woning. Als de thuisbatterij gaat laden, kan de auto minder krijgen.",
                            "The charger monitors the whole home. The car may get less when the battery starts charging.",
                          )
                        : tr(
                            "Geef aan wat de laadpaal al regelt. Deze keuze verandert de laadpaal niet.",
                            "Describe what the charger already controls. This does not change charger settings.",
                          ),
                    )}
                    <details className="hh-note">
                      <summary>
                        {tr(
                          "Bekijk een laadvoorbeeld",
                          "View a charging example",
                        )}
                      </summary>
                      <p>
                        {tr(
                          "Voorbeeld op L1 met een grens van 4 kW en 0,4 kW voor het huis. Dit blijft over voor de auto.",
                          "Example on L1 with a 4 kW limit and 0.4 kW home use. Remaining capacity for the car is shown below.",
                        )}
                      </p>
                      {line(
                        tr("Batterij in rust", "Battery idle"),
                        watts(3600),
                      )}
                      <div className="hh-bar">
                        <i style={{ width: "90%" }} />
                      </div>
                      {line(
                        tr(
                          "Batterij laadt met 2 kW",
                          "Battery charging at 2 kW",
                        ),
                        watts(1600),
                      )}
                      <div className="hh-bar">
                        <i style={{ width: "40%" }} />
                      </div>
                    </details>
                  </>
                ) : (
                  <>
                    {field(tr("Naam", "Name"), item.name, (name) =>
                      patch({ name }),
                    )}
                    {field(
                      tr("Locatie", "Location"),
                      item.location,
                      (location) => patch({ location }),
                    )}
                    {item.kind !== "grid"
                      ? picker(
                          tr("Aangesloten achter", "Connected behind"),
                          item.parent,
                          toOptions(groups),
                          (parent) => patch({ parent }),
                        )
                      : line(
                          tr("Hoofdzekering", "Main fuse"),
                          savedFuse ?? report.fuse,
                        )}
                    {picker(
                      tr("Fasen", "Phases"),
                      item.phase,
                      Object.fromEntries(
                        ["unknown", "L1", "L2", "L3", "L123"].map((k) => [
                          k,
                          k === "unknown" ? tr("Onbekend", "Unknown") : k,
                        ]),
                      ),
                      (phase) => patch({ phase }),
                    )}
                    {["grid", "meter"].includes(item.kind) && (
                      <details className="hh-note">
                        <summary>
                          {tr(
                            "Bekende grenzen per fase",
                            "Known limits per phase",
                          )}
                        </summary>
                        {note(
                          tr(
                            "Bevestigde grenzen tellen mee voor het laadadvies. Laat onbekende grenzen leeg.",
                            "Confirmed limits affect charging advice. Leave unknown limits blank.",
                          ),
                        )}
                        {["L1", "L2", "L3"].map((phase) => (
                          <label className="hh-line" key={phase}>
                            {phase} (W)
                            <input
                              type="text"
                              inputMode="numeric"
                              value={item.limits[phase] ?? ""}
                              onChange={(e) => {
                                const v = e.target.value,
                                  limits = { ...item.limits };
                                if (!v) delete limits[phase];
                                else if (
                                  /^[1-9]\d*$/.test(v) &&
                                  Number(v) <= 1000000
                                )
                                  limits[phase] = Number(v);
                                else return;
                                patch({ limits });
                              }}
                            />
                          </label>
                        ))}
                      </details>
                    )}
                    {item.kind === "heat" && (
                      <Heating layout={layout} update={edit} />
                    )}
                    {picker(
                      tr("Meten via", "Metered by"),
                      item.source,
                      sources(item, report),
                      (source) => patch({ source }),
                    )}
                    {line(
                      tr("Meting", "Reading"),
                      watts(report.power[item.source]),
                    )}
                    {item.kind === "load" &&
                      !item.source &&
                      note(
                        tr(
                          "Dit apparaat telt mee in het overige verbruik.",
                          "This appliance stays in other usage.",
                        ),
                      )}
                    {car && (
                      <>
                        {picker(
                          tr("Controlemeting", "Cross-check"),
                          item.witness,
                          sources(item, report, true),
                          (witness) => patch({ witness }),
                        )}
                        {item.witness &&
                          line(
                            sourceName({ ...item, source: item.witness }),
                            watts(report.power[item.witness]),
                          )}
                        {note(
                          tr(
                            "Alleen de hoofdmeting telt mee. De tweede meting is ter controle.",
                            "Only the primary meter counts. The second reading is for comparison.",
                          ),
                        )}
                      </>
                    )}
                    {item.kind !== "grid" && !children(item.id).length && (
                      <button
                        className="hh-link"
                        onClick={() => {
                          edit({ nodes: nodes.filter((n) => n !== item) });
                          go("grid");
                        }}
                      >
                        {tr("Uit indeling verwijderen", "Remove from layout")}
                      </button>
                    )}
                  </>
                )}
              </fieldset>
            </>
          )}
          {!editable &&
            note(
              tr(
                "Alleen lezen. Een beheerder kan deze indeling wijzigen.",
                "Read only. An administrator can edit this layout.",
              ),
            )}
          {(screen !== "add" || dirty) && actions}
        </section>
      </div>
    </fieldset>
  );
}
export function HouseSettings(props: {
  onDirty: (value: boolean) => void;
  canEdit: boolean;
  savedFuse?: string;
  onBalance: (v: boolean) => void;
  setup?: () => void;
  onCapacity?: (value: number) => void;
}) {
  const [data, set] = useState<Snapshot>(),
    [retry, refresh] = useState(0),
    [failed, fail] = useState(false);
  useEffect(() => {
    let alive = true;
    set(undefined);
    fail(false);
    apiFetch(endpoint)
      .then((r) => {
        if (!r.ok) throw Error();
        return r.json();
      })
      .then((s) => {
        if (alive) {receiveArt(s.appearance,true);set(s)}
      })
      .catch(() => {
        if (alive) fail(true);
      });
    return () => {
      alive = false;
    };
  }, [retry]);
  if (failed)
    return (
      <button onClick={() => refresh(retry + 1)}>
        {tr(
          "Mijn huis niet beschikbaar. Probeer opnieuw.",
          "Home unavailable. Retry.",
        )}
      </button>
    );
  return data ? (
    <Household
      {...props}
      snapshot={data}
      reload={() => {
        props.onDirty(false);
        refresh(retry + 1);
      }}
    />
  ) : (
    <p>{tr("Laden…", "Loading…")}</p>
  );
}
