import { batteryPercent as pct } from "./format";
import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { HouseDrawing } from "./HouseDrawing";
import { apiFetch } from "./auth";
import { goalTime } from "./ChargeGoal";
import { locale, tr } from "./i18n";
import "./goalProgress.css";

const BatteryDay = lazy(() => import("./BatteryDay"));
type Point = { ts: string; soc_pct: number };
type Update = { power_w?: number | null; charge_start?: string | null; state: string; reason?: string | null; ready_at?: string | null;
  soc_pct?: number | null; projected_pct?: number | null };
export type ChargeOption = {
  kind: "base" | "later" | "higher"; deadline: string; limit: number; ready_at: string | null;
  cost_eur: number; import_kwh: number; forecast: Point[];
  moments: (NonNullable<PriceExample["moment"]> & {price:number})[];
};
export type ChargeSelection = { option: ChargeOption; revision: string };
type Preview = Update & { options?: ChargeOption[]; revision?: string; suggested_hhmm?: string; suggested_pct?: number | null; deadline: string };
type PriceExample = {
  moment?: { ts: string; battery_w: number; grid_w: number; solar_w: number; load_w: number };
  current_limit: number; example_limit: number; cost_delta_eur: number;
  import_delta_kwh: number; ready_at: string; forecast: Point[] };
export type Progress = Preview & { target_soc_pct: number; expected_pct?: number | null;
  estimated_cost_eur?: number|null; observed_cost_eur?: number|null;
  price_example?: PriceExample | null;
  created: string; updated: string; actual: Point[]; original: Point[]; forecast: Point[];
  events: (Update & {ts: string})[] };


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
    case "tight": return tr("Er is weinig speling. Als het laden later begint, haal je je doel misschien niet.", "There is little time to spare. A late start could put your target at risk.");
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
  if ((u.state === "missed" || u.state === "reached") && u.soc_pct != null)
    return label(u.state) + " · " + tr("Gemeten ", "Measured ") + pct(u.soc_pct);
  return u.ready_at ? tr("Verwacht rond ", "Expected around ") + goalTime(u.ready_at)
    : u.state === "risk" && u.projected_pct != null ? tr("Verwacht ", "Expected ") + pct(u.projected_pct)
    : label(u.state);
}

const dateTime = (ts:string) => new Date(ts).toLocaleString(locale(), {weekday:"short", hour:"2-digit", minute:"2-digit"});
const optionTitle = (option:ChargeOption) => option.kind==="later" ? tr("Later klaar","Later deadline")
  : option.kind==="higher" ? tr("Op tijd klaar","On time") : tr("Huidige prijsgrens","Current price limit");

function ChargeComparison({options,select}:{options:ChargeOption[];select:(o:ChargeOption)=>void}) {
  const [picked,pick] = useState(0);
  const [tick,seek] = useState<number>();
  const [pref,prefer] = useState(() => {
    try { return localStorage.getItem("ems.charge.preference")==="time"; } catch { return false; }
  });
  const active = options[picked] ?? options[0];
  const best = options.filter(o=>o.ready_at).sort((a,b)=>pref
    ? Date.parse(a.ready_at!)-Date.parse(b.ready_at!) : a.cost_eur-b.cost_eur)[0];
  const {moments,forecast} = active;
  const index = tick ?? Math.max(0,moments.findIndex(m=>m.battery_w<0 && (active.kind!=="higher" || m.price>options[0].limit)));
  const m = moments[index];
  const origin = Date.parse(forecast[0].ts);
  const scale = (ts:string)=>300*(Date.parse(ts)-origin)/Math.max(1,Date.parse(active.deadline)-origin);
  const line = (points:Point[])=>points.map(v=>scale(v.ts)+","+(70-.66*v.soc_pct)).join(" ");
  return <section className="charge-choices">
    <strong>{tr("Vergelijk je opties","Compare options")}</strong>
    <small>{tr("Geschatte inkoop voor de batterij tot de eindtijd","Estimated grid cost for charging until the deadline")}</small>
    {options.map((o,i)=><button type="button" key={o.kind} aria-pressed={i===picked}
      onClick={()=>{pick(i);seek(undefined);select(o);}}>
      <span>{i===picked?"✓ ":""}{optionTitle(o)}<small>{pct(o.forecast.at(-1)?.soc_pct)} · {dateTime(o.ready_at ?? o.deadline)}</small></span>
      <b>{money(o.cost_eur)}</b>
    </button>)}
    <div className="charge-visual">
    {m && <div className="gp-sample">
      <div className="flow-scene"><HouseDrawing time={Date.parse(m.ts)} flows={{battery:-m.battery_w,
        grid:-m.grid_w,solar:-m.solar_w,home:m.load_w,car:null}}/></div>
      <div><b>{dateTime(m.ts)}</b><br/>{money(m.price)}/kWh<br/>
        {m.battery_w<0?tr("Laden ","Charging "):m.battery_w>0?tr("Ontladen ","Discharging "):tr("In rust","Idle")}
        {m.battery_w!==0 && Math.round(Math.abs(m.battery_w))+" W"}</div>
    </div>}
    <svg viewBox="-2 0 304 74" role="img" aria-label={tr("Verwachte batterijlading","Forecast battery level")}>
      {picked!==0 && <polyline stroke="var(--muted)" strokeDasharray="4 4" fill="none" points={line(options[0].forecast)}/>}
      <polyline stroke="var(--accent-text)" strokeWidth="2.6" fill="none" points={line(forecast)}/>
      {m && <path d={"M"+scale(m.ts)+" 0v74"} stroke="currentColor"/>}
    </svg>
    <input type="range" min="0" max={moments.length-1} value={index} aria-label={tr("Bekijk tijdstip","Explore time")}
      aria-valuetext={m && dateTime(m.ts)} onChange={e=>seek(e.currentTarget.valueAsNumber)}/>
    <small>{pct(forecast[0].soc_pct)} → {pct(forecast.at(-1)?.soc_pct)} · {dateTime(active.deadline)}
      {picked!==0 && tr(" · Stippellijn is het oorspronkelijke voorstel"," · Dashed line is the original proposal")}</small>
    </div>
    {active.kind==="higher" && <strong>{tr("Alleen voor dit doel","For this goal only")} · {money(options[0].limit)} → {money(active.limit)}/kWh</strong>}
    {best && <label>{tr("Voorkeur","Preference")} <select value={pref?"time":"cost"} onChange={e=>{
      prefer(e.target.value==="time"); try{localStorage.setItem("ems.charge.preference",e.target.value);}catch{/* session only */}
    }}><option value="cost">{tr("Lage kosten","Lower cost")}</option><option value="time">{tr("Eerder klaar","Earlier finish")}</option></select>
      <small>{tr("Advies","Recommendation")} · {optionTitle(best)} · {best.import_kwh.toLocaleString(locale())} kWh</small></label>}
  </section>;
}

export function GoalPreview({ target, deadline, choose, later, select }: {
  select?: (value: ChargeSelection) => void;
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
      {select && preview.options?.length===1 && <div>
        {tr("Geschatte netlaadkosten","Estimated grid charging cost")} · {money(preview.options[0].cost_eur)}
      </div>}
      {select && preview.revision && preview.options && preview.options.length>1 &&
        <ChargeComparison options={preview.options} select={option=>select({option,revision:preview.revision!})}/>}
      {preview.suggested_hhmm && <button type="button" className="btn-secondary"
        onClick={() => later(preview.suggested_hhmm!)}>{tr("Kies ", "Use ")}{preview.suggested_hhmm}</button>}
      {preview.suggested_pct != null && <button type="button" className="btn-secondary"
        onClick={() => choose(preview.suggested_pct!)}>{tr("Kies ", "Use ")}{preview.suggested_pct}%</button>}
    </> : preview === null ? label("pending") : tr("Haalbaarheid berekenen…", "Checking feasibility…")}
  </div>;
}

const money = (v: number) => v.toLocaleString(locale(), { style: "currency", currency: "EUR" });
function PriceComparison({ example, target }: { example: PriceExample; target: number }) {
  const [open, setOpen] = useState(false);
  const moment = example.moment;
  const watts = (v: number) => Math.round(v).toLocaleString(locale()) + " W";
  return <section className="gp-example" data-testid="goal-example">
    <strong>{tr("Voorbeeld met hogere prijsgrens", "Higher price limit example")}</strong>
    <div>{money(example.current_limit)} → {money(example.example_limit)}/kWh</div>
    <div className="gp-row"><span>{tr("Verwacht", "Forecast")}</span><b>{pct(target)} · {goalTime(example.ready_at)}</b></div>
    <div className="gp-row"><span>{tr("Verschil in inkoop", "Import change")}</span>
      <b>{example.import_delta_kwh.toLocaleString(locale(), {maximumFractionDigits: 2})} kWh</b></div>
    <div className="gp-row"><span>{tr("Verschil in kosten", "Cost change")}</span><b>{money(example.cost_delta_eur)}</b></div>
    {moment && <>
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>
        {open ? tr("Sluit voorbeeld", "Close example") : tr("Bekijk voorbeeld in huis", "Preview in the house")}
      </button>
      {open && <div className="gp-sample">
        <div className="flow-scene">
          <HouseDrawing time={Date.parse(moment.ts)} flows={{ battery: -moment.battery_w, grid: -moment.grid_w,
            solar: -moment.solar_w, home: moment.load_w, car: null }} />
        </div>
        <div><b>{goalTime(moment.ts)}</b><br/>
          {tr("Uit het net ", "From grid ")}{watts(moment.grid_w)}<br/>
          {tr("Laden ", "Charging ")}{watts(-moment.battery_w)}</div>
      </div>}
    </>}
    <small>{tr("De oranje lijn is een schatting tot je eindtijd. Je instellingen blijven gelijk.",
      "The orange line is an estimate up to your deadline. Your settings stay the same.")}</small>
  </section>;
}

function Curves({ p, example }: {p: Progress; example?: PriceExample | null}) {
  const start = Date.parse(p.created), end = Date.parse(p.deadline);
  const x = (ts: string) => Math.min(314, 6 + 308 * (Date.parse(ts)-start) / Math.max(1,end-start));
  const y = (v: number) => 126 - v * 1.18;
  return <>
    <svg viewBox="0 0 320 134" width="100%" role="img" aria-label={tr("Laadverloop", "Charge progress")}>
      {[0,25,50,75,100].map(v=><path key={v} d={"M6 "+y(v)+"h308"} stroke="currentColor" opacity=".14"/>)}
      <path d={"M6 "+y(p.target_soc_pct)+"H314V126"} stroke="currentColor" opacity=".55" fill="none" strokeDasharray="2 4"/>
      {example && <polyline strokeWidth="2" fill="none" stroke="#dc912e" strokeDasharray="3 3"
        points={example.forecast.map(v=>x(v.ts)+","+y(v.soc_pct)).join(" ")} />}
      {[p.original,p.forecast,p.actual].map((line,i)=><g key={i} fill="none" stroke={["var(--muted)","#519fee","var(--accent-text)"][i]}>
        <polyline strokeWidth={i===2?3:2} strokeDasharray={["3 4","7 3","none"][i]}
          points={line.map(v=>x(v.ts)+","+y(v.soc_pct)).join(" ")} />
        {line.slice(-1).map(v=><circle key={v.ts} cx={x(v.ts)} cy={y(v.soc_pct)} r="3" />)}
      </g>)}
    </svg>
    <div className="gp-row"><span>{goalTime(p.created)}</span><span>{pct(p.target_soc_pct)} · {goalTime(p.deadline)}</span></div>
    <small>
      {!!p.original.length && <span>{tr("··· Eerste plan", "··· Original plan")}　</span>}
      {!!p.actual.length && <b>{tr("━━ Gemeten", "━━ Measured")}　</b>}
      {!!p.forecast.length && <span>{tr("– – Verwacht", "– – Forecast")}　</span>}
      {example && <span>{tr("· · Voorbeeld", "· · Example")}</span>}
    </small>
  </>;
}

export function GoalReceipt({p}:{p:Progress}) {
  if(!["reached","missed","unknown"].includes(p.state)) return null;
  return <section className="goal-preview" data-testid="goal-receipt">
    <strong>{tr("Terugblik","Review")} · {dateTime(p.deadline)} · {label(p.state)}</strong>
    <div>{tr("Doel","Target")} {pct(p.target_soc_pct)} · {tr("Verwacht","Forecast")} {pct(p.original.at(-1)?.soc_pct)}
      {" · "}{tr("Gemeten","Measured")} {pct(p.soc_pct)}</div>
    {p.estimated_cost_eur!=null && <div>{tr("Netladen","Grid charging")} · {money(p.estimated_cost_eur)} {tr("verwacht","forecast")}
      {" · "}{p.observed_cost_eur!=null ? money(p.observed_cost_eur)+tr(" gemeten"," measured") : tr("Onvoldoende meetgegevens","Incomplete readings")}</div>}
  </section>;
}

export function GoalProgress({ p, edit }: {p: Progress; edit: () => void}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [day, showDay] = useState(false);
  const title = tr("Laaddoel", "Charge target") + " · " + pct(p.target_soc_pct) + " · " + goalTime(p.deadline);
  const example = p.state === "risk" && p.reason === "price" ? p.price_example : null;
  const first = p.events[0]?.ready_at;
  const last = p.events.at(-1);
  const cause = p.reason ?? (last?.state === p.state ? last.reason : null);
  const context = cause && (["risk","adjusted","paused"].includes(p.state) || cause === "recovered")
    ? explain({ ...p, reason: cause }) : null;
  const slack = p.ready_at && Math.trunc((Date.parse(p.deadline)-Date.parse(p.ready_at))/60000);
  return <>
    <button className="gp-summary" type="button" aria-haspopup="dialog" data-state={p.state}
      onClick={()=>dialog.current?.showModal()}>
      <span><strong>{title}</strong><br/>{estimate(p)}
        {typeof slack === "number" && slack > 0 && ["on_track","adjusted"].includes(p.state) &&
          <> · {slack}{tr(" min speling", " min to spare")}</>}
      </span>
      <span>{(p.ready_at || (p.state==="risk" && p.projected_pct!=null)) && label(p.state)} ›</span>
      {context && <span className="gp-context">{context}</span>}
      {example && <strong>{tr("Vergelijk een hogere prijsgrens", "Compare a higher price limit")} ›</strong>}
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
      <GoalReceipt p={p}/>
      {context && <p>{context}</p>}
      {first && p.ready_at && goalTime(first) !== goalTime(p.ready_at) &&
        <div className="gp-row">{tr("Verwachte eindtijd", "Estimated finish")}<b>{goalTime(first)} → {goalTime(p.ready_at)}</b></div>}
      {example && <PriceComparison example={example} target={p.target_soc_pct}/>}
      <Curves p={p} example={example}/>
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
