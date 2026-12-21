import { useEffect, useState } from "react";
import { locale, tr } from "./i18n";
import "./chargingCosts.css";

type Amount = number | null;
type Charge = {
  end:string; state:string; charger_wh:Amount; homewizard_wh:Amount; joulo_wh:Amount;
  cost:Amount; fee:Amount;
};
type Month = { month:string; local_only?:boolean; wh:Amount; cost:Amount; fee:Amount; net:Amount; sessions:Charge[] };
export type Report = {
  status:string; year?:number; as_of?:string; access:string; months:Month[];
  position?:{paid:number; payable:number; reserved:number} | null;
};
const money = (n:Amount) => n == null ? "—" :
  (n/100).toLocaleString(locale(), {style:"currency",currency:"EUR"});
const energy = (n:Amount) => n == null ? "—" :
  (n/1000).toLocaleString(locale(),{maximumFractionDigits:3})+" kWh";
const monthName = (s:string) => new Date(s+"-01T12:00Z").toLocaleString(locale(),
  {month:"long",year:"numeric",timeZone:"UTC"});

function stateName(state:string) {
  switch(state) {
    case "matched": return tr("Meters komen overeen","Meters agree");
    case "mixed": return tr("Telt deels mee","Partly eligible");
    case "excluded": return tr("Telt niet mee voor ERE","Not eligible for ERE");
    case "missing": return tr("Nog niet bij Joulo","Waiting for Joulo");
    case "mismatch": return tr("Meters wijken af","Meters disagree");
    case "ambiguous": return tr("Meerdere mogelijke sessies","Ambiguous match");
    case "pending": return tr("Vergoeding nog onbekend","Estimate pending");
    case "unmatched": return tr("Lokale sessie ontbreekt","Local session missing");
    case "unavailable": return tr("Joulo niet beschikbaar","Joulo unavailable");
    default: return tr("Onvolledige meting","Incomplete measurement");
  }
}
function line(name:string, value:string) {
  return <div className="ride-between"><span>{name}</span><b>{value}</b></div>;
}
export function ChargingCosts({report,zone,declared}:{report:Report;zone?:string;declared?:boolean}) {
  const [selected,select] = useState("");
  const [tab,open] = useState(0);
  const [,refresh]=useState(0);
  useEffect(()=>{
    if (!report.as_of) return;
    const remaining = Date.parse(report.as_of)+1800000-Date.now();
    if (!(remaining>0 && remaining<=1805000)) return;
    const timer=setTimeout(()=>refresh(n=>n+1),remaining+20);
    return ()=>clearTimeout(timer);
  },[report.as_of]);
  const age=Date.now()-Date.parse(report.as_of??"");
  if (report.as_of && !(age>=-5000 && age<1800000)) {
    return <section className="ev-trial"><strong>{tr("Je laadkosten","Charging costs")}</strong>
      <p>{tr("Gegevens verouderd. Wacht op een nieuwe meting.","Outdated readings. Waiting for an update.")}</p></section>;
  }
  const m=report.months.find(x=>x.month===selected)??report.months[0];
  const p=report.position;
  const tabs=[tr("Kosten","Costs"),tr("Sessies","Sessions"),"Joulo",tr("Regeling","Control")];
  const when=(date:string)=>new Date(date).toLocaleString(locale(),{timeZone:zone,day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"});
  const notice = report.status==="loading" ? tr("Metingen ophalen…","Loading readings…")
    : report.status==="unlinked" ? tr("Koppel Joulo op de Mac mini voor je ERE-vergoeding.","Connect Joulo on the Mac mini for ERE estimates.")
    : report.status==="configuration" ? tr("Controleer de Joulo-koppeling op de Mac mini.","Check Joulo setup on the Mac mini.")
    : report.status!=="online" ? tr("Joulo is tijdelijk niet bereikbaar. Laden gaat door.","Joulo is unavailable. Charging continues.")
    : null;
  const blocked=report.access==="blocked";
  return <section className="ev-trial ev-bill" aria-label={tr("Laadkosten","Charging costs")}>
    <div className="ride-between">
      <strong>{tr("Je laadkosten","Charging costs")}</strong>
      {m && <select aria-label={tr("Maand","Month")} value={m.month} onChange={e=>select(e.target.value)}>
        {report.months.map(x=><option key={x.month} value={x.month}>{monthName(x.month)}</option>)}
      </select>}
    </div>
    <div className="bill-layout">
      <div className="bill-summary">
        <small>{m?.net!=null?tr("Na ERE · schatting","After ERE · estimate"):tr("Vóór vergoeding · schatting","Before ERE · estimate")}</small>
        <strong aria-live="polite">{money(m?.net??m?.cost??null)}</strong>
        <span>{m && m.sessions.length>0 ? energy(m.wh) : tr("Geen afgeronde sessies","No completed sessions")}
          {m?.net!=null && !!m.wh && " · "+money(1000*m.net/m.wh)+"/kWh"}</span>
        {report.as_of && <small>{tr("Bijgewerkt","Updated")} · {when(report.as_of)}</small>}
        {m?.local_only && <small>{tr("Alleen lokale sessies. Sommige Joulo-sessies missen een lokale meting.","Local sessions only. Some Joulo sessions have no local reading.")}</small>}
        {notice && <p>{notice}</p>}
        {blocked && <p>{tr("Lokale uitlezing geblokkeerd. Bekijk Regeling.","Local readings blocked. See Control.")}</p>}
      </div>
      <div className="bill-body">
        <div className="bill-pick">{tabs.map((name,i)=>
          <button type="button" key={name} onClick={()=>open(i)} aria-pressed={tab===i}>{name}</button>)}</div>
        {tab===0 && m && <>
          {line(tr("Stroomkosten","Electricity"),money(m.cost))}
          {line(tr("Vergoeding via Joulo","Joulo estimate"),money(m.fee ? -m.fee : m.fee))}
          {line(tr("Netto geschat","Estimated net"),money(m.net))}
          {m.net==null && !!m.sessions.length && <button type="button" onClick={()=>open(1)}>
            {tr("Bekijk ontbrekende gegevens","Review missing data")}</button>}
          <details><summary>{tr("Hoe is dit berekend?","How is this calculated?")}</summary>
            <p>{tr("EMS schat de extra stroomkosten per kwartier, inclusief gemiste teruglevering. De geschatte ERE-vergoeding gaat er één keer af. Deze telt niet als besparing door slim laden.",
            "EMS estimates additional costs per quarter hour, including lost export credits. The ERE estimate is deducted once and kept separate from smart charging savings.")}</p></details>
        </>}
        {tab===1 && m?.sessions.map((r,i)=><details key={r.end+i}>
          <summary>{when(r.end)} · {stateName(r.state)}</summary>
          {line(tr("Laadpaal","Charger"),energy(r.charger_wh))}
          {line("HomeWizard",energy(r.homewizard_wh))}
          {line("Joulo",energy(r.joulo_wh))}
          {line(tr("Stroomkosten","Electricity"),money(r.cost))}
          {line(tr("ERE geschat","Estimated ERE"),money(r.fee))}
          {r.cost==null && r.state==="matched" && <p>{tr("Onvoldoende kwartierprijzen of vermogensmetingen.","Missing prices or power readings.")}</p>}
          {line(tr("Netto geschat","Estimated net"),money(r.fee!=null && r.cost!=null?r.cost-r.fee:null))}
        </details>)}
        {tab===2 && <>
          <strong>{tr("Hele Joulo-account","Entire Joulo account")}{report.year ? " · "+report.year : ""}</strong>
          {p ? <>
            {line(tr("Uitbetaald","Paid"),money(p.paid))}
            {line(tr("Klaar voor uitbetaling","Payable"),money(p.payable))}
            {line(tr("Gereserveerd","Reserved"),money(p.reserved))}
          </> : <p>{tr("Geen jaaroverzicht beschikbaar.","Yearly totals unavailable.")}</p>}
          <small>{tr("Joulo verkoopt de emissiereductie-eenheden (ERE) voor je geregistreerde laadstroom. Uitbetalingen staan los van de maandberekening.","Joulo sells emission reduction units (ERE) for eligible charging. Payouts are separate from monthly estimates.")}</small>
        </>}
        {tab===3 && <>
          {declared && <strong>{tr("Tibber plant het laden","Tibber schedules charging")}</strong>}
          <p>{tr("EMS leest alleen. De laadpaal bewaakt de stroomgrens. Joulo verzorgt de ERE-registratie via OCPP.","EMS only reads. The charger manages current limits. Joulo handles ERE registration via OCPP.")}</p>
          {line(tr("Lokale API","Local API"),blocked?"ReadWrite":report.access==="unknown"?"—":report.access)}
          {blocked && <p>{tr("Kies Alleen lezen of geef op de Mac mini expliciet toestemming voor uitlezen bij ReadWrite. Laat Managed actief.","Select ReadOnly or explicitly allow monitoring of ReadWrite on the Mac mini. Keep Managed enabled.")}</p>}
        </>}
      </div>
    </div>
  </section>;
}
