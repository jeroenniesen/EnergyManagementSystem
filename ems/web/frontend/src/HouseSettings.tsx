import { useState, useEffect, useRef, type ReactNode } from "react";
import { about, AllDevices, DeviceIcon, partTrouble, say as named, since, summary, useDevices, type HomeDevice } from "./AllDevices";
import { DevicePage, type Values } from "./DevicePage";
import { DeviceRoles, useRolesState } from "./DeviceRoles";
import { deviceOf, houseHash, isHouseHash, keyFromHash, keyOf, loose, needsCheck } from "./homeList";
import { PlugSwitch } from "./PlugSwitch";
import { toast } from "./toast";
import { apiFetch } from "./auth";
import { Icon, type IconName } from "./icons";
import { tr, locale } from "./i18n";
import { watts } from "./power";
import { receiveArt, type Appearance, ArtEditor, PersonalHouse, artValues, useArt } from "./PersonalArt";
import house from "./assets/home/day.webp";
import "./HouseSettings.css";
import { HouseJourney, type Journey } from "./HouseJourney";
import { openAddDevice } from "./addDeviceFlow";
import { DrawDevice } from "./HouseDevices";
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
  /** Only EMS itself added devices to this draft. */
  draft_auto?: boolean;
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
  charger: "bolt",
};
function names(): Record<string, string> {
  return {
    grid: tr("Slimme meter", "Smart meter"),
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
  onCapacity,
  reload,
  onDirty,
  onSaved,
  more,
}: {
  snapshot: Snapshot;
  canEdit: boolean;
  savedFuse?: string;
  onBalance: (v: boolean) => void;
  onCapacity?: (value: number) => void;
  reload: () => void;
  onDirty: (v: boolean) => void;
  onSaved?: (values: Values, configured?: string[]) => void;
  more?: ReactNode;
}) {
  const [saved, setSaved] = useState(s);
  const [layout, setLayout] = useState(s.layout);
  const [report, setReport] = useState(s);
  // What is open at the side: a device, "node-<id>" for a drawn part, or "sources".
  const [key, open] = useState(() => keyFromHash(window.location.hash)),
    [screen, setScreen] = useState("detail");
  const { data: overview, failed: silent, reload: readDevices } = useDevices();
  const devices = overview?.devices ?? [];
  const roles = useRolesState();
  const [guideFirst] = useState(() => !!s.journey && s.journey.revision > 0 && s.journey.step !== "complete");
  const [busy, wait] = useState(false),
    [dirty, mark] = useState(false);
  const now = useRef({ dirty, saved });
  now.current = { dirty, saved };
  const editable = saved.editable && canEdit;
  const nodes = layout.nodes;
  const get = (id: string) => nodes.find((x) => x.id === id);
  const device = devices.find((d) => d.id === key);
  const asked = key.startsWith("node-") ? get(key.slice(5)) : nodes.find((n) => keyOf(n, devices, nodes) === key);
  // An unknown address, such as a device that was removed, opens the list.
  const at = device || asked || key === "sources" || (key && !overview && !silent) ? key : "";
  const item = asked ?? get("grid")!;
  const shown = device ?? deviceOf(item, devices, nodes);
  const loading = !!at && at !== "sources" && !device && !asked;
  const deep = !!at || screen !== "detail";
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
  function goTo(next: string) {
    setScreen("detail");
    open(next);
    if (next !== keyFromHash(window.location.hash)) window.location.hash = houseHash(next);
  }
  function go(id: string) {
    const node = get(id);
    goTo(node ? keyOf(node, devices, nodes) : "node-" + id);
  }
  useEffect(() => {
    const follow = () => {
      if (!isHouseHash(window.location.hash)) return;
      open(keyFromHash(window.location.hash));
      setScreen("detail");
    };
    window.addEventListener("hashchange", follow);
    window.addEventListener("popstate", follow);
    return () => {
      window.removeEventListener("hashchange", follow);
      window.removeEventListener("popstate", follow);
    };
  }, []);
  const last = useRef(""); // the row that gets the focus back
  useEffect(() => {
    if (key) last.current = key;
    else if (last.current) {
      document.querySelector<HTMLElement>(`[data-row="${CSS.escape(last.current)}"]`)?.focus();
      last.current = "";
    }
  }, [key]);
  /** A name or limit saved at the side also changes the layout. Keep what is being edited here. */
  async function afterSave() {
    readDevices();
    try {
      const r = await apiFetch(endpoint);
      if (!r.ok) return;
      const fresh: Snapshot = await r.json();
      const wires = (l: Layout) => JSON.stringify(l.nodes.map((n) => ({ ...n, name: "", location: "", balancing: false, scope: "" })));
      if (now.current.dirty) {
        // Somebody else drew something: saving will say so instead of overwriting it.
        if (wires(fresh.layout) !== wires(now.current.saved.layout)) return;
        // What was not touched here follows the server, also the load balancing of a charger.
        const before = now.current.saved.layout.nodes;
        setLayout((old) => ({ ...old, nodes: old.nodes.map((n) => {
          const was = before.find((x) => x.id === n.id), same = fresh.layout.nodes.find((x) => x.id === n.id);
          if (!was || !same) return n;
          return {
            ...n,
            name: n.name === was.name ? same.name : n.name,
            location: n.location === was.location ? same.location : n.location,
            balancing: n.balancing === was.balancing ? same.balancing : n.balancing,
            scope: n.scope === was.scope ? same.scope : n.scope,
          };
        }) }));
      } else setLayout(fresh.layout);
      setSaved(fresh);
      setReport(fresh);
    } catch {
      /* the next refresh shows it */
    }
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
    goTo("node-" + id);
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
    try {
      const r = await apiFetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ revision: saved.revision, action, layout }),
      });
      if (!r.ok) {
        toast({ bad: true, text:
          r.status === 409
            ? tr(
                "Er is elders iets gewijzigd. Laad opnieuw voor je verdergaat.",
                "Changed on another device. Reload before continuing.",
              )
            : tr(
                "Controleer de indeling en je rechten. Er is niets opgeslagen.",
                "Check your layout and permissions. Nothing saved.",
              ) });
        return;
      }
      const data: Snapshot = await r.json();
      setReport(data);
      if (action === "preview") {
        setScreen("review");
        return;
      }
      setLayout(data.layout);
      setSaved(data);
      mark(false);
      onDirty(false);
      goTo("");
      readDevices();
      if (action === "activate") {
        const cars = data.layout.nodes.filter((n) => n.kind === "charger");
        if (cars.length === 1)
          onBalance(cars[0].balancing && cars[0].scope === "grid");
      }
      toast({ text:
        action === "draft"
          ? tr("Concept bewaard", "Draft saved")
          : action === "activate"
            ? tr("Indeling bevestigd", "Layout confirmed")
            : tr("Concept verwijderd", "Draft discarded") });
    } catch {
      toast({ bad: true, text: tr("Geen verbinding. Controleer de opgeslagen versie.",
        "Connection lost. Check the saved version.") });
    } finally {
      wait(false);
    }
  }
  /** One line in the list, the same for a linked device and a drawn part. */
  function row(id: string, d: HomeDevice | undefined, n?: Unit, hint = "") {
    const name = d ? named(d.name) : title(n!);
    const value = d ? summary(d) : watts(report.power[n!.source]);
    const check = n && report.report.issues.some((i) => i.node === n.id && i.code !== "missing");
    const trouble = d && (d.access_lost || d.state !== "fresh" ? since(d) : partTrouble(d));
    return (
      <div className="hh-row" data-current={screen === "detail" && !loading && shownKey === id}>
        <button
          type="button"
          className="hh-node"
          data-row={id}
          data-device={d?.id}
          data-testid={n ? "house-node-" + n.id : undefined}
          onClick={() => goTo(id)}
        >
          {d ? <DeviceIcon kind={d.kind} /> : <Icon name={symbols[n!.kind]} />}
          <span>
            <b>{name}</b>
            <small>{hint || (d ? about(d) : n!.location || sourceName(n!))}</small>
            {trouble && <small className="hh-amber">{trouble}</small>}
            {check && <small className="hh-amber">{tr("Nog controleren", "Needs a check")}</small>}
          </span>
          <strong>{value}</strong>
        </button>
        {d?.plug && overview?.editable && <PlugSwitch device={d} reload={readDevices} />}
      </div>
    );
  }
  function tree(n: Unit, level = 0): ReactNode {
    const below = children(n.id);
    const cars = n.kind === "charger" ? others.energy.filter((d) => d.kind === "car") : [];
    const first = level === 0 ? others.energy.filter((d) => d.kind !== "car" || !hasCharger) : [];
    return (
      <li key={n.id}>
        {row(keyOf(n, devices, nodes), deviceOf(n, devices, nodes), n,
          n.kind === "grid" ? savedFuse ?? report.fuse : level > 2 ? ancestors(n).reverse().map(title).join(" › ") : "")}
        {!!(below.length + cars.length + first.length) && (
          <ul className={level > 3 ? "hh-flat" : ""}>
            {below.map((c) => tree(c, level + 1))}
            {[...first, ...(cars.length && n === charger ? cars : [])].map((d) => <li key={d.id}>{row(d.id, d)}</li>)}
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
  const charger = nodes.find((n) => n.kind === "charger");
  const hasCharger = !!charger;
  const others = loose(nodes, devices);
  const shownKey = at === "sources" ? at : shown?.id ?? "node-" + item.id;
  const problem = needsCheck({ dirty, draft: saved.draft, active: saved.active, issues: report.report.issues });
  function undo() {
    setLayout(saved.layout);
    setReport(saved);
    mark(false);
    onDirty(false);
    setScreen("detail");
    if (key.startsWith("node-") && !saved.layout.nodes.some((n) => "node-" + n.id === key)) goTo("");
  }
  const check = editable && problem && screen !== "add" && (
    <div className="hh-check" role="status">
      <p>{problem === "changed" ? tr("Je hebt de indeling gewijzigd.", "You changed the layout.")
        : problem === "unconfirmed" ? tr("Je indeling is nog niet bevestigd.", "Your layout is not confirmed yet.")
        : tr("De metingen passen niet bij je indeling.", "The readings do not fit your layout.")}</p>
      <div>
        {screen !== "review" && (
          <button type="button" className="hh-primary" onClick={() => run("preview")}>
            {tr("Controleer indeling", "Check layout")}
          </button>
        )}
        {screen === "review" && dirty && (
          <button type="button" onClick={() => run("draft")}>{tr("Concept bewaren", "Save draft")}</button>
        )}
        {dirty ? <button type="button" onClick={undo}>{tr("Toch niet", "Never mind")}</button>
          : saved.draft && <button type="button" onClick={() => run("discard")}>{tr("Concept weggooien", "Discard draft")}</button>}
      </div>
    </div>
  );
  const peblar = editable && saved.peblar && (saved.peblar.ip || saved.peblar.source === "environment") && (
    <PeblarSetup revision={saved.revision} config={saved.peblar} dirty={dirty} wait={wait}
      reload={() => { readDevices(); reload(); }} />
  );
  const labelled = !!shown && !!overview?.manage && !overview.demo; // name and room save at once above
  const guide = editable && "journey" in saved && (
    <HouseJourney inspect={go} home={saved} dirty={dirty} review={() => run("preview")} reload={refreshGuide} />
  );
  const wiring = (
    <fieldset className={shown ? "dp-card" : undefined} disabled={!editable}>

                    {!labelled && field(tr("Naam", "Name"), item.name, (name) =>
                      patch({ name }),
                    )}
                    {!labelled && field(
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
                      : !labelled && line(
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
                      (source) => {
                        patch({ source });
                        // It may no longer be the same device. Stay with the part that is being edited.
                        goTo("node-" + item.id);
                      },
                    )}
                    {!shown && line(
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
                    {item.kind !== "grid" && !shown && !children(item.id).length && (
                      <button
                        className="hh-link"
                        onClick={() => {
                          edit({ nodes: nodes.filter((n) => n !== item) });
                          goTo("");
                        }}
                      >
                        {tr("Uit indeling verwijderen", "Remove from layout")}
                      </button>
                    )}
      {!labelled && (item.kind === "grid" || car) && (
        <button type="button" className="hh-link" onClick={() => { window.location.hash = "manage/settings/" + (car ? "charger" : "grid"); }}>
          {car ? tr("Laadvermogen en laadgroep", "Charging power and circuit") : tr("Hoofdzekering instellen", "Set the main fuse")} ›
        </button>
      )}
      {car && (
        <details className="hh-note">
          <summary>Load balancing</summary>

                    {!labelled && toggle(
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
        </details>
      )}
    </fieldset>
  );
  return (
    <fieldset className="hh-wrap" disabled={busy} data-testid="house-editor">
      <div className="hh-state" role="status">
        {(dirty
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
          {guideFirst && guide}
          {roles === "broken" && (
            <div className="hh-check" role="alert">
              <p>{tr("Je keuze van apparaten is niet te lezen. De accu regelt zichzelf.",
                "Your choice of devices cannot be read. The battery runs itself.")}</p>
              <div>
                <button type="button" onClick={() => goTo("sources")}>{tr("Bekijken", "View")} ›</button>
              </div>
            </div>
          )}
          {problem === "changed" ? <div className="hh-compact">{check}</div> : screen !== "review" && check}
          {silent && note(tr("De metingen zijn nu niet op te halen.", "The readings are unavailable right now."))}
          <ul>{tree(get("grid")!)}</ul>
          {([[tr("Stekkers", "Plugs"), others.plugs], [tr("Slimme apparaten", "Smart appliances"), others.appliances]] as const)
            .filter(([, list]) => list.length).map(([name, list]) => (
              <section key={name} aria-label={name}>
                <h3 className="hh-group">{name}</h3>
                <ul>{list.map((d) => <li key={d.id}>{row(d.id, d)}</li>)}</ul>
              </section>
            ))}
          {overview?.appliances_pending && note(tr("Je slimme apparaten verschijnen zodra EMS ze heeft uitgelezen.",
            "Your smart appliances appear once EMS has read them."))}
          {!hasCharger && peblar}
          {editable && (
            <button type="button" className="hh-primary hh-add" disabled={dirty}
              onClick={() => openAddDevice("manage/settings/house")}>
              ＋ {tr("Apparaat toevoegen", "Add device")}
            </button>
          )}
          {editable && dirty && note(tr("Bewaar eerst je indeling om een apparaat toe te voegen.", "Save your layout first to add a device."))}
          <h3 className="hh-group">{tr("Meer", "More")}</h3>
          <div className="hh-more">
            {roles && (
              <button type="button" className="hh-link" data-row="sources" data-testid="open-sources" onClick={() => goTo("sources")}>
                {tr("Waarmee EMS rekent", "What EMS calculates with")} ›
              </button>
            )}
            {editable && nodes.length < 48 && (
              <button type="button" className="hh-link" onClick={() => setScreen("add")}>
                {tr("Onderdeel tekenen zonder koppeling", "Draw a part without linking")} ›
              </button>
            )}
            {!guideFirst && guide}
            <ArtEditor source={house} editable={editable && "journey" in saved}/>
            {more}
          </div>
        </section>
        <section className="hh-panel hh-editor">
          {(screen !== "detail" || !shown || at === "sources") && (
            <button type="button" className="hh-link hh-compact" onClick={() => goTo("")}>
              ‹ {tr("Mijn huis", "My home")}
            </button>
          )}
          {screen === "review" ? (
            <>
              {review()}
              {check}
            </>
          ) : screen === "add" ? (
            <DrawDevice
              battery={!!saved.commissioning && nodes.some((n) => n.kind === "battery")}
              taken={["charger", ...(saved.commissioning ? [] : ["battery"])].filter((k) => nodes.some((n) => n.kind === k))}
              onCapacity={onCapacity}
              add={add}
              close={() => setScreen("detail")}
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
          ) : at === "sources" ? (
            <div data-testid="sources">
              {problem === "changed" && check}
              <DeviceRoles />
            </div>
          ) : loading ? (
            <p role="status">{tr("Laden…", "Loading…")}</p>
          ) : shown ? (
            <DevicePage
              key={shown.id}
              device={shown}
              editable={overview!.editable}
              manage={!!overview!.manage && !overview!.demo}
              focus={!!at}
              back={(message) => {
                goTo("");
                if (!message) return;
                toast({ text: message });
                void afterSave();
              }}
              reload={() => void afterSave()}
              onSaved={onSaved}
              notice={problem === "changed" && check}
              link={peblar}
              wiring={nodes.some((n) => deviceOf(n, [shown], nodes)) && wiring}
            />
          ) : (
            <>
              {problem === "changed" && check}
              <h3>
                <Icon name={symbols[item.kind]} /> {title(item)}
              </h3>
              {wiring}
              {car && peblar}
            </>
          )}
          {!editable &&
            note(
              tr(
                "Alleen lezen. Een beheerder kan deze indeling wijzigen.",
                "Read only. An administrator can edit this layout.",
              ),
            )}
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
  onCapacity?: (value: number) => void;
  onSaved?: (values: Values, configured?: string[]) => void;
  /** Other settings of the home, under "More". */
  more?: ReactNode;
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
      <>
        <button type="button" className="btn-ghost" onClick={() => refresh(retry + 1)}>
          {tr("Je indeling is niet bereikbaar. Probeer opnieuw.", "Your layout is unavailable. Try again.")}
        </button>
        <AllDevices />
        {props.more}
      </>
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
