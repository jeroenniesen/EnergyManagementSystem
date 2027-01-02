import type { Report } from "./reportTypes";
import { SharedHouse } from "./PersonalArt";
import { useEffect, useRef, useState } from "react";
import { apiFetch } from "./auth";
import { locale, tr } from "./i18n";
import { batteryPercent, eur } from "./format";
import { power } from "./EnergyHome";
import { confirmedTrips, homeDate, homeHour, homeWeek, homeZone, type WeekDay } from "./homeWeek";
import type { CarPlanResp } from "./CarCard";
import { departureTitle, readiness } from "./departureStatus";
import { useReadingAge } from "./ChargerCard";
import { Icon, type IconName } from "./icons";
import day from "./assets/home/day.webp";
import night from "./assets/home/night.webp";
import "./homeGuide.css";
import { ReviewButton } from "./ReviewButton";

export type GuidePage = "start" | "roles" | "today" | "help" | "week";
type Props = {
  report?:Report|null;
  page: GuidePage; change: (page: GuidePage | null) => void;
  car?: CarPlanResp; grid?: number | null; battery?: number | null; solar?: number | null;
  soc?: number | null; dryRun: boolean; manual: boolean; siteZone?: string;
  settings?: (vehicle: boolean) => void; openCar: () => void;
};

function Row({icon, title, detail}: {icon: IconName; title: string; detail: string}) {
  return <div className="guide-row"><Icon name={icon}/><div><b>{title}</b><p>{detail}</p></div></div>;
}

export function GuideWeek({days,car}: {days:WeekDay[]; car?:CarPlanResp}) {
  const w = homeWeek(days);
  const trips = confirmedTrips(car?.parallel,w.dates,car?.time_zone);
  const yes = trips.filter(t=>t.onTime).length;
  return <>
    <Row icon="grid" title={w.grid == null ? tr("Nog geen kosten bekend","No costs yet") :
      tr("Stroom van het net na teruglevering","Grid cost after exports")+" · "+eur(w.grid)}
      detail={w.count+"/7 "+tr("dagen met bedragen","days with amounts")+
        (w.provisional ? tr(" · voorlopig"," · provisional") : "")+
        (w.partial ? tr(". Alleen perioden met metingen én prijzen tellen mee.",". Only periods with readings and prices count.") : "")+
        (w.count < 7 ? tr(". Ontbrekende dagen tellen niet mee.",". Missing days are excluded.") : "")}/>
    {w.saved != null && <Row icon="euro" title={tr("Schatting","Estimate")+" · "+eur(Math.abs(w.saved))+" "+
      (w.saved < 0 ? tr("extra kosten","extra cost") : tr("bespaard","saved"))}
      detail={tr("Vergeleken met hetzelfde huis zonder thuisaccu. Teruglevering en slijtage tellen mee.",
        "Compared with the same home without a battery. Includes exports and wear.")}/>}
    {trips.length > 0 && <Row icon="car" title={tr("Op tijd bevestigd","Confirmed on time")+" · "+yes+"/"+trips.length}
      detail={tr("Zichtbare ritten · uitkomst onbekend","Visible trips · outcome unknown")+" · "+(trips.length-yes)}/>}
  </>;
}

function Week({car}:{car?:CarPlanResp}) {
  const [days, set] = useState<WeekDay[] | null>();
  const [attempt, retry] = useState(0);
  useEffect(()=>{
    const request = new AbortController();
    set(undefined);
    apiFetch("/api/finance?period=week&rolling=true",{signal:request.signal})
      .then(async r=>r.ok ? r.json() : null)
      .then(value=>{if(!request.signal.aborted)set(Array.isArray(value?.days) ? value.days : null);})
      .catch(()=>{if(!request.signal.aborted)set(null);});
    return ()=>request.abort();
  },[attempt]);
  if(days === undefined)return <p role="status">{tr("Week ophalen…","Loading week…")}</p>;
  if(days === null)return <><p role="status">{tr("Week niet beschikbaar.","Week unavailable.")}</p>
    <button onClick={()=>retry(n=>n+1)}>{tr("Opnieuw proberen","Retry")}</button></>;
  return <><GuideWeek days={days} car={car}/><ReviewButton/></>;
}

export default function HomeGuide({report,page,change,car,grid,battery,solar,soc,dryRun,manual,settings,openCar,siteZone}:Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(()=>{
    const node=dialog.current!;
    node.showModal();
    return ()=>node.close();
  },[]);
  const zone=homeZone(siteZone ?? car?.time_zone);
  const now=new Date();
  const peak=report?.series?.filter(slot=>{
    const start=new Date(slot.start);
    return slot.samples>0 && Number.isFinite(slot.house_kwh) && slot.house_kwh>0 &&
      +start+900000<=+now && homeDate(start,zone)===homeDate(now,zone);
  }).sort((a,b)=>b.house_kwh-a.house_kwh)[0];
  const hour=homeHour(zone,now);
  const evening=hour>=18 || hour<5;
  const morning=!evening && hour<12;
  const {fresh}=useReadingAge(car?.charger);
  const ready=car && readiness(car,fresh);
  const plan=car?.journey?.recommended;
  const tibber=car?.parallel?.declared;
  const vehicle=car?.tibber_vehicle;
  const fix=!!vehicle && ["expired","unlinked","authorization","changed","revoked"].includes(vehicle.status);
  const waiting=ready==="waiting";
  const issue=grid==null || battery==null;
  const names={start:tr("Start","Start"),roles:tr("Wie doet wat?","Who does what?"),today:tr("Vandaag","Today"),
    help:tr("Hulp","Help"),week:tr("Je week","Your week")};
  const titles={
    start:issue ? tr("We missen een meting","A reading is missing") : tr("Je netmeter en thuisaccu geven metingen door","Your grid meter and battery are reporting"),
    roles:tibber ? tr("Tibber ingesteld voor slim laden","Tibber selected for smart charging") : tr("Zo werkt je huis","How your home works"),
    today:evening ? tr("Klaar voor de nacht?","Ready for tonight?") : morning ? tr("Hoe begon je dag?","How was your morning?") : tr("Je stroom op dit moment","Your power right now"),
    help:fix ? tr("Controleer je Tibber-koppeling","Check your Tibber connection") : tr("Metingen controleren","Check readings"),
    week:tr("De afgelopen zeven dagen","The last seven days")
  };
  const time=(date:Date)=>date.toLocaleString(locale(),{weekday:"short",hour:"2-digit",minute:"2-digit",hourCycle:"h23",timeZone:zone});
  const last=morning ? confirmedTrips(car?.parallel,new Set([homeDate(now,zone)]),zone,now)[0] : null;
  const meter=<Row icon="grid" title={tr("Slimme meter","Smart meter")} detail={grid==null ? tr("Geen actuele meting","No recent reading") :
    (grid>0 ? tr("Teruglevering","Export") : tr("Afname","Import"))+" · "+power(Math.abs(grid))}/>;
  const pack=<Row icon="battery-level" title={tr("Thuisaccu","Home battery")} detail={battery==null ? tr("Geen actuele meting","No recent reading") :
    (soc!=null ? batteryPercent(soc)+" · " : "")+(battery>50 ? tr("Laadt","Charging") : battery< -50 ? tr("Levert stroom","Supplying power") : tr("In rust","Idle"))+" · "+power(Math.abs(battery))}/>;
  const schedule=car?.needs_schedule && !car.paused_for_away && !car.skip_today?.active;
  const trip=car && ready ? <Row icon="car" title={departureTitle(ready,car)}
    detail={plan ? tr("Doel","Target")+" · "+batteryPercent(plan.target_pct)+" · "+time(new Date(plan.ready_by)) :
      tr("Bekijk de bron bij Auto.","Check the source in Car.")}/> :
    schedule && <Row icon="car" title={tr("Nog geen vertrektijd","No departure time yet")}
      detail={tr("Kies bij Auto wanneer je wilt vertrekken.","Choose a departure time in Car.")}/>;
  const next=(dest:GuidePage,text:string)=> <button onClick={()=>change(dest)}>{text} ›</button>;
  return <dialog ref={dialog} className="home-guide" aria-labelledby="guide-title"
    onCancel={e=>{e.preventDefault();change(null);}}>
    <header><strong id="guide-title">{tr("Wegwijs in EMS","Getting to know EMS")}</strong>
      <button onClick={()=>change(null)}>{tr("Sluiten","Close")}</button></header>
    <nav aria-label={tr("Onderwerpen","Topics")}>{(Object.keys(names) as GuidePage[]).map(key=>
      <button key={key} aria-pressed={page===key} onClick={()=>change(key)}>{names[key]}</button>)}</nav>
    <div className="guide-layout">
      <div className="guide-scene"><h2 aria-live="polite">{titles[page]}</h2><SharedHouse fallback={evening ? night : day} night={evening}/></div>
      <div className="guide-content">
        {page==="start" && <>{meter}{pack}{trip}
          {issue || waiting || fix ? next("help",tr("Bekijk wat je kunt doen","See what to do")) : next("roles",names.roles)}</>}
        {page==="roles" && <>
          <Row icon="grid" title={tr("Slimme meter","Smart meter")} detail={tr("Meet wat je koopt en teruglevert.","Measures what you buy and export.")}/>
          <Row icon="battery-level" title={tr("Thuisaccu","Home battery")} detail={dryRun ? tr("EMS kijkt alleen mee.","EMS is observing only.") : manual ?
            tr("Je eigen instelling heeft voorrang.","Your override takes priority.") : tr("EMS plant wanneer de accu laadt en stroom levert.","EMS plans when to charge and supply power.")}/>
          {car && <Row icon="car" title={tr("Auto","Car")} detail={(tibber ? tr("Je beheert de laadtijden bij Tibber. ","Manage charging times in Tibber. ") : "")+
            tr("EMS geeft advies en bedient de laadpaal niet.","EMS advises without controlling the charger.")}/>}
          {car?.parallel?.balancing && <p>{tr("Volgens je instellingen bewaakt de laadpaal de stroomgrens.","Your settings indicate the charger manages the current limit.")}</p>}
          {next("today",names.today)}</>}
        {page==="today" && <>
          {peak&&<Row icon="grid" title={tr("Drukste gemeten kwartier","Busiest measured quarter hour")+" · "+time(new Date(peak.start))}
            detail={peak.house_kwh.toLocaleString(locale(),{maximumFractionDigits:3})+
              tr(" kWh in huis, zonder auto. Alleen gemeten kwartieren van vandaag tellen mee.",
                " kWh at home, excluding the car. Only measured intervals today count.")}/>}
          {last && <Row icon="car" title={batteryPercent(last.target)+" · "+time(last.departure)}
            detail={last.onTime ? tr("Op tijd bevestigd","Confirmed on time")+" · "+time(last.confirmed!) :
              last.confirmed ? tr("Pas later bevestigd","First confirmed later")+" · "+time(last.confirmed) : tr("Niet bevestigd","Unconfirmed")}/>}
          {evening && trip}
          {solar!=null && <Row icon="solar" title={tr("Zonnepanelen","Solar panels")} detail={power(Math.abs(solar))}/>}
          {pack}{meter}{!evening && trip}
          {car && <button onClick={openCar}>{tr("Bekijk Auto","Open Car")} ›</button>}
          {next("week",names.week)}</>}
        {page==="help" && <>
          {waiting || fix ? <Row icon="car" title={tr("Accustand auto","Car battery")} detail={fix ?
            tr("Controleer de toestemming voor de gekozen auto. Je vertrektijd blijft bewaard.","Check access for the selected car. Your departure time is kept.") :
            tr("Wacht op een nieuwe meting. Controleer bij vertrek de stand in de auto.","Wait for a new reading. Check the car before you leave.")}/> : null}
          {issue && <p>{tr("Controleer de voeding en netwerkverbinding van de apparatuur.","Check device power and network connections.")}</p>}
          {!issue && !waiting && !fix && <>{meter}{pack}{trip}</>}
          {settings ? <button onClick={()=>settings(!!vehicle && (waiting||fix))}>{vehicle && (waiting||fix) ? tr("Open de Tibber-koppeling","Open Tibber settings") : tr("Bekijk de installatie","View installation")} ›</button>
            : <p>{tr("Vraag de beheerder om hulp bij het wijzigen van koppelingen.","Ask your administrator to change connections.")}</p>}
          {next("today",tr("Terug naar vandaag","Back to today"))}</>}
        {page==="week" && <Week car={car}/>}
      </div>
    </div>
  </dialog>;
}
