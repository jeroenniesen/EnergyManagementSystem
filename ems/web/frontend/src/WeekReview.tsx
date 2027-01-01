import { SharedHouse } from "./PersonalArt";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { apiFetch } from "./auth";
import { tr, locale } from "./i18n";
import { batteryPercent, eur, eurDigits } from "./format";
import { confirmedTrips, homeDate, homeWeek, homeZone, type WeekDay } from "./homeWeek";
import { departureLabel, reason, type Session } from "./CarTrial";
import type { CarPlanResp } from "./CarCard";
import house from "./assets/home/day.webp";
import "./weekReview.css";

type Check = {
  slots:number; matched:number; share:number|null; tip:string;
  solar:number|null; expected_solar:number|null; home:number|null; expected_home:number|null;
  battery_samples:number; battery_error:number|null;
  home_error:number|null; solar_error:number|null;
  prior_solar_error?:number; prior_home_error?:number;
};
type Data = {days:WeekDay[]; car:CarPlanResp|null; check?:Check};
const date = (key:string,short=false) => new Date(key+"T12:00:00Z").toLocaleDateString(locale(),{
  timeZone:"UTC",weekday:"short",day:"numeric",month:short?undefined:"short"
});
const time = (stamp:string,zone:string) => new Date(stamp).toLocaleString(locale(),{
  timeZone:zone,day:"numeric",month:"short",hour:"2-digit",minute:"2-digit",hourCycle:"h23",timeZoneName:"short"
});
const kwh=(n?:number|null)=>n==null?"—":n.toLocaleString(locale(),{maximumFractionDigits:3})+" kWh";
const amount=(n:number|null)=>n==null?"—":eur(n);
const delta=(n:number|null)=>n==null?tr("Onbekend","Unknown"):n===0?tr("Geen verschil","No difference"):
  eur(Math.abs(n))+" "+(n<0?tr("extra kosten","extra cost"):tr("voordeel","saved"));
function Line({label,value}:{label:string;value:string}){
  return <div className="wr-line"><span>{label}</span><b>{value}</b></div>;
}

export function Bill({days}:{days:WeekDay[]}){
  const w=homeWeek(days);
  if(w.saved==null)return <p>{tr("Geen bedrag bekend. We missen metingen of prijzen. Deze dagen tellen niet mee.","No amount available. Readings or prices are missing. These days are excluded.")}</p>;
  const rounding=w.baseline!=null && w.wear!=null && w.grid!=null ?
    Math.round(100*(w.saved-w.baseline+w.grid+w.wear))/100:0;
  const split=w.buy!=null && w.credit!=null && w.grid!=null ?
    Math.round(100*(w.grid-w.buy+w.credit+w.refund))/100:0;
  return <>
    <p>{tr("Vergeleken met hetzelfde huis zonder thuisaccu, bij hetzelfde verbruik en dezelfde zon.","Compared with the same home without a battery, using the same consumption and sunlight.")}</p>
    <Line label={tr("Zonder thuisaccu · schatting","Without battery · estimate")} value={amount(w.baseline)}/>
    <Line label={tr("Netkosten met accu","Grid cost with battery")} value={amount(w.grid)}/>
    <Line label={tr("Slijtage · schatting","Wear · estimate")} value={amount(w.wear)}/>
    {rounding!==0 && <Line label={tr("Afrondingsverschil","Rounding difference")} value={eur(rounding)}/>}
    <strong className={w.saved<0?"wr-loss":"wr-gain"}>{tr("Schatting","Estimate")} · {delta(w.saved)}</strong>
    {w.provisional && <p>{tr("Voorlopige bedragen","Provisional amounts")}</p>}
    {w.partial && <p>{tr("Alleen perioden met metingen én prijzen tellen mee.","Only intervals with readings and prices count.")}</p>}
    <details><summary>{tr("Hoe is dit berekend?","How is this calculated?")}</summary>
      {w.buy!=null && w.credit!=null ? <>
        <Line label={tr("Stroom gekocht","Electricity imported")} value={eur(w.buy)}/>
        <Line label={tr("Waarde teruglevering","Export credit")} value={eur(w.credit)}/>
        {w.refund!==0 && <Line label={tr("Teruggave energiebelasting · schatting","Energy tax refund · estimate")} value={eur(w.refund)}/>}
        {split!==0 && <Line label={tr("Afrondingsverschil","Rounding difference")} value={eur(split)}/>}
        <p>{w.refund!==0
          ? tr("Inkoop min teruglevering en teruggave geeft de netkosten. De teruggave geldt alleen voor netstroom die je accu heeft teruggeleverd. Bedragen zijn per dag afgerond.","Grid cost is imports minus export credit and refund. The refund only covers grid power your battery fed back. Amounts are rounded daily.")
          : tr("Inkoop min teruglevering geeft de netkosten. Bedragen zijn per dag afgerond.","Grid cost is imports minus export credit. Amounts are rounded daily.")}</p>
      </>:<p>{tr("De uitsplitsing van inkoop en teruglevering ontbreekt voor deze periode.","No import and export split for this period.")}</p>}
      <p>{tr("We trekken de netkosten en de geschatte slijtage per geleverde kWh af van de kosten zonder accu. Laadverlies zit al in de netmeting. Vaste kosten vallen weg.","We subtract grid cost and estimated wear per discharged kWh from the no-battery cost. The meter includes charging losses. Fixed costs cancel out.")}</p>
    </details>
  </>;
}

function Intervals({r,zone}:{r:Session;zone:string}){
  const slots=r.quarters;
  const [index,select]=useState(()=>Math.max(0,slots?.findIndex(q=>q.measured_kwh>0||q.planned_kwh>0)??0));
  const strip=useRef<HTMLDivElement>(null);
  useLayoutEffect(()=>{
    const root=strip.current, item=root?.children[index] as HTMLElement|undefined;
    if(!root || !item)return;
    const align=()=>{root.scrollLeft=item.offsetLeft-(root.clientWidth-item.offsetWidth)/2};
    align();
    const panel=root.closest("details");
    panel?.addEventListener("toggle",align);
    return ()=>panel?.removeEventListener("toggle",align);
  },[index]);
  if(!slots?.length)return <>
    <p>{tr("Geen kwartierdetails opgeslagen.","No quarter-hour breakdown saved.")}</p>
    {[r.measured_windows,r.planned_windows].map((lane,i)=>lane?.length?<div key={i}>
      <b>{i?tr("Gepland","Planned"):tr("Gemeten","Measured")}</b>
      {lane.map(x=><p key={x.start}>{time(x.start,zone)} – {time(x.end,zone)}</p>)}</div>:null)}
  </>;
  const q=slots[index];
  const peak=Math.max(0.001,...slots.map(x=>Math.max(x.measured_kwh,x.planned_kwh)));
  return <>
    <p>{tr("Boven gemeten · onder EMS-plan","Top measured · bottom EMS plan")}</p>
    <div className="wr-intervals" ref={strip}>{slots.map((v,i)=>
      <button key={v.start} type="button" aria-pressed={i===index} onClick={()=>select(i)}
        aria-label={time(v.start,zone)+" · "+kwh(v.measured_kwh)+" / "+kwh(v.planned_kwh)}>
        {time(v.start,zone)}
        <i style={{width:100*v.measured_kwh/peak+"%"}}/><i style={{width:100*v.planned_kwh/peak+"%"}}/>
      </button>)}</div>
    <select value={index} aria-label={tr("Tijdvak","Interval")} onChange={e=>select(Number(e.target.value))}>
      {slots.map((v,i)=><option key={v.start} value={i}>{time(v.start,zone)} · {kwh(v.measured_kwh)} / {kwh(v.planned_kwh)}</option>)}
    </select>
    <small>{time(q.start,zone)} – {time(q.end,zone)}</small>
    <Line label={tr("Auto gemeten","Car measured")} value={kwh(q.measured_kwh)}/>
    <Line label={tr("Auto gepland","Car planned")} value={kwh(q.planned_kwh)}/>
    <Line label={tr("In kosten · meting / plan","Priced · actual / plan")} value={kwh(q.measured_priced_kwh)+" / "+kwh(q.planned_priced_kwh)}/>
    <Line label={tr("Netafname zonder auto","Net import excluding car")} value={kwh(q.home_net_kwh)}/>
    <Line label={tr("Inkoop per kWh","Import per kWh")} value={eurDigits(q.buy,4)}/>
    <Line label={tr("Teruglevering per kWh","Export per kWh")} value={eurDigits(q.sell,4)}/>
    <Line label={tr("Huis en auto · meting","Home and car · actual")} value={eurDigits(q.measured_eur,4)}/>
    <Line label={tr("Huis en auto · simulatie","Home and car · simulation")} value={eurDigits(q.planned_eur,4)}/>
  </>;
}

export function Comparison({r,zone}:{r:Session;zone:string}){
  const a=r.measured_eur,b=r.planned_eur;
  const diff=!r.reason && a!=null && b!=null ? Math.round((a-b)*100) : null;
  const bill=r.receipt;
  const first=r.reached && Date.parse(r.reached)<=Date.now()?r.reached:null;
  const label=r.departure_status ? departureLabel(r.departure_status) : first && Date.parse(first)<=Date.parse(r.departure)?
    tr("Op tijd bevestigd","Confirmed on time"):tr("Stand bij vertrek onbekend","Level at departure unknown");
  return <>
    <h3>{label}</h3>
    {r.level_at && r.level_pct!=null && <p>{tr("Laatste meting","Last reading")} · {batteryPercent(r.level_pct)} · {time(r.level_at,zone)}</p>}
    <p>{tr("Doel","Target")} · {batteryPercent(r.target)} · {time(r.departure,zone)}</p>
    {first && <p>{Date.parse(first)>Date.parse(r.departure)
      ? tr("Pas na vertrek bevestigd","First confirmed after departure")
      : tr("Eerst bevestigd","First confirmed")} · {time(first,zone)}</p>}
    {r.start && <p>{tr("Plan vastgelegd","Plan saved")} · {time(r.start,zone)}</p>}
    {diff==null?<p>{tr("Geen kostenvergelijking.","No cost comparison.")} {reason(r.reason||"gap")}</p>:<>
      <h3>{tr("Netkosten huis en auto","Home and car grid costs")}</h3>
      <Line label={tr("Gemeten laadpatroon","Measured schedule")} value={amount(a)}/>
      <Line label={tr("EMS-plan · simulatie","EMS plan · simulation")} value={amount(b)}/>
      <p className="wr-result">{diff===0?tr("Gelijke kosten","Same cost"):diff>0?
        tr("EMS zou ","EMS would cost ")+eur(diff/100)+tr(" goedkoper zijn."," less."):
        tr("Gemeten was ","Actual cost was ")+eur(-diff/100)+tr(" lager."," lower.")}</p>
      <p>{tr("Voor de kosten rekenen we beide laadpatronen om naar de kleinste van de twee hoeveelheden. Het huisverbruik blijft gelijk. Het verschil telt niet mee als besparing.","We price both schedules at the smaller charge volume, keeping home demand fixed. The difference is excluded from savings.")}</p>
      <Line label={tr("Zon · gemeten / simulatie","Solar · measured / simulated")} value={kwh(r.measured_solar)+" / "+kwh(r.planned_solar)}/>
      {r.charge_estimate!=null && r.charge_actual!=null && <details>
        <summary>{tr("Laadkosten van de auto","Car charging costs")}</summary>
        <Line label={tr("Verwacht in het proefplan","Trial forecast")} value={eur(r.charge_estimate)}/>
        <Line label={tr("Op basis van metingen","Based on readings")} value={eur(r.charge_actual)}/>
        <small>{tr("Bij de eigen laadvolumes, inclusief gemiste teruglevering. Al verwerkt in de netkosten.","At each plan’s own volume, including lost exports. Already included in grid costs.")}</small>
      </details>}
      <details><summary>{tr("Vergelijk de laaduren","Compare charging times")}</summary><Intervals r={r} zone={zone}/></details>
    </>}
    <details><summary>{tr("Meetgegevens en Joulo","Readings and Joulo")}</summary>
      <Line label={tr("Laadpaal","Charger")} value={kwh(r.charger_kwh)}/>
      <Line label={tr("Autometer","EV meter")} value={kwh(r.measured_kwh)}/>
      <Line label={tr("Gepland","Planned")} value={kwh(r.planned_kwh)}/>
      <p>{tr("De netmeter telt de auto al mee. De laadpaal dient als controle.","The grid meter includes the car. The charger is a cross-check.")}</p>
      {bill?.fee!=null?<Line label={tr("Joulo · schatting","Joulo · estimate")} value={eur(bill.fee/100)}/>:
        <p>{tr("Geen bevestigde vergoeding beschikbaar.","No confirmed reward available.")}</p>}
      <small>{tr("Een vergoeding staat los van de besparing van je thuisaccu.","Rewards are separate from battery savings.")}</small>
    </details>
  </>;
}

function WeeklyCheck({c}:{c:Check}) {
  const tips: Record<string,string> = {
    solar:tr("Zet de vaatwasser aan als je zonnestroom teruglevert.","Run the dishwasher when you’re exporting solar power."),
    usage:tr("Je huis gebruikte meer dan verwacht. Bekijk de piekuren in Mijn dag.","Your home used more than expected. Review peak hours in My day."),
    clouds:tr("Je wekte minder op dan verwacht. Bekijk ook de planning bij minder zon.","You generated less than expected. Check the plan for less sunshine too."),
    coverage:tr("Er ontbreken metingen of verwachtingen. Bekijk de installatiestatus als dit zo blijft.","Some readings or forecasts are missing. Check installation status if this continues."),
    early:tr("De vergelijking groeit met elk gemeten kwartier.","Each measured quarter adds to the comparison."),
    routine:tr("Bekijk voor het volgende wasmoment de tip op Vandaag.","See Today for your next laundry window.")
  };
  const n=(v:number)=>v.toLocaleString(locale(),{maximumFractionDigits:1});
  return <section className="week-check">
    {c.share!=null && <b>{c.share}% {tr("van je zonnestroom zelf gebruikt","of your solar used at home")}</b>}
    <p>{tips[c.tip]}</p>
    <details>
      <summary>{tr("Verwacht en gemeten","Forecast and actuals")}</summary>
      <small>{c.matched}/{c.slots} {tr("kwartieren met een verwachting én een meting","completed quarters with both readings and forecasts")}</small>
      {c.matched>0 && c.expected_solar!=null && c.solar!=null && c.expected_home!=null && c.home!=null && <>
        <table><thead><tr><th>kWh</th><th>{tr("Verwacht","Forecast")}</th><th>{tr("Gemeten","Measured")}</th></tr></thead>
          <tbody><tr><th>{tr("Zon","Solar")}</th><td>{n(c.expected_solar)}</td><td>{n(c.solar)}</td></tr>
          <tr><th>{tr("Huis","Home")}</th><td>{n(c.expected_home)}</td><td>{n(c.home)}</td></tr></tbody></table>
        <small>{tr("Huis zonder auto. Gemiddelde absolute afwijking per kwartier","Home excludes the car. Mean absolute error per quarter")}</small>
        {c.solar_error!=null && c.home_error!=null && <p>{tr("Zon","Solar")} {n(c.solar_error)} W · {tr("Huis","Home")} {n(c.home_error)} W</p>}
        {c.prior_solar_error!=null && c.prior_home_error!=null && <small>{tr("Een week eerder","One week earlier")} · {n(c.prior_solar_error)} W / {n(c.prior_home_error)} W</small>}
        {c.battery_error!=null && <p>{tr("Thuisaccu","Home battery")} · {n(c.battery_error)} {tr("procentpunt","percentage points")} ({c.battery_samples}×)</p>}
      </>}
    </details>
  </section>;
}

export function WeekContent({data,departure}:{data:Data;departure?:string}){
  const {days,car}=data,w=homeWeek(days),zone=homeZone(car?.time_zone);
  const trips=confirmedTrips(car?.enabled?car.parallel:undefined,w.dates,zone);
  const sessions=trips.map(t=>t.session);
  const comparable=sessions.filter(t=>!t.reason && t.measured_eur!=null && t.planned_eur!=null).length;
  const [selected,choose]=useState(departure);
  const [day,setDay]=useState<string>();
  const r=sessions.find(x=>x.departure===selected);
  const key=r?homeDate(new Date(r.departure),zone):day;
  const values=days.map(d=>homeWeek([d]).saved);
  const max=Math.max(0.01,...values.map(v=>Math.abs(v??0)));
  const list=key?days.filter(d=>d.day===key):days;
  if(!days.length)return <p>{tr("Nog geen weekgegevens.","No weekly data yet.")}</p>;
  return <div className="wr-body">
    <div className="wr-hero">
      <div className="wr-scene"><div><b>{tr("Je thuisaccu","Home battery")}</b><h2>{delta(w.saved)}</h2>
        <p>{tr("Schatting","Estimate")} · {w.count}/7 {tr("dagen","days")}</p></div><SharedHouse fallback={house}/></div>
      <b>{tr("Voordeel per dag in euro","Daily benefit in euros")}</b>
      <div className="wr-days">{days.map((d,i)=>{
        const v=values[i];
        return <button type="button" key={d.day} aria-pressed={key===d.day} aria-label={date(d.day)+" · "+delta(v)}
          onClick={()=>{choose(undefined);setDay(d.day)}}>
          <span>{v==null?"—":v.toLocaleString(locale(),{minimumFractionDigits:2,maximumFractionDigits:2})}</span>
          <i>{v!=null && <i className={v<0?"negative":""} style={{height:Math.abs(v)/max*49+"%"}}/>}</i>
          {date(d.day,true)}
        </button>;
      })}</div>
      <button type="button" aria-pressed={!key} onClick={()=>{choose(undefined);setDay(undefined)}}>{tr("Weekberekening","Week calculation")}</button>
      {sessions.length>0 && <p>{tr("Tibber regelt het laden","Tibber controls charging")} · {trips.filter(t=>t.onTime).length}/{trips.length} {tr("zichtbare vertrekken op tijd bevestigd","visible departures confirmed on time")}</p>}
      {sessions.length>0 && <small>{comparable}/{sessions.length} {tr("vergelijkbaar","comparable")} · {tr("De meting toont wanneer de auto laadde. Het schema van Tibber kennen we niet.","Measurements show when the car charged. Tibber’s schedule is unknown.")}</small>}
      {data.check && <WeeklyCheck c={data.check}/>}
      {car===null && <p>{tr("Autogegevens niet beschikbaar.","Car data unavailable.")}</p>}
    </div>
    <div className="wr-detail" aria-live="polite" key={r?.departure??key??"week"}>
      {r && zone?<><button type="button" onClick={()=>{setDay(key);choose(undefined)}}>‹ {date(key!)}</button>
        <Comparison r={r} zone={zone}/></>:<>
        {selected && car && <p>{tr("Dit vertrek is niet meer beschikbaar.","Departure no longer available.")}</p>}
        <h2>{key?date(key):date(days[0].day)+" – "+date(days[days.length-1].day)}</h2>
        <Bill days={list}/>
        {sessions.filter(t=>!key||homeDate(new Date(t.departure),zone)===key).map(t=>
          <button type="button" key={t.departure} onClick={()=>choose(t.departure)}>{tr("Laadsessie","Charging session")} · {time(t.departure,zone!)} ›</button>)}
      </>}
    </div>
  </div>;
}

export default function WeekReview({departure,zone,close}:{departure?:string;zone?:string;close:()=>void}){
  const ref=useRef<HTMLDialogElement>(null);
  const [data,set]=useState<Data|null>();
  const [attempt,retry]=useState(0);
  useLayoutEffect(()=>{
    const dialog=ref.current!;
    dialog.showModal();
    return ()=>dialog.close();
  },[]);
  useEffect(()=>{
    const req=new AbortController();
    const read=async(path:string)=>{
      const response=await apiFetch(path,{signal:req.signal});
      if(!response.ok)throw Error();
      return response.json();
    };
    set(undefined);
    const anchor=departure&&homeZone(zone)?"&date="+homeDate(new Date(departure),zone):"";
    Promise.all([read("/api/finance?period=week&rolling=true"+anchor),read("/api/car/plan?review=true").catch(()=>null)])
      .then(([fin,car])=>{if(!req.signal.aborted)set(Array.isArray(fin?.days)?{days:fin.days.slice(-7),car,check:fin.week_check}:null)})
      .catch(()=>{if(!req.signal.aborted)set(null)});
    return ()=>req.abort();
  },[attempt,departure,zone]);
  const heading=departure?tr("Week tot vertrek","Week ending at departure"):tr("Laatste 7 dagen","Last 7 days");
  return <dialog className="week-review" ref={ref} aria-label={heading} onCancel={close}>
    <header><b>{heading}</b><button type="button" onClick={close}>{tr("Sluiten","Close")}</button></header>
    {data===undefined?<p role="status">{tr("Week ophalen…","Loading week…")}</p>:data===null?
      <button type="button" onClick={()=>retry(n=>n+1)}>{tr("Week niet beschikbaar. Opnieuw proberen","Week unavailable. Retry")}</button>:
      <WeekContent data={data} departure={departure}/>}
  </dialog>;
}
