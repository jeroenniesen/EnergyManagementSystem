import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { apiFetch } from "./auth";
import { goalTime } from "./ChargeGoal";
import { tr } from "./i18n";
import "./goalProgress.css";

const BatteryDay = lazy(() => import("./BatteryDay"));
type Point = { ts: string; soc_pct: number };
type Update = { power_w?: number | null; charge_start?: string | null; state: string; reason?: string | null; ready_at?: string | null;
  soc_pct?: number | null; projected_pct?: number | null };
type Preview = Update & { suggested_hhmm?: string; suggested_pct?: number | null; deadline: string };
export type Progress = Preview & { target_soc_pct: number; expected_pct?: number | null;
  created: string; updated: string; actual: Point[]; original: Point[]; forecast: Point[];
  events: (Update & {ts: string})[] };

const pct = (n?: number | null) => n == null ? "—" : Math.floor(n) + "%";
function label(state: string) {
  switch (state) {
    case "on_track": return tr("Op schema", "On track");
    case "met": return tr("Doel bereikt", "Target reached");
    case "adjusted": return tr("Bijgestuurd", "Adjusted");
    case "paused": return tr("Gepauzeerd", "Paused");
    case "risk": return tr("In gevaar", "At risk");
    case "reached": return tr("Gehaald", "Reached");
    case "missed": return tr("Gemist", "Missed");
    case "unknown": return tr("Geen eindmeting", "No final reading");
    default: return tr("Nog geen inschatting", "No estimate yet");
  }
}

function explain(u: Update) {
  if (u.state === "unknown") return tr("Er was geen betrouwbare meting bij de eindtijd.", "There was no reliable reading at the deadline.");
  if (u.state === "reached") return tr("Je batterij had op tijd genoeg energie.", "Your battery had enough energy on time.");
  switch (u.reason) {
    case "slow": return tr("De batterij laadt langzamer. EMS rekent nu met meer laadtijd.", "Charging is slower. EMS is allowing more time.");
    case "behind": return tr("De batterij loopt achter. EMS heeft de resterende laadtijd opnieuw berekend.", "The battery fell behind. EMS recalculated the time it needs.");
    case "stalled": return tr("Er was laden gepland, maar we meten geen laadvermogen.", "Charging was planned, but no charging power was measured.");
    case "recovered": return tr("Je doel lijkt weer haalbaar.", "Your target looks achievable again.");
    case "manual": return tr("Je handmatige bediening gaat voor.", "Your manual setting takes priority.");
    case "price": return tr("Er zijn te weinig goedkope momenten binnen je prijsgrens.", "Too few periods are within your price limit.");
    case "budget": return tr("De daglimiet voor laden of batterijgebruik is bereikt.", "The daily limit for charging or battery use was reached.");
    case "time": return tr("Er is te weinig laadtijd. Kies een later tijdstip of een lager doel.", "There is too little time. Try a later time or a lower target.");
    case "data": return tr("EMS mist meetgegevens of prijzen om te kunnen plannen.", "EMS needs current readings and prices to plan.");
    case "watch": return tr("Alleen advies. EMS stuurt de batterij niet aan.", "Advice only. EMS is not controlling the battery.");
  }
  if (u.state === "missed") return tr("De batterij bleef onder je doel.", "The battery fell short of your target.");
  if (u.state === "met") return tr("EMS blijft je doel tot de eindtijd bewaken.", "EMS will keep checking until the deadline.");
  if (u.charge_start) return tr("EMS plant het laden vanaf ", "EMS plans to charge from ") + goalTime(u.charge_start)
    + tr(" binnen je prijsgrens.", " within your price limit.");
  return tr("EMS plant het laden binnen je prijsgrens.", "EMS schedules charging within your price limit.");
}

function estimate(u: Update) {
  return u.ready_at ? tr("Verwacht rond ", "Expected around ") + goalTime(u.ready_at)
    : u.state === "risk" && u.projected_pct != null ? tr("Verwacht ", "Expected ") + pct(u.projected_pct)
    : label(u.state);
}

export function GoalPreview({ target, deadline, choose, later }: {
  target: number; deadline: string; choose: (value: number) => void; later: (value: string) => void;
}) {
  const [preview, set] = useState<Preview | null>();
  useEffect(() => {
    let current = true;
    set(undefined);
    const timer = setTimeout(async () => {
      try {
        const response = await apiFetch("/api/override/must-charge?" +
          new URLSearchParams({target_soc:String(target), deadline}));
        const data = response.ok ? await response.json() : null;
        if (current) set(data?.preview ?? null);
      } catch { if (current) set(null); }
    }, 300);
    return () => { current = false; clearTimeout(timer); };
  }, [target, deadline]);
  return <div className="goal-preview" aria-live="polite">
    {preview ? <>
      <strong>{estimate(preview)}</strong> · {explain(preview)}
      {preview.suggested_hhmm && <button type="button" className="btn-secondary"
        onClick={() => later(preview.suggested_hhmm!)}>{tr("Kies ", "Use ")}{preview.suggested_hhmm}</button>}
      {preview.suggested_pct != null && <button type="button" className="btn-secondary"
        onClick={() => choose(preview.suggested_pct!)}>{tr("Kies ", "Use ")}{preview.suggested_pct}%</button>}
    </> : preview === null ? label("pending") : tr("Haalbaarheid berekenen…", "Checking feasibility…")}
  </div>;
}

function Curves({ p }: {p: Progress}) {
  const start = Date.parse(p.created), end = Date.parse(p.deadline);
  const x = (ts: string) => Math.min(314, 6 + 308 * (Date.parse(ts)-start) / Math.max(1,end-start));
  const y = (v: number) => 126 - v * 1.18;
  return <>
    <svg viewBox="0 0 320 134" width="100%" role="img" aria-label={tr("Laadverloop", "Charge progress")}>
      {[0,25,50,75,100].map(v=><path key={v} d={"M6 "+y(v)+"h308"} stroke="currentColor" opacity=".14"/>)}
      <path d={"M6 "+y(p.target_soc_pct)+"H314V126"} stroke="currentColor" opacity=".55" fill="none" strokeDasharray="2 4"/>
      {[p.original,p.forecast,p.actual].map((line,i)=><g key={i} fill="none" stroke={["var(--muted)","#519fee","var(--accent-text)"][i]}>
        <polyline strokeWidth={i===2?3:2} strokeDasharray={["3 4","7 3","none"][i]}
          points={line.map(v=>x(v.ts)+","+y(v.soc_pct)).join(" ")} />
        {line.slice(-1).map(v=><circle key={v.ts} cx={x(v.ts)} cy={y(v.soc_pct)} r="3" />)}
      </g>)}
    </svg>
    <div className="gp-row"><span>{goalTime(p.created)}</span><span>{pct(p.target_soc_pct)} · {goalTime(p.deadline)}</span></div>
    <small>{tr("··· Eerste plan", "··· Original plan")}　<b>{tr("━━ Gemeten", "━━ Measured")}</b>
      {!!p.forecast.length && <span>　{tr("– – Verwacht", "– – Forecast")}</span>}</small>
  </>;
}

export function GoalProgress({ p, edit }: {p: Progress; edit: () => void}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [day, showDay] = useState(false);
  const title = tr("Laaddoel", "Charge target") + " · " + pct(p.target_soc_pct) + " · " + goalTime(p.deadline);
  const slack = p.ready_at && Math.trunc((Date.parse(p.deadline)-Date.parse(p.ready_at))/60000);
  return <>
    <button className="gp-summary" type="button" aria-haspopup="dialog" data-state={p.state}
      onClick={()=>dialog.current?.showModal()}>
      <span><strong>{title}</strong><br/>{estimate(p)}</span>
      <span>{(p.ready_at || (p.state==="risk" && p.projected_pct!=null)) && label(p.state)} ›</span>
    </button>
    {createPortal(<dialog className="gp-dialog" ref={dialog} aria-label={title}>
      <div className="gp-row"><h2>{title}</h2><button type="button" onClick={()=>dialog.current?.close()}>{tr("Sluit","Close")}</button></div>
      <div className="gp-hero">
        <div className="gp-meter" style={{background:"conic-gradient(var(--accent-text) "+(p.soc_pct ?? 0)+"%,var(--border) 0)"}}><strong>{pct(p.soc_pct)}</strong></div>
        <div><strong>{label(p.state)}</strong><br/>{p.ready_at || p.state==="risk" ? estimate(p) : goalTime(p.updated)}
          {typeof slack === "number" && Number.isFinite(slack) && <> · {slack === 0 ? tr("Rond je eindtijd","Around your deadline") :
            Math.abs(slack)+" min "+(slack < 0 ? tr("na je eindtijd","after your deadline") : tr("vóór je eindtijd","before your deadline"))}</>}
          {p.expected_pct != null && <div>{tr("Nu verwacht volgens het eerste plan", "Expected now in the original plan")} · {pct(p.expected_pct)}</div>}
        </div>
      </div>
      <Curves p={p}/>
      <h3>{tr("Wat doet EMS?", "What is EMS doing?")}</h3>
      <ol>{p.events.map((e,i)=><li key={i}><strong>{goalTime(e.ts)} · {label(e.state)}</strong>
        {!!e.power_w && <div>{tr("Laden met ", "Charging at ")}{Math.round(e.power_w)} W</div>}
        <div>{explain(e)} {e.ready_at && estimate(e)}{e.soc_pct != null && " · "+pct(e.soc_pct)}</div></li>)}</ol>
      <div className="gp-row">
        <button type="button" onClick={()=>{dialog.current?.close(); showDay(true);}}>{tr("Dagverloop","Explore the day")} ›</button>
        <button type="button" onClick={()=>{dialog.current?.close(); edit();}}>{tr("Doel instellen","Set target")} ›</button>
      </div>
    </dialog>,document.body)}
    {day && <Suspense><BatteryDay live={tr("Batterij", "Battery") + " · " + pct(p.soc_pct) + " · " + goalTime(p.updated)} close={()=>showDay(false)}/></Suspense>}
  </>;
}
