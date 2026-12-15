// Audit log: a transparent, read-only history of every plan/battery-mode decision, configuration
// change and manual override the app makes — newest first, filterable by type.
import { useCallback, useEffect, useState } from "react";

import { apiFetch } from "./auth";
import { locale, localized } from "./i18n";
import { AUDIT_VIEW } from "./labels";

type Planned = {start:string;end:string;action:string};
type Entry = {
  state?: string;
  explanation?: string;
  result?: string;
  id: number;
  ts: string;
  category: string;
  summary: string;
  detail: Record<string, unknown>;
};

const T = localized({
  nl: {
    cat: {
      battery_decision: "Besluit",
      config_change: "Instelling",
      manual_override: "Handmatig ingesteld",
      ai_validation: "AI-controle",
      auth: "Toegang", car_departure: "Vertrektijd", car_soc_anchor: "Laadniveau",
    } as Record<string, string>,
    title: "Wijzigingslog",
    filterAria: "Filter het wijzigingslog op soort",
    all: "Alle wijzigingen",
    decisions: "Batterijbesluiten",
    settings: "Gewijzigde instellingen",
    overrides: "Handmatig ingesteld",
    ai: "AI-controles",
    access: "Toegang en accounts",
  },
  en: {
    cat: {
      battery_decision: "Decision",
      config_change: "Setting",
      manual_override: "Set manually",
      ai_validation: "AI check",
      auth: "Access", car_departure: "Departure", car_soc_anchor: "Charge level",
    } as Record<string, string>,
    title: "Audit log",
    filterAria: "Filter the audit log by type",
    all: "All changes",
    decisions: "Battery decisions",
    settings: "Setting changes",
    overrides: "Set manually",
    ai: "AI checks",
    access: "Access & accounts",
  },
});

function when(ts: string, timeZone?: string): string {
  const d = new Date(ts);
  return Number.isNaN(d.getTime())
    ? ts
    : d.toLocaleString(locale(), { timeZone, dateStyle: "medium", timeStyle: "short" });
}

export function AuditView() {
  const nl = locale().startsWith("nl");
  const [upcoming, setUpcoming] = useState<Planned[] | null>(null);
  const [zone,setZone] = useState<string>();
  const [search,setSearch] = useState("");
  const names: Record<string,string> = nl ? {
    grid_charge:"Laden uit het net", solar_charge:"Laden met zon", discharge:"Batterij ontladen",
    full_speed_discharge:"Versneld ontladen", car:"Auto laden", manual:"Handmatig",
    not_applied:"Niet uitgevoerd", attention:"Controle nodig", applied:"Uitgevoerd", recorded:"Vastgelegd",
  } : {car:"Car charging",applied:"Applied",attention:"Needs attention",not_applied:"Not applied"};
  const [entries, setEntries] = useState<Entry[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [filter, setFilter] = useState("");
  const [scope, setScope] = useState<"all" | "battery" | "manual" | "planned">("all");
  const [fetchGen, setFetchGen] = useState(0);

  const retry = useCallback(() => setFetchGen((g) => g + 1), []);

  useEffect(() => {
    let alive = true;
    setErr(null);
    setEntries(null);
    setUpcoming(null);
    const url = "/api/audit?limit=200" + (filter ? `&category=${filter}` : "&timeline=true");
    apiFetch(url)
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error("http"))))
      .then((b) => {
        if (alive) {
          setEntries(b.entries ?? []);
          setUpcoming(b.upcoming ?? null);
          if (b.time_zone) setZone(b.time_zone);
        }
      })
      .catch(() => {
        if (alive) {
          setEntries(null);
          setErr(AUDIT_VIEW.loadError);
        }
      });
    return () => {
      alive = false;
    };
  }, [filter, fetchGen]);

  const query = search.trim().toLowerCase();
  const matches = (labels: Array<string | undefined>) => labels.join(" ").toLowerCase().includes(query);
  const planned = (upcoming ?? []).filter(b => matches([b.action, names[b.action], when(b.start, zone)]));
  const visible = entries?.filter(e => {
    if (scope === "manual" && e.state !== "manual" && e.category !== "manual_override") return false;
    if (scope === "battery" && e.category !== "battery_decision") return false;
    return matches([e.summary, e.explanation, e.result, e.category, T.cat[e.category], e.state, e.state && names[e.state]]);
  });
  const groups = [
    ["all", nl ? "Alles" : "All"],
    ["battery", nl ? "Batterij" : "Battery"],
    ["manual", nl ? "Handmatig" : "Manual"],
    ["planned", nl ? "Gepland" : "Planned"],
  ] as const;
  return (
    <section data-testid="audit" className="resident-activity">
      <div className="activity-tabs glass-bar" role="group" aria-label={nl ? "Activiteit tonen" : "Show activity"}>
        {groups.map(([key, label]) => (
          <button key={key} type="button" aria-pressed={scope === key} data-testid={"activity-" + key}
            onClick={() => { setScope(key); setFilter(""); }}>
            {label}
          </button>
        ))}
      </div>
      {(scope === "all" || scope === "planned") && planned.length > 0 && <div className="resident-panel" data-testid="upcoming">
        <strong>{nl ? "Gepland · nog niet uitgevoerd" : "Planned · not yet executed"}</strong>
        {planned.map(b => <div key={b.start+b.action} className="resident-row">
          <span>{names[b.action] ?? b.action.replaceAll("_"," ")}</span>
          <time dateTime={b.start}>{when(b.start,zone)} – {when(b.end,zone)}</time>
        </div>)}
      </div>}
      {scope === "all" && <div className="override-head">
        <span className="metric-label">{T.title}</span>
        <select
          className="audit-filter"
          value={filter}
          onChange={(e) => { setScope("all"); setFilter(e.target.value); }}
          aria-label={T.filterAria}
          data-testid="audit-filter"
        >
          <option value="">{T.all}</option>
          <option value="battery_decision">{T.decisions}</option>
          <option value="config_change">{T.settings}</option>
          <option value="manual_override">{T.overrides}</option>
          <option value="ai_validation">{T.ai}</option>
          <option value="car_departure">{T.cat.car_departure}</option>
          <option value="auth">{T.access}</option>
        </select>
      </div>}
      {err && (
        <div className="error" role="alert" data-testid="audit-error">
          <p>{err}</p>
          <button type="button" className="btn secondary" data-testid="audit-retry" onClick={retry}>
            {AUDIT_VIEW.retry}
          </button>
        </div>
      )}
      <div className="resident-actions">
        <input type="search" value={search} onChange={e=>setSearch(e.target.value)}
          aria-label={nl ? "Zoek in activiteit" : "Search activity"}
          placeholder={nl ? "Zoek in activiteit" : "Search activity"}/>
        <button type="button" onClick={retry}>{nl ? "Vernieuwen" : "Refresh"}</button>
      </div>
      {!err && entries === null ? (
        <div className="loading">{nl ? "Activiteit laden…" : "Reading the change log…"}</div>
      ) : !err && scope === "planned" ? (
        planned.length === 0 && <p className="plan-reason" data-testid="audit-empty">
          {upcoming === null
            ? (nl ? "De planning is nu niet beschikbaar." : "The schedule is currently unavailable.")
            : (nl ? "Geen geplande activiteiten gevonden" : "No scheduled activities found")}
        </p>
      ) : !err && visible && visible.length === 0 && !(scope === "all" && planned.length > 0) ? (
        <p className="plan-reason" data-testid="audit-empty">
          {search ? (nl ? "Geen resultaten" : "No results") : (nl ? "Nog geen activiteit" : "No changes recorded yet — decisions appear here as the system runs.")}
        </p>
      ) : !err && entries ? (
        <ul className="audit-list" data-testid="audit-list">
          {visible?.map((e) => (
            <li key={e.id} className="audit-row">
              <span className={`audit-cat audit-cat-${e.category}`}>
                {T.cat[e.category] ?? e.category}
              </span>
              <div className="audit-summary">
                {e.state && <strong className={e.state==="attention"?"resident-risk":""}>{names[e.state] ?? e.state} · </strong>}
                {e.summary}
                {e.explanation && e.explanation!==e.summary && <p>{e.explanation}</p>}
                <details><summary>{nl ? "Technische details" : "Technical details"}</summary>
                  <pre>{JSON.stringify(e.detail,null,2)}</pre></details>
              </div>
              <span className="audit-time">{when(e.ts,zone)}</span>
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}
