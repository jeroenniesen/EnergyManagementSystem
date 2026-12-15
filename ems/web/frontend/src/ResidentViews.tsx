import { useState } from "react";
import { apiFetch } from "./auth";
import { locale } from "./i18n";
import type { CarPlanResp, Deadline } from "./CarCard";

const tr = (nl: string, en: string) => locale().startsWith("nl") ? nl : en;
const money = (value: number | null | undefined) => value == null ? "—" :
  value.toLocaleString(locale(), {style:"currency", currency:"EUR"});
const dateLabel = (day: string) => new Date(day+"T12:00:00").toLocaleDateString(locale(), {
  weekday:"short", day:"numeric", month:"short",
});

export type Outlook = { days_used: number; days_total: number; projection_eur: number | null };
type Day = {day: string; saved_eur: number | null; provisional?: boolean};
export function SavingsExplorer({days, outlook, period}: {days: Day[]; outlook?: Outlook; period: string}) {
  const [picked, setPicked] = useState<number>();
  const index = Math.min(days.length-1, picked ?? days.length-1);
  const day = days[index];
  if (!day || days.length < 2) return null;
  const values = days.map(d => d.saved_eur ?? 0);
  const ceiling = Math.max(0, ...values);
  const floor = Math.min(0, ...values);
  const scale = 94 / Math.max(.01, ceiling - floor);
  const zero = 3 + ceiling * scale;
  function pickDay(event: React.PointerEvent<SVGSVGElement>) {
    const rect = event.currentTarget.getBoundingClientRect();
    const pickedIndex = Math.floor((event.clientX - rect.left) / rect.width * days.length);
    setPicked(Math.max(0, Math.min(days.length - 1, pickedIndex)));
  }
  const selected = dateLabel(day.day) + " · " + money(day.saved_eur) +
    (day.provisional ? tr(" · voorlopig"," · provisional") : "");
  return <section className="resident-panel" data-testid="savings-explorer">
    <strong>{tr("Besparing per dag","Daily savings")}</strong>
    <div className="resident-bars">
      <svg onPointerDown={pickDay} onPointerMove={pickDay} viewBox={`0 0 ${days.length} 100`} preserveAspectRatio="none" aria-hidden="true">
        <path d={`M0 ${zero}H${days.length}`} stroke="var(--muted)" strokeWidth=".7"/>
        {days.map((d,i) => {
          const value = d.saved_eur;
          const h = Math.abs(value ?? 0) * scale;
          return value == null ? <line key={d.day} x1={i+.5} x2={i+.5} y1={zero - 4} y2={zero + 4}
            stroke="var(--muted)" strokeDasharray="2 2" vectorEffect="non-scaling-stroke"/> : <rect key={d.day} x={i+.1} y={value>0 ? zero-h : zero}
            width=".8" height={Math.max(1,h)} fill={value<0 ? "var(--amber-text)" : "var(--accent-text)"}
            opacity={i === index ? 1 : d.provisional ? .45 : .72}/>;
        })}
        <rect x={index} y={0} width="1" height={100} fill="currentColor" opacity=".14"/>
      </svg>
      <input type="range" min={0} max={days.length-1} value={index} aria-valuetext={selected}
        aria-label={tr("Kies een dag","Choose a day")} onChange={e => setPicked(e.target.valueAsNumber)}/>
    </div>
    <div className="resident-row"><small>{dateLabel(days[0].day)}</small><small>{dateLabel(days.at(-1)!.day)}</small></div>
    <output>{selected}</output>
    {outlook?.projection_eur != null && <>
      <div className="resident-row"><strong>{period==="year" ? tr("Jaarindicatie","Year estimate") : tr("Maandindicatie","Month estimate")}</strong>
        <b>≈ {money(outlook.projection_eur)}</b></div>
      <small>{tr("Bij gelijk tempo op basis van","At the average rate of")} {outlook.days_used} {tr("volledige dagen. Seizoenen kunnen dit veranderen.","complete days. Seasonal conditions may change this.")}</small>
    </>}
  </section>;
}

export type Departure = {
  day: string; tomorrow: boolean; regular: string; override: string | null; revision: number; target: number;
};
type Preview = {preview: string; goal: Deadline | null; ready: string | null};

function Goal({goal}: {goal: Deadline}) {
  return <>
    <div className="resident-row">
      <strong>{tr("Verwacht bij vertrek","Projected at departure")} {goal.expected_pct}%</strong>
      <span>{tr("Doel","Target")} {goal.min_pct}%</span>
    </div>
    {goal.feasible === false ? <b className="resident-risk">{tr("Doel onhaalbaar","Target unreachable")}</b>
      : goal.pending_kwh > 0 && <b className="resident-risk">{tr("Nog niet volledig ingepland","Not fully scheduled")} · {goal.pending_kwh} kWh</b>}
    <small>{tr("Geplande laadkosten tot vertrek","Planned charging costs until departure")} {money(goal.cost_eur)}
      {goal.solar_overlap_pct != null && ` · ${goal.solar_overlap_pct}% ${tr("van de laadkwartieren valt samen met verwacht zonoverschot","of charging intervals overlap expected surplus solar")}`}</small>
  </>;
}

function DepartureEditor({option, locked, refresh}: {option: Departure; locked: boolean; refresh: () => void}) {
  const [clock,setClock] = useState(option.override ?? option.regular);
  const [editing,setEditing] = useState(false);
  const [preview,setPreview] = useState<Preview>();
  const [busy,setBusy] = useState(false);
  const [saved,setSaved] = useState(false);
  const [failure,setFailure] = useState<string>();
  async function submit(ready: string | null, confirm?: string) {
    setBusy(true);
    setFailure(undefined);
    try {
      const r = await apiFetch("/api/car/departure", {method:"POST", headers:{"Content-Type":"application/json"},
        body: JSON.stringify({day:option.day, ready_by:ready, revision:option.revision, confirm})});
      if (!r.ok) {
        setPreview(undefined);
        if (r.status===409) refresh();
        setFailure(r.status===422 ? tr("Kies een geldig lokaal tijdstip.","Choose a valid local time.") :
          tr("Controleer het laadniveau en vernieuw het plan.","Check the charge level and refresh the plan."));
        return;
      }
      const result = await r.json();
      if (confirm && result.saved) {
        setSaved(true);
        setPreview(undefined);
        setEditing(false);
        refresh();
      } else if (result.preview) setPreview({...result,ready});
    } catch {
      setPreview(undefined);
      setFailure(tr("Geen bevestiging ontvangen. Controleer het plan.","No confirmation received. Check the plan."));
    } finally {setBusy(false);}
  }
  return <div className="resident-editor">
    <div className="resident-row">
      <strong>{option.tomorrow ? tr("Morgen","Tomorrow") : tr("Vandaag","Today")} · {dateLabel(option.day)}</strong>
      <span>{option.override ?? option.regular} · {option.target}%</span>
    </div>
    {option.override && <small>{tr("Eenmalig aangepast. Normaal","Changed once. Normally")} {option.regular}</small>}
    {saved ? <span role="status">{tr("Opgeslagen · plan vernieuwen…","Saved · refreshing plan…")}</span> : preview ? <div role="status" className="resident-preview">
      <strong>{option.override ?? option.regular} → {preview.ready ?? option.regular}</strong>
      {preview.goal ? <Goal goal={preview.goal}/> : <span>{tr("Vertrektijd verstreken","Departure time passed")}</span>}
      <small>{tr("Alleen het advies voor deze datum verandert. Het weekschema blijft gelijk.","Only this date’s advice changes. The weekly schedule stays the same.")}</small>
      <div className="resident-actions">
        <button disabled={busy || (preview.ready !== null && (locked || preview.goal?.feasible === false))} onClick={() => submit(preview.ready, preview.preview)}>{tr("Bevestigen","Confirm")}</button>
        <button disabled={busy} onClick={() => {setPreview(undefined);setEditing(false);}}>{tr("Annuleren","Cancel")}</button>
      </div>
    </div> : <div className="resident-actions">
      {option.tomorrow && (editing ? <>
        <input aria-label={tr("Vertrektijd","Departure time")} type="time" value={clock}
          onChange={e=>setClock(e.target.value)} disabled={busy}/>
        <button disabled={busy || !clock || locked || clock===(option.override ?? option.regular)}
          onClick={()=>submit(clock)}>{tr("Bekijk voorstel","Preview")}</button>
        <button disabled={busy} onClick={()=>setEditing(false)}>{tr("Annuleren","Cancel")}</button>
      </> : <button disabled={busy || locked} onClick={()=>setEditing(true)}>{tr("Vertrektijd wijzigen","Change departure")}</button>)}
      {!editing && option.override && <button disabled={busy} onClick={()=>submit(null)}>{tr("Herstel weekschema","Restore weekly time")}</button>}
    </div>}
    {failure && <div role="alert">{failure}</div>}
  </div>;
}

export function TripOverview({data,canOperate,refresh}: {data:CarPlanResp;canOperate:boolean;refresh:()=>void}) {
  const goal=data.plan?.deadlines[0];
  if (!goal || goal.expected_pct == null) return null;
  return <section className="resident-panel" data-testid="trip-overview">
    <div className="trip-departure">{tr("Volgend vertrek","Next departure")}<strong>{new Date(goal.ready_by).toLocaleString(locale(),{
      timeZone:data.time_zone, weekday:"short",hour:"2-digit",minute:"2-digit"})}</strong></div>
    {data.soc?.stale ? <p>{tr("Werk eerst het laadniveau bij.","Update the battery level first.")}</p> : <Goal goal={goal}/>}
    <small>{tr("Laadadvies in de tijdzone van je woning. EMS start de laadpaal niet.","Advice in the home’s time zone. EMS does not start the charger.")}</small>
    {data.departures?.map(o=>canOperate && data.can_edit_departure !== false ?
      <DepartureEditor key={o.day+":"+o.revision+":"+o.regular+":"+o.target} option={o} locked={!!data.soc?.stale} refresh={refresh}/> :
      o.override && <span key={o.day}>{dateLabel(o.day)} · {o.override}</span>)}
  </section>;
}
