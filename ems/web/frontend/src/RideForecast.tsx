import {useEffect, useState} from "react";
import {apiFetch} from "./auth";
import {channels, HouseDrawing} from "./HouseDrawing";
import {power,label} from "./EnergyHome";
import {Icon} from "./icons";
import {tr,locale} from "./i18n";
import type {JourneyData} from "./Journey";
type Option = JourneyData["recommended"];
type Moment = Option["windows"][number];

export function useForecast(plan:JourneyData) {
  const [sun,change] = useState(100);
  const [earlier,shift] = useState(0);
  const [away,exclude] = useState<string[]>([]);
  const [response,set] = useState<{key:string;option?:Option}>();
  const deadline=Date.parse(plan.recommended.ready_by);
  const minutes=plan.earlier_supported && deadline-earlier*60000>Date.now()?earlier:0;
  useEffect(()=>{if(earlier!==minutes)shift(0)},[earlier,minutes]);
  const variant = minutes!==0 || sun!==100 || away.length>0;
  const query = new URLSearchParams({sun_pct:String(sun),away:away.join(",")});
  if(minutes)query.set("earlier",String(minutes));
  const key = variant && plan.simulation ? query.toString()+"#"+plan.version : "";
  useEffect(()=>{
    if (!key) return;
    const controller=new AbortController();
    const [params,version]=key.split("#");
    const timer=setTimeout(()=>apiFetch("/api/car/plan?"+params,{signal:controller.signal,cache:"no-store"})
      .then(async r=>{
        if(r.status===409 && params.includes("earlier=") && !controller.signal.aborted){
          shift(0);
          return;
        }
        if(!r.ok) throw Error();
        const result=await r.json();
        if(result.version!==version || !result.option) throw Error();
        if(!controller.signal.aborted) set({key,option:result.option});
      })
      .catch(()=>{if(!controller.signal.aborted) set({key});}),200);
    return ()=>{clearTimeout(timer);controller.abort()};
  },[key]);
  const loading=!!key && response?.key!==key;
  const option=key && response?.key===key ? response.option : undefined;
  const reset=()=>{change(100);shift(0);exclude([]);set(undefined)};
  return {earlier:minutes,shift,canShift:plan.earlier_supported,deadline:plan.recommended.ready_by,sun,change,away,exclude,variant,loading,option,reset};
}

export function ForecastControls({forecast:f,day,update,zone,tibber}:{forecast:ReturnType<typeof useForecast>;day?:string;zone?:string;tibber?:boolean;update:()=>void}){
  const days = day && !f.away.includes(day) ? [...f.away,day] : f.away;
  return <div className="ride-forecast">
    <h3>{tr("Wat als de zon verandert?","What if the sunshine changes?")}</h3>
    <div className="trial-options">{[0,50,100,125].map((sun,i)=>
      <button key={sun} aria-pressed={sun===f.sun} onClick={()=>{update();f.change(sun)}}>
        {[tr("Geen","None"),tr("Minder","Less"),tr("Verwacht","Expected"),tr("Meer","More")][i]}
      </button>)}</div>
    <small>{f.sun}% {tr("van de voorspelde opwek","of forecast generation")}</small>
    {f.canShift && <>
      <strong>{tr("Eerder vertrekken?","Leaving earlier?")}</strong>
      <div className="trial-options">{[0,60,120].map(n=><button key={n} aria-pressed={f.earlier===n}
        disabled={n!==0 && Date.parse(f.deadline)-n*60000<=Date.now()} onClick={()=>{update();f.shift(n)}}>
        {n?"−"+n/60+tr(" uur"," h"):tr("Volgens plan","As planned")}</button>)}</div>
      {f.earlier>0&&<strong role="status">{tr("Voorbeeld","Preview")} · {new Date(Date.parse(f.deadline)-f.earlier*60000).toLocaleString(locale(),{timeZone:zone,weekday:"short",hour:"2-digit",minute:"2-digit"})}
        {tibber&&tr(" · Pas je echte vertrek aan in Tibber."," · Change your actual departure in Tibber.")}</strong>}
      <small>{tr("Alleen een voorbeeld. Je vertrek blijft hetzelfde.","Preview only. Your departure is unchanged.")}</small>
    </>}
    {days.map(date=><button key={date} className="away-day" aria-pressed={f.away.includes(date)}
      onClick={()=>{update(); f.exclude(f.away.includes(date)?f.away.filter(a=>a!==date):[...f.away,date])}}>
      {new Date(date+"T12:00:00Z").toLocaleDateString(locale(),{weekday:"short",day:"numeric",month:"short",timeZone:"UTC"})}
      {" · "}{f.away.includes(date)?tr("Toch thuis","Restore availability"):tr("Weg van 08:00 tot 18:00","Away from 08:00 to 18:00")}</button>)}
    {f.variant && <button className="away-day" onClick={()=>{update();f.reset()}}>{tr("Herstel verwachting","Reset forecast")}</button>}
  </div>
}

export function RideHouse({moment:w}:{moment:Moment}) {
  const {pv_w:pv,house_w:home,battery_w:battery,power_w:car}=w;
  const grid=pv!=null && home!=null && battery!=null?pv-home-battery-car:null;
  const flows={solar:pv==null?null:-pv,home:home??null,grid,battery:battery??null,car};
  return <div className="flow-scene">
    <HouseDrawing flows={flows} time={Date.parse(w.start)}/>
    {channels.map(({key,color,icon})=><div key={key} className={"flow-pin flow-"+key}>
      <span><i style={{color}}><Icon name={icon}/></i>{label(key,flows[key])}</span><b>{power(flows[key])}</b>
    </div>)}
  </div>;
}

export function ChargeCurve({windows,soc,zone,active,pick}:{windows:Moment[];soc:number;zone?:string;active?:Moment;pick:(s:string)=>void}){
  if(!windows.length) return null;
  const index=active?windows.indexOf(active):-1;
  const start=Math.max(0,Math.min(index-1,windows.length-4));
  const points=[undefined,...windows.slice(start,start+3)];
  if (windows.length>3) points.push(windows.at(-1));
  const min=Math.min(soc,90), range=Math.max(10,points.at(-1)!.end_pct-min);
  const y=(w?:Moment)=>52-42*((w?.end_pct??soc)-min)/range;
  const coords=points.map((w,i)=>[(i+.5)*100/points.length,y(w)]);
  const line=coords.map(([x,v])=>x+","+v).join(" ");
  return <div className="ride-curve" role="group" aria-label={tr("Accustand per laadmoment","Battery level after each charge")}>
    <svg viewBox="0 0 100 60" preserveAspectRatio="none" aria-hidden="true">
      <defs><linearGradient id="ride-fill" x2="0" y2="1"><stop stopColor="var(--accent)" stopOpacity=".24"/><stop offset="1" stopColor="var(--accent)" stopOpacity="0"/></linearGradient></defs>
      <polygon points={coords[0][0]+",60 "+line+" "+coords.at(-1)![0]+",60"} fill="url(#ride-fill)"/>
      <polyline points={line} fill="none" stroke="var(--accent)" strokeWidth="2" vectorEffect="non-scaling-stroke"/>
    </svg>
    {points.map(w=><button key={w?.start??"now"} aria-pressed={active===w} onClick={()=>pick(w?.start??"now")}>
      <i style={{top:y(w)}}/>
      <small>{w?new Date(w.end).toLocaleString(locale(),{timeZone:zone,weekday:"short",hour:"2-digit",minute:"2-digit",hourCycle:"h23"}):tr("Nu","Now")}</small>
      {Math.floor(w?.end_pct??soc)}%
    </button>)}
  </div>;
}
