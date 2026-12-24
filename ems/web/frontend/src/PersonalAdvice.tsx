import {useEffect, useState, type ReactNode} from "react";
import {eur} from "./format";
import {locale, tr} from "./i18n";
import "./personalAdvice.css";

type WashWindow = {start:string; end:string; cost:number; baseline:number; saving:number};
type Day = {day:string; weekend:boolean; away:boolean; windows:Record<string,WashWindow>};
type Usage = {actual:number; typical:number; samples:number; unusual:boolean; start:string; end:string};
export type PersonalDayData = Day & {generated_at:string; zone:string; tomorrow:Day; usage:Usage|null};
type Preference = "standard"|"comfort"|"free"|"late"|"skip";
type Routine = {weekday?:Preference; weekend?:Preference; once?:{day:string; value:Preference}};
const key = "ems.routine.v1";
function readRoutine():Routine {
  try {return JSON.parse(localStorage.getItem(key) || "{}") ?? {}} catch {return {}}
}
export function preference(routine:Routine, day:Day):Preference {
  const value=day.day===routine.once?.day?routine.once.value:routine[day.weekend?"weekend":"weekday"];
  return value && ["free","late","comfort","skip"].includes(value) ? value : "standard";
}

export function currentDay(data:PersonalDayData|undefined, time:number) {
  if(!data?.tomorrow || !data.zone)return null;
  const age=time-Date.parse(data.generated_at);
  if(!(age>=-60000 && age<17*60000))return null;
  try {
    const site = new Intl.DateTimeFormat("sv-SE",{timeZone:data.zone,year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",hourCycle:"h23"});
    const at = site.format(time);
    if(!at.startsWith(data.day))return null;
    return !data.away && Number(site.formatToParts(time).find(p=>p.type==="hour")?.value)>=18 ? data.tomorrow : data;
  } catch {return null}
}

export function usePersonalAdvice(data:PersonalDayData|undefined){
  const [routine,setRoutine]=useState(readRoutine);
  const [error,setError]=useState(false);
  const [now,tick]=useState(Date.now);
  useEffect(()=>{
    const timer=setInterval(()=>tick(Date.now()),30000);
    const refresh=()=>{tick(Date.now());setRoutine(readRoutine())};
    window.addEventListener("storage",refresh);
    return ()=>{clearInterval(timer);window.removeEventListener("storage",refresh)};
  },[]);
  const time=Math.max(now,Date.now());
  const day=currentDay(data,time);
  const pref=day?preference(routine,day):"standard";
  const repeat=day?.weekend?"weekend":"weekday";
  const recurring=routine[repeat]??"standard";
  function save(next:Preference,permanent:boolean){
    if(!day)return;
    const updated:Routine=permanent?{...routine,[repeat]:next,once:undefined}:{...routine,once:{day:day.day,value:next}};
    try{localStorage.setItem(key,JSON.stringify(updated));setError(false)}catch{setError(true)}
    setRoutine(updated);
  }
  return {data,day,pref,recurring,save,error,time,custom:!!day&&(pref!=="standard"||day.away||!!data?.away)};
}
type Advice=ReturnType<typeof usePersonalAdvice>;
function clock(iso:string,zone:string) {
  return new Date(iso).toLocaleTimeString(locale(),{timeZone:zone,hour:"2-digit",minute:"2-digit"});
}
export function UsageNote({state}:{state:Advice}) {
  const u=state.data?.usage;
  if(!state.day||!state.data||!u?.unusual||!Number.isFinite(u.actual)||!Number.isFinite(u.typical))return null;
  const kWh=(v:number)=>v.toLocaleString(locale(),{maximumFractionDigits:2})+" kWh";
  return <details className="day-money">
    <summary>{u.actual>u.typical?tr("Meer verbruikt dan gewoonlijk","Higher use than usual"):tr("Minder verbruikt dan gewoonlijk","Lower use than usual")}</summary>
    <p>{clock(u.start,state.data.zone)} – {clock(u.end,state.data.zone)} · {kWh(u.actual)} {tr("in huis, zonder auto. Gewoonlijk","at home, excluding the car. Usually")} {kWh(u.typical)}.</p>
    <p>{tr("Mediaan van hetzelfde uur op","Median for the same hour on")} {u.samples} {tr("vergelijkbare dagen. We weten niet welk apparaat het verschil maakte.","similar days. We cannot identify the appliance behind this difference.")}</p>
  </details>
}
export function PersonalAdvice({state,children}:{state:Advice;children:ReactNode}){
  const {data,day,pref,save,recurring,error,time}=state;
  if(!day||!data)return <>{children}</>;
  const when=day.day===data.day?tr("Vandaag","Today"):tr("Morgen","Tomorrow");
  const w=day.windows?.[pref];
  const choices:Record<Preference,string>={
    standard:tr("Standaard · inclusief zon","Default · includes solar"),
    free:tr("Goedkoopste netstroom · 07–22 uur","Lowest grid price · 07–22"),
    comfort:tr("Overdag · 09–17 uur","Daytime · 09–17"),
    late:tr("Na het werk · 18–22 uur","After work · 18–22"),
    skip:tr("Geen wastip","No laundry tip")
  };
  const valid=w&&Date.parse(w.start)>=time&&Date.parse(w.end)>Date.parse(w.start)&&[w.cost,w.baseline,w.saving].every(Number.isFinite);
  const period=day.weekend?tr("weekenddagen","weekends"):tr("werkdagen","weekdays");
  return <div className="personal-advice">
    {!state.custom&&children}
    {day.away?<p>{when} · {tr("Vakantiestand. Het wasadvies is gepauzeerd.","Away mode. Laundry advice is paused.")}</p>:
      <>
      {state.custom&&<div role="status">
        <small>{when} · {choices[pref]}</small>
        {pref!=="skip"&&(valid?<details>
          <summary>{tr("Was van","Laundry from")} {clock(w.start,data.zone)} – {clock(w.end,data.zone)} · ≈ {eur(w.cost)}</summary>
          <p>{tr("Gemiddeld over alle resterende startmomenten","Average over remaining starts")} {eur(w.baseline)}. {Math.abs(w.saving)>=0.005?
            eur(Math.abs(w.saving))+" "+(w.saving>0?tr("goedkoper","less"):tr("duurder","more")):tr("Nauwelijks verschil","Little difference")}.</p>
          <p>{tr("Raming voor één was van 1 kWh in twee uur op netstroom, zonder eigen zon of accu. Je start zelf.","Estimate for one 1 kWh wash over two hours on grid power, excluding solar and storage. You start it yourself.")}</p>
        </details>:<p>{tr("Geen volledig geprijsd wasmoment binnen deze uren.","No fully priced laundry slot in these hours.")}</p>)}
      </div>}
      <details className="routine">
        <summary>{tr("Pas wasadvies aan","Adjust laundry advice")} · {when}</summary>
        <label>{tr("Wanneer past het?","What suits you?")}
          <select value={pref} onChange={e=>save(e.target.value as Preference,false)}>
            {Object.entries(choices).map(([v,label])=><option key={v} value={v}>{label}</option>)}
          </select>
        </label>
        <p>{tr("Alleen dit advies op dit apparaat verandert. Meldingen en apparaten blijven gelijk.","Only this advice on this device changes. Notifications and devices stay the same.")}</p>
        {pref!==recurring&&<><button type="button" onClick={()=>save(pref,true)}>{tr("Onthoud voor","Remember for")} {period}</button>
          <button type="button" onClick={()=>save(recurring,false)}>{tr("Herstel routine","Restore routine")}</button></>}
        {pref===recurring&&<small>{tr("Jouw routine voor","Your routine for")} {period}</small>}
        {error&&<p role="status">{tr("Bewaren mislukt. Je keuze geldt tot je vernieuwt.","Could not save. This choice lasts until you refresh.")}</p>}
      </details>
      {state.custom&&!data.away&&pref!=="skip"&&children&&<details><summary>{tr("Algemeen advies met eigen zon","General advice with solar")}</summary>{children}</details>}
      </>}
  </div>
}
