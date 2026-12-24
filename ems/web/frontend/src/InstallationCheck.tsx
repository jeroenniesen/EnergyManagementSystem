import { useEffect, useRef, useState } from "react";
import { locale, tr } from "./i18n";
import { Icon, type IconName } from "./icons";
import { CustomRide } from "./PersonalArt";
import vehicle from "./vehicle.svg?raw";
import { TrialProgress, type Parallel } from "./CarTrial";
import "./installationCheck.css";

type Copy = { nl: string; en: string };
type Fact = { label: Copy; value: Copy };
type Item = {
  id: string; status: "ok" | "warn" | "wait";
  title: Copy; summary: Copy; guide: Copy; facts: Fact[];
};
export type Check = {
  checked_at: string; valid_for: number; vehicle: Copy; connection: string; night: boolean;
  declared: boolean; circuit_unconfirmed?:boolean; metrics: Fact[]; departure: Copy | null; items: Item[];
  session?: Item; target: string; heading: Copy; hint: Copy;
};
const icons: Record<string, IconName> = {
  charger: "bolt", battery: "battery-level", meter: "grid", balance: "sliders",
  joulo: "euro", trial: "insights",
};
const copy = (s: Copy) => tr(s.nl, s.en);
// The journey and this dialog can coexist. Keep the SVG paint servers distinct.
const art = vehicle.replaceAll('id="', 'id="ic-').replaceAll('url(#', 'url(#ic-').replaceAll('href="#','href="#ic-');

function Status({item}: {item: Item}) {
  const ok = item.status === "ok";
  const warn = item.status === "warn";
  return <span className={"ic-mark " + item.status} role="img"
    aria-label={ok ? tr("Bevestigd", "Confirmed") : warn ? tr("Aandacht nodig", "Needs attention") : tr("In afwachting", "Pending")}>
    <Icon name={ok ? "check" : warn ? "alert" : "activity"}/>
  </span>;
}

function Overview({data, select}: {data: Check; select: (id: string)=>void}) {
  const target = data.target === "session" ? data.session : data.items.find(i=>i.id === data.target);
  const connected = ["connected", "charging"].includes(data.connection);
  return <div className="ic-overview">
    <section className="ride ic-hero">
      <div className="ride-between"><h3>{copy(data.vehicle)}</h3>
        <span className="ic-state">{copy(data.items[0].summary)}</span></div>
      <div className={"scene" + (data.connection === "charging" ? " running" : connected ? "" : " off")}
        data-sky={data.night ? "night" : "day"} ><CustomRide original={art}/></div>
      <div className="ic-metrics">{data.metrics.map((m,i)=><div key={m.label.en}>
        {copy(m.label)}{i===2 && data.departure && " · " + copy(data.departure)}
        <strong>{copy(m.value)}</strong>
      </div>)}</div>
    </section>
    <section className="ic-panel">
      <small>{data.declared ? tr("Opgegeven laadregelaar · Tibber", "Selected charging service · Tibber") : tr("EMS leest alleen mee", "EMS monitors only")}</small>
      <h3>{copy(data.heading)}</h3><p>{copy(data.hint)}</p>
      {target && <button className="ic-action" onClick={()=>select(target.id)}>
        {tr("Bekijk", "View")} · {copy(target.title)} <Icon name="next"/>
      </button>}
    </section>
  </div>;
}

export function InstallationCheck({data,parallel,refresh}: {data?: Check; parallel?: Parallel; refresh: ()=>void}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [open, show] = useState(false);
  const [expired, expire] = useState(false);
  const [selected, select] = useState("");
  const focus = useRef<HTMLHeadingElement>(null);
  useEffect(()=>{
    expire(false);
    if (!data) return;
    const id = setTimeout(()=>expire(true), data.valid_for*1000);
    return ()=>clearTimeout(id);
  },[data]);
  useEffect(()=>{
    if (open) dialog.current?.showModal();
  },[open]);
  useEffect(()=>{
    if (open && focus.current) {
      focus.current.focus({preventScroll:true});
      dialog.current?.scrollTo(0,0);
    }
  },[selected,open]);
  if (!data && !open) return null;
  const title = tr("Installatiecheck", "Installation check");
  const item = selected === "session" ? data?.session : data?.items.find(i=>i.id===selected);
  const next = data?.items.find((_,i)=>i>0 && data.items[i-1]===item);
  const count = data?.items.filter(i=>i.status==="ok").length;
  const capture=parallel?.declared && parallel.capture;
  const issue=data?.items.find(i=>i.status==="warn" && i.id!=="trial")
    ?? data?.items.find(i=>i.id==="balance" && data.circuit_unconfirmed);
  return <>
    <div className={capture?"ic-capture":undefined}>
    {capture && <div>
      {expired ? <small>{tr("Vernieuw de installatiecheck voor de actuele status.","Refresh the installation check for current readings.")}</small> :
        <div role="status"><strong>{copy(capture.summary)}</strong>
          <div>{copy(capture.guide)}</div>
          {issue && <small>{copy(issue.summary)}</small>}
        </div>}
      {parallel.profile && <TrialProgress p={parallel.profile}/>}
    </div>}
    <button className="ic-open" onClick={()=>{select(""); show(true); refresh();}}>
      <Icon name="check"/> {title} <Icon name="next"/>
    </button>
    </div>
    <dialog ref={dialog} className="ic-dialog" aria-labelledby="ic-title" onClose={()=>show(false)}>
      <div className="ic-header">
        <button onClick={()=>dialog.current?.close()} aria-label={tr("Sluiten","Close")}>×</button>
        <h2 id="ic-title">{title}</h2>
        <button onClick={refresh} aria-label={tr("Vernieuwen","Refresh")}><Icon name="activity"/><span>{tr("Vernieuwen","Refresh")}</span></button>
      </div>
      {open && (data && !expired ? <>
        <div className={"ic-grid"+(item?" ic-selected":"")}>
          <Overview data={data} select={select}/>
          <section className="ic-panel ic-list">
            {item ? <>
              <button onClick={()=>select("")}>‹ {tr("Alle controles","All checks")}</button>
              <h3 ref={focus} tabIndex={-1}><Status item={item}/> {copy(item.title)}</h3>
              <strong>{copy(item.summary)}</strong><p>{copy(item.guide)}</p>
              <dl>{item.facts.map((f,i)=><div key={i}><dt>{copy(f.label)}</dt><dd>{copy(f.value)}</dd></div>)}</dl>
              {data.session && selected !== "session" && <button className="ic-action" onClick={()=>select("session")}>
                {copy(data.session.title)} <Icon name="next"/>
              </button>}
              {next && selected !== "session" && <button className="ic-action" onClick={()=>select(next.id)}>{copy(next.title)} <Icon name="next"/></button>}
            </> : <>
              <div className="ride-between"><h3 ref={focus} tabIndex={-1}>{tr("Jouw installatie","Your setup")}</h3>
                <span>{count} {tr("van","of")} {data.items.length} {tr("bevestigd","confirmed")}</span></div>
              {data.items.map(i=><button key={i.id} className="ic-row" onClick={()=>select(i.id)}>
                <span className="ic-icon"><Icon name={icons[i.id] ?? "car"}/></span>
                <span><strong>{copy(i.title)}</strong>{copy(i.summary)}</span>
                <Status item={i}/><Icon name="next"/>
              </button>)}
            </>}
          </section>
        </div>
        <footer>{tr("Laatste controle","Last check")} {new Date(data.checked_at).toLocaleTimeString(locale(),{hour:"2-digit",minute:"2-digit",second:"2-digit"})} · {tr("EMS leest alleen mee", "EMS monitors only")}</footer>
      </> : <p role="status">{tr("Geen actuele gegevens. Vernieuw de controle.", "No current readings. Refresh the check.")}</p>)}
    </dialog>
  </>;
}
