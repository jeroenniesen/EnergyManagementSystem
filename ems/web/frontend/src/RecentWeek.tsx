import { useEffect, useState } from "react";
import { apiFetch } from "./auth";
import { locale, tr } from "./i18n";

type Day = {day:string; saved_eur:number|null; has_data:boolean; provisional?:boolean;
  grid_export_kwh:number|null; battery_discharge_kwh:number|null; baseline_cost_eur:number|null;
  grid_cost_eur:number|null; battery_cost_eur:number|null};
export type Pattern = {days:number; higher:number; midday_kwh:number; evening_kwh:number};
const currency = (v:number|null)=>v==null?"—":v.toLocaleString(locale(),{style:"currency",currency:"EUR"});
const date = (d:Day)=>new Date(d.day+"T12:00:00").toLocaleDateString(locale(),{weekday:"short",day:"numeric",month:"short"});
const energy = (n:number|null)=>n==null?"—":n.toLocaleString(locale(),{maximumFractionDigits:2})+" kWh";

export function RecentWeek({pattern,chat}:{pattern?:Pattern|null;chat:(answer:string)=>void}) {
  const [open,show]=useState(false);
  const [days,set]=useState<Day[]|null>();
  const [picked,pick]=useState<number>();
  useEffect(()=>{
    if(!open)return;
    const abort = new AbortController();
    set(undefined);pick(undefined);
    apiFetch("/api/finance?period=week&rolling=true",{signal:abort.signal})
      .then(async r=>r.ok?await r.json():null)
      .then(data=>{if(!abort.signal.aborted)set(Array.isArray(data?.days)&&data.days.length ? data.days.slice(-7):null);})
      .catch(()=>{if(!abort.signal.aborted)set(null);});
    return ()=>abort.abort();
  },[open]);
  const valid=days?.filter(d=>d.has_data&&d.saved_eur!=null)??[];
  const chosen=days?.[picked??days.length-1];
  const high=Math.max(.01,...valid.map(d=>Math.abs(d.saved_eur!)));
  return <section className="day-week">
    <button className="day-glass" type="button" aria-expanded={open} onClick={()=>show(!open)}>
      {tr("Mijn week","My week")} {open?"−":"+"}</button>
    {open && (days && chosen ? <>
      <div className="gp-row"><strong>{tr("Besparing","Savings")} · {currency(valid.length ? valid.reduce((a,b)=>a+b.saved_eur!,0):null)}</strong>
        <small>{valid.length}/{days.length} {tr("dagen met bedragen","days priced")}{valid.some(d=>d.provisional)&&tr(" · voorlopig"," · provisional")}</small></div>
      <div className="week-bars">{days.map((d,i)=>{
        const n=d.has_data?d.saved_eur:null;
        return <button type="button" key={d.day} aria-pressed={chosen===d} onClick={()=>pick(i)}
          aria-label={date(d)+" · "+currency(n)}>
          <span><i className={n!=null&&n<0?"negative":undefined} style={{height:(n==null?0:Math.abs(n)*48/high)+"%",bottom:n!=null&&n<0?"auto":"50%",top:n!=null&&n<0?"50%":"auto"}}/></span>
          {new Date(d.day+"T12:00:00").toLocaleDateString(locale(),{weekday:"short"})}</button>;
      })}</div>
      <div aria-live="polite">
        <b>{date(chosen)} · {currency(chosen.saved_eur)} {chosen.provisional&&tr("voorlopig","provisional")}</b>
        {chosen.has_data ? <><div className="gp-row">{tr("Teruggeleverd","Exported")}<b>{energy(chosen.grid_export_kwh)}</b></div>
          <div className="gp-row">{tr("Uit de batterij","From battery")}<b>{energy(chosen.battery_discharge_kwh)}</b></div></>:
          <p>{tr("Geen metingen","No readings")}</p>}
      </div>
      {pattern && pattern.days>0 && pattern.higher*2>pattern.days && <p>{tr(
        "Op "+pattern.higher+" van "+pattern.days+" vergelijkbare dagen gebruikte je ’s avonds meer stroom. Kijk of je een was naar het geadviseerde moment kunt verplaatsen.",
        "On "+pattern.higher+" of "+pattern.days+" similar days you used more power in the evening. Try the suggested laundry window.")}</p>}
      {chosen.saved_eur!=null && <details><summary>{tr("Hoe is dit berekend?","How is this calculated?")}</summary>
        <p>{tr("Geschatte kosten zonder batterij","Estimated cost without battery")} · {currency(chosen.baseline_cost_eur)}<br/>
        {tr("Netkosten","Grid cost")} · {currency(chosen.grid_cost_eur)}<br/>{tr("Slijtage","Battery wear")} · {currency(chosen.battery_cost_eur)}</p>
      </details>}
      <button type="button" className="day-glass" onClick={()=>chat(date(chosen)+" · "+(chosen.saved_eur==null?tr("Geen bedrag beschikbaar.","No amount available."):
        tr("Besparing ","Savings ")+currency(chosen.saved_eur)+(chosen.provisional?tr(" (voorlopig)"," (provisional)"):"")+
        tr(". Zonder batterij ",". Without the battery ")+currency(chosen.baseline_cost_eur)+
        tr(", netkosten ",", grid cost ")+currency(chosen.grid_cost_eur)+tr(", slijtage ",", wear ")+currency(chosen.battery_cost_eur)+"."))}>{tr("Vraag het de assistent","Ask the assistant")} ›</button>
    </>:<p role="status">{days===null?tr("Geen weekgegevens beschikbaar.","No weekly data available."):tr("Laden…","Loading…")}</p>)}
  </section>;
}
