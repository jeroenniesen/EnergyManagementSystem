import { reason } from "./trialReason";
import { useState } from "react";
import { apiFetch } from "./auth";
import { locale, tr } from "./i18n";
import type { Parallel } from "./CarTrial";
import { CustomRide } from "./PersonalArt";
import vehicle from "./vehicle.svg?raw";
import "./vehicle.css";
import "./smartCharging.css";

// The mounted trip scene already owns the unprefixed SVG ids.
const reviewVehicle = vehicle.replace(/(id="|url\(#|href="#)([\w-]+)/g, "$1ic-$2");
type Profile = NonNullable<Parallel["profile"]>;
type Page = "home" | "cost" | "profile" | "departure" | "export";
const euros = (c: number) => (c / 100).toLocaleString(locale(), { style: "currency", currency: "EUR" });

function revisionReason(key: string) {
  if (key === "limit") return tr("Onvoldoende ruimte binnen de laad- of netlimiet.", "Insufficient charging or grid capacity.");
  if (key === "battery") return tr("Het laden botst met het thuisaccuplan.", "Charging conflicts with the home battery plan.");
  return reason(key);
}

function Download({profile: p}: {profile: Profile}) {
  const [status, set] = useState<"idle"|"busy"|"failed"|"sent">("idle");
  async function download() {
    set("busy");
    try {
      const response = await apiFetch("/api/car/trial-export", {cache: "no-store"});
      if (!response.ok || response.headers.get("content-type") !== "application/zip") throw Error();
      const zip = await response.blob();
      if (!zip.size) throw Error();
      const link = document.createElement("a");
      link.download = "EMS-laadproef.zip";
      link.href = URL.createObjectURL(zip);
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(link.href), 30000);
      set("sent");
    } catch { set("failed"); }
  }
  return <>
    <p>{p.days} {tr("dagen · alles in één ZIP","days · one ZIP file")}</p>
    <div><b>CSV</b> · {p.sessions} {tr("laadbeurten","sessions")} · {p.departures} {tr("vertrekken","departures")}<br/>
      <small>{tr("Inclusief beschikbare kwartiermetingen en tarieven.","Includes available interval readings and rates.")}</small></div>
    <div><b>JSON</b> · {tr("Proefplannen en uitkomsten","Trial plans and results")}<br/>
      <b>TXT</b> · {tr("Leeswijzer","Reading guide")}</div>
    <small>{tr("Laadtijden en verbruik kunnen laten zien wanneer je thuis bent. Deel bewust.","Charging times and usage can reveal when you are home. Share with care.")}</small>
    <button className="smart-primary" type="button" disabled={status==="busy"} onClick={download}>
      {status==="busy" ? tr("ZIP maken…","Preparing ZIP…") : tr("Download ZIP","Download ZIP")}</button>
    <span role="status">{status==="failed" ? tr("Download mislukt. Controleer je verbinding en toegang en probeer opnieuw.","Download failed. Check your connection and permissions and try again.") :
      status==="sent" ? tr("Download gestart.","Download started.") : ""}</span>
  </>;
}

function Counter({label, count, goal, onClick}: {label:string; count:number; goal:number; onClick:()=>void}) {
  return <button type="button" className="smart-counter" onClick={onClick}>
    <span className="ride-between">{label}<b>{count} / {goal} ›</b></span>
    <span className="smart-track" aria-hidden>{Array.from({length: Math.min(goal, 30)}, (_,i) =>
      <i key={i} className={count>i?"filled":""}/>)}</span>
  </button>;
}

function Learning({trial, profile}: {trial:Parallel; profile:Profile}) {
  const info = trial.learning;
  if (!info) return null;
  const lang = locale().startsWith("nl") ? "nl" : "en";
  const paired = profile.evaluation ? profile.evaluation.candidate?.count ?? 0 : null;
  return <div className="smart-learning">
    {info.setup && <div><b>{info.setup.summary[lang]}</b><p>{info.setup.guide[lang]}</p></div>}
    {profile.scope_known!==false && paired!=null && <div className="ride-between">
      <span>{tr("Vertrekken met beide plannen","Departures with both plans")}</span>
      <b>{paired} / {profile.review_minimum}</b>
    </div>}
    {info.last && info.missed>0 && <details>
      <summary>{tr("Laadstarts zonder beide plannen","Starts without both plans")} · {info.missed}</summary>
      <p>{tr("Laatste reden","Last reason")} · {info.last.summary[lang]}</p>
      <small>{tr("Laatste 28 dagen. Een vertrek kan wel meetellen voor het oorspronkelijke plan.",
        "Last 28 days. A departure can still count towards the original plan.")}</small>
    </details>}
    {info.nightly && <small>{tr("Elke nacht vol blijft aan.","Full every night stays on.")}</small>}
  </div>;
}

export function SmartCharging({trial, profile:p, readings}: {trial:Parallel; profile:Profile; readings:()=>void}) {
  const [current, show] = useState<Page>("home");
  const page = p.scope_known===false && current!=="export" ? "home" : current;
  const r = p.evaluation;
  const candidate = r?.candidate;
  const known = p.scope_known !== false;
  const delta = known && r && r.compared>0 && r.measured_cents!=null && r.planned_cents!=null ?
    r.measured_cents-r.planned_cents : null;
  const guide=trial.capture?.guide[locale().startsWith("nl")?"nl":"en"];
  const missed = ["unseen","started","ended"].includes(trial.capture?.code??"");
  const heading = !known ? tr("Vergelijking gepauzeerd","Comparison paused") :
    trial.tracking ? trial.capture?.summary[locale().startsWith("nl")?"nl":"en"] ?? tr("Proefplan vastgelegd","Trial plan saved") :
    missed ? tr("Laden al begonnen","Charging already started") : tr("We leren je auto kennen","Learning about your car");
  const count = (name:string, value:number|string) => <div className="ride-between"><span>{name}</span><b>{value}</b></div>;
  const departure = tr("Vergelijkbare vertrekken","Comparable departures");
  const samples = tr("Profielmetingen","Profile readings");
  return <section className="smart" aria-label={tr("Hoe slim laden we?","How smart is our charging?")}>
    <div className="ride-between"><small>{tr("Tibber regelt het laden","Tibber controls charging")}</small>
      {trial.export_available && <button type="button" aria-expanded={page==="export"} onClick={()=>show(page==="export"?"home":"export")}>
        {tr("Exporteer","Export")} ↑</button>}</div>
    <div className="ride">
      <div className="ride-hero">
        <div className="ride-between"><h3>{tr("Hoe slim laden we?","How smart is our charging?")}</h3><small>{p.days} {tr("dagen","days")}</small></div>
        {delta!==null && <small className="smart-estimate">{tr("Simulatie","Simulation")}</small>}
        <strong className={delta===null?"":delta>0?"lower":delta<0?"higher":""}>
          {delta===null ? heading : delta===0 ? tr("Gelijke kosten","Same cost") :
            euros(Math.abs(delta)) + (delta>0 ? tr(" lager"," less") : tr(" hoger"," more"))}</strong>
        <p>{delta!==null ? tr("Geschatte netkosten voor huis en auto als je het EMS-plan had gevolgd.","Estimated grid costs for home and car if you had followed the EMS plan.") :
          !known ? tr("We kunnen je auto en laadpaal nog niet aan dezelfde installatie koppelen.","We cannot yet match your car and charger to this installation.") :
          guide ?? tr("Alleen plannen van vóór het laden tellen mee.","Only plans saved before charging count.")}</p>
        <div className="scene" data-sky="night" aria-hidden><CustomRide original={reviewVehicle}/></div>
      </div>
      <div className="ride-track smart-content" aria-live="polite">
        {page!=="home" && <button type="button" className="smart-back" onClick={()=>show("home")}>‹ {tr("Terug","Back")}</button>}
        {page==="home" && <>
          <h3>{!known ? tr("Controleer je koppelingen","Check your connections") : p.review && delta!==null ?
            tr("Oorspronkelijk plan klaar voor beoordeling","Original plan ready for review") : delta===null ? tr("Nog aan het meten","Collecting readings") :
            tr("Voorlopige vergelijking","Preliminary comparison")}</h3>
          <Learning trial={trial} profile={p}/>
          {r && delta!==null && <p>{tr("Proefplan goedkoper bij ","Trial cheaper for ")}{r.cheaper} / {r.compared} {tr("vertrekken","departures")} · {r.dearer}× {tr("duurder","more expensive")}</p>}
          {trial.diagnosis==="meters" && <p>{tr("Drie vertrekken zonder betrouwbare vergelijking. Controleer of de autometer alleen de laadpaal meet.","Three departures without a reliable comparison. Check that the EV meter covers only the charger.")}</p>}
          {trial.diagnosis==="departure" && <p>{tr("Bij drie vertrekken ontbrak een recente accustand. Controleer de autobron bij Auto en laden.","Three departures lacked a recent battery level. Check the source in Car and charging.")}</p>}
          {trial.diagnosis==="short" && <p>{tr("De laatste drie laadbeurten waren te kort om van te leren. Een volgende lading van minstens 10 procentpunt kan helpen.","The last three top-ups were too small for learning. A future charge of at least 10 percentage points can help.")}</p>}
          {trial.diagnosis==="setup" && delta!==null && guide && <p>{guide}</p>}
          {known && p.review && delta!==null && <small>{tr("EMS neemt het laden niet automatisch over.","EMS will not take over charging automatically.")}</small>}
          {known && <>
            <Counter label={departure} count={p.comparable} goal={p.review_minimum} onClick={()=>show("departure")}/>
            <Counter label={samples} count={p.samples} goal={p.minimum} onClick={()=>show("profile")}/>
          </>}
          <button type="button" className="smart-primary" onClick={()=>delta!==null ? show("cost") : readings()}>
            {delta!==null ? tr("Vergelijk de kosten","Compare costs") : tr("Bekijk meetgegevens","View readings")} →</button>
        </>}
        {page==="departure" && <>
          <h3>{tr("Laatste meting vóór vertrek","Last reading before departure")}</h3>
          {r && <>{count(tr("Doel bevestigd","Target confirmed"),r.confirmed)}
            {count(tr("Meting onder doel","Reading below target"),r.below)}{count(tr("Onbekend","Unknown"),r.unknown)}</>}
          <h3>{tr("Kostenvergelijking","Cost comparison")}</h3>
          {count(tr("Meegeteld","Included"),p.comparable)}
          {count(tr("Uitgesloten","Excluded"),p.departures-p.comparable)}
          {r && Object.entries(r.excluded).filter(([,n])=>n>0).map(([key,n])=><small key={key}>{n} × {reason(key)}</small>)}
          <small>{tr("We kijken naar de laatste 15 minuten. Na een lage meting kan de auto nog hebben bijgeladen.","We use the final 15 minutes. The car may have continued charging after a low reading.")}</small>
          <button type="button" onClick={readings}>{tr("Bekijk meetgegevens","View readings")} ›</button>
        </>}
        {page==="profile" && <>
          <h3>{samples}</h3>
          {count(tr("Afgeronde laadbeurten","Completed sessions"),p.sessions)}
          {count(tr("Bruikbare metingen","Usable readings"),p.samples)}
          {p.learned && p.active_w!=null && p.efficiency_pct!=null && <>
            {count(tr("Typisch laadvermogen","Typical charging power"), (p.active_w/1000).toLocaleString(locale(),{maximumFractionDigits:1})+" kW")}
            {count(tr("Geschat laadverlies","Estimated charging loss"), (100-p.efficiency_pct).toLocaleString(locale(),{maximumFractionDigits:1})+"%")}
          </>}
          <p>{tr("Een vergelijkbaar vertrek met minstens 10 procentpunt extra lading, voldoende actieve laadtijd en een betrouwbaar rendement.","A comparable departure with at least 10 percentage points gained, sufficient active charging and reliable efficiency.")}</p>
          <button type="button" onClick={readings}>{tr("Bekijk meetgegevens","View readings")} ›</button>
        </>}
        {page==="cost" && delta===null && <p>{tr("Nog geen kostenvergelijking","No cost comparison yet")}</p>}
        {page==="cost" && r && delta!==null && <>
          <h3>{tr("Netkosten","Grid costs")}</h3>
          {count(tr("Gemeten laadpatroon","Measured charging"),euros(r.measured_cents!))}
          {count(tr("EMS-proefplan","EMS trial plan"),euros(r.planned_cents!))}
          {candidate && <details className="smart-comparison">
            <summary>{tr("Nieuwe laadplanning","New charging plan")} · {candidate.count} / {r.compared}</summary>
            <strong>{p.learned && candidate.count>=p.review_minimum
              ? tr("Genoeg metingen voor beoordeling","Enough readings for review")
              : tr("Nog aan het meten","Collecting readings")}</strong>
            <small>{tr("Voor beoordeling","For review")} · {p.minimum} {tr("profielmetingen","profile readings")} · {p.review_minimum} {tr("ritten met beide plannen","trips with both plans")}</small>
            <small>{tr("Alleen dezelfde ritten, bij gelijk laadvolume. Tibber regelt het laden.","Same departures and charge volume only. Tibber still controls charging.")}</small>
            {candidate.count>0 && candidate.measured!=null && candidate.initial!=null && candidate.trial!=null && <>
              {count(tr("Gemeten onder Tibber","Measured under Tibber"),euros(candidate.measured))}
              {count(tr("Oorspronkelijk EMS-plan","Original EMS plan"),euros(candidate.initial))}
              {count(tr("Nieuwe simulatie","New simulation"),euros(candidate.trial))}
              {candidate.measured_solar_wh!=null && candidate.solar_wh!=null &&
                count(tr("Eigen zon · gemeten → nieuw","Own solar · measured → new"),
                  [candidate.measured_solar_wh,candidate.solar_wh].map(v=>(v/1000).toLocaleString(locale(),{maximumFractionDigits:2})).join(" → ")+" kWh")}
              <small>{tr("Nieuw tegenover gemeten","New vs measured")} · {candidate.cheaper}× {tr("goedkoper","cheaper")} · {candidate.dearer}× {tr("duurder","dearer")}</small>
            </>}
            {Object.entries(candidate.excluded).map(([key,n])=>
              <small key={key}>{n} × {key==="missing"?tr("Geen nieuwe simulatie","No new simulation"):revisionReason(key)}</small>)}
          </details>}
          {r.rolling && <>
            <h3>{tr("Effect van bijsturen","Effect of replanning")}</h3>
            <small>{r.rolling.count} {tr("vertrekken met beide plannen · gelijk huisverbruik","departures with both plans · same household demand")}</small>
            {r.rolling.measured != null && r.rolling.initial != null && r.rolling.revised != null && <>
              {count(tr("Gemeten","Measured"), euros(r.rolling.measured))}
              {count(tr("Oorspronkelijk","Original"), euros(r.rolling.initial))}
              {count(tr("Bijgesteld","Revised"), euros(r.rolling.revised))}
            </>}
            {Object.entries(r.rolling.excluded ?? {}).map(([key,n])=>
              <small key={key}>{tr("Bijsturing uitgesloten","Replanning excluded")} · {n} × {revisionReason(key)}</small>)}
          </>}
          <p>{tr("Simulatie bij gelijk laadvolume en hetzelfde overige huisverbruik, zonder ERE. Het Tibber-schema is onbekend.","Simulation for equal charge volumes and unchanged household demand, excluding ERE. The Tibber schedule is unknown.")}</p>
          <button type="button" onClick={()=>show("departure")}>{tr("Welke ritten tellen mee?","Which departures count?")} ›</button>
        </>}
        {page==="export" && (trial.export_available ? <Download profile={p}/> : <p>{tr("Ververs de laadgegevens.","Refresh charging data.")}</p>)}
      </div>
    </div>
  </section>;
}
