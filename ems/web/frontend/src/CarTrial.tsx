import { useState } from "react";
import { locale, tr } from "./i18n";
import type { CarPlanResp } from "./CarCard";
import { useReadingAge } from "./ChargerCard";
import { TibberReading } from "./TibberVehicle";
import "./carTrial.css";

type Session = {
  departure: string; target: number; reason: string | null;
  measured_eur: number | null; planned_eur: number | null;
  measured_kwh: number | null; planned_kwh: number | null;
  measured_solar: number | null; planned_solar: number | null;
  measured_start: string | null; planned_start: string | null;
};
export type Parallel = {
  source: string; declared: boolean; tracking: boolean; meter: boolean;
  needs_read_only?: boolean; reader: boolean; balancing: boolean; fuse?: string; sessions: Session[];
};
function reason(key: string) {
  switch(key) {
    case "limit": return tr("Het proefplan zou de netgrens overschrijden.", "The trial would exceed the grid limit.");
    case "energy": return tr("De geladen hoeveelheden verschillen.", "Different amounts of energy delivered.");
    case "goal": return tr("Het vertrekdoel is niet bevestigd.", "Departure goal unconfirmed.");
    case "battery": return tr("De thuisbatterij leverde stroom tijdens het laden.", "Home battery discharged while charging.");
    case "price": return tr("Tarieven ontbreken.", "Missing prices.");
    case "changed": return tr("De aansluiting of het doel veranderde.", "Connection or goal changed.");
    default: return tr("De metingen zijn onvolledig of wijken af.", "Incomplete or inconsistent readings.");
  }
}
const money = (x:number) => x.toLocaleString(locale(), {style:"currency",currency:"EUR"});
const kwh = (x:number|null) => x == null ? "—" : x.toLocaleString(locale(),{maximumFractionDigits:1})+" kWh";
function Amount({label, value, max}: {label:string; value:number; max:number}) {
  return <div><div className="ride-between"><span>{label}</span><strong>{money(value)}</strong></div>
    {max>0 && <div className="trial-track"><i style={{width:100*value/max+"%"}}/></div>}</div>;
}
export function CarTrial({data,settings}:{data:CarPlanResp;settings?:()=>void}) {
  const [detail,choose] = useState("");
  const [links,show] = useState(false);
  const c=data.charger;
  const {fresh}=useReadingAge(c);
  const p=data.parallel;
  if (!p) return null;
  const when=(s:string)=>new Date(s).toLocaleString(locale(),{timeZone:data.time_zone, weekday:"short",day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"});
  const one=p.sessions.find(r=>r.departure===detail);
  const rows=(one?[one]:p.sessions).filter(r=>!r.reason && r.measured_eur!=null && r.planned_eur!=null);
  const tibber=rows.reduce((v,r)=>v+r.measured_eur!,0);
  const ems=rows.reduce((v,r)=>v+r.planned_eur!,0);
  const max=Math.min(tibber,ems)<0?0:Math.max(tibber,ems);
  const diff=Math.round((tibber-ems)*100)/100;
  const live=c && fresh && !c.warning && ["charging","connected","unplugged"].includes(c.state);
  const needed = !p.declared ? tr("Gebruik je Slim laden via Tibber? Bevestig dit bij Auto in Instellingen.", "Using Tibber Smart Charging? Confirm under Car in Settings.")
    : !data.enabled ? tr("Zet laadadvies aan.", "Enable charging advice.")
    : p.needs_read_only ? tr("Zet de Peblar REST API op Alleen lezen. EMS stuurt geen token zolang schrijftoegang aanstaat.", "Select ReadOnly in the Peblar REST API. EMS withholds the token when writes are enabled.")
    : !live ? tr("Wachten op de laadpaal.", "Waiting for the charger.")
    : !p.meter ? tr("Koppel een aparte autometer.", "Connect a separate car meter.")
    : p.source==="manual" || !data.soc?.source_label || data.soc.stale ? tr("Een actuele, automatische accustand is nodig.", "A fresh automatic battery reading is required.")
    : c.state==="unplugged" ? tr("Sluit de auto aan.", "Plug in your car.")
    : !p.fuse || p.fuse==="unset" ? tr("Controleer de hoofdzekering in Mijn huis.", "Check the main fuse in My home.")
    : p.tracking ? tr("Proef loopt tot vertrek.", "Trial running until departure.")
    : tr("Wachten op een volledig plan vóór de laadstart.", "Waiting for a complete plan before charging starts.");
  return <section className="ev-trial" aria-label={tr("Laadproef","Charging trial")}>
    <div className="ride-between">
      <strong>{links?tr("Koppelingen","Connections"):tr("Vergelijk met Tibber","Compare with Tibber")}</strong>
      <button type="button" aria-expanded={links} onClick={()=>show(!links)}>{links?tr("Terug","Back"):tr("Koppelen","Connect")}</button>
    </div>
    {links ? <>
      <div>{c?.label ?? tr("Laadpaal","Charger")} · {live?tr("Alleen lezen","Read only"):tr("Geen meting","No reading")}</div>
      {!live && <small>{tr("Controleer op de EMS-server het adres, het token en de leesmodus van de laadpaal.","Check the charger address, token and read-only mode on the EMS server.")}</small>}
      {data.tibber_vehicle ? <TibberReading value={data.tibber_vehicle}/> : <>
      <div>{tr("Accustand","Battery")} · {data.soc?.source_label ?? (p.source==="manual"?tr("Handmatig","Manual"):tr("Geen meting","No reading"))}
        {data.soc?.anchor_ts && " · "+when(data.soc.anchor_ts)}</div>
      <small>{tr("Kies Tibber Data of Home Assistant bij Instellingen → Auto en laden.","Choose Tibber Data or Home Assistant in Settings → Car and charging.")}</small>
      </>}
      <div>{tr("Hoofdzekering","Main fuse")} · {p.fuse && p.fuse!=="unset"?p.fuse:"—"}</div>
      <small>{p.balancing?tr("Load balancing opgegeven. De laadpaal regelt de stroom.","Load balancing declared. The charger controls the current."):tr("Geen load balancing opgegeven.","Load balancing not declared.")}</small>
      {settings && <button type="button" onClick={settings}>{tr("Auto-instellingen","Car settings")}</button>}
    </> : <>
      {p.sessions.length>0 && <select aria-label={tr("Vertrek","Departure")} value={one?.departure??""} onChange={e=>choose(e.target.value)}>
        <option value="">{tr("Recente vertrekken","Recent departures")}</option>
        {p.sessions.map(s=><option key={s.departure} value={s.departure}>{when(s.departure)} · {s.target}% {s.reason?"(—)":""}</option>)}
      </select>}
      {rows.length>0 && <>
        <strong className="trial-total">{!diff?tr("Gelijke kosten","Same cost"):money(Math.abs(diff))+" "+(diff>0?tr("lager met EMS","less with EMS"):tr("hoger met EMS","more with EMS"))}</strong>
        <Amount label={tr("Tibber · gemeten verbruik","Tibber · actual use")} value={tibber} max={max}/>
        <Amount label={tr("EMS · simulatie","EMS · simulation")} value={ems} max={max}/>
        <details><summary>{tr("Hoe berekend?","How is this calculated?")}</summary>
          <p>{tr("Geschatte stroomkosten van het hele huis, inclusief teruglevering. Alleen de laadtijden veranderen. Dezelfde tarieven en gemeten thuisbatterij. Slim laden is door jou opgegeven.","Estimated whole-home cost including exports. Only charging times change. Same tariffs and measured home battery. Smart Charging is self-reported.")}</p>
          <p>{tr("We vergelijken de laadtijden bij evenveel energie. Tot 5% verschil schalen we de grootste laadbeurt terug. De thuisbatterij zou in werkelijkheid anders kunnen reageren.", "We compare timing at equal energy. For differences up to 5%, we scale down the larger charge. The home battery might respond differently in practice.")}</p>
          {rows.map(r=><div key={r.departure}><b>{when(r.departure)} · {r.target}%</b>
            <div>{tr("Vergelijkingsbasis","Compared volume")} · {kwh(Math.min(r.measured_kwh!,r.planned_kwh!))}</div>
            <div>Tibber · {kwh(r.measured_kwh)} · ☀ {kwh(r.measured_solar)}</div>
            <div>EMS · {kwh(r.planned_kwh)} · ☀ {kwh(r.planned_solar)}</div>
            {r.measured_start&&r.planned_start&&<small>Start · Tibber {when(r.measured_start)} · EMS {when(r.planned_start)}</small>}
          </div>)}
        </details>
      </>}
      {one?.reason && <p>{tr("Niet meegeteld. ","Excluded. ")}{reason(one.reason)} {one.reason==="energy" && "Tibber "+kwh(one.measured_kwh)+" · EMS "+kwh(one.planned_kwh)}</p>}
      {!one && p.declared && <small>{rows.length} {tr("vergelijkbaar","comparable")} · {tr("streef naar 3", "aim for 3")} · {p.sessions.length-rows.length} {tr("uitgesloten","excluded")}</small>}
    </>}
    <small role="status">{needed}</small>
  </section>;
}
