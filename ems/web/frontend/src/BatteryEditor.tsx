import { useEffect, useRef, useState } from "react";
import { apiFetch } from "./auth";
import { tr } from "./i18n";
import { Icon, type IconName } from "./icons";
import type { OptionsProps } from "./BatteryOptions";
import night from "./assets/home/night.webp";
import "./batteryEditor.css";

const endpoint = "/api/battery-options";
const localizedModes = () => ({
  auto: ["auto", tr("Automatisch", "Automatic"), tr("Volg mijn seizoensstrategie", "Follow my seasonal strategy")],
  full: ["battery-level", tr("Elke nacht vol", "Full every night"), tr("Naar 100% om 07.00 uur", "Aim for 100% by 07:00")],
  self: ["solar", tr("Eigen stroom eerst", "Own power first"), tr("Geen geplande netlading", "No scheduled grid charging")],
  room: ["home", tr("Minder terugleveren", "Reduce export"), tr("Vannacht ruimte maken voor zon", "Make room for solar overnight")],
  safe: ["battery-tower", tr("Extra reserve", "Extra reserve"), tr("Een buffer voor de ochtend", "Keep a morning buffer")],
  trip: ["flag", tr("Vakantie", "Vacation"), tr("Tijdelijk lager verbruik", "Temporarily lower usage")],
  cheap: ["euro", tr("Goedkope stroom", "Cheap power"), tr("Laden onder mijn prijsgrens", "Charge below my price limit")],
} as const satisfies Record<string, readonly [IconName,string,string]>);
type Mode = keyof ReturnType<typeof localizedModes>;
type Choice = { mode: Mode; value: number };
type Saved = Choice & { reserve: number; advice: boolean };
type Point = { time: string; pct: number; price?: number; buy: boolean };
type Forecast = { state: string; points?: Point[]; pct?: number; soc?: number; target?: number; cost?: number; kwh?: number };
type Comparison = { nightly_full?:boolean; saved: Saved; active: Choice; revision: string; editable: boolean; trial: boolean;
  current: Forecast; preview: Forecast; watch: boolean; goal?: { pct: number; time: string };
  history: (Saved & {at: string})[] };
const money = (x: number) => x.toLocaleString(tr("nl-NL","en-IE"), {style:"currency",currency:"EUR"});
const same = (a: Saved, b: Saved) => a.mode === b.mode && a.value === b.value && a.advice === b.advice && a.reserve === b.reserve;
const copy = (p: Saved): Saved => ({mode:p.mode, value:p.value, advice:p.advice, reserve:p.reserve});
export function Graph({ points, current }: { points: Point[]; current?: Point[] }) {
  const [index, setIndex] = useState(points.length-1);
  const at = Math.min(points.length-1,index);
  const p = points[at];
  const x = (i: number) => 100*i/(points.length-1);
  const price = Math.max(.001,...points.map(t => Math.abs(t.price ?? 0)));
  const line = (series: Point[]) => series.map((t,i) => x(i)+","+(96-.89*t.pct)).join(" ");
  const compare = current?.length === points.length && current.every((t,i)=>t.time===points[i].time) && current.some((t,i) => t.pct !== points[i].pct);
  const action = at===points.length-1 ? tr("Einde nachtplan","End of night plan")
    : p.buy ? tr("Laden uit het net","Charging from the grid")
    : points[at+1].pct<p.pct ? tr("De accu levert stroom","Battery supplies power")
    : points[at+1].pct>p.pct ? tr("De accu laadt","Battery charges") : tr("Accustand blijft gelijk","Battery level unchanged");
  const starts=points.flatMap((t,i)=>t.buy&&!points[i-1]?.buy?[i]:[]);
  return <div className="bo-chart">
    <div className="bo-row"><small>{tr("Batterij","Battery")}{compare && tr(" · - - huidig"," · - - current")}{tr(" · ▥ prijs", " · ▥ price")}</small>
      <b>{p.time} · {Math.round(p.pct)}% {p.price != null && " · "+money(p.price)+"/kWh"}</b></div>
    <div className="bo-plot">
      <svg viewBox="0 0 100 122" preserveAspectRatio="none" aria-hidden="true">
        {[7,51.5,96].map(y => <path key={y} d={"M0 "+y+" h100"} stroke="var(--line)" vectorEffect="non-scaling-stroke" />)}
        {points.slice(0,-1).map((t,i) => {
          const h = Math.abs(t.price ?? 0)*10/price;
          return <rect key={i} x={x(i)} y={(t.price ?? 0)<0?111:111-h} width={x(1)*.84} height={h}
            fill={t.buy?"var(--accent-text)":"var(--muted)"} opacity={t.buy?1:.5}/>;
        })}
        {compare && <polyline points={line(current)} stroke="var(--muted)" strokeDasharray="4 4" strokeWidth="2" fill="none" vectorEffect="non-scaling-stroke"/>}
        <polyline points={line(points)} stroke="var(--accent-text)" strokeWidth="3" fill="none" vectorEffect="non-scaling-stroke"/>
        <path d={"M"+x(at)+" 0 v111"} stroke="var(--text)" vectorEffect="non-scaling-stroke"/>
      </svg>
      <input type="range" min={0} max={points.length-1} value={at} aria-label={tr("Tijd","Time")}
        aria-valuetext={p.time+" · "+Math.round(p.pct)+"% · "+action} onChange={e=>setIndex(+e.target.value)}/>
    </div>
    <div className="bo-row">{Array.from(new Set([0,.25,.5,.75,1].map(f=>Math.round((points.length-1)*f)))).map(i=><small key={i}>{points[i].time}</small>)}</div>
    <div className="bo-row"><b>{action}</b>
      {compare && <small>{tr("Huidig plan","Current plan")} · {Math.round(current[at].pct)}%</small>}
    </div>
    {starts.length>0 && <div className="bo-moments">{Array.from(new Set([...starts,points.length-1])).map(i=>
      <button key={i} type="button" aria-pressed={i===at} onClick={()=>setIndex(i)}>
        <Icon name={i===points.length-1?"flag":"bolt"}/>{points[i].time}
      </button>)}</div>}
  </div>;
}

function Preview({data, draft}: {data: Comparison; draft: Saved}) {
  const {preview:p, current:c, goal} = data;
  const windows: string[] = [];
  p.points?.forEach((t,i,a) => {
    if(t.buy && !a[i-1]?.buy) windows.push(t.time);
    if(!t.buy && a[i-1]?.buy) windows[windows.length-1]+="–"+t.time;
  });
  const title = p.state === "manual" ? tr("Handmatige bediening gaat voor","Manual control has priority")
    : p.state === "unavailable" ? tr("Geen actuele batterijgegevens of laadverbinding","Battery or charging data unavailable")
    : p.state === "pending" ? tr("Wachten op nachtprijzen en plangegevens","Waiting for overnight prices and plan data")
    : p.state === "limited" ? tr("Door laad- of prijsgrenzen blijft het doel buiten bereik.","Time, price or charging limits prevent reaching the target.")
    : windows.length ? tr("Laden","Charging")+" · "+windows.join(", ") : tr("Geen netlading vannacht","No grid charging tonight");
  const delta = p.cost != null && c.cost != null ? Math.round((p.cost-c.cost)*100)/100 : 0;
  return <section className="bo-preview">
    <div className="bo-hero"><div>{data.trial && <small><b>{tr("Proefplan · niet actief","Trial · inactive")}</b></small>}{tr("Om 07.00 uur","At 07:00")}<strong>{p.pct==null?"—":p.pct+"%"}</strong>
      {c.pct!=null && (data.trial || c.pct!==p.pct) && <div>{tr("Huidig plan","Current plan")} · {c.pct}%</div>}
      {p.soc!=null && <small>{tr("Nu","Now")} · {Math.floor(p.soc)}%</small>}</div>
      <img src={night} alt=""/></div>
    <div className="bo-content">
      {goal && <b>{tr("Je eenmalige doel gaat voor","Your one-time goal takes priority")} · {goal.pct}% · {goal.time}</b>}
      <b>{title}</b>
      {p.target!=null && p.state!=="planned" && <span>{tr("Doel","Target")} · {p.target}%</span>}
      {!goal && p.state==="planned" && <p>{({
        auto:tr("EMS volgt je bestaande seizoensplan.","EMS follows your seasonal plan."),
        full:tr("EMS kiest de goedkoopste uren tussen 23.00 en 07.00, ook als je niets bespaart.","EMS picks the cheapest hours between 23:00 and 07:00 even without savings."),
        self:tr("Je huis gebruikt eerst je eigen stroom. Een overschot gaat naar de batterij.","Your home uses your own power first. Surplus power charges the battery."),
        room:tr("Je huis gebruikt vannacht opgeslagen stroom tot de minimumreserve. Overdag geldt je seizoensplan.","Use stored energy down to the reserve overnight. The seasonal plan applies during the day."),
        safe:tr("EMS bewaart vannacht de opgeslagen stroom en laadt zo nodig bij tot je ochtenddoel.","EMS holds stored power overnight and tops up to your morning target if needed."),
        trip:tr("EMS rekent met het basisverbruik. Bij terugkomst geldt je vorige modus weer.","EMS assumes base load and restores the previous mode on return."),
        cheap:tr("EMS laadt vannacht alleen onder jouw prijsgrens. Lagere veiligheidslimieten blijven gelden.","EMS charges only below your price limit overnight. Lower safety limits still apply."),
      })[draft.mode]}</p>}
      {p.points && p.points.length>1 && <Graph points={p.points} current={c.points} />}
      {p.cost!=null && <div className="bo-row"><div>{tr("Uit het net laden","Grid charging")}<h3>{p.kwh} kWh</h3></div>
        <div>{tr("Laadkosten","Charging cost")}<h3>{money(p.cost)}</h3>{delta!==0 && <small>{money(Math.abs(delta))} {delta>0?tr("meer dan nu gepland","more than the current plan"):tr("minder dan nu gepland","less than the current plan")}</small>}</div></div>}
    </div>
  </section>;
}

export default function BatteryEditor({ close, onSaved, winter }: OptionsProps & {close:()=>void}) {
  const modes = localizedModes();
  const limits: Partial<Record<Mode, [number,number,number,string]>> = {
    safe: [20,90,50,"%"], cheap: [10,40,20," ct/kWh"], trip: [1,28,7,tr(" dgn", " d")],
  };
  const name = (p: Choice) => modes[p.mode][1] + (p.value ? " · " + p.value + limits[p.mode]?.[3] : "");
  const summary = (p: Saved) => name(p) + " · " + p.reserve + " kWh · " +
    (p.advice ? tr("Laadadvies aan","Advice on") : tr("Laadadvies uit","Advice off"));
  const ref = useRef<HTMLDialogElement>(null);
  const [data,setData] = useState<Comparison>();
  const [draft,setDraft] = useState<Saved>();
  const [state,setState] = useState<"loading"|"ready"|"saving"|"saved"|"failed"|"conflict"|"confirm"|"unknown">("loading");
  const [reload,setReload] = useState(0);
  const generation = useRef(0);
  const base = useRef("");
  const syncSettings = (result: Comparison) => onSaved({
    "strategy.nightly_full":result.nightly_full ?? (result.active.mode==="full"),
    "battery.night_reserve_kwh":result.saved.reserve,
    "ev.advice_enabled":result.saved.advice,
  });
  const loading = state==="loading";
  const saving = state==="saving";
  const pending = state==="unknown" || state==="conflict" || state==="failed";
  useEffect(()=>{
    const dialog=ref.current!;
    dialog.showModal();
    return ()=>dialog.close();
  },[]);
  useEffect(()=>{
    const n=++generation.current;
    const controller=new AbortController();
    const timer=setTimeout(async()=>{
      try {
        const url = draft ? endpoint+"?mode="+draft.mode+"&value="+draft.value : endpoint;
        const r = await apiFetch(url,{signal:controller.signal});
        if(!r.ok) throw Error();
        const result:Comparison=await r.json();
        if(n!==generation.current || controller.signal.aborted) return;
        setData(result);
        if(base.current && base.current!==result.revision){setState("conflict");return;}
        if(!base.current && draft && result.editable) syncSettings(result);
        base.current=result.revision;
        setState("ready");
      } catch { if(!controller.signal.aborted) setState("failed"); }
    },draft?180:0);
    return ()=>{clearTimeout(timer);controller.abort();};
  },[draft?.mode,draft?.value,reload]);
  const pick=draft ?? data?.saved;
  const choose=(p:Saved)=>{
    setDraft(copy(p));
    if (draft && p.mode===draft.mode && p.value===draft.value && !loading) {
      setState("ready");
      return;
    }
    setState("loading");setReload(v=>v+1);
  };
  const submit=async()=>{
    if(!pick || !data?.editable || state!=="confirm") return;
    setState("saving");
    try {
      const r=await apiFetch(endpoint,{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({...copy(pick),revision:data.revision})});
      if(r.status===409){setState("conflict");return;}
      if(!r.ok){setState(r.status===403||r.status===422?"failed":"unknown");return;}
      const ack=await r.json();
      if(!same(ack.saved,pick)) throw Error();
      const refreshed=await apiFetch(endpoint);
      if(!refreshed.ok) throw Error();
      const result:Comparison=await refreshed.json();
      if(!same(result.saved,pick)){setState("conflict");return;}
      base.current=result.revision;
      setData(result);setState("saved");
      syncSettings(result);
    } catch {setState("unknown");}
  };
  const limit=pick && limits[pick.mode];
  return <dialog className="bo" ref={ref} aria-labelledby="bo-title" onCancel={e=>{e.preventDefault();if(!saving)close();}}>
    <header className="bo-row"><h2 id="bo-title">{tr("Batterijmodus","Battery mode")}</h2>
      <button type="button" disabled={saving} onClick={close}>{tr("Sluiten","Close")} <span aria-hidden="true">×</span></button></header>
    {pending && <div role="alert" className="bo-row"><b>{state==="conflict"?tr("Iemand heeft het plan gewijzigd. Vergelijk opnieuw.","The plan has changed. Compare again."):
      state==="unknown"?tr("Geen bevestiging ontvangen. Controleer eerst het opgeslagen plan.","No confirmation received. Check the saved plan first."):
      tr("Plan niet beschikbaar. Controleer je verbinding, rechten en EMS-versie.","Plan unavailable. Check your connection, access and EMS version.")}</b>
      <button type="button" onClick={()=>{base.current="";setState("loading");setReload(v=>v+1);}}>{tr("Haal plan op","Reload plan")}</button></div>}
    {!data && loading && <p role="status">{tr("Plan ophalen…","Loading plan…")}</p>}
    {data && pick && <div className="bo-layout"><div>
      <div className="bo-row"><b>{tr("Actief","Active")} · {name(data.active)}</b>
        {data.watch && <span>{tr("Alleen advies","Watch only")}</span>}</div>
      <div className="bo-list">{(Object.keys(modes) as Mode[]).map(id=>
        <button type="button" key={id} disabled={saving||pending} aria-pressed={pick.mode===id}
          onClick={()=>choose({...pick,mode:id,value:id===data.saved.mode?data.saved.value:limits[id]?.[2]??0})}>
          <Icon name={modes[id][0]}/><span><b>{modes[id][1]}</b><small>{modes[id][2]}</small></span>
          {pick.mode===id && <Icon name="check"/>}
        </button>)}</div>
      {limit && <label>{modes[pick.mode][1]} · {pick.value}{limit[3]}
        <input type="range" min={limit[0]} max={limit[1]} value={pick.value} disabled={saving||pending}
          onChange={e=>choose({...pick,value:+e.target.value})}/></label>}
      <details><summary>{tr("Voorkeuren","Preferences")}</summary>
        <label>{tr("Nachtreserve","Night reserve")} · {pick.reserve} kWh
          <input type="range" disabled={winter||saving||pending} min={0} max={20} step={.5} value={pick.reserve}
            onChange={e=>choose({...pick,reserve:+e.target.value})}/></label>
        {winter && <small>{tr("Het winterplan bepaalt de reserve.","The winter plan manages your reserve.")}</small>}
        <label><input type="checkbox" checked={pick.advice} disabled={saving||pending}
          onChange={e=>choose({...pick,advice:e.target.checked})}/> {tr("Laadadvies auto","Car charging advice")}</label>
      </details>
      {data.history.length>0 && <details><summary><Icon name="activity"/> {tr("Eerdere keuzes","Previous choices")}</summary>
        {data.history.map(h=><button type="button" key={h.at} disabled={saving||pending} onClick={()=>choose(h)}>
          {new Date(h.at).toLocaleString()} · {summary(h)} ›</button>)}</details>}
    </div><div aria-busy={loading}>
      {loading && <small role="status">{tr("Nieuwe voorspelling berekenen…","Updating forecast…")}</small>}
      <div style={{visibility:loading||pending?"hidden":"visible"}}>
        <Preview data={data} draft={pick}/>
      </div>
      {!loading && !pending && data.trial && <p className="bo-notice">{tr("Proefplan. De batterij blijft werken volgens","Trial plan. The battery continues using")} {name(data.active)}.</p>}
      {!data.editable && <p>{tr("Alleen lezen. Opslaan vereist beheerdersrechten.","Read only. Saving requires administrator access.")}</p>}
      {state==="saved" && <div className="bo-row" role="status">{data.trial ? tr("Proefplan bewaard","Trial saved") : tr("Opgeslagen op de Mac mini","Saved on the Mac mini")}
        {data.history[0] && <button type="button" onClick={()=>choose(data.history[0])}>{tr("Herstel","Restore")}</button>}</div>}
      {state==="confirm" && <div className="bo-notice" role="status">{summary(data.saved)} → <b>{summary(pick)}</b>
        {data.trial && (pick.reserve!==data.saved.reserve || pick.advice!==data.saved.advice) &&
          <p>{tr("Het proefplan stuurt je batterij niet aan. Wijzigingen aan je voorkeuren gelden wel direct.",
            "The trial does not control your battery. Your preference changes take effect immediately.")}</p>}
        {pick.mode==="full" && <p>{tr("Dit kan elke nacht extra geld kosten.","This may cost more every night.")}</p>}</div>}
      {data.editable && !same(pick,data.saved) && !pending && <div className="bo-row">
        <button type="button" disabled={saving} onClick={()=>choose(data.saved)}>{tr("Annuleer","Cancel")}</button>
        <button type="button" className="bo-primary" disabled={loading||saving}
          onClick={()=>state==="confirm"?void submit():setState("confirm")}>
          {saving?tr("Opslaan…","Saving…"):state==="confirm"?tr("Bevestigen","Confirm"):data.trial?
          tr("Proefplan bewaren","Save trial plan"):tr("Opslaan","Save")}</button></div>}
    </div></div>}
  </dialog>;
}
