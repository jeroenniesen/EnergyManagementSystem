import { batteryPercent as pct } from "./format";
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { apiFetch } from "./auth";
import { locale, tr } from "./i18n";
import { Icon, type IconName } from "./icons";
import { RecentWeek, type Day as WeekDay } from "./RecentWeek";
import { GoalProgress, type Progress } from "./GoalProgress";
import "./batteryDay.css";
import { HouseholdPlan, type Trial } from "./HouseholdPlan";
import { whenVisible } from "./pollVisible";

type Moment = { minute: number; time: string; kind: string };
type Point = Moment & { soc: number | null; price: number | null };
type Choice = Moment & {
  title: string; why: string; detail: string; icon: string; measured: number | null;
  target: number | null;
};
type Day = {
  household?: Trial;
  review?: Review;
  pattern?: {days:number; higher:number; midday_kwh:number; evening_kwh:number} | null;
  shift?: {first:string; later:string; first_rate:number; later_rate:number} | null;
  date: string; duration: number; now: number | null; points: Point[]; events: Choice[];
  goal: { minute: number; target: number; due: string; next_day: boolean; status: string } | null;
};


const price = (n: number | null) => n == null ? "—" : n.toLocaleString(locale(), {
  style: "currency", currency: "EUR", maximumFractionDigits: 3,
}) + "/kWh";

function phase(kind: string) {
  switch (kind) {
    case "actual": return tr("Gemeten", "Measured");
    case "planned": return tr("Verwacht", "Expected");
    case "decision": return tr("Besluit", "Decision");
    case "advice": return tr("Advies", "Advice");
    case "goal": return tr("Doel", "Target");
    case "outcome": return tr("Uitkomst", "Outcome");
    default: return tr("Geen meting", "No reading");
  }
}

const icons: Record<string, IconName> = {
  hold:"battery-level", grid_charge:"bolt", solar_charge:"solar", sun:"solar",
  warning:"alert", goal:"flag", discharge:"home", full_speed_discharge:"grid", change:"activity",
};

// Draw at site-local elapsed minutes, not browser wall-clock hours. Extra event
// timestamps must not move the quarter-hour price bars or bridge missing data.
function DayChart({ day, selected, pick }: {day: Day; selected: Point; pick: (minute: number) => void}) {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(340);
  useEffect(() => {
    const observer = new ResizeObserver(entries => setWidth(entries[0].contentRect.width));
    observer.observe(box.current!);
    return () => observer.disconnect();
  }, []);
  const left = 38, right = Math.max(left+1,width-8);
  const x = (minute: number) => left + (right-left)*minute/day.duration;
  const y = (soc: number) => 158 - soc*1.35;
  const quarters = day.points.filter(p => p.minute%15 === 0);
  const values = quarters.map(p => p.price ?? 0);
  const low = Math.min(0,...values), high = Math.max(0,...values);
  const py = (value: number) => 228-50*(value-low)/(high-low || 1);
  const priceWidth = (right-left)/quarters.length;
  const targets = day.events.filter(e => (e.kind==="goal" || e.kind==="outcome") && e.target!=null);
  // Keep the dash phase across consecutive slots, even on a flat forecast.
  const paths = {actual: "", forecast: ""};
  let prev: Point | undefined;
  let previousPath = "";
  for (const p of day.points) {
    if (p.soc == null) {
      if (p.minute % 15 === 0) prev = undefined;
      continue;
    }
    const key = p.kind === "actual" ? "actual" : "forecast";
    if (!prev || prev.soc == null || p.minute - prev.minute > 15) {
      paths[key] += " M" + x(p.minute) + " " + y(p.soc);
    } else {
      if (previousPath !== key) paths[key] += " M" + x(prev.minute) + " " + y(prev.soc);
      paths[key] += " L" + x(p.minute) + " " + y(p.soc);
    }
    previousPath = key;
    prev = p;
  }
  const closest = (minute: number) => day.points.reduce((best,p) =>
    Math.abs(minute-p.minute)<Math.abs(minute-best.minute)?p:best);
  const i = day.points.indexOf(selected);
  return <div ref={box} className="bd-chart">
    <svg aria-hidden="true" width="100%" height="257">
      {[0,50,100].map(v=><g key={v}>
        <line x1={left} x2={right} y1={y(v)} y2={y(v)} stroke="var(--line)"/>
        <text x="0" y={y(v)+4}>{v}%</text>
      </g>)}
      <text x="0" y="194">€/</text><text x="0" y="208">kWh</text>
      <line x1={left} x2={right} y1={py(0)} y2={py(0)} stroke="var(--line)"/>
      {quarters.map(p=>p.price!=null&&<rect key={p.minute} x={x(p.minute)}
        y={Math.min(py(p.price),py(0))} width={Math.max(1,priceWidth-.7)}
        height={Math.abs(py(p.price)-py(0))} fill="var(--amber-text)"
        opacity={selected.minute>=p.minute&&selected.minute<p.minute+15?1:.6}/>)}
      {quarters.filter(p=>["00:00","06:00","12:00","18:00"].includes(p.time)).map(p=>
        <text x={x(p.minute)} textAnchor={p.minute?"middle":"start"} y="248" key={p.minute}>{p.time}</text>)}
      <text x={right} textAnchor="end" y="248">24:00</text>
      <g fill="none" stroke="var(--accent-text)" strokeWidth="2.6" strokeLinejoin="round">
        <path d={paths.actual}/>
        <path d={paths.forecast} strokeDasharray="5 4"/>
      </g>
      {day.points.map(p=>p.soc!=null && p.kind==="actual" &&
        <circle key={p.minute} cx={x(p.minute)} cy={y(p.soc)} r="1.5" fill="var(--accent-text)"/>)}
      {targets.map((e,j)=><g key={j}>
        <line x1={x(e.minute)} x2={x(e.minute)} y1={y(e.target!)} y2={158} stroke="currentColor" strokeDasharray="2 4"/>
        <circle cx={x(e.minute)} cy={y(e.target!)} r="3" fill="currentColor"/>
        {targets.length===1&&<text x={Math.max(left+38,Math.min(right-38,x(e.minute)))} y={y(e.target!)-9} textAnchor="middle">{pct(e.target)} · {e.time}</text>}
      </g>)}
      <line x1={x(selected.minute)} x2={x(selected.minute)} y1={22} y2={228} stroke="currentColor"/>
      {selected.soc!=null&&<circle cx={x(selected.minute)} cy={y(selected.soc)} r="5" stroke="currentColor" strokeWidth="2" fill="var(--panel)"/>}
    </svg>
    <input type="range" min={0} max={day.duration} step={1} value={selected.minute}
      aria-label={tr("Tijdstip in de grafiek","Chart time")}
      aria-valuetext={[selected.time,phase(selected.kind),pct(selected.soc),price(selected.price)].join(", ")}
      onChange={e=>pick(closest(e.target.valueAsNumber).minute)}
      onKeyDown={e=>{
        const dir=({ArrowLeft:-1,ArrowRight:1,ArrowUp:1,ArrowDown:-1} as Record<string,number>)[e.key];
        if(dir){e.preventDefault();pick(day.points[i+dir]?.minute??selected.minute);}
      }}/>
  </div>;
}

function Story({day, today, live}: {day: Day; today:()=>void; live:string}) {
  const {events, points, goal}=day;
  const initial = day.now ?? events.find(e=>e.kind==="outcome")?.minute ?? events.at(-1)?.minute ?? 0;
  const [pinned,setMinute]=useState<number|null>(null);
  const minute=pinned ?? initial;
  const outcome = events.findIndex(e=>e.kind==="outcome");
  const [specific,setSpecific]=useState<number|null>(day.now==null&&outcome>=0?outcome:null);
  const point=points.reduce((best,p)=>Math.abs(p.minute-minute)<Math.abs(best.minute-minute)?p:best);
  const last = events.reduce((n,e,i)=>e.minute<=minute?i:n,-1);
  const index=specific!=null&&events[specific]?.minute===minute?specific:last;
  const event=events[index];
  function pick(m:number,n:number|null=null){setMinute(m===day.now&&n==null?null:m);setSpecific(n);}
  function choose(n:number){if(events[n])pick(events[n].minute,n);}
  const before=event&&minute>event.minute?index:index-1;
  return <div className="bd-layout">
    <section className="bd-body">
      <div className="bd-between">
        <b>{day.now===minute?tr("Nu","Now"):phase(point.kind)} · {point.time}</b>
        {minute!==day.now&&<button onClick={()=>day.now==null?today():pick(day.now)}>{tr("Terug naar nu","Back to now")}</button>}
      </div>
      <div className="bd-between">
        <div><strong className="bd-soc">{pct(point.soc)}</strong> {price(point.price)}</div>
        <div>
          <button aria-label={tr("Vorige keuze","Previous decision")} disabled={before<0} onClick={()=>choose(before)}>‹</button>
          <button aria-label={tr("Volgende keuze","Next decision")} disabled={index+1>=events.length} onClick={()=>choose(index+1)}>›</button>
        </div>
      </div>
      {day.now===minute&&<div className="bd-live">{tr("Nu gemeten","Measured now")} · {live}</div>}
      <DayChart day={day} selected={point} pick={pick}/>
      <div className="bd-key"><span>{tr("Gemeten","Measured")}</span>
        {day.now!=null&&<span>{tr("Verwachting","Forecast")}</span>}
        <span className="bd-price">{tr("Stroomprijs","Power price")}</span></div>
      <div aria-live="polite" className="bd-reading">
        {event?<><small>{event.time} · {phase(event.kind)}</small><h3>{event.title}</h3>
          <p>{event.why}</p>
          {event.detail&&<details key={index}><summary>{["sun","change"].includes(event.icon)
            ?tr("Wat is er veranderd?","What changed?"):tr("Meer uitleg","More detail")}</summary>{event.detail}</details>}</>:
          <p>{tr("Nog geen keuzes vastgelegd op dit tijdstip.","No decisions recorded by this time.")}</p>}
      </div>
      {goal&&<div className="bd-goal"><Icon name="flag"/> {pct(goal.target)} · {goal.next_day&&tr("morgen ","tomorrow ")}{goal.due}<br/>{goal.status}</div>}
    </section>
    <section className="bd-events">
      <div className="bd-between"><h3>{tr("Keuzes van EMS","EMS decisions")}</h3><small>{day.date}</small></div>
      {!events.length&&<p>{tr("Geen keuzes vastgelegd.","No recorded decisions.")}</p>}
      {events.map((e,i)=><div key={i}>
        <button className="bd-step" aria-current={index===i} onClick={()=>choose(i)}>
          <Icon name={icons[e.icon]??"battery-level"}/>
          <span><small>{e.time} · {phase(e.kind)} {e.measured!=null&&pct(e.measured)}</small>
          <strong>{e.title}</strong><span>{e.why}</span></span>
        </button>
        {index===i&&e.detail&&<p className="bd-extra">{e.detail}</p>}
      </div>)}
    </section>
  </div>;
}

type Solar = {actual_kwh: number; forecast_kwh: number} | null;
function DayInsights({day,solar}:{day: Day; solar?: Solar}) {
  const {pattern,shift}=day;
  const [kwh,setKwh]=useState(1);
  const cost=(n:number)=>n.toLocaleString(locale(), {style:"currency",currency:"EUR"});
  const energy=(n:number)=>n.toLocaleString(locale(), {maximumFractionDigits:2})+" kWh";
  const delta=shift ? kwh*(shift.first_rate-shift.later_rate) : 0;
  return <div className="bd-layout personal-extras">
    <section>
      <h3>{tr("Wat als ik mijn verbruik verplaats?", "What if I shift my energy use?")}</h3>
      {shift ? <>
        <div className="bd-switch" role="group" aria-label={tr("Verbruik in één uur","Energy used in one hour")}>
          {[0.5,1,2].map(n=><button key={n} aria-pressed={n===kwh} onClick={()=>setKwh(n)}>{energy(n)}</button>)}
        </div>
        <div aria-live="polite">
          <div className="bd-between"><span>{shift.first} · {cost(shift.first_rate*kwh)}</span>
            <span>{shift.later} · {cost(shift.later_rate*kwh)}</span></div>
          <strong>{Math.abs(delta)<.005 ? tr("Vrijwel dezelfde kosten","Almost the same cost")
            : cost(Math.abs(delta))+" "+(delta>0 ? tr("goedkoper bij de latere start","less with the later start") : tr("duurder bij de latere start","more with the later start"))}</strong>
        </div>
        <p>{tr("Rekenvoorbeeld voor één uur gelijkmatig netverbruik. We vergelijken met het goedkoopste latere uur met bekende prijzen. Je planning blijft gelijk.",
          "One hour of steady grid use compared with the cheapest later hour with known prices. Your plan stays unchanged.")}</p>
      </> : <p>{tr("Nog geen twee volledige uren met bekende prijzen.","Two complete hours of prices are unavailable.")}</p>}
    </section>
    <section>
      {solar && <>
        <h3>{tr("Zon · dezelfde kwartieren","Solar · matching intervals")}</h3>
        <div className="bd-between"><span>{tr("Verwacht","Forecast")}</span><b>{energy(solar.forecast_kwh)}</b></div>
        <div className="bd-between"><span>{tr("Gemeten","Measured")}</span><b>{energy(solar.actual_kwh)}</b></div>
      </>}
      <h3>{tr("Jouw avondverbruik","Your evening usage")}</h3>
      {pattern ? <>
        <strong>{tr("Op "+pattern.higher+" van "+pattern.days+" vergelijkbare dagen gebruikte je ’s avonds meer stroom.",
          "You used more power in the evening on "+pattern.higher+" of "+pattern.days+" comparable days.")}</strong>
        <div className="bd-between"><span>12:00–15:00</span><b>{energy(pattern.midday_kwh)}</b></div>
        <div className="bd-between"><span>17:00–20:00</span><b>{energy(pattern.evening_kwh)}</b></div>
        <p>{tr("Gemiddeld op dezelfde weekdag in de afgelopen vier weken, zonder de auto.",
          "Average for the same weekday over the previous four weeks, excluding the car.")}</p>
      </> : <p>{tr("Dit patroon verschijnt na twee vergelijkbare dagen met voldoende metingen.",
        "This pattern appears after two comparable days with sufficient readings.")}</p>}
    </section>
  </div>;
}

type Review = {
  summary:string; note:string; coverage:string;
  details:{kind:string; title:string; value?:string; text:string}[];
};

function YesterdayReview({review}:{review:Review}){
  if(typeof review.summary!=="string"||typeof review.note!=="string"||typeof review.coverage!=="string"||
    !Array.isArray(review.details)||!review.details.every(d=>typeof d?.title==="string"&&
      typeof d?.text==="string"&&(d.value==null||typeof d.value==="string")))return null;
  const icons:Record<string,IconName>={home:"home",solar:"solar",battery:"battery-level",car:"car",profile:"insights"};
  return <section className="day-review" data-testid="day-review">
    <h3><Icon name="activity"/>{tr("Terugblik","Day review")}</h3>
    <strong>{review.summary}</strong>
    <p>{review.note}</p>
    <details>
      <summary>{tr("Plan en metingen","Plan and readings")}<small>{review.coverage}</small></summary>
      <div className="day-review-items">
        {review.details.map((d,i)=><div key={i}>
          <Icon name={icons[d.kind]??"activity"}/>
          <div><b>{d.title}</b>{d.value&&<span>{d.value}</span>}<p>{d.text}</p></div>
        </div>)}
      </div>
    </details>
  </section>;
}

export default function BatteryDay({close,live,progress,edit,solar,revision=0,chat,initialDay,planTime,startPlan}:{
  planTime?: number; startPlan?: boolean;
  solar?:Solar;
  initialDay?:string;chat?:(answer:WeekDay)=>void;close?:()=>void;live:string;progress?:Progress|null;edit?:()=>void;revision?:number;
}) {
  const dialog=useRef<HTMLDialogElement>(null);
  const [page,setPage]=useState<"today"|"yesterday"|"plan">(startPlan?"plan":"today");
  const yesterday=page==="yesterday";
  const [loaded,setLoaded]=useState<{day:Day;yesterday:boolean}|null>(null);
  const day=loaded?.yesterday===yesterday ? loaded.day : null;
  const [attempt,retry]=useState(0);
  const [error,setError]=useState(false);
  const lang=locale().startsWith("nl")?"nl":"en";
  useEffect(()=>{
    const node=dialog.current;
    if (!node) return;
    node.showModal();
    return ()=>node.close();
  },[]);
  useEffect(()=>{
    const abort=new AbortController();
    setError(false);setLoaded(null);
    let timer: number | undefined;
    let stopWaiting=()=>{};
    function load() {
      apiFetch("/api/battery-day?day="+(yesterday?"yesterday":"today")+"&language="+lang,{signal:abort.signal})
      .then(async r=>{if(!r.ok)throw Error();return await r.json();})
      .then((result:Day)=>{
        if(!result.points?.length||!Array.isArray(result.events))throw Error();
        if(abort.signal.aborted)return;
        setLoaded({day:result,yesterday});
        if(!yesterday) timer=window.setTimeout(()=>{stopWaiting=whenVisible(load);},300_000);
      }).catch(()=>{if(!abort.signal.aborted)setError(true);});
    }
    load();
    return ()=>{abort.abort();window.clearTimeout(timer);stopWaiting();};
  },[lang,yesterday,attempt,revision,!!close]);
  const unavailable=<div role="status" className="bd-unavailable">
    <strong>{tr("Nog geen actueel energieplan","No current energy plan")}</strong>
    <p>{tr("Bekijk je metingen bij Vandaag of probeer het plan opnieuw te laden.",
      "See your readings in Today or try loading the plan again.")}</p>
    <button onClick={()=>retry(n=>n+1)}>{tr("Opnieuw proberen","Try again")}</button>
  </div>;
  const trial=day?.household;
  const content=<>
    <header className="bd-between">
      <h2 id="bd-title">{page==="plan"?tr("Energieplan","Energy plan"):tr("Batterij door de dag","Battery through the day")}</h2>
      <div className="bd-switch bd-pages" role="group" aria-label={tr("Dagweergave","Day view")}>
        <button aria-pressed={yesterday} onClick={()=>setPage("yesterday")}>{tr("Gisteren","Yesterday")}</button>
        <button aria-pressed={page==="today"} onClick={()=>setPage("today")}>{tr("Vandaag","Today")}</button>
      </div>
      <button className="bd-plan" aria-pressed={page==="plan"} onClick={()=>setPage("plan")}>
        <Icon name="planner"/>{tr("Energieplan","Energy plan")}
      </button>
      <button onClick={()=>retry(n=>n+1)} aria-label={tr("Vernieuwen","Refresh")}>↻</button>
      {close && <button onClick={close} aria-label={tr("Sluiten","Close")}><Icon name="cross"/></button>}
    </header>
    {page==="plan" ? (!error && !day ? <p role="status">{tr("Laden…","Loading…")}</p> :
      !error && trial && Array.isArray(trial.plans) && trial.plans.length>0 &&
      trial.plans.every(p=>Array.isArray(p?.events)&&p.events.length)
        ? <HouseholdPlan initialTime={planTime} trial={trial} unavailable={unavailable}/> : unavailable) : <>
    {!close && !error && yesterday && day?.review && <YesterdayReview review={day.review}/>}
    {!close && !yesterday && edit && <div className="personal-links">
      {progress && <GoalProgress p={progress} edit={edit}/>}
      <button onClick={edit}>{tr("Batterij bedienen","Control battery")}</button>
    </div>}
    {error?<p role="alert">{tr("Dagverloop niet beschikbaar. Controleer je verbinding en de versie van EMS.","Day unavailable. Check your connection and EMS version.")}</p>:
      day?<Story key={day.date} day={day} live={live} today={()=>setPage("today")}/>:<p role="status">{tr("Laden…","Loading…")}</p>}
    {!close && !yesterday && chat && <RecentWeek initialDay={initialDay} pattern={day?.pattern} chat={chat}/>}
    {!close && !error && day && <DayInsights day={day} solar={yesterday ? null : solar}/>}
    </>}
  </>;
  if (!close) return <div className="battery-day personal-day" data-testid="personal-day">{content}</div>;
  return createPortal(<dialog className="battery-day" ref={dialog} onCancel={close}
    aria-labelledby="bd-title" data-testid="battery-day">{content}</dialog>,document.body);
}
