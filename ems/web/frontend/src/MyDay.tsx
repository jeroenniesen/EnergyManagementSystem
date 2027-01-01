import { lazy, Suspense, useEffect, useState, type ReactNode } from "react";
import { DayCurve, useEnergyPreview, type EnergyPreview } from "./EnergyHome";
import { exportingSolar, type Frame } from "./energyFlow";
import type { CarPlanResp } from "./CarCard";
import { homeHour } from "./homeWeek";
import { DepartureLink, readiness } from "./departureStatus";
import { useReadingAge } from "./ChargerCard";
import { apiFetch } from "./auth";
import { GoalReceipt } from "./GoalProgress";
import type { DashboardMove } from "./TodaysMove";
import { goalStatus, NightlyCaption } from "./ChargeGoal";
import type { BatteryPlanData, EnergyStoryData } from "./EnergyStory";
import { batteryPercent, eur } from "./format";
import type { ChargeGoal } from "./EnergyStory";
import { locale, tr } from "./i18n";
import { defaults, moveSection, preferences, upcoming, type Preferences } from "./dayPreferences";
import "./dayCards.css";

const BatteryDay = lazy(() => import("./BatteryDay"));
const storageKey = "ems.dashboard.myDay.v1";
const amount = (v?: number | null) => v != null && Number.isFinite(v) ? eur(v) : "—";
const time = (iso: string) => new Date(iso).toLocaleString(locale(), {
  weekday: "short", hour: "2-digit", minute: "2-digit",
});

type Entry = {
  id: number; ts: string; category: string; summary: string; explanation?: string; state?: string;
  detail?: { from_mode?: string; desired_mode?: string; decision_reason?: { expected_benefit?: { eur?: number | null } } };
};
function mode(value?: string) {
  switch (value) {
    case "auto": return tr("Automatisch", "Automatic");
    case "idle": return tr("Vasthouden", "Hold");
    case "charge": return tr("Laden", "Charge");
    case "discharge": return tr("Ontladen", "Discharge");
    default: return null;
  }
}

function Earlier({ story }: { story: EnergyStoryData | null }) {
  const [history, setHistory] = useState<Entry[] | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let active = true;
    apiFetch("/api/audit?category=battery_decision&limit=5")
      .then(async r => {
        if (!r.ok) throw Error();
        const data = await r.json();
        if (active) setHistory((data.entries ?? []).filter((e: Entry) =>
          e.category === "battery_decision" && Number.isFinite(Date.parse(e.ts))));
      }).catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, []);
  const solar = story?.recent_review?.matched_solar;
  const kWh = (value: number) => value.toLocaleString(locale(), { maximumFractionDigits: 2 }) + " kWh";
  return <>
    {solar && <div className="day-comparison">
      <b>{tr("Zon · dezelfde kwartieren", "Solar · matching intervals")} ({solar.samples})</b>
      <p>{tr("Verwacht", "Forecast")} {kWh(solar.forecast_kwh)} · {tr("Gemeten", "Measured")} {kWh(solar.actual_kwh)}</p>
    </div>}
    {failed ? tr("Geschiedenis niet beschikbaar.", "History unavailable.") :
      !history ? tr("Laden…", "Loading…") : !history.length ? tr("Nog geen besluiten.", "No decisions yet.") :
      history.map(e => {
        const before = mode(e.detail?.from_mode);
        const after = mode(e.detail?.desired_mode);
        const changed = e.state === "applied" && e.explanation && before && after;
        return <details key={e.id}>
        <summary>{new Date(e.ts).toLocaleString(locale(), {dateStyle:"medium", timeStyle:"short"})} · {e.state === "applied" ? tr("Uitgevoerd", "Applied") :
          e.state === "attention" ? tr("Controle nodig", "Needs attention") :
          e.state === "not_applied" ? tr("Niet uitgevoerd", "Not applied") : tr("Vastgelegd", "Recorded")}</summary>
        {changed ? <p>{before} → {after}</p> : <p>{e.summary}</p>}
        {e.explanation && (changed || !e.summary.includes(e.explanation)) && <p>{e.explanation}</p>}
        {e.detail?.decision_reason?.expected_benefit?.eur != null &&
          <p>{tr("Toen verwacht planvoordeel", "Plan benefit estimated then")} · {amount(e.detail.decision_reason.expected_benefit.eur)}</p>}
      </details>;
      })}
  </>;
}

type DayData = {
  story: EnergyStoryData | null; plan: BatteryPlanData | null;
  battery?: number | null; grid?: number | null; solar?: number | null; goal?: ChargeGoal | null;
  dryRun: boolean; manual: boolean; measured: number | null; expected: number | null;
};

// Signed as in the house diagram: positive towards the battery.
export function measuredTitle(watts?: number | null) {
  if (watts == null) return tr("Wachten op een meting", "Waiting for a reading");
  if (watts > 50) return tr("De batterij laadt op", "The battery is charging");
  if (watts < -50) return tr("De batterij levert stroom", "The battery is supplying power");
  return tr("De batterij is in rust", "The battery is idle");
}

function Briefing({plan, goal, battery, manual, dryRun, story}: DayData) {
  const soc = plan?.current_soc_pct;
  if (!plan || battery == null || plan.status === "data_stale") {
    return <p>{tr("We wachten op actuele batterijgegevens.", "Waiting for a fresh battery reading.")}</p>;
  }
  const progress = plan.graph?.goal_progress;
  const live = (soc == null ? "" : batteryPercent(soc)+" · ")+measuredTitle(battery);
  const next = upcoming(plan, Date.now())[0];
  const note = plan.status === "paused_safely" || plan.current_action === "paused"
    ? tr("De sturing is gepauzeerd.", "Control is paused.")
    : dryRun ? tr("EMS geeft alleen advies.", "EMS is advising only.")
    : progress?.state === "risk" ? tr("Je laaddoel is in gevaar. Bekijk je opties.", "Your charge target is at risk. Review your options.")
    : goal ? goalStatus(goal)
    : manual ? tr("Je handmatige keuze gaat voor.", "Your manual setting takes priority.")
    : next ? time(next.start)+" · "+actionCopy(next.action)[0]
    : story?.recent_review?.matched_solar ? tr("Bekijk hoeveel zon er werkelijk was.", "See how much solar energy you generated.") : null;
  return <p className="personal-briefing">{live}{note && <><br/>{note}</>}</p>;
}

function actionCopy(action: string): [string, string] {
  switch (action) {
    case "solar_charge": return [tr("Laden met zon", "Charge from solar"), tr("Wat je huis niet nodig heeft, gaat naar de batterij.", "Extra solar power goes into the battery for later.")];
    case "grid_charge": return [tr("Laden uit het net", "Charge from the grid"), tr("Zo heb je later stroom in de batterij.", "This stores electricity for later.")];
    case "hold": return [tr("Stroom bewaren", "Save stored energy"), tr("Je huis kan de opgeslagen stroom later gebruiken.", "Your home can use the stored energy later.")];
    case "full_speed_discharge": return [tr("Stroom terugleveren", "Export electricity"), tr("Het net krijgt de stroom die je huis niet gebruikt.", "The grid receives what your home does not use.")];
    case "discharge": return [tr("De batterij gebruiken", "Use stored energy"), tr("Je hoeft dan minder stroom te kopen.", "Your home needs to buy less electricity.")];
    default: return [tr("Eerst eigen stroom", "Use home power first"), tr("Je huis gebruikt eerst wat beschikbaar is. Het net vult aan.", "Your home uses available power first. The grid covers the rest.")];
  }
}

export function actionReason(action:string, price?:number|null, current?:number|null) {
  return price != null && current != null && action === "grid_charge" && price < current - 0.005
    ? tr("Stroom is dan goedkoper dan nu. EMS wil die stroom bewaren voor later.", "Power costs less here than it does now. EMS plans to store it for later.")
    : price != null && current != null && action === "discharge" && price > current + 0.005
    ? tr("Stroom is dan duurder dan nu. Met de batterij hoef je minder in te kopen.", "Power costs more here than it does now. Stored energy reduces what you buy.")
    : actionCopy(action)[1];
}

function Step({ when, title, why, live, children, preview, target, active, liveSoc }: {
  when: string; title: string; why?: string; live?: boolean; children?: ReactNode;
  preview?: EnergyPreview; target?: Frame | null; active?: boolean; liveSoc?: number | null;
}) {
  const selected = live ? !preview?.frame : active ?? (!!target && preview?.frame === target);
  const soc = live ? liveSoc : target?.soc;
  const level = batteryPercent(soc);
  return <li className={selected ? "is-current" : ""}>
    <span>{when}</span>
    <div>
      {preview && target !== undefined ? (
        <button type="button" className="step-preview" aria-controls="energy-home"
          aria-pressed={selected}
          onClick={() => preview.reveal(target)}>
          <span className="step-time">{when}</span><span className="sr-only"> · </span><b>{title}</b>
          <span className="step-level" data-known={soc != null && !title.includes("%")}> {level}</span>
          <span className="step-arrow" aria-hidden="true"> ›</span>
        </button>
      ) : <b>{title}</b>}
      {why && <p>{why}</p>}{children}
    </div>
  </li>;
}

function Timeline({ story, plan, dryRun, manual, battery, grid, solar, goal, preview, withChart, comparison }: DayData & { preview?: EnergyPreview; withChart: boolean; comparison?: ReactNode }) {
  const [showDay, setShowDay] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [history, showHistory] = useState(false);
  const now = Date.now();
  const paused = plan?.current_action === "paused" || ["data_stale","paused_safely"].includes(plan?.status ?? "");
  const locked = manual && (!goal || goal.state === "paused");
  const next = locked || paused ? [] : upcoming(plan, now);
  const reason = (plan?.current_reason ?? "").toLowerCase();
  const benefit = plan?.reason?.expected_benefit?.eur;
  const previous = story?.recent?.at(-1);
  const at = (iso: string, kind: Frame["kind"] = "forecast") =>
    preview?.frames.find(f => f.kind === kind && f.time === Date.parse(iso));
  const selected = preview?.frame;
  const fromGrid = battery != null && Math.abs(battery) <= 50 && grid != null && grid < 0 && solar != null && solar < 0;
  const reserve = battery != null && Math.abs(battery) <= 50 && plan?.current_soc_pct != null && plan.current_soc_pct <= plan.reserve_soc_pct;
  const waits = goal?.state === "planned" && goal.charge_start && Date.parse(goal.charge_start) > now;
  const charge = waits && goal.charge_start ? at(goal.charge_start) : undefined;
  const deadline = goal && !paused && !locked && ["planned", "shortfall"].includes(goal.state)
    ? at(goal.deadline) : undefined;
  const ready = goal?.state === "planned" && goal.ready_at && !locked && !paused
    && Date.parse(goal.ready_at) > now && Date.parse(goal.ready_at) < Date.parse(goal.deadline)
    && goal.ready_at !== goal.charge_start ? goal.ready_at : null;
  // A requested percentage is not a forecast. Keep the written plan whenever
  // a step has no corresponding frame, including an unpriced deadline.
  const chargingFrame = charge && (charge.flows.battery ?? 0) > 0 ? charge : undefined;
  const canFold = !!preview && !paused && !locked && (goal
    ? goal.state === "planned" && !!deadline && (!waits || !!chargingFrame) && (!ready || !!at(ready))
    : next.length > 0 && next.every(block => at(block.start)?.action === block.action));
  const why = !plan ? tr("Het plan wordt opgehaald.", "Waiting for the plan.")
    : paused ? tr("EMS wacht tot het weer veilig kan sturen.", "EMS is waiting until it can safely take control.")
    : locked ? tr("Je handmatige keuze gaat voor op het automatische plan.", "Your manual choice overrides the automatic plan.")
    : dryRun ? tr("EMS geeft alleen advies en stuurt de batterij niet aan.", "EMS is advising only and is not controlling the battery.")
    : waits ? tr("EMS wacht tot het geplande laadmoment.", "EMS is waiting for the planned charging period.")
    : goal?.state === "planned" ? tr("EMS plant het laden rond jouw laaddoel.", "EMS is planning around your charge target.")
    : goal?.state === "met" ? tr("Bijladen voor je doel is nu niet nodig.", "No top-up is needed for your target right now.")
    : goal ? goalStatus(goal)
    : reserve && reason.includes("spread below break-even")
      ? tr("Je batterij zit op de reserve. Stroom inkopen voor later levert nu te weinig op.", "The battery is at its reserve. Buying power for later would not pay off right now.")
    : reason.includes("spread below break-even") ? tr("Het prijsverschil is te klein om de kosten van laden en ontladen terug te verdienen.", "The price difference is too small to cover the cost of charging and discharging.")
    : plan.current_action === "hold" ? tr("EMS bewaart de stroom voor later.", "EMS is saving the stored energy for later.")
    : reserve
      ? tr("Je batterij zit op de ingestelde reserve. Het net vult aan wat je zonnepanelen niet leveren.", "The battery is at its reserve. The grid covers what solar cannot supply.")
    : actionCopy(plan.current_action)[1];
  return <section className="day-panel" data-testid="day-decisions">
    <div className="decision-heading">
      <h3>{tr("Batterij", "Battery")}</h3>
      {(canFold || previous) && <button type="button" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
        {expanded ? tr("Minder tonen", "Show less") : tr("Meer uitleg", "More details")}
      </button>}
    </div>
    {preview && expanded && <p className="decision-tip">
      {tr("Kies een tijdstip om de stroom in huis te zien.", "Select a time to see how power flows at home.")}
    </p>}
    {withChart && preview && <DayCurve preview={preview} goal={goal} />}
    {!goal && !paused && !locked && plan?.graph?.nightly && <NightlyCaption night={plan.graph.nightly} />}
    <ol className={canFold && !expanded ? "decision-line time-picks" : "decision-line"}>
      {expanded && previous && <Step when={time(previous.start)} preview={preview} target={at(previous.start, "measured")} title={tr("Gemeten", "Measured") +
          (previous.soc_pct == null ? "" : " · " + batteryPercent(previous.soc_pct))}
        why={previous.battery_w < -50 ? tr("De batterij laadde op.", "The battery was charging.") :
          previous.battery_w > 50 ? tr("De batterij leverde stroom.", "The battery supplied power.") :
          tr("De batterij was in rust.", "The battery was idle.")} />}
      <Step when={tr("Nu", "Now")} live liveSoc={battery == null ? null : plan?.current_soc_pct} preview={preview} target={null} title={measuredTitle(battery)} why={why}>
        {fromGrid && <small>{tr("Zon", "Solar")} {Math.round(-solar)} W · {tr("Uit het net", "From grid")} {Math.round(-grid)} W</small>}
        {plan && !manual && !paused && benefit != null && <details><summary>{tr("Wat bespaart dit plan?", "What could this plan save?")}</summary>
          <p>{tr("Verwachte besparing voor dit plan", "Estimated savings for this plan")} · {amount(benefit)}</p>
        </details>}
      </Step>
      {waits && goal?.charge_start && <Step when={time(goal.charge_start)} preview={preview} target={chargingFrame} title={tr("Gepland laden", "Planned charging")}
        why={tr("EMS koos dit moment om je doel te halen binnen je prijsgrens.", "EMS chose this time to reach your target within your price limit.")} />}
      {ready && goal && <Step when={time(ready)} preview={preview} target={at(ready)}
        title={tr("Verwacht", "Forecast") + " · " + goal.target_soc_pct + "%"}
        why={tr("Je doel is dan naar verwachting bereikt.", "Your battery is expected to reach your target then.")} />}
      {goal && <Step when={time(goal.deadline)} preview={preview} target={deadline} title={tr("Jouw laaddoel", "Your charge target") + " · " + goal.target_soc_pct + "%"}
        why={goalStatus(goal)} />}
      {!goal && next.map(block => {
        const [title] = actionCopy(block.action);
        const frame = at(block.start);
        const target = frame?.action === block.action ? frame : undefined;
        const price = target?.price ?? story?.slots?.find(s =>
          Date.parse(s.start) === Date.parse(block.start) && s.action === block.action)?.eur_per_kwh;
        const current = story?.current_price_eur_per_kwh;
        const why = actionReason(block.action, price, current);
        const active = selected?.kind === "forecast" && selected.action === block.action
          && selected.time >= Date.parse(block.start) && selected.time < Date.parse(block.end);
        return <Step key={block.start} when={time(block.start)} preview={preview}
          target={target} active={active}
          title={(dryRun ? tr("Advies", "Advice") : tr("Gepland", "Planned")) + " · " + title}
          why={why}>
          <small>{tr("Tot ", "Until ")}{time(block.end)}{price != null && " · " + amount(price) + "/kWh"}</small>
        </Step>;
      })}
    </ol>
    {canFold && !expanded && <p className="day-next">
      {selected ? selected.kind === "measured" ? measuredTitle(selected.flows.battery)
        : selected.action ? actionCopy(selected.action)[0] : measuredTitle(selected.flows.battery)
        : goal ? goalStatus(goal)
        : (dryRun ? tr("Advies", "Advice") : tr("Straks", "Up next")) + " · " +
          time(next[0].start) + " · " + actionCopy(next[0].action)[0]}
    </p>}
    {comparison}
    <button type="button" className="day-glass" aria-haspopup="dialog" onClick={()=>setShowDay(true)}>
      {selected?.kind==="forecast"?tr("Bekijk energieplan","View energy plan"):tr("Bekijk dagverloop", "Explore the day")} ›
    </button>
    {showDay && <Suspense fallback={<span role="status">{tr("Laden…","Loading…")}</span>}>
      <BatteryDay planTime={selected?.kind==="forecast"?selected.time:undefined} startPlan={selected?.kind==="forecast"} live={measuredTitle(battery)} close={()=>setShowDay(false)}/>
    </Suspense>}
    <button className="day-glass" type="button" aria-expanded={history} onClick={() => showHistory(!history)}>
      {history ? tr("Geschiedenis sluiten", "Close history") : tr("Eerdere keuzes", "Earlier decisions")}
    </button>
    {history && <div className="day-detail"><Earlier story={story} /></div>}
  </section>;
}

export function MyDay(props: DayData & {
  skipSuggestion?:boolean; appearance?:()=>void; firstWeek?:number; guide?: () => void; zone?: string; usageNote?: ReactNode;
  bill?: {grid?:number|null; baseline?:number|null; wear?:number|null};
  move?: DashboardMove|null; openDay: () => void; advice: ReactNode; savings: ReactNode; moment: ReactNode;
  trip?: {data: CarPlanResp; open: () => void; prioritize: boolean};
  compare?: (preview: EnergyPreview) => ReactNode;
  house?: (preview: EnergyPreview, chartHere: boolean) => ReactNode; canPreview: boolean; facts: ReactNode;
  /** The next main parts of the dashboard, right below the home and its plan. */
  main?: ReactNode;
}) {
  const preview = useEnergyPreview(props.story, props.goal);
  const {trip} = props;
  const {fresh} = useReadingAge(trip?.data.charger);
  const state = trip ? readiness(trip.data, fresh) : null;
  const needsAttention = state==="plug" || state==="check" || state==="short" || state==="waiting";
  const urgent = trip?.prioritize && needsAttention && !preview.frame;
  const departure = trip && <DepartureLink data={trip.data} state={state} open={trip.open}/>;
  const [prefs, setPrefs] = useState(() => {
    try { return preferences(localStorage.getItem(storageKey)); } catch { return defaults; }
  });
  const [editing, edit] = useState(false);
  function save(next: Preferences) {
    setPrefs(next);
    try { localStorage.setItem(storageKey, JSON.stringify(next)); } catch { /* session only */ }
  }
  const names = { summary: tr("Dagoverzicht", "Day summary"), decisions: tr("Besluiten", "Decisions"),
    advice: tr("Advies", "Advice"), savings: tr("Maandoverzicht", "Monthly summary") };
  const hour = homeHour(props.zone);
  const morning = hour >= 5 && hour < 12;
  const evening = hour >= 18 || hour < 5;
  const solar = props.story?.recent_review?.matched_solar;
  const canForecast = !props.manual && props.plan != null && props.plan.current_action !== "paused"
    && !["data_stale","paused_safely"].includes(props.plan.status);
  const interactive = props.house && props.canPreview && preview.frames.length > 0;
  const visible = prefs.order.filter(key => !prefs.hidden.includes(key));
  const extra = props.measured != null && props.measured < 0;
  const estimate = canForecast ? props.expected : null;
  const chartInPlan = !!interactive && visible.slice(0, 2).includes("decisions");
  const surplus = !needsAttention && canForecast && !props.goal && !props.skipSuggestion
    && exportingSolar({battery:props.battery,grid:props.grid,solar:props.solar}) && !trip?.data.focus;
  const blocks = {
    advice: props.advice, savings: props.savings,
    decisions: <Timeline {...props} withChart={chartInPlan} preview={interactive ? preview : undefined}
      comparison={chartInPlan && preview.frame && props.compare?.(preview)} />,
    summary: <div className="day-panel day-summary">
      <b>{morning ? tr("Goedemorgen", "Good morning") : evening ? tr("Goedenavond", "Good evening") : tr("Goedemiddag", "Good afternoon")}</b>
      {(!props.house || prefs.hidden.includes("decisions")) && <Briefing {...props} />}
      {surplus && !prefs.hidden.includes("advice") && <p className="personal-briefing">
        {tr("Je levert nu zonnestroom terug. Een goed moment om een apparaat aan te zetten.",
          "You’re exporting solar power. Now is a good time to run an appliance.")}</p>}
      {!surplus && !needsAttention && !trip?.data.focus && morning && props.move?.kind==="shift" && !prefs.hidden.includes("advice") &&
        <button type="button" className="day-glass" onClick={()=>{
          const el=document.querySelector<HTMLElement>(".todays-move");
          el?.scrollIntoView({block:"nearest"});
          el?.querySelector("button")?.focus({preventScroll:true});
        }}>{tr("Wasmoment","Laundry")} · {time(props.move.start.toISOString())} · ≈ {eur(props.move.savingEur)} ›</button>}
      {props.plan?.graph?.goal_progress && <GoalReceipt p={props.plan.graph.goal_progress}/>}
      {props.usageNote}
      {evening && <button className="day-glass" onClick={props.openDay}>{tr("Bekijk mijn dag en week","Review my day and week")} ›</button>}
      {props.measured != null && <div className="day-values">
        <div>{extra ? tr("Extra kosten tot nu toe", "Extra cost so far") : tr("Bespaard tot nu toe", "Saved so far")}
          <strong>{amount(Math.abs(props.measured))}</strong>
          <small>{tr("Berekend uit metingen en een schatting zonder thuisaccu", "Based on readings and an estimate without a home battery")}</small>
        </div>
      </div>}
      {(props.measured != null || estimate != null) && <details className="day-money">
        <summary>{extra?tr("Waarom extra kosten?", "Why the extra cost?"):tr("Berekening en prijsvoordeel", "Calculation and price benefit")}</summary>
        {extra && props.bill?.grid!=null && props.bill.baseline!=null && props.bill.wear!=null && <>
          <p>{tr("Netkosten","Grid cost")} {amount(props.bill.grid)} · {tr("slijtage","wear")} {amount(props.bill.wear)}
            {" · "}{tr("zonder accu","without battery")} {amount(props.bill.baseline)}</p>
          <p>{props.bill.grid>props.bill.baseline
            ?tr("De netkosten liggen al boven de schatting zonder accu.","Grid costs already exceed the estimate without a battery.")
            :tr("Het voordeel op je netkosten dekt de geschatte slijtage nog niet.","The grid savings do not yet cover estimated wear.")}</p>
        </>}
        {estimate != null && <strong>{tr("Geschat prijsvoordeel", "Estimated price benefit")} · {amount(estimate)}</strong>}
        <p>{tr("We vergelijken je kosten vandaag met hetzelfde huis zonder batterij. We tellen batterijslijtage mee. Laden kost nu geld. Het voordeel kan later komen.",
               "We compare today’s costs, including battery wear, with the same home without a battery. Charging costs money now and can pay off later.")}</p>
        <p>{tr("Het prijsvoordeel is een aparte schatting voor goedkoop laden en later gebruiken. Tel de bedragen niet bij elkaar op.",
               "The price benefit estimates what charging at low prices and using the energy later could save. The two amounts do not add up to a total.")}</p>
      </details>}
      {props.goal ? !props.house && <p>{tr("Laaddoel", "Charge target")} · {props.goal.target_soc_pct}% · {time(props.goal.deadline)}</p>
        : evening && solar && (solar.actual_kwh > 0 || solar.forecast_kwh > 0) ? <p>{tr("Zon · dezelfde kwartieren", "Solar · matching intervals")}<br/>
          {tr("Verwacht", "Forecast")} {solar.forecast_kwh.toLocaleString(locale())} kWh · {tr("Gemeten", "Measured")} {solar.actual_kwh.toLocaleString(locale())} kWh</p>
        : canForecast && props.plan?.target_deadline && Date.parse(props.plan.target_deadline) > Date.now() && props.plan.target_soc_pct != null &&
          <p>{tr("Doel van EMS", "EMS target")} · {Math.round(props.plan.target_soc_pct)}% · {time(props.plan.target_deadline)}</p>}
    </div>,
  };
  const cards = visible.map(key => <div key={key} data-day={key}>{blocks[key]}</div>);
  const shortDay = cards.length < 2;
  const timelineFirst = visible[0] === "decisions" && !!props.house;
  return <div className="my-day" data-testid="my-day">
    <div className={props.house ? "energy-pair" : undefined}>
      {urgent && departure}
      {props.house?.(preview, !chartInPlan)}
      <div className="energy-brief">
        {timelineFirst && cards[0]}
        {!urgent && departure}
        {!needsAttention && props.moment}
        <div className="day-heading"><button className="day-glass" onClick={props.openDay}><strong>{tr("Mijn dag", "My day")} ›</strong></button>
          {props.guide && <button className="day-glass" type="button" aria-haspopup="dialog" onClick={props.guide}>{props.firstWeek?tr("Eerste week · dag ","First week · day ")+props.firstWeek+"/7":tr("Wegwijs","Guide")}</button>}
          <button className="day-glass" type="button" aria-expanded={editing} onClick={() => edit(!editing)}>
            {editing ? tr("Gereed", "Done") : tr("Pas aan", "Customize")}</button></div>
        {editing && <div className="day-panel day-editor">
          {props.appearance&&<button type="button" onClick={props.appearance}>{tr("Uiterlijk van mijn huis","Home appearance")} ›</button>}
          {prefs.order.map((key,i) => <div key={key}>
            <label><input type="checkbox" checked={!prefs.hidden.includes(key)} onChange={e =>
              save({ ...prefs, hidden: e.target.checked ? prefs.hidden.filter(k => k !== key) : [...prefs.hidden, key] })} /> {names[key]}</label>
            {[-1,1].map(offset => <button key={offset} type="button" disabled={i + offset < 0 || i + offset >= prefs.order.length}
              aria-label={names[key] + " " + (offset < 0 ? tr("omhoog", "up") : tr("omlaag", "down"))}
              onClick={() => save({ ...prefs, order: moveSection(prefs.order,key,offset) })}>{offset < 0 ? "↑" : "↓"}</button>)}
          </div>)}
          <button type="button" onClick={() => save(defaults)}>{tr("Herstel standaard", "Restore defaults")}</button>
        </div>}
        {cards.slice(timelineFirst ? 1 : 0, 2)}
        {shortDay && props.facts}
      </div>
    </div>
    {props.main}
    {cards.length > 2 && <div className="day-extras">{cards.slice(2)}</div>}
    {!shortDay && props.facts}
  </div>;
}
