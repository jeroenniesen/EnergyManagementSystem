import { useEffect, useState, type ReactNode } from "react";
import { apiFetch } from "./auth";
import { batteryActionLabel } from "./decisionWhy";
import type { BatteryPlanData, EnergyStoryData } from "./EnergyStory";
import { eur } from "./format";
import { localizeHeroPhrase } from "./heroSynthesis";
import { locale, tr } from "./i18n";
import { defaults, moveSection, preferences, upcoming, type Preferences } from "./dayPreferences";
import "./dayCards.css";

const storageKey = "ems.dashboard.myDay.v1";
const amount = (v?: number | null) => v != null && Number.isFinite(v) ? eur(v) : "—";
const time = (iso: string) => new Date(iso).toLocaleString(locale(), {
  weekday: "short", hour: "2-digit", minute: "2-digit",
});

type Entry = {
  id: number; ts: string; category: string; summary: string; explanation?: string; state?: string;
  detail?: { from_mode?: string; desired_mode?: string; decision_reason?: { expected_benefit?: { eur?: number | null } } };
};
function mode(value?: string) {
  switch (value) {
    case "auto": return tr("Automatisch", "Automatic");
    case "idle": return tr("Vasthouden", "Hold");
    case "charge": return tr("Laden", "Charge");
    case "discharge": return tr("Ontladen", "Discharge");
    default: return null;
  }
}

function alternativeText(reason: string) {
  switch (reason) {
    case "self-consumption only — rejected in favour of the selected charge window":
      return tr("EMS koos een laadmoment in plaats van alleen eigen verbruik.", "EMS chose a charging window over self-consumption alone.");
    case "holding through the peak — rejected in favour of self-consumption to serve house load":
      return tr("Tijdens de piek krijgt je huis stroom uit de batterij.", "Stored energy supplies the house during the peak.");
    case "grid charge — not selected for this horizon":
      return tr("Laden uit het net valt buiten dit plan.", "This plan does not include grid charging.");
    default: return reason;
  }
}

function Earlier({ story }: { story: EnergyStoryData | null }) {
  const [history, setHistory] = useState<Entry[] | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let active = true;
    apiFetch("/api/audit?category=battery_decision&limit=5")
      .then(async r => {
        if (!r.ok) throw Error();
        const data = await r.json();
        if (active) setHistory((data.entries ?? []).filter((e: Entry) =>
          e.category === "battery_decision" && Number.isFinite(Date.parse(e.ts))));
      }).catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, []);
  const solar = story?.recent_review?.matched_solar;
  const kWh = (value: number) => value.toLocaleString(locale(), { maximumFractionDigits: 2 }) + " kWh";
  return <>
    {solar && <div className="day-comparison">
      <b>{tr("Zon · dezelfde kwartieren", "Solar · matching intervals")} ({solar.samples})</b>
      <p>{tr("Verwacht", "Forecast")} {kWh(solar.forecast_kwh)} · {tr("Gemeten", "Measured")} {kWh(solar.actual_kwh)}</p>
    </div>}
    {failed ? tr("Geschiedenis niet beschikbaar.", "History unavailable.") :
      !history ? tr("Laden…", "Loading…") : !history.length ? tr("Nog geen besluiten.", "No decisions yet.") :
      history.map(e => {
        const before = mode(e.detail?.from_mode);
        const after = mode(e.detail?.desired_mode);
        const changed = e.state === "applied" && e.explanation && before && after;
        return <details key={e.id}>
        <summary>{new Date(e.ts).toLocaleString(locale(), {dateStyle:"medium", timeStyle:"short"})} · {e.state === "applied" ? tr("Uitgevoerd", "Applied") :
          e.state === "attention" ? tr("Controle nodig", "Needs attention") :
          e.state === "not_applied" ? tr("Niet uitgevoerd", "Not applied") : tr("Vastgelegd", "Recorded")}</summary>
        {changed ? <p>{before} → {after}</p> : <p>{e.summary}</p>}
        {e.explanation && (changed || !e.summary.includes(e.explanation)) && <p>{e.explanation}</p>}
        {e.detail?.decision_reason?.expected_benefit?.eur != null &&
          <p>{tr("Toen verwacht planvoordeel", "Plan benefit estimated then")} · {amount(e.detail.decision_reason.expected_benefit.eur)}</p>}
      </details>;
      })}
  </>;
}

type DayData = {
  story: EnergyStoryData | null; plan: BatteryPlanData | null;
  dryRun: boolean; manual: boolean; measured: number | null; expected: number | null;
};

function Timeline({ story, plan, dryRun, manual }: DayData) {
  const [tab, select] = useState(1);
  const now = Date.now();
  const next = manual ? [] : upcoming(plan, now);
  const why = plan && (localizeHeroPhrase(plan.current_reason)
    || plan.current_reason);
  const benefit = plan?.reason?.expected_benefit?.eur;
  const alternative = plan?.reason?.rejected_alternative?.reason;
  const paused = plan?.current_action === "paused" || ["data_stale","paused_safely"].includes(plan?.status ?? "");
  return <section className="day-panel" data-testid="day-decisions">
    <div className="my-day-periods">{[tr("Eerder", "Earlier"), tr("Nu", "Now"), tr("Straks", "Next")].map((label, i) =>
      <button key={i} type="button" aria-pressed={tab === i} onClick={() => select(i)}>{label}</button>)}</div>
    <div className="day-detail" aria-live="polite" key={tab}>
      {tab === 0 && <Earlier story={story} />}
      {tab === 1 && (!plan ? tr("Wachten op het batterijplan.", "Waiting for a battery plan.") :
        <details>
          <summary>{manual ? tr("Handmatige stand", "Manual control") :
            paused ? tr("Plan gepauzeerd", "Plan paused") :
            (dryRun ? tr("Advies · ", "Advice · ") : "") + batteryActionLabel(plan.current_action)}</summary>
          <p>{manual ? tr("De handmatige stand heeft voorrang.", "Manual control takes priority.") : why}</p>
          {!manual && !paused && alternative && <p>{tr("Waarom deze keuze?", "Why this choice?")} {alternativeText(alternative)}</p>}
          {!manual && !paused && benefit != null && <p>{tr("Verwacht planvoordeel", "Estimated plan benefit")} · {amount(benefit)}</p>}
        </details>)}
      {tab === 2 && (!next.length ? tr("Geen volgende stap bekend.", "No upcoming step available.") :
        next.map(block => {
          const slot = story?.slots?.find(s => Date.parse(s.start) === Date.parse(block.start) && s.action === block.action);
          return <details key={block.start}>
            <summary>{time(block.start)} · {batteryActionLabel(block.action)}</summary>
            <p>{tr("Gepland tot", "Planned until")} {time(block.end)}
              {slot?.eur_per_kwh != null && " · " + tr("Starttarief", "Starting rate") + " " + amount(slot.eur_per_kwh) + "/kWh"}</p>
          </details>;
        }))}
    </div>
  </section>;
}

export function MyDay(props: DayData & { advice: ReactNode; savings: ReactNode }) {
  const [prefs, setPrefs] = useState(() => {
    try { return preferences(localStorage.getItem(storageKey)); } catch { return defaults; }
  });
  const [editing, edit] = useState(false);
  function save(next: Preferences) {
    setPrefs(next);
    try { localStorage.setItem(storageKey, JSON.stringify(next)); } catch { /* session only */ }
  }
  const names = { summary: tr("Dagoverzicht", "Day summary"), decisions: tr("Besluiten", "Decisions"),
    advice: tr("Advies", "Advice"), savings: tr("Maandoverzicht", "Monthly summary") };
  const hour = new Date().getHours();
  const morning = hour >= 5 && hour < 12;
  const evening = hour >= 18 || hour < 5;
  const solar = props.story?.recent_review?.matched_solar;
  const canForecast = !props.manual && props.plan != null && props.plan.current_action !== "paused"
    && !["data_stale","paused_safely"].includes(props.plan.status);
  const blocks = {
    advice: props.advice, savings: props.savings, decisions: <Timeline {...props} />,
    summary: <div className="day-panel day-summary">
      <b>{morning ? tr("Goedemorgen", "Good morning") : evening ? tr("Goedenavond", "Good evening") : tr("Goedemiddag", "Good afternoon")}</b>
      <div className="day-values">
        <div>{tr("Bespaard tot nu toe", "Saved so far")}<strong>{amount(props.measured)}</strong></div>
        <div>{tr("Verwacht vandaag", "Expected today")}<strong>{amount(canForecast ? props.expected : null)}</strong></div>
      </div>
      {evening && solar ? <p>{tr("Recente zonnestroom", "Recent solar")} · {solar.actual_kwh.toLocaleString(locale())} kWh</p>
        : canForecast && props.plan?.target_deadline && Date.parse(props.plan.target_deadline) > Date.now() && props.plan.target_soc_pct != null &&
          <p>{tr("Batterijdoel", "Battery target")} · {Math.round(props.plan.target_soc_pct)}% · {time(props.plan.target_deadline)}</p>}
    </div>,
  };
  return <div className="my-day" data-testid="my-day">
    <div className="day-heading"><strong>{tr("Mijn dag", "My day")}</strong>
      <button className="day-glass" type="button" aria-expanded={editing} onClick={() => edit(!editing)}>
        {editing ? tr("Gereed", "Done") : tr("Pas aan", "Customize")}</button></div>
    {editing && <div className="day-panel day-editor">
      {prefs.order.map((key,i) => <div key={key}>
        <label><input type="checkbox" checked={!prefs.hidden.includes(key)} onChange={e =>
          save({ ...prefs, hidden: e.target.checked ? prefs.hidden.filter(k => k !== key) : [...prefs.hidden, key] })} /> {names[key]}</label>
        {[-1,1].map(offset => <button key={offset} type="button" disabled={i + offset < 0 || i + offset >= prefs.order.length}
          aria-label={names[key] + " " + (offset < 0 ? tr("omhoog", "up") : tr("omlaag", "down"))}
          onClick={() => save({ ...prefs, order: moveSection(prefs.order,key,offset) })}>{offset < 0 ? "↑" : "↓"}</button>)}
      </div>)}
      <button type="button" onClick={() => save(defaults)}>{tr("Herstel standaard", "Restore defaults")}</button>
    </div>}
    {prefs.order.map(key => !prefs.hidden.includes(key) && <div key={key} data-day={key}>{blocks[key]}</div>)}
  </div>;
}
