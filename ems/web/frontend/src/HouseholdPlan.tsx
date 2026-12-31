import { batteryPercent as pct } from "./format";
import { useEffect, useState, type ReactNode } from "react";
import { locale, tr } from "./i18n";
import { Icon, type IconName } from "./icons";
import { channels, HouseDrawing } from "./HouseDrawing";
import { label, power } from "./EnergyHome";
import type { Channel, Flows } from "./energyFlow";
import "./householdPlan.css";

type Moment = {
  levels?:Record<string,{home:number|null;car:number|null}>;
  at: string; until?: string; date: string; time: string; end: string; day: string;
  title: string; why: string; action: string;
  house_w: number; solar_w: number; battery_w: number|null; car_w: number;
  car_pct: number|null; home_pct: number|null; car_end: number|null; home_end: number|null;
  price: number|null;
  charge?: {solar_kwh:number; grid_kwh:number; grid_eur:number; export_eur:number}|null;
};
type Daily = {solar:number; grid:number; cost:number};
type Outlook = {days:Record<string,Daily>; title:string; note:string; source:string; assumptions:string};
const kwh=(n:number)=>n.toLocaleString(locale(),{maximumFractionDigits:2})+" kWh";
export function DayCharge({day}: {day?:Daily}) {
  if (!day || day.solar+day.grid<=0) return null;
  return <div className="hp-energy">
    <div className="bd-between"><b>{tr("Auto deze dag","Car this day")}</b>
      <span>{money(day.cost)} · {tr("incl. terugleverwaarde","incl. export value")}</span></div>
    <div className="hp-share" aria-hidden="true"><i style={{width:(100*day.solar/(day.solar+day.grid))+"%"}}/></div>
    <div className="bd-between"><span>{tr("Zon","Solar")} · {kwh(day.solar)}</span>
      <span>{tr("Net","Grid")} · {kwh(day.grid)}</span></div>
  </div>;
}

type Option = {
  outlook?:Outlook|null;
  mode: string; title: string; detail: string; message: string|null;
  cost: number|null; low_cost: number|null; low_risk: boolean;
  solar_kwh: number|null; grid_kwh: number|null; events: Moment[];
};
export type Trial = {
  zone?: string;
  replay?: {title:string; lines:string[]};
  tibber?: boolean; as_of: string; provisional: boolean; caution?: string|null; plans: Option[];
  target: number|null; due: string|null; home_target: number|null; battery_due: string|null;
};
export function projectedFlow(m: Moment): Flows {
  return {solar: -m.solar_w, home: m.house_w, battery: m.battery_w,
    car: m.car_pct == null ? null : m.car_w,
    grid: m.battery_w == null ? null : m.solar_w - m.house_w - m.battery_w - m.car_w};
}

const money = (v:number|null)=>v==null?tr("Onbekend","Unknown"):v.toLocaleString(locale(),{style:"currency",currency:"EUR"});
const icons:Record<string,IconName>={home_supply:"home",home_solar:"solar",home_charge:"battery-level",
  export:"grid",car_solar:"car",car_grid:"car",car_mixed:"car",hold:"battery-level",unknown:"activity"};

export function ChargeBreakdown({charge:c}: Pick<Moment,"charge">){
  if (!c) return null;
  const energy=(kwh:number)=>kwh.toLocaleString(locale(),{maximumFractionDigits:3})+" kWh";
  return <div className="hp-breakdown">
    <strong>{tr("Auto in dit tijdvak","Car in this interval")}</strong>
    <div>{tr("Uit het net","From grid")} · {energy(c.grid_kwh)} · {money(c.grid_eur)}</div>
    <div>{tr("Eigen zon","Solar")} · {energy(c.solar_kwh)}</div>
    <div>{tr("Waarde gemiste teruglevering","Forgone export value")} · {money(c.export_eur)}</div>
  </div>;
}

function Level({name,value,target}:{name:string;value:number|null;target:number|null}){
  return <div><span>{name}<strong>{pct(value)}</strong></span>
    <div className="hp-track" aria-hidden="true">
      <b style={{width:(value??0)+"%"}}/>{target!=null&&<i style={{left:target+"%"}}/>}
    </div></div>;
}

function periods(events: Moment[]) {
  const groups: Moment[][] = [];
  for (const event of events) {
    const group = groups.at(-1), previous = group?.at(-1);
    if (group && previous && previous.until === event.at && previous.action === event.action &&
        previous.title === event.title && previous.why === event.why) group.push(event);
    else groups.push([event]);
  }
  return groups;
}

export function HouseholdPlan({trial,unavailable,initialTime}:{initialTime?:number;trial:Trial; unavailable:ReactNode}){
  const [mode,choose]=useState("economic");
  const [instant,pick]=useState(()=>initialTime!=null && Number.isFinite(initialTime)?new Date(initialTime).toISOString():"");
  const [detail,show]=useState<"cost"|"why"|Channel|null>(null);
  const [expired,expire]=useState("");
  useEffect(()=>{
    const remaining=Date.parse(trial.as_of)+600_000-Date.now();
    if(!Number.isFinite(remaining)||remaining<=0||remaining>660_000){
      expire(trial.as_of);
      return;
    }
    const timer=window.setTimeout(()=>expire(trial.as_of),remaining);
    return ()=>window.clearTimeout(timer);
  },[trial.as_of]);
  const age=Date.now()-Date.parse(trial.as_of);
  if(!Number.isFinite(age) || age < -60_000 || age >= 600_000 || expired===trial.as_of) return unavailable;
  const plan=trial.plans.find(p=>p.mode===mode)??trial.plans[0];
  const events=plan.events;
  const match=events.find(e=>Date.parse(e.at)===Date.parse(instant)) ??
    events.find(e=>e.until && Date.parse(e.at)<=Date.parse(instant) && Date.parse(instant)<Date.parse(e.until));
  const selected=match ?? events[0];
  const inside = !!match && Date.parse(match.at) !== Date.parse(instant);
  const point = inside ? Object.entries(selected.levels ?? {}).find(([at])=>Date.parse(at)===Date.parse(instant))?.[1] : undefined;
  const clock = inside && trial.zone ? new Date(instant).toLocaleTimeString(locale(), {
    timeZone: trial.zone, hour:"2-digit", minute:"2-digit", hourCycle:"h23"
  }) : selected.time;
  const days=events.filter((e,i)=>!i||e.date!==events[i-1].date);
  const flows=projectedFlow(selected);
  const page=events.filter(e=>e.date===selected.date);
  const first=selected===events[0];
  const next=events[events.indexOf(selected)+1];
  function select(e:Moment){pick(e.at);show(null)}
  const title=trial.target!=null?tr("Auto","Car")+" · "+pct(trial.target)+" · "+trial.due:
    trial.home_target!=null?tr("Thuis","Home")+" · "+pct(trial.home_target)+" · "+(trial.battery_due??""):tr("Thuisbatterij","Home battery");
  return <section className="hp" data-testid="household-plan">
    <div className="bd-between">
      <small>{trial.tibber ? tr("Tibber regelt het laden · EMS rekent mee","Tibber controls charging · EMS simulates") : tr("Proefplan · Dit verandert de aansturing niet","Preview · This does not change live control")}</small>
      {trial.plans.length>1&&<button aria-expanded={detail==="cost"} onClick={()=>show(detail==="cost"?null:"cost")}>{tr("Vergelijk","Compare")}</button>}
    </div>
    {instant && !match && <p role="status">{tr("Dit tijdstip valt buiten het plan. Je ziet het eerste moment.", "This time is outside the plan. Showing its first moment.")}</p>}
    <div className="hp-days" role="group" aria-label={tr("Dag kiezen","Select day")}>
      {days.map(e=><button key={e.date} aria-pressed={e.date===selected.date} onClick={()=>select(e)}>
        {plan.outlook?.days[e.date] ? <span>{e.day}<small>{kwh(plan.outlook.days[e.date].solar+plan.outlook.days[e.date].grid)}</small></span> : e.day}{!plan.outlook && events.some(x=>x.date===e.date&&x.solar_w>0)&&<Icon name="solar"/>}
      </button>)}
    </div>
    {plan.message&&<p className="hp-note" role="status"><Icon name="alert"/> {plan.message}</p>}
    {trial.provisional&&<p>{trial.caution??tr("Voorlopig advies.","Provisional advice.")}</p>}
    {detail==="cost"&&<div className="hp-compare">
      <b>{tr("Laadkosten auto inclusief gemiste teruglevering","Car charging cost including forgone exports")}</b>
      {trial.plans.map(p=><button key={p.mode} aria-pressed={plan===p} onClick={()=>{choose(p.mode);show(null)}}>
        <span>{p.title}<small>{p.detail}</small></span><strong>{money(p.cost)}</strong>
      </button>)}
      <small>{tr("Een keuze verandert alleen deze proef.","Your selection only changes this preview.")}</small>
    </div>}
    <div className="hp-pair">
      <div className="hp-house power-map" data-motion="true">
        <div className="bd-between">
          <b>{plan.title} · {clock}</b>
          <button style={{visibility:first?"hidden":"visible"}} onClick={()=>select(events[0])}>{tr("Terug naar nu","Back to now")}</button>
        </div>
        {inside && <small>{tr("Gemiddeld vermogen", "Average power")} · {selected.time} – {selected.end}
          {!point && tr(" · Accustanden bij begin blok"," · Battery levels at start of interval")}</small>}
        <div aria-live="polite" className="hp-choice"><h3>{selected.title}</h3><p>{selected.why}</p></div>
        <div className="flow-scene">
          <HouseDrawing flows={flows} time={Date.parse(inside ? instant : selected.at)} includeCar={trial.target!=null}/>
          {channels.filter(c=>c.key!=="car"||trial.target!=null).map(({key,icon,color})=>
            <button key={key} className={"flow-pin flow-"+key} aria-pressed={detail===key}
              onClick={()=>show(detail===key?null:key)}>
              <span><i style={{color}}><Icon name={icon}/></i>{label(key,flows[key])}</span>
              <b>{power(flows[key])}</b>
            </button>)}
        </div>
        <div className="hp-levels">
          <Level name={tr("Thuis","Home")} value={point ? point.home : selected.home_pct} target={trial.home_target}/>
          {trial.target!=null&&<Level name={tr("Auto","Car")} value={point ? point.car : selected.car_pct} target={trial.target}/>}
        </div>
        {detail&&detail!=="cost"&&detail!=="why"&&<p>{label(detail,flows[detail])} · {power(flows[detail])} · {tr("verwacht tot","expected until")} {selected.end}</p>}
      </div>
      <div className="hp-story">
        <div className="bd-between"><h3>{tr("Je planning","Your timeline")}</h3>
          <button aria-expanded={detail==="why"} onClick={()=>show(detail==="why"?null:"why")}>{tr("Waarom?","Why?")}</button></div>
        {trial.replay && <details className="hp-info" data-testid="parallel-replay">
          <summary>{trial.replay.title}</summary>
          {trial.replay.lines.map(line=><p key={line}>{line}</p>)}
        </details>}
        <DayCharge day={plan.outlook?.days[selected.date]}/>
        {plan.outlook&&<small>{plan.outlook.title}</small>}
        {detail==="why"&&<div className="hp-info">
          <p>{trial.target!=null?tr("De auto wacht als de thuisbatterij ontlaadt of het huisplan nog onbekend is. Daardoor kunnen de tijden afwijken van het advies bij Auto.",
            "Charging waits while the home battery discharges or the home forecast is missing. Times can differ from Car advice."):plan.detail}</p>
          {trial.home_target!=null&&<p>{tr("Thuis","Home")} · {pct(trial.home_target)} · {trial.battery_due}</p>}
          {plan.outlook&&<><b>{plan.outlook.note}</b><p>{plan.outlook.source}</p><p>{plan.outlook.assumptions}</p></>}
          <ChargeBreakdown charge={selected.charge}/>
          {!selected.charge&&selected.price!=null&&<p>{money(selected.price)}/kWh</p>}
          {plan.solar_kwh!=null&&<p>{tr("Zon voor de hele rit","Solar for the whole trip")} · {plan.solar_kwh.toLocaleString(locale())} kWh</p>}
          {plan.low_cost!=null&&<p>{tr("Opnieuw gepland met minder zon","Replanned with less sun")} · {money(plan.low_cost)}</p>}
          {!plan.outlook&&plan.low_risk&&<p>{tr("Bij minder zon komt het vertrekdoel in gevaar.","Less solar puts departure at risk.")}</p>}
        </div>}
        {periods(page).map(group=><div key={group[0].at}>
          {group.length>1&&<h4>{group[0].title}</h4>}
          {group.map(e=>{
          const car=e.car_w>0;
          const start=car?e.car_pct:e.home_pct, end=car?e.car_end:e.home_end;
          return <button key={e.at} className="hp-step" data-grouped={group.length>1} aria-pressed={e===selected} onClick={()=>select(e)}>
            <time>{e.time}</time><Icon name={icons[e.action]??"activity"}/>
            <span><span className={group.length>1?"sr-only":undefined}>{e.title}</span><small>{start!=null&&end!=null&&pct(start)!==pct(end)?
              pct(start)+" → "+pct(end):tr("Tot ","Until ")+e.end}</small></span>
          </button>
          })}
        </div>)}
        <div className="hp-goal"><Icon name="flag"/><span><b>{title}</b><small>{plan.detail}</small></span></div>
      </div>
    </div>
    <div className="bd-between">
      <button onClick={()=>select(next??events[0])}>{next?tr("Volgend moment","Next event"):tr("Terug naar nu","Back to now")} ›</button></div>
  </section>;
}
