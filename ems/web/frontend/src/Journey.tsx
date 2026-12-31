import { useState } from "react";
import { locale, tr } from "./i18n";
import { Icon } from "./icons";
import type { CarPlanResp } from "./CarCard";
import { useReadingAge } from "./ChargerCard";
import { RideHouse, ChargeCurve, useForecast, ForecastControls } from "./RideForecast";
import { readiness, departureTitle, estimatedLevel } from "./departureStatus";
import { CarTrial } from "./CarTrial";
import { SettingsTrip } from "./SettingsTrip";
import { CustomRide } from "./PersonalArt";
import vehicle from "./vehicle.svg?raw";
import "./vehicle.css";

type Energy = { grid_kwh: number; solar_kwh: number; cost_eur: number | null };
type Window = Energy & {
  pv_w?:number|null; house_w?:number|null; battery_w?:number|null; phases?:number|null;
  start: string; end: string; end_pct: number; source: "solar" | "grid" | "mixed"; power_w: number;
};
type Option = Energy & {
  status: "met" | "planned" | "incomplete" | "shortfall";
  ready_by: string; latest_start?: string | null; finish_at: string | null; end_pct: number; target_pct: number; windows: Window[];
};
export type JourneyData = {
  personal?:boolean; assumed_w?:number; earlier_supported?:boolean; simulation?: boolean; version?:string; efficiency?:number;
  recommended: Option;
  battery_may_supply_car?: boolean;
  immediate: Option; limited: boolean; home_complete: boolean; prices_complete: boolean; solar_complete: boolean;
};

const pct = (n: number) => Math.floor(n + .00001) + "%";
const amount = (n: number | null) => n == null ? "—" :
  n.toLocaleString(locale(), { style: "currency", currency: "EUR" });
function source(w: Window) {
  if (w.source === "solar") return tr("Laden met de zon", "Solar charging");
  if (w.source === "mixed") return tr("Zon en netstroom", "Solar and grid");
  if ((w.cost_eur ?? 0) < 0) return tr("Negatieve stroomprijs", "Negative price");
  return tr("Laden via het net", "Grid charging");
}

export function Journey({ data, plan, canEdit, refresh, settings }: {
  settings?: () => void;
  data: CarPlanResp; plan: JourneyData; canEdit: boolean; refresh: () => void;
}) {
  const [selected, select] = useState("now");
  const [immediate, compare] = useState(false);
  const [editing, edit] = useState(false);
  const [house,setHouse] = useState(false);
  const [tab,open] = useState(0);
  const f=useForecast(plan);
  const option = immediate ? plan.immediate : f.option??plan.recommended;
  const timeZone = data.time_zone;
  const when = (t: string) => new Date(t).toLocaleString(locale(), {
    timeZone, weekday: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  });
  const w = option.windows.find(x => x.start === selected);
  const departure = selected === "departure";
  const preview = !!w || departure;
  const stamp = w?.start ?? (departure ? option.ready_by : new Date().toISOString());
  const hour = Number(new Date(stamp).toLocaleString("en-GB", { timeZone, hour: "2-digit", hourCycle: "h23" }));
  const soc = data.soc!.soc_pct;
  const current = w?.end_pct ?? (departure ? option.end_pct : soc);
  const state = data.charger?.state;
  const { fresh, measured } = useReadingAge(data.charger);
  const live = fresh && !data.charger?.warning && ["charging","connected","unplugged"].includes(state ?? "");
  const connected = live && state !== "unplugged";
  const charging = connected && state === "charging";
  const first = option.windows[0];
  const total = option.solar_kwh + option.grid_kwh;
  const status = !live ? tr("Aansluiting onbekend", "Plug status unknown")
    : !connected ? tr("Niet aangesloten", "Unplugged")
    : charging ? tr("De auto laadt", "Charging") : tr("Aangesloten", "Connected");
  const constrained = plan.limited && option.status === "shortfall";
  const estimated = estimatedLevel(data.soc);
  const gap = Math.max(0, Math.ceil(option.target_pct-option.end_pct));
  const title = option.status === "met" ? estimated ? tr("Geschatte accustand", "Estimated battery level") : tr("Je hebt genoeg voor vertrek", "Ready to leave")
    : option.status === "incomplete" ? tr("Je plan is nog niet compleet", "Your plan is incomplete")
    : tr("Je laadplan tot vertrek", "Your charging plan");
  const detail = option.status === "met" && estimated
    ? tr("Ritten sinds de invoer zijn onbekend. Controleer de stand in de auto.", "Trips since entry are unknown. Check the car’s battery level.")
    : constrained ? tr("Het laadvermogen is nu beperkt.", "Charging power is currently limited.")
    : option.status === "met" ? tr("Laden is niet nodig.", "No charging needed.")
    : option.status === "shortfall" ? tr("Kies een lager doel of vertrek later.", "Set a lower target or leave later.")
    : option.status === "incomplete" ? tr("We rekenen opnieuw zodra er meer gegevens zijn.", "We’ll update as more data arrives.")
    : "";
  const solar = w?.source === "solar";
  const activity = charging && !preview || !!w;
  const tibber = data.parallel?.declared;
  const focus=w??(departure?option.windows.at(-1):first);
  const day=focus && new Date(focus.start).toLocaleDateString("sv-SE",{timeZone});
  const stateNow = readiness(data, fresh);
  const example = immediate || f.variant;
  const tibberReminder = tibber ? tr(" Controleer je vertrekdoel in Tibber.", " Check your departure target in Tibber.") : "";
  const guidance = f.variant ? f.loading ? tr("Voorbeeld berekenen… Je ziet nog het basisplan.","Calculating… Still showing the base plan.")
    : !f.option ? tr("Voorbeeld niet beschikbaar. Je ziet het basisplan.","Preview unavailable. Showing the base plan.")
    : tr("Rekenvoorbeeld. Je vertrek en de laadregeling blijven gelijk.","What-if only. Departure and charging controls are unchanged.")
    : immediate ? tr("Zo vroeg mogelijk laden. Dit is alleen een voorbeeld.","Earliest possible charge. Preview only.")
    : stateNow === "check" ? tr("De laadpaal bevestigt de aansluiting niet. Het plan geldt alleen als je auto is aangesloten.", "No confirmed connection from your charger. This estimate assumes your car is plugged in.") + tibberReminder
    : stateNow === "plug" ? (first
        ? tr("Sluit de auto aan vóór ", "Plug in before ") + when(first.start) + "."
        : tr("De kabel is los. Na aansluiten werkt EMS de schatting bij.", "Your car is unplugged. EMS will update the estimate when you plug in."))
      + tibberReminder
    : tibber ? tr("EMS schat de laadtijden. Controleer je vertrekdoel in Tibber.", "EMS estimates these times. Check your departure target in Tibber.")
    : plan.limited && fresh ? tr("De laadpaal begrenst nu het vermogen. We rekenen met die lagere grens.", "Your charger is limiting power. The estimate uses that lower limit.")
    : tr("EMS geeft advies. Je bedient zelf de laadpaal.", "Advice only. You control the charger.");
  const model=[data.car?.brand,data.car?.model].filter(Boolean).join(" ");
  const titleText = !example && stateNow ? departureTitle(stateNow, data) : option.status==="shortfall" ? pct(option.end_pct)+tr(" bij vertrek in plaats van "," at departure instead of ")+pct(option.target_pct)
    : option.status==="planned" && option.finish_at
    ? pct(option.target_pct)+" · "+tr("verwacht ","expected ")+when(option.finish_at)
    : title;
  const difference = !immediate && !f.variant && option.status==="planned" && plan.immediate.status==="planned"
    && plan.prices_complete && plan.immediate.cost_eur!=null && option.cost_eur!=null
    ? plan.immediate.cost_eur-option.cost_eur : 0;
  const explanation = immediate
    ? tr("Je ziet het vroegste laadmoment binnen de grenzen van je huis.", "This shows the earliest charging within your home limits.")
    : difference >= .01 ? tr("Met deze laadmomenten kost de netstroom naar schatting ","At these times, grid power costs an estimated ")
      +amount(difference)+tr(" minder dan bij direct laden. Gemiste terugleververgoeding telt hierin niet mee.", " less than charging immediately. This excludes forgone export earnings.")
    : first?.source==="solar" ? tr("Bij de eerste laadstap is er na verbruik van huis en thuisaccu nog genoeg zon voor de auto.",
      "At the first charge, there is enough solar left for the car after home and battery demand.")
    : tr("Eerst reserveren we stroom voor je huis en thuisaccu. Daarna vergelijken we wat laden kost met wat terugleveren oplevert.",
      "We reserve power for your home and battery first, then compare charging costs with export earnings.");
  const activeTab=tibber?tab:0;
  return <div data-testid="journey">
    {tibber && <div className="ride-tabs trial-options">
      {[tr("Volgende rit","Next trip"),tr("Terugblik","History"),tr("Meetgegevens","Readings")].map((t,i)=>
        <button key={i} aria-pressed={i===tab} onClick={()=>open(i)}>{t}</button>)}
    </div>}
    {/* Keep the history picker mounted when switching between trips and readings. */}
    {tibber && <CarTrial data={data} settings={settings} page={activeTab} open={open}/>}
    <div hidden={activeTab!==0}>
    <section className="ride">
    <div className="ride-hero">
      <small><Icon name="car"/> {model && model+" · "}{status} · {tibber ? tr("Tibber regelt het laden","Tibber controls charging") : tr("Alleen advies", "Advice only")}</small>
      <h2 aria-live="polite">{example && tr("Voorbeeld · ", "Preview · ")}{titleText}</h2>
      <small>{tr("Vertrek","Departure")} · {when(option.ready_by)} · {tr("doel", "target")} {pct(option.target_pct)}</small>
      {f.variant && <div className="ride-between">
        <small>{tr("Oorspronkelijk vertrek","Original departure")} · {when(plan.recommended.ready_by)}
          {tibber && tr(" · Wijzig je echte vertrek in Tibber."," · Change your actual departure in Tibber.")}</small>
        <button onClick={()=>{f.reset();select("now")}}>{tr("Terug naar mijn plan","Back to my plan")}</button>
      </div>}
      {timeZone && timeZone !== Intl.DateTimeFormat().resolvedOptions().timeZone &&
        <small>{tr("Huistijd · ","Home time · ")}{timeZone}</small>}
      {!example && stateNow==="check" && Number.isFinite(measured) &&
        <small>{tr("Laatste signaal van de laadpaal · ", "Last charger signal · ")}{when(new Date(measured).toISOString())}</small>}
      {!example && stateNow==="planned" && option.finish_at && <small>{tr("EMS verwacht het doel rond ", "EMS estimates completion around ")}{when(option.finish_at)}</small>}
      {estimated && data.soc && Number.isFinite(data.soc.age_hours) && <small>{tr("Geschat · invoer ", "Estimated · entered ")}{Math.round(data.soc.age_hours)}{tr(" uur geleden","h ago")}</small>}
      {option.status==="shortfall" && <div>{gap}{gap === 1 ? tr(" procentpunt tekort"," percentage point short") : tr(" procentpunten tekort"," percentage points short")}</div>}
      {option.status!=="planned" && <div>{detail}</div>}
      {(option.status!=="met" || f.variant || immediate) && <p role="status">{guidance}</p>}
      {house && preview && focus?.house_w!=null ? <><RideHouse moment={focus}/><small>{tr("Gemiddeld volgens EMS","EMS average forecast")} · {when(focus.start)} – {when(focus.end)}</small></> : <>
      {/* Only the bundled, static illustration is injected. */}
      <div className={"scene" + (activity ? " running" : connected || departure ? "" : " off")}
        data-sky={!solar && (hour < 7 || hour >= 19) ? "night" : w?.source === "grid" ? "cloud" : "day"}
        ><CustomRide original={vehicle}/></div></>}
      {focus?.house_w!=null && <div className="trial-options ride-mode">{[tr("Auto","Car"),tr("Huis","Home")].map((name,i)=><button key={i} aria-pressed={(house && preview)===!!i} onClick={()=>{setHouse(!!i);if(i && !preview) select(focus.start)}}>{name}</button>)}</div>}
      <div className="ride-readout" aria-live="polite">
        {preview ? <button onClick={()=>select("now")}>{tr("Terug naar nu", "Back to now")} · {when(w?.end ?? option.ready_by)}</button>
          : first ? <span>{tr("Startadvies", "Suggested start")} · {when(first.start)}</span> : status}
      </div>
      <div className="ride-between"><strong>{preview ? tr("Verwacht", "Expected") : tr("Nu", "Now")} {pct(current)}</strong>
        <span>{tr("Doel","Target")} {pct(option.target_pct)}</span></div>
      <ChargeCurve windows={option.windows} soc={soc} zone={timeZone} active={w??(departure?focus:undefined)} pick={select}/>
      {!option.windows.length && <div className="ride-level"><i style={{width:pct(current)}}/><b style={{left:pct(option.target_pct)}}/></div>}
      <div className="ride-actions">
        {f.canShift && plan.simulation && !editing && !f.variant && !immediate && Date.parse(f.deadline)-3600000>Date.now() &&
          <button onClick={()=>{select("now");f.shift(60)}}>{tr("Bekijk een uur eerder vertrek","Preview leaving an hour earlier")}</button>}
        {canEdit && data.next_trip_supported && <button aria-expanded={editing} onClick={()=>edit(!editing)}>
          <Icon name="planner"/>{tibber ? tr("Vertrek in EMS aanpassen","Edit EMS departure") : tr("Vertrek aanpassen","Edit departure")}</button>}
        {plan.recommended.status !== "met" && <button aria-pressed={immediate} onClick={()=>{compare(!immediate);f.reset();select("now");}}>
          <Icon name="bolt"/>{immediate ? tr("Terug naar plan", "Back to plan") : tr("Wat als ik nu laad?","What if I charge now?")}</button>}
      </div>
      {editing && tibber && <p>{tr("Je wijzigt alleen de berekening in EMS. Pas je vertrek ook aan in Tibber.", "Only the EMS estimate changes. Update your departure in Tibber as well.")}</p>}
      {editing && <SettingsTrip canEdit={canEdit} capacity={0} onSave={()=>{edit(false); refresh();}}/>}
      <div className="ride-between"><span>{plan.battery_may_supply_car ? tr("Netkosten zonder thuisbatterij", "Grid cost without battery support") : tr("Geschatte netkosten", "Estimated grid cost")} <strong>{amount(option.cost_eur)}</strong></span>
        <span>{tr("Eigen zon","Own solar")} <strong>{total ? pct(100*option.solar_kwh/total) : "—"}</strong></span></div>
      {tibber && data.parallel?.profile && <button className="ride-profile" onClick={()=>open(2)}>
        <span>{plan.personal?tr("Je eigen laadprofiel","Your charging profile"):tr("Voorlopige schatting","Preliminary estimate")}</span>
        <strong>{plan.assumed_w!=null?(plan.assumed_w/1000).toLocaleString(locale())+" kW · ":""}{plan.efficiency?.toLocaleString(locale(),{style:"percent",maximumFractionDigits:1})} ›</strong>
      </button>}
      <details><summary>{tr("Bekijk berekening","View estimate")}</summary>
        {plan.efficiency!=null && <p>{plan.personal?tr("Geschat laadrendement","Estimated efficiency"):tr("Ingesteld laadrendement","Configured efficiency")} · {Math.round(plan.efficiency*100)}%</p>}
        {option.latest_start && <p>{tr("Uiterlijk starten","Latest start")} · {when(option.latest_start)}</p>}
        {option.grid_kwh.toLocaleString(locale(),{maximumFractionDigits:2})} kWh {tr("net","grid")} + {option.solar_kwh.toLocaleString(locale(),{maximumFractionDigits:2})} kWh {tr("zon","solar")}.
        {" "}{tr("Netkosten zijn exclusief gemiste terugleververgoeding.", "Grid costs exclude forgone export earnings.")}
        {!plan.solar_complete && tr(" Ontbrekende zon telt niet mee.", " Missing solar forecasts are excluded.")}
        {!plan.home_complete && tr(" De thuisbatterij is deels onbekend.", " Home battery forecast incomplete.")}
      </details>
    </div>
    <div className="ride-track">
      {data.parallel && !tibber && <CarTrial data={data} settings={settings}/>}
      <div className="ride-between"><h3>{tr("Tot je vertrek","Until departure")}</h3></div>
      {!plan.prices_complete && <p>{tr("Nog niet alle tarieven zijn bekend.", "Some prices are still unknown.")}</p>}
      <div className="ride-list">
        <button aria-pressed={!preview} onClick={()=>select("now")}><Icon name="activity"/>
          <span>{tr("Nu","Now")}<small>{status}</small></span>{pct(soc)}</button>
        {option.windows.map(x=><button key={x.start} aria-pressed={w===x} onClick={()=>select(x.start)}>
          <Icon name={x.source === "solar" ? "solar" : "bolt"}/>
          <span>{source(x)}<small>{when(x.start)} – {when(x.end)}</small>
          {Number.isFinite(x.solar_kwh+x.grid_kwh) && <small>{(x.solar_kwh+x.grid_kwh).toLocaleString(locale(),{maximumFractionDigits:2})} kWh · {amount(x.cost_eur)}</small>}</span>{pct(x.end_pct)}
        </button>)}
        <button aria-pressed={departure} onClick={()=>select("departure")}><Icon name="flag"/>
          <span>{tr("Vertrek", "Departure")}<small>{when(option.ready_by)}</small></span>{pct(option.end_pct)}</button>
      </div>
      {option.status!=="met" && <div className="ride-why" aria-live="polite">{w ? <>
        <strong>{source(w)} · {(w.power_w/1000).toLocaleString(locale(),{maximumFractionDigits:1})} kW{w.phases?" · "+w.phases+"φ":""}</strong>
        <p>{when(w.end)} · {pct(w.end_pct)} · {amount(w.cost_eur)}</p>
      </> : <><strong>{tr("Waarom dit plan?", "Why this plan?")}</strong>
        <p>{explanation}</p></>}</div>}
      {plan.simulation && !immediate && option.status!=="met" && <>
        <ForecastControls forecast={f} zone={timeZone} tibber={tibber} day={day} update={()=>select("now")}/>
        {f.variant && <div role="status">{f.option ? pct(option.end_pct)+" / "+pct(option.target_pct)
          +tr(" bij vertrek · net ", " at departure · grid ")+option.grid_kwh.toLocaleString(locale(),{maximumFractionDigits:1})
          +" kWh · "+amount(option.cost_eur) : guidance}</div>}
      </>}
      {tibber && data.parallel?.active && <details><summary>{tr("Vastgelegd proefplan","Saved trial plan")}</summary><CarTrial data={data} frozen/></details>}
    </div>
    </section>
    </div>
  </div>;
}
