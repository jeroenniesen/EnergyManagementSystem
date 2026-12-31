import { reason } from "./trialReason";
import { SmartCharging } from "./SmartCharging";
import { useState } from "react";
import { locale, tr } from "./i18n";
import type { CarPlanResp } from "./CarCard";
import { useReadingAge } from "./ChargerCard";
import { TibberReading } from "./TibberVehicle";
import "./carTrial.css";
import { ReviewButton } from "./ReviewButton";

type Span = {start:string; end:string; solar:boolean};
type Scenario = {
  sun_pct:number; complete:boolean; cost_eur:number|null; windows:Span[];
  home_kwh:number; battery_kwh:number; generation_kwh:number; solar_kwh:number; grid_kwh:number;
};
type Active = {start:string; departure:string; soc:number; target:number; restored:boolean; reached?:string|null; scenarios:Scenario[]};
export type ReviewQuarter = {
  start:string; end:string; buy:number; sell:number; home_net_kwh:number;
  measured_kwh:number; planned_kwh:number; measured_eur:number; planned_eur:number;
  measured_priced_kwh:number; planned_priced_kwh:number;
};
export type Session = {
  departure_status?:"confirmed"|"below"|"unknown";
  quarters?:ReviewQuarter[]|null;
  assumptions?:{personal:boolean;assumed_w:number;efficiency:number}|null;
  age_days?:number; matched?:boolean; active_w?:number|null; start_pct?:number|null;
  efficiency_pct?:number|null;
  start?:string|null; reached?:string|null; level_at?:string|null; level_pct?:number|null; restored?:boolean;
  measured_windows?:Span[]|null; planned_windows?:Span[]|null; charger_kwh?:number|null;
  receipt?:{state:string; joulo_wh:number|null; fee:number|null; cost:number|null; transactions:number}|null;
  departure: string; target: number; reason: string | null;
  charge_actual?:number|null; charge_estimate?:number|null;
  measured_eur: number | null; planned_eur: number | null;
  measured_kwh: number | null; planned_kwh: number | null;
  measured_solar: number | null; planned_solar: number | null;
  measured_start: string | null; planned_start: string | null;
};
type Evaluation = {
  candidate?: {count:number; measured:number|null; initial:number|null; trial:number|null;
    cheaper:number; dearer:number; solar_wh:number|null; measured_solar_wh:number|null;
    excluded:Record<string,number>};
  rolling?: {count:number; measured:number|null; initial:number|null; revised:number|null; excluded?:Record<string,number>};
  confirmed:number; below:number; unknown:number; compared:number; cheaper:number; dearer:number;
  measured_cents:number|null; planned_cents:number|null; excluded:Record<string,number>;
};
type Profile = {
  scope_known?:boolean;
  evaluation?:Evaluation;
  days:number; minimum:number; review_minimum:number; departures:number; comparable:number;
  wall_kwh?:number; pack_kwh?:number;
  samples:number; sessions:number; session_kwh:number; efficiency_pct:number|null;
  active_w:number|null; low_w:number|null; high_w:number|null; learned:boolean; review:boolean;
};
type Copy = {nl:string; en:string};
export type Parallel = {
  diagnosis?:string;
  export_available?: boolean;
  capture?: {code:string; summary:Copy; guide:Copy};
  learning?: {setup?: {summary:Copy; guide:Copy} | null; last?: {summary:Copy} | null;
    missed:number; nightly:boolean};
  profile?:Profile;
  active?:Active|null;
  source: string; declared: boolean; tracking: boolean; meter: boolean;
  needs_read_only?: boolean; reader: boolean; balancing: boolean; fuse?: string; sessions: Session[];
};
export { reason } from "./trialReason";
const money = (x:number) => x.toLocaleString(locale(), {style:"currency",currency:"EUR"});
const kwh = (x:number|null) => x == null ? "—" : x.toLocaleString(locale(),{maximumFractionDigits:1})+" kWh";
function Amount({label, value, max}: {label:string; value:number; max:number}) {
  return <div><div className="ride-between"><span>{label}</span><strong>{money(value)}</strong></div>
    {max>0 && <div className="trial-track"><i style={{width:100*value/max+"%"}}/></div>}</div>;
}
const kw = (value:number|null)=>value==null?"—":(value/1000).toLocaleString(locale(),{maximumFractionDigits:2})+" kW";
function ChargingReview({report:r}:{report:Evaluation}) {
  const measured=r.measured_cents, planned=r.planned_cents;
  const delta=measured!=null && planned!=null ? measured-planned : null;
  return <details>
    <summary>{tr("Wat als EMS had geladen?", "What if EMS had charged?")}</summary>
    <p>{tr("Accustand in de laatste 15 minuten voor vertrek","Battery level in the last 15 minutes before departure")}</p>
    <div className="ride-between">{tr("Doel bevestigd","Target confirmed")}<strong>{r.confirmed}</strong></div>
    <div className="ride-between">{tr("Laatste meting onder doel","Last reading below target")}<strong>{r.below}</strong></div>
    <div className="ride-between">{tr("Onbekend","Unknown")}<strong>{r.unknown}</strong></div>
    {delta!=null && measured!=null && planned!=null ? <>
      <p><strong>{delta===0 ? tr("Hetzelfde bedrag","Same cost") : money(Math.abs(delta)/100) +
        (delta>0 ? tr(" lager in het proefplan"," less in the trial plan") : tr(" hoger in het proefplan"," more in the trial plan"))}</strong></p>
      <div className="ride-between">{tr("Vertrekken vergeleken","Departures compared")}<strong>{r.compared}</strong></div>
      <div className="ride-between">{tr("Gemeten","Measured")}<strong>{money(measured/100)}</strong></div>
      <div className="ride-between">{tr("EMS-proefplan","EMS trial plan")}<strong>{money(planned/100)}</strong></div>
      <p>{tr("Proefplan goedkoper bij ","Trial cheaper for ")}{r.cheaper}{tr(" · duurder bij "," · more expensive for ")}{r.dearer}</p>
      <small>{tr("Geschatte kosten voor het hele huis bij evenveel laden, zonder ERE. Het verschil is een simulatie.",
                 "Estimated whole-home costs for equal charging volumes, excluding ERE. The difference is simulated.")}</small>
    </> : <p>{tr("Nog geen kostenvergelijking","No cost comparison yet")}</p>}
    {Object.keys(r.excluded).length>0 && <>
      <p><strong>{tr("Buiten de kostenvergelijking","Excluded from costs")}</strong></p>
      {Object.entries(r.excluded).map(([key,count])=><p key={key}>{count} × {reason(key)}</p>)}
    </>}
  </details>;
}
export function TrialProgress({p}:{p:Profile}) {
  const title=tr("Vergelijkbare vertrekken","Comparable departures");
  return <label className="capture-progress">{title} · {p.comparable}/{p.review_minimum}
    <progress max={p.review_minimum} value={Math.min(p.comparable,p.review_minimum)} aria-label={title}/>
  </label>;
}
export function departureLabel(status: NonNullable<Session["departure_status"]>) {
  if (status==="confirmed") return tr("Doel op tijd bevestigd","Target confirmed in time");
  if (status==="below") return tr("Laatste meting onder doel","Last reading below target");
  return tr("Stand bij vertrek onbekend","Level at departure unknown");
}
function ChargingProfile({p}:{p:Profile}) {
  const title=p.learned?tr("Je eigen laadprofiel","Your charging profile"):tr("We leren je auto kennen","Learning about your car");
  return <section className="trial-note">
    <div className="ride-between"><strong>{title}</strong><small>{p.days} {tr("dagen","days")}</small></div>
    <div>{p.sessions} {tr("afgeronde laadbeurten","completed charger sessions")} · {kwh(p.session_kwh)}</div>
    {p.scope_known===false ? <small>{tr("EMS kan de auto en laadpaal nog niet aan dezelfde installatie koppelen. Controleer de installatiecheck.","EMS cannot yet match the car and charger to this installation. Open the installation check.")}</small>
      : p.sessions>0 && p.departures===0 && <small>{tr("Nog geen vertrek met een vooraf vastgelegd plan. Alleen zulke ritten tellen mee voor de vergelijking.","No departures with a plan saved before charging yet. Only those trips count towards the comparison.")}</small>}
    <TrialProgress p={p}/>
    {p.departures>p.comparable && <small>{p.departures-p.comparable} {tr("uitgesloten","excluded")}</small>}
    {!!p.wall_kwh && p.pack_kwh!=null && <small>{tr("Voor je profiel","For your profile")} · {kwh(p.wall_kwh)} {tr("uit de laadpaal → circa ","from the charger → about ")}{kwh(p.pack_kwh)} {tr("in de accu","in the battery")}</small>}
    <label className="capture-progress">{tr("Profielmetingen","Profile readings")} · {p.samples}/{p.minimum}
      <progress max={p.minimum} value={Math.min(p.samples,p.minimum)} aria-label={tr("Profielmetingen","Profile readings")}/>
    </label>
    {p.samples>0 && <div className="profile-pair">
      <div><small>{tr("Geschat rendement","Estimated efficiency")}</small><strong>{p.efficiency_pct?.toLocaleString(locale())}%</strong></div>
      <div><small>{tr("Typisch vermogen","Typical power")}</small><strong>{kw(p.active_w)}</strong></div>
    </div>}
    {!p.learned && <small>{tr("Tot ","Until ")}{p.minimum}{tr(" bruikbare metingen gebruiken we je instellingen."," usable readings, we use your settings.")}</small>}
    <details><summary>{tr("Welke metingen tellen mee?","Which readings count?")}</summary>
      <p>{tr("Alleen vergelijkbare vertrekken met minimaal 10 procentpunt erbij en voldoende actieve laadtijd. We wegen het rendement naar geladen energie. Wachttijd telt niet mee voor het vermogen.","Only comparable departures with a gain of at least 10 percentage points and sufficient active charging time. Efficiency is energy-weighted. Power excludes idle time.")}</p>
      {p.samples>0 && <p>{tr("Medianen per laadbeurt","Session medians")} · {kw(p.low_w)} – {kw(p.high_w)}</p>}
      <p>{tr("Een lage meting kan meerdere oorzaken hebben. De laadpaal bewaakt de aansluiting.","Low readings can have several causes. The charger manages load balancing.")}</p>
    </details>
    <strong>{p.review?tr("Genoeg gegevens voor evaluatie","Enough data for review"):tr("Nog aan het meten","Still collecting data")}</strong>
    {p.evaluation && p.departures>0 && <ChargingReview report={p.evaluation}/>}
    <small>{tr("Tibber blijft sturen. EMS neemt het laden nooit automatisch over.","Tibber stays in control. EMS never takes over automatically.")}</small>
  </section>;
}
export function CarTrial({data,settings,page,open,frozen}:{data:CarPlanResp;settings?:()=>void;page?:number;open?:(n:number)=>void;frozen?:boolean}) {
  const [detail,choose] = useState<string|null>(page != null?"":null);
  const [period,periodChange] = useState(28);
  const [offset,setOffset] = useState(0);
  const [inner,select] = useState(0);
  const tab=page===1?0:page===2?2:inner;
  const setTab=(v:number)=>open?open(v===1?0:v===0?1:2):select(v);
  const links=tab===2;
  const c=data.charger;
  const {fresh}=useReadingAge(c);
  const p=data.parallel;
  if (!p || page===0) return null;
  const when=(s:string)=>new Date(s).toLocaleString(locale(),{timeZone:data.time_zone, weekday:"short",day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"});
  const sessions=p.profile?p.sessions.filter(r=>period===0 ||
    (r.matched && r.age_days!=null && r.age_days>=0 && r.age_days<period)):p.sessions;
  const start=offset<sessions.length?offset:0;
  const one=sessions.find(r=>r.departure===(detail??(!p.profile?sessions[0]?.departure:undefined)));
  const priced=(r:Session)=>!r.reason && r.measured_eur!=null && r.planned_eur!=null;
  const comparable=sessions.filter(r=>(!p.profile || r.matched) && priced(r));
  const rows=one?[one].filter(priced):comparable;
  const tibber=rows.reduce((v,r)=>v+r.measured_eur!,0);
  const ems=rows.reduce((v,r)=>v+r.planned_eur!,0);
  const max=Math.min(tibber,ems)<0?0:Math.max(tibber,ems);
  const diff=Math.round((tibber-ems)*100)/100;
  const live=c && fresh && !c.warning && ["charging","connected","unplugged"].includes(c.state);
  const vehicle=p.source==="tibber"?data.tibber_vehicle:undefined;
  const age=Date.now()-Date.parse(vehicle?.reported_at??"");
  const old=vehicle && (vehicle.fresh===false || age>900000 || vehicle.status!=="current");
  const needed = !p.declared ? tr("Gebruik je Slim laden via Tibber? Bevestig dit bij Auto in Instellingen.", "Using Tibber Smart Charging? Confirm under Car in Settings.")
    : !data.enabled ? tr("Zet laadadvies aan.", "Enable charging advice.")
    : p.needs_read_only ? tr("Zet de Peblar REST API op Alleen lezen. EMS stuurt geen token zolang schrijftoegang aanstaat.", "Select ReadOnly in the Peblar REST API. EMS withholds the token when writes are enabled.")
    : !live ? tr("Wachten op de laadpaal.", "Waiting for the charger.")
    : !p.meter ? tr("Koppel een aparte autometer.", "Connect a separate car meter.")
    : old ? tr("We wachten op een nieuwe meting van Tibber. Je hoeft niets in te vullen.","Waiting for a new Tibber reading. No manual entry needed.")
    : p.source==="manual" || !data.soc?.source_label || data.soc.stale ? tr("Een actuele, automatische accustand is nodig.", "A fresh automatic battery reading is required.")
    : c.state==="unplugged" ? tr("Sluit de auto aan.", "Plug in your car.")
    : !p.fuse || p.fuse==="unset" ? tr("Controleer de hoofdzekering in Mijn huis.", "Check the main fuse in My home.")
    : p.tracking ? tr("Proef loopt tot vertrek.", "Trial running until departure.")
    : tr("Wachten op een volledig plan vóór de laadstart.", "Waiting for a complete plan before charging starts.");
  if(frozen) return p.active?<Preview key={p.active.start} plan={p.active} when={when}/>:null;
  const wins=comparable.filter(r=>r.measured_eur!>r.planned_eur!).length;
  return <section className="ev-trial" aria-label={tr("Laadproef","Charging trial")}>
    {!(page===1 && p.profile && !one) && <div className="ride-between">
      <strong>{links?tr("Koppelingen","Connections"):tr("Vergelijk met Tibber","Compare with Tibber")}</strong>
      {!page && <button type="button" aria-expanded={links} onClick={()=>setTab(links?0:2)}>{links?tr("Terug","Back"):tr("Koppelen","Connect")}</button>}
    </div>}
    {p.declared && <>
      {!(tab===0 && p.profile && !one) && <small>{tr("Tibber regelt het laden","Tibber controls charging")}</small>}
      {!page && <Choices labels={[tr("Terugblik","History"),tr("Proefplan","Trial plan"),tr("Meetgegevens","Readings")]} index={tab} select={setTab}/>}
    </>}
    {p.declared && tab===1 ? p.active ? <Preview key={p.active.start} plan={p.active} when={when}/> :
      <p>{tr("EMS legt het plan vast vóór de eerste laadstap. Daarna kun je hier zien wat meer of minder zon zou betekenen.","EMS saves the plan before charging starts. Then you can explore how sunlight changes the plan.")}</p>
    : links ? <>
      {p.profile ? <ChargingProfile p={p.profile}/> : p.declared && <div className="trial-note"><strong>{tr("Praktijkproef","Field trial")} · {Math.min(3,comparable.length)}/3</strong>
        <progress value={Math.min(3,comparable.length)} max={3} aria-label={tr("Vergelijkbare vertrekken","Comparable departures")}/>
        <span>{needed}</span>
        <small>{tr("Alleen vergelijkbare vertrekken tellen mee. Tibber blijft het laden regelen, ook na drie metingen.","Only comparable departures count. Tibber remains in control even after three readings.")}</small></div>}
      <div>{c?.label ?? tr("Laadpaal","Charger")} · {live?tr("Alleen lezen","Read only"):tr("Geen meting","No reading")}</div>
      {!live && <small>{tr("Controleer op de EMS-server het adres, het token en de leesmodus van de laadpaal.","Check the charger address, token and read-only mode on the EMS server.")}</small>}
      {vehicle ? <TibberReading value={old && vehicle.status==="current"?{...vehicle,status:"older"}:vehicle}/> : <>
      <div>{tr("Accustand","Battery")} · {data.soc?.source_label ?? (p.source==="manual"?tr("Handmatig","Manual"):tr("Geen meting","No reading"))}
        {data.soc?.anchor_ts && " · "+when(data.soc.anchor_ts)}</div>
      <small>{tr("Kies Tibber Data of Home Assistant bij Instellingen → Auto en laden.","Choose Tibber Data or Home Assistant in Settings → Car and charging.")}</small>
      </>}
      {vehicle?.checked_at && <small>{tr("Laatst gecontroleerd","Last checked")} · {when(vehicle.checked_at)}</small>}
      {live && <div>{tr("Laadkabel","Cable")} · {c.state==="unplugged"?tr("Los","Unplugged"):tr("Aangesloten","Connected")}</div>}
      <div>{tr("Hoofdzekering","Main fuse")} · {p.fuse && p.fuse!=="unset"?p.fuse:"—"}</div>
      <small>{p.balancing?tr("Load balancing opgegeven. De laadpaal regelt de stroom.","Load balancing declared. The charger controls the current."):tr("Geen load balancing opgegeven.","Load balancing not declared.")}</small>
      {p.declared && <details><summary>{tr("Aansluitherinnering","Plug-in reminder")}</summary>
        <p>{tr("Met meldingen aan kan EMS je vanaf drie uur voor het eerste berekende laadmoment herinneren aan de kabel. Tibber bepaalt de werkelijke start.",
          "With notifications enabled, EMS can remind you to plug in from three hours before its first suggested charge. Tibber determines the actual start.")}</p>
      </details>}
      {p.active && <strong>{p.active.restored?tr("Proef hervat","Trial resumed"):tr("Plan vastgelegd","Plan saved")} · {when(p.active.start)}</strong>}
      <small>{tr("Na een herstart controleert EMS de auto, het doel en de meterstanden. Bij twijfel vervalt de vergelijking.","After a restart EMS checks the car, goal and meters. Uncertain trials are excluded.")}</small>
      {(one??p.sessions[0]) && <Meters row={one??p.sessions[0]} when={when} label={c?.label}/>}
      {settings && <button type="button" onClick={settings}>{tr("Auto-instellingen","Car settings")}</button>}
    </> : <>
      {p.declared && p.profile && !one && <SmartCharging trial={p} profile={p.profile} readings={()=>setTab(2)}/>}
      {!p.profile && p.declared && !p.sessions.length && ["started","unseen","ended"].includes(p.capture?.code??"") ? <>
        <p>{tr("Alleen vooraf vastgelegde plannen tellen mee.","Only plans saved before charging count.")}</p>
        <button type="button" onClick={()=>setTab(2)}>{tr("Bekijk meetgegevens","View readings")}</button>
      </> : !p.profile && p.declared && !p.sessions.length && <><strong>{tr("Nog geen vergelijking","No comparison yet")}</strong>
        <p>{tr("Na vertrek zie je hier wanneer je auto laadde en wanneer EMS zou laden.","After departure, see when your car charged and when EMS would have charged.")}</p>
        <button onClick={()=>setTab(1)}>{tr("Bekijk proefplan","View trial plan")}</button></>}
      {p.profile && p.sessions.length>0 && <>
        <label className="ride-between">{tr("Vertrekken tonen","Show departures")}
          <select value={period} onChange={e=>{periodChange(Number(e.target.value));choose("");setOffset(0)}}>
            {[7,14,28,0].map(n=><option key={n} value={n}>{n?n+tr(" dagen"," days"):tr("Archief","Archive")}</option>)}
          </select>
        </label>
        {period!==p.profile.days && p.declared && !one && <small>{tr("Alleen de lijst en het totaal hieronder veranderen. De kaart toont altijd de laatste ","Only the list and total below change. The card always covers the last ")}{p.profile.days}{tr(" dagen."," days.")}</small>}
        {!sessions.length && <small>{tr("Geen vertrekken voor deze installatie in deze periode. Kijk ook in het archief.","No departures for this installation in this period. Check the archive too.")}</small>}
        {!period && <small>{tr("Ook eerdere installaties staan hier. Alleen de huidige installatie telt mee voor het totaal.","Includes older installations. Only the current installation counts towards totals.")}</small>}
      </>}
      {sessions.length>0 && !one && <div className="trial-session-list">
        {sessions.slice(start,start+4).map(s=><button key={s.departure} onClick={()=>choose(s.departure)}>
          <span>{when(s.departure)} · {s.target}%</span><small>{s.reason?reason(s.reason):
            s.measured_eur==null || s.planned_eur==null?"—":s.measured_eur===s.planned_eur?tr("Gelijk","Equal"):
            tr("Simulatie · ","Simulation · ")+money(Math.abs(s.measured_eur-s.planned_eur))+" · "+(s.measured_eur>s.planned_eur?tr("lager in het proefplan","lower in the trial plan"):tr("hoger in het proefplan","higher in the trial plan"))}</small>
        </button>)}
      </div>}
      {sessions.length>4 && !one && <div className="ride-between">
        <button disabled={!start} onClick={()=>setOffset(start-4)}>{tr("Nieuwer","Newer")}</button>
        <small>{1+start/4} / {Math.ceil(sessions.length/4)}</small>
        <button disabled={start+4>=sessions.length} onClick={()=>setOffset(start+4)}>{tr("Ouder","Older")}</button>
      </div>}
      {sessions.length>0 && <select aria-label={tr("Vertrek","Departure")} value={one?.departure??""} onChange={e=>choose(e.target.value)}>
        <option value="">{tr("Recente vertrekken","Recent departures")}</option>
        {sessions.map(s=><option key={s.departure} value={s.departure}>{when(s.departure)} · {s.target}% {s.reason?"(—)":""}</option>)}
      </select>}
      {one && <div className="trial-result" aria-live="polite">
      <strong>{when(one.departure)} · {tr("doel","target")} {one.target}%</strong>
      {one.matched && p.declared && data.time_zone && Date.parse(one.departure)<=Date.now() &&
        <ReviewButton departure={one.departure} zone={data.time_zone}/>}
      {one.departure_status && <span>{departureLabel(one.departure_status)}</span>}
      {!one.departure_status && !one.reached && <span>{tr("Vertrekdoel niet bevestigd","Departure target unconfirmed")}</span>}
      {one.level_pct!=null && <small>{one.start_pct!=null && one.start_pct+"% → "}{one.level_pct}%
        {one.level_at && " · "+when(one.level_at)}{one.active_w!=null?" · "+kw(one.active_w):""}</small>}
      {one.reached && Date.parse(one.reached)<=Date.now() && <span>{Date.parse(one.reached)>Date.parse(one.departure)
        ? tr("Pas na vertrek bevestigd","First confirmed after departure")
        : one.departure_status ? tr("Eerst bevestigd","First confirmed") : tr("Doel op tijd bevestigd","Target confirmed in time")} · {when(one.reached)}</span>}
      </div>}

      {rows.length>0 && <>
        <strong className="trial-total">{tr("Simulatie · ","Simulation · ")}{!diff?tr("Gelijke kosten","Same cost"):money(Math.abs(diff))+" "+(diff>0?tr("lager in het proefplan","lower in the trial plan"):tr("hoger in het proefplan","higher in the trial plan"))}</strong>
        <small>{tr("Huis en auto samen. Het verschil telt niet mee als besparing.","Home and car combined. This difference is not counted as savings.")}</small>
        {!one && <div>{tr("EMS was in de simulatie goedkoper bij ","In simulation EMS was cheaper for ")}{wins} / {comparable.length} {tr("vertrekken.","departures.")}</div>}
        {one?.efficiency_pct!=null && <small>{tr("Geschat laadrendement","Estimated charging efficiency")} · {one.efficiency_pct}%</small>}
        {one && one.start ? <Moments key={one.departure} row={one} when={when}/> : <>
        <Amount label={tr("Gemeten","Measured")} value={tibber} max={max}/>
        <Amount label={tr("Proefplan","Trial plan")} value={ems} max={max}/></>}
        <details><summary>{tr("Hoe berekend?","How is this calculated?")}</summary>
          <p>{tr("Geschatte stroomkosten van het hele huis, inclusief teruglevering. Alleen de laadtijden veranderen. Dezelfde tarieven en gemeten thuisbatterij. Slim laden is door jou opgegeven.","Estimated whole-home cost including exports. Only charging times change. Same tariffs and measured home battery. Smart Charging is self-reported.")}</p>
          <p>{tr("We vergelijken de laadtijden bij evenveel energie. Tot 5% verschil schalen we de grootste laadbeurt terug. De thuisbatterij zou in werkelijkheid anders kunnen reageren.", "We compare timing at equal energy. For differences up to 5%, we scale down the larger charge. The home battery might respond differently in practice.")}</p>
          <p>{tr("Dit is een schatting zonder vaste kosten of ERE. Het verschil is geen gerealiseerde besparing.","Estimate excluding fixed fees and ERE. The difference is not a realized saving.")}</p>
          {rows.map(r=><div key={r.departure}><b>{when(r.departure)} · {r.target}%</b>
            <div>{tr("Vergelijkingsbasis","Compared volume")} · {kwh(r.measured_kwh==null || r.planned_kwh==null?null:Math.min(r.measured_kwh,r.planned_kwh))}</div>
            <div>{tr("Gemeten","Measured")} · {kwh(r.measured_kwh)} · ☀ {kwh(r.measured_solar)}</div>
            <div>{tr("Proefplan","Trial plan")} · {kwh(r.planned_kwh)} · ☀ {kwh(r.planned_solar)}</div>
            {r.measured_start&&r.planned_start&&<small>Start · {tr("Gemeten","Measured")} {when(r.measured_start)} · {tr("Proefplan","Trial plan")} {when(r.planned_start)}</small>}
          </div>)}
        </details>
      </>}
      {one && !one.reason && !rows.length && <p>{tr("Niet meegeteld. De kosten zijn nog niet compleet.","Excluded. Cost data is incomplete.")}</p>}
      {one?.reason && <p>{tr("Niet meegeteld. ","Excluded. ")}{reason(one.reason)} {one.reason==="energy" && tr("Gemeten ","Measured ")+kwh(one.measured_kwh)+" · EMS "+kwh(one.planned_kwh)}</p>}
      {one?.reason && <button onClick={()=>setTab(2)}>{tr("Controleer metingen","Check readings")}</button>}
      {one?.assumptions && <small>{one.assumptions.personal?tr("Plan met eigen profiel","Plan with personal profile"):tr("Plan met instellingen","Plan with configured values")} · {kw(one.assumptions.assumed_w)} · {one.assumptions.efficiency.toLocaleString(locale(),{style:"percent",maximumFractionDigits:1})}</small>}
      {one && data.charging_costs && <Reward row={one}/>}
      {p.declared && sessions.length>0 && <small>{comparable.length} {tr("van","of")} {sessions.length} {tr("vergeleken","compared")} · {sessions.length-comparable.length} {tr("uitgesloten","excluded")}</small>}
    </>}
    {!p.capture && (!p.declared || tab!==0 || !page) && (!links||!p.declared||p.profile) && <small role="status">{needed}</small>}
  </section>;
}

type Clock = (s:string)=>string;
function Choices({labels,index,select}:{labels:string[];index:number;select:(i:number)=>void}) {
  return <div className="trial-options">{labels.map((label,i)=>
    <button type="button" key={label} aria-pressed={i===index} onClick={()=>select(i)}>{label}</button>)}</div>;
}

function Bands({start,end,series,when}:{start:string;end:string;series:[string,Span[]][];when:Clock}) {
  const origin=Date.parse(start), range=Date.parse(end)-origin;
  if (!(range>0)) return null;
  const pos=(ts:string)=>Math.min(100,Math.max(0,100*(Date.parse(ts)-origin)/range));
  return <div className="trial-bands" aria-hidden="true">
    {series.map(([label,windows])=><div key={label}><b>{label}</b><div>{windows.map((w,i)=>
      <i key={i} className={w.solar?"sun":""} style={{left:pos(w.start)+"%",width:pos(w.end)-pos(w.start)+"%"}}/>)}</div></div>)}
    <small className="ride-between"><span>{when(start)}</span><span>{when(end)}</span></small>
    {series.some(([,windows])=>windows.some(w=>w.solar)) && <small>{tr("Geel · volledig op eigen zon","Yellow · entirely solar")}</small>}
  </div>;
}
function periods(items:Span[],when:Clock) {
  return items.map(w=>when(w.start)+" – "+when(w.end)+(w.solar?" ☀":"")).join(" · ") || "—";
}
function Moments({row:r,when}:{row:Session;when:Clock}) {
  const [focus,setFocus]=useState(0);
  const a=r.measured_windows, b=r.planned_windows;
  return <>
    <small>{tr("Schatting voor huis en auto bij","Estimated home and car cost for")} {kwh(Math.min(r.measured_kwh!,r.planned_kwh!))}</small>
    {a && b && <Bands start={r.start!} end={r.departure} series={[[tr("Gemeten","Measured"),a],[tr("Proefplan","Trial plan"),b]]} when={when}/>}
    <table className="trial-metrics"><thead><tr><td/><th>{tr("Gemeten","Measured")}</th><th>{tr("Proefplan","Trial plan")}</th></tr></thead><tbody>
      <tr><th>Start</th><td>{r.measured_start?when(r.measured_start):"—"}</td><td>{r.planned_start?when(r.planned_start):"—"}</td></tr>
      <tr><th>{tr("Eigen zon","Solar")}</th><td>{kwh(r.measured_solar)}</td><td>{kwh(r.planned_solar)}</td></tr>
      <tr><th>{tr("Huis + auto","Home + car")}</th><td>{money(r.measured_eur!)}</td><td>{money(r.planned_eur!)}</td></tr>
    </tbody></table>
    <Choices labels={[tr("Waarom","Why"),tr("Tijden","Times"),tr("Kosten","Costs")]} index={focus} select={setFocus}/>
    {focus===0 ? <p>{tr("EMS kiest vooraf de voordeligste uren met ruimte voor de auto. Eigen zon telt mee tegen de prijs die je anders voor teruglevering krijgt.","EMS picks the cheapest available hours in advance. Solar is valued at the export income you give up.")}</p>
      : focus===1 ? <p>{tr("Gemeten","Measured")} · {periods(a??[],when)}<br/>{tr("Proefplan","Trial plan")} · {periods(b??[],when)}</p>
      : <p>{tr("We rekenen per kwartier met dezelfde stroomprijzen en hetzelfde verbruik in huis. Alleen het laadmoment verandert.","We use the same prices and household demand each quarter hour. Only the charging times change.")}</p>}
  </>;
}

function Preview({plan:p,when}:{plan:Active;when:Clock}) {
  const [sun,change]=useState(100);
  const options=[...p.scenarios].sort((a,b)=>a.sun_pct-b.sun_pct);
  const s=options.find(v=>v.sun_pct===sun);
  return <>
    <strong>{p.restored?tr("Proef hervat","Trial resumed"):tr("Plan vastgelegd","Plan saved")} · {when(p.start)}</strong>
    <div>{p.soc}% → {p.target}% · {when(p.departure)}</div>
    {p.reached && <small>{tr("Eerst bevestigd","First confirmed")} · {when(p.reached)}</small>}
    {!s && <p>{tr("Zonverwachting niet beschikbaar.","Solar forecast unavailable.")}</p>}
    {s && <>
      <strong>{tr("Zo zou EMS laden","How EMS would charge")}</strong>
      <Bands start={p.start} end={p.departure} series={[["EMS",s.windows]]} when={when}/>
      <small>{periods(s.windows,when)}</small>
      <div className="ride-between"><span>{tr("Eigen zon","Solar")} · {kwh(s.solar_kwh)}</span><span>{tr("Net","Grid")} · {kwh(s.grid_kwh)}</span></div>
      {s.complete ? <strong>{tr("Geschatte laadkosten","Estimated charging cost")} · {s.cost_eur==null?"—":money(s.cost_eur)}</strong> :
        <strong>{tr("Doel niet haalbaar in dit scenario","Target out of reach in this scenario")}</strong>}
      <div className="trial-note">
        <b>{tr("Hoeveel van de verwachte zon?","How much of the solar forecast?")}</b>
        <Choices labels={options.map(o=>o.sun_pct+"%")} index={options.indexOf(s)} select={i=>change(options[i].sun_pct)}/>
        <small>{tr("Opwek","Generation")} {kwh(s.generation_kwh)} · {tr("naar huis","home")} {kwh(s.home_kwh)} · {tr("naar thuisaccu","home battery")} {kwh(s.battery_kwh)}</small>
        {sun!==100 && <><p>{tr("Rekenvoorbeeld. Het opgeslagen plan blijft gelijk.","What-if only. The saved plan stays unchanged.")}</p>
          <button onClick={()=>change(100)}>{tr("Terug naar het vaste plan","Back to saved plan")}</button></>}
      </div>
    </>}
  </>;
}

function Meters({row:r,when,label}:{row:Session;when:Clock;label?:string}) {
  const bill=r.receipt;
  return <div className="trial-note">
    <strong>{tr("Vertrek","Departure")} · {when(r.departure)}</strong>
    {r.level_pct!=null && r.level_at && <small>{r.level_pct}% · {when(r.level_at)}</small>}
    {r.restored && <small>{tr("Hervat na herstart","Resumed after restart")}</small>}
    <div className="ride-between">{label??tr("Laadpaal","Charger")}<b>{kwh(r.charger_kwh??null)}</b></div>
    <div className="ride-between">HomeWizard EV<b>{kwh(r.measured_kwh)}</b></div>
    {bill && <div className="ride-between">Joulo · {bill.transactions} {tr("registraties","records")}<b>{kwh(bill.joulo_wh==null?null:bill.joulo_wh/1000)}</b></div>}
    {r.efficiency_pct!=null && <small>{tr("Laadrendement op basis van accustand en capaciteit","Efficiency from battery readings and capacity")} ≈ {r.efficiency_pct}%</small>}
    <small>{r.reason?reason(r.reason):tr("De twee meters bevestigen dezelfde laadbeurt. We tellen ze één keer mee.","Both meters confirm the same charge. We count it once.")}</small>
    {bill && <Reward row={r}/>}
  </div>;
}

function Reward({row:r}:{row:Session}) {
  const b=r.receipt;
  return <div className="trial-note"><b>Joulo · ERE</b>
    {b?.fee!=null ? <>
      <div className="ride-between">{tr("Geschatte vergoeding","Estimated reward")}<b>{money(b.fee/100)}</b></div>
      {b.cost!=null && <div className="ride-between">{tr("Netto laadkosten","Net charging cost")}<b>{money((b.cost-b.fee)/100)}</b></div>}
      <small>{tr("Alleen voor de echte laadbeurt. Staat los van de vergelijking.","Actual charge only. Separate from the comparison.")}</small>
    </> : <small>{b?.state==="mismatch"||b?.state==="ambiguous"?tr("Registratie wijkt af.","Records disagree."):tr("Nog geen bevestigde vergoeding.","No confirmed reward yet.")}</small>}
  </div>;
}
