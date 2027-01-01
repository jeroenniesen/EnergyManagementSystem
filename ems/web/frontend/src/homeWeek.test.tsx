import { afterEach, expect, test } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import type { Parallel, Session } from "./CarTrial";
import { Bill, Comparison, WeekContent } from "./WeekReview";
import { confirmedTrips, homeHour, homeWeek } from "./homeWeek";
import { setLangForTests } from "./i18n";
import HomeGuide, { GuideWeek } from "./HomeGuide";

afterEach(()=>setLangForTests("nl"));

test("show signed credits, losses and incomplete historical splits",()=>{
  const day={day:"2026-03-29",has_data:true,baseline_cost_eur:1.75,grid_cost_eur:2,
    import_cost_eur:1.95,export_credit_eur:-0.05,battery_cost_eur:0.1,saved_eur:-0.35};
  const html=renderToStaticMarkup(<Bill days={[day]}/>);
  expect(html).toContain("extra kosten");
  expect(html).toContain("−€ 0,05");
  expect(html).not.toContain("Afrondingsverschil");
  const legacy={...day,day:"2026-03-30",export_credit_eur:null};
  expect(homeWeek([day,legacy])).toMatchObject({credit:null,saved:-0.7});
  const noCar=renderToStaticMarkup(<WeekContent data={{days:[day,legacy],car:{enabled:false,soc:null,plan:null}}}/>);
  expect(noCar).not.toContain("Tibber");
  expect(noCar).toContain("uitsplitsing");
});

test("an energy tax refund explains the lower grid cost; days without one add nothing",()=>{
  const day={day:"2027-01-04",has_data:true,baseline_cost_eur:1.75,grid_cost_eur:1.7,
    import_cost_eur:2,export_credit_eur:0.1,tax_refund_eur:0.2,battery_cost_eur:0.1,saved_eur:-0.05};
  const html=renderToStaticMarkup(<Bill days={[day]}/>);
  expect(html).toContain("Teruggave energiebelasting");
  expect(html).not.toContain("Afrondingsverschil");
  const before={...day,day:"2027-01-03",grid_cost_eur:1.9,tax_refund_eur:undefined,saved_eur:-0.25};
  expect(homeWeek([before,day]).refund).toBe(0.2);
  expect(renderToStaticMarkup(<Bill days={[before]}/>)).not.toContain("Teruggave");
});

test("show the frozen comparison separately from a reward and skip unsupported comparisons",()=>{
  const session={departure:"2026-03-29T05:00:00Z",target:80,reason:null,charge_estimate:0.35,charge_actual:0.65,
    reached:"2026-03-29T05:01:00Z",measured_eur:1.1,planned_eur:0.9,receipt:{fee:44},
    quarters:[{start:"2026-03-29T04:45:00Z",end:"2026-03-29T05:00:00Z",
      buy:0.3312,sell:-0.05,home_net_kwh:0.5,measured_kwh:1,planned_kwh:1.04,
      measured_priced_kwh:1,planned_priced_kwh:1,measured_eur:0.5,planned_eur:0.5}]} as Session;
  const html=renderToStaticMarkup(<Comparison r={session} zone="Europe/Amsterdam"/>);
  expect(html).toContain("Stand bij vertrek onbekend");
  expect(html).toContain("Pas na vertrek bevestigd");
  expect(html).toContain("0,20 goedkoper");
  expect(html).toContain("Laadkosten van de auto");
  expect(html).toContain("0,35");
  expect(html).toContain("0,65");
  expect(html).toContain("0,3312");
  expect(html).toContain("1,04 kWh");
  expect(html).toContain("1 kWh / 1 kWh");
  const future=renderToStaticMarkup(<Comparison r={{...session,reached:"2099-01-01T04:30:00Z"}} zone="Europe/Amsterdam"/>);
  expect(future).not.toContain("Eerst bevestigd");
  expect(html).toContain("0,44");
  const excluded=renderToStaticMarkup(<Comparison r={{...session,reason:"limit"}} zone="Europe/Amsterdam"/>);
  expect(excluded).toContain("netgrens");
  expect(excluded).not.toContain("Laadkosten van de auto");
  expect(excluded).not.toContain("goedkoper");
  expect(excluded).not.toContain("0,3312");
});

const now = new Date("2026-03-29T05:30:00Z");
const zone = "Europe/Amsterdam";
const dates = new Set(["2026-03-29"]);
const trial = {declared:true,sessions:[
  {matched:true,departure:"2026-03-28T23:10:00Z",reached:"2026-03-28T23:10:00Z",target:80},
  {matched:true,departure:"2026-03-29T05:00:00Z",reached:"2026-03-29T05:10:00Z",target:75},
  {matched:false,departure:"2026-03-29T05:00:00Z"},
  {matched:true,departure:"2026-03-29T06:00:00Z"},
  {matched:true,departure:"2026-03-28T22:59:00Z"},
]} as Parallel;

test("home time across midnight and daylight saving separates a late first confirmation",()=>{
  expect(homeHour(zone,now)).toBe(7);
  expect(homeHour("invalid",now)).toBe(now.getHours());
  expect(confirmedTrips(trial,dates,"invalid",now)).toEqual([]);
  const trips=confirmedTrips(trial,dates,zone,now);
  expect(trips.map(t=>t.onTime)).toEqual([false,true]);
  expect(trips[0].target).toBe(75);
  expect(confirmedTrips(trial,dates,undefined,now)).toEqual([]);
  expect(confirmedTrips({...trial,declared:false},dates,zone,now)).toEqual([]);
});

test("incomplete or missing days never become zero or extend one side of the comparison",()=>{
  const days=[{day:"2026-03-28",has_data:true,grid_cost_eur:10,saved_eur:null},
    {day:"2026-03-29",has_data:false,grid_cost_eur:20,saved_eur:0}];
  expect(homeWeek(days)).toMatchObject({count:0,saved:null,grid:null});
  const html=renderToStaticMarkup(<GuideWeek days={[...days,
    {day:"2026-03-30",has_data:true,grid_cost_eur:0,saved_eur:-0.35,provisional:true,price_coverage:0.6}]}/>);
  expect(html).toContain("metingen én prijzen");
  expect(html).toContain("1/7");
  expect(html).toContain("voorlopig");
  expect(html).toContain("extra kosten");
  expect(html).toContain("0,35");
  expect(html).not.toContain("Auto");
});

test("household without car sees read-only operation and no EV tasks",()=>{
  setLangForTests("en");
  const html=renderToStaticMarkup(<HomeGuide page="roles" change={()=>{}} dryRun manual={false} openCar={()=>{}}/>);
  expect(html).toContain("observing only");
  expect(html).not.toContain("Tibber");
  expect(html).not.toContain("charger");
});

test("suggest a missing schedule only for an active car",()=>{
  const soc={soc_pct:80, stale:false, anchor_pct:80, anchor_ts:now.toISOString(), added_kwh:0,
    sessions_since_anchor:0, age_hours:0};
  const car={enabled:true,soc,plan:null,needs_schedule:true};
  const props={dryRun:false,manual:false,openCar:()=>{},change:()=>{}};
  expect(renderToStaticMarkup(<HomeGuide page="start" {...props} car={car}/>)).toContain("Nog geen vertrektijd");
  expect(renderToStaticMarkup(<HomeGuide page="start" {...props} car={{...car,paused_for_away:true}}/>)).not.toContain("vertrektijd");
});

test("only administrators get a repair link for an expired grant",()=>{
  const car={enabled:true,soc:null,plan:null,tibber_vehicle:{status:"authorization",linked:false}};
  const props={car,dryRun:false,manual:false,openCar:()=>{},change:()=>{}};
  const reader=renderToStaticMarkup(<HomeGuide page="help" {...props}/>);
  expect(reader).toContain("beheerder");
  expect(reader).not.toContain("Open de Tibber-koppeling");
  expect(renderToStaticMarkup(<HomeGuide page="help" settings={()=>{}} {...props}/>)).toContain("Open de Tibber-koppeling");
});

test("an early target crossing is not the final reading before departure",()=>{
  const early=trial.sessions[0];
  const sessions:Session[]=[
    {...early, departure_status:"below", level_pct:79, reason:"goal"},
    {...trial.sessions[1], reached:null, departure_status:"confirmed"},
  ];
  const trips=confirmedTrips({...trial,sessions},dates,zone,now);
  expect(trips.map(t=>t.onTime)).toEqual([true,false]);
  expect(trips[1].confirmed).toEqual(new Date(early.reached!));
  const html=renderToStaticMarkup(<Comparison r={sessions[0]} zone={zone}/>);
  expect(html).toContain("Laatste meting onder doel");
  expect(html).toContain("Eerst bevestigd");
  expect(html).not.toContain("goedkoper");
});
