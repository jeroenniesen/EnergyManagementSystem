import { afterEach, expect, test } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import type { CarPlanResp } from "./CarCard";
import { readiness, DepartureLink, departureTitle } from "./departureStatus";
import { setLangForTests } from "./i18n";
import { actionReason, MyDay } from "./MyDay";
import { Journey } from "./Journey";
import { CarTrial, type Parallel } from "./CarTrial";

afterEach(()=>setLangForTests("nl"));

function data(status = "planned", state = "connected", current = 42): CarPlanResp {
  const option = {status:status as NonNullable<CarPlanResp["journey"]>["recommended"]["status"],
    ready_by:"2026-06-30T05:30:00Z",target_pct:80,end_pct:68,finish_at:null,windows:[],
    cost_eur:null,grid_kwh:0,solar_kwh:0};
  return { enabled: true, plan:null, soc: {soc_pct: current, stale: false, anchor_pct:current,
      anchor_ts:"2026-06-29T15:00:00Z",added_kwh:0,age_hours:0,sessions_since_anchor:0},
    journey: {recommended:option,immediate:option,limited:false,prices_complete:true,
      home_complete:true,solar_complete:true},
    charger:{state, recent:[], age_s:0, observed_at:null},
    time_zone:"Europe/Amsterdam" };
}

test.each([
  ["planned","connected",42,"planned"],["planned","charging",42,"planned"],
  ["planned","unplugged",42,"plug"],["planned","fault",42,"check"],
  ["met","unplugged",82,"enough"],["shortfall","charging",60,"short"],
  ["incomplete","connected",42,"incomplete"],
])("departure %s, %s at %i", (plan,state,pct,result)=>{
  expect(readiness(data(String(plan),String(state),Number(pct)),true)).toBe(result);
});

test("unknown signals never mean unplugged, disabled and away homes stay quiet",()=>{
  const d=data("planned","unplugged");
  expect(readiness(d,false)).toBe("check");
  expect(readiness({...d,charger:undefined},false)).toBe("planned");
  expect(readiness({...d,soc:null},true)).toBe("waiting");
  expect(readiness({...d,charger:{...d.charger!,warning:true}},true)).toBe("check");
  for (const props of [{enabled:false},{paused_for_away:true},{skip_today:{active:true}}]) {
    const plan = {...d, ...props};
    expect(renderToStaticMarkup(<DepartureLink data={plan} state={readiness(plan,true)} open={()=>{}}/>)).toBe("");
  }
  expect(renderToStaticMarkup(<DepartureLink data={d} state={readiness(d,true)} open={()=>{}}/>)).toContain("07:30");
});

test("confirmation after the deadline is not proof of on-time readiness",()=>{
  const d=data();
  const parallel: Parallel = {source:"tibber",declared:true,meter:true,reader:true,tracking:false,balancing:true,
    sessions:[{departure:"2026-06-30T05:30:00Z",reached:"2026-06-30T05:35:00Z",target:80,
      reason:null,measured_eur:7.6,planned_eur:7.2,measured_kwh:38,planned_kwh:38,
      measured_solar:0,planned_solar:0,planned_start:null,measured_start:null}]};
  const text=renderToStaticMarkup(<CarTrial data={{...d,parallel}}/>);
  expect(text).toContain("Pas na vertrek bevestigd");
  expect(text).toContain("Simulatie · ");
  expect(text).not.toContain("Tibber stuurde het laden");
});

test("missing and expired Tibber access call for different actions", () => {
  setLangForTests("en");
  const hint = (status:string) => renderToStaticMarkup(<DepartureLink state="waiting"
    data={{...data(),needs_anchor:true,soc:null,journey:undefined,tibber_vehicle:{status,linked:true}}}
    open={()=>{}}/>);
  expect(hint("older")).toContain("Waiting for Tibber");
  expect(hint("authorization")).toContain("Check your Tibber connection");
});

test("a confirmed loose cable keeps the suggested time and Tibber reminder", () => {
  setLangForTests("en");
  const d = data("planned", "unplugged");
  d.parallel = {source:"tibber",declared:true,meter:true,reader:true,tracking:false,balancing:true,sessions:[]};
  const journey = d.journey!;
  journey.recommended.windows = [{start:"2026-06-30T01:15:00Z",end:"2026-06-30T02:15:00Z",
    source:"grid",power_w:4000,grid_kwh:4,solar_kwh:0,cost_eur:1,end_pct:48}];
  const html = renderToStaticMarkup(<Journey data={d} plan={journey} canEdit={false} refresh={()=>{}}/>);
  expect(html).toMatch(/Plug in before [^<]+03:15/);
  expect(html).toContain("Check your departure target in Tibber");
  expect(html).not.toContain("No comparison yet");
  expect(html).not.toContain("Edit EMS departure");
  const uncertain = {...d, charger:{...d.charger!,age_s:120}};
  const message = renderToStaticMarkup(<Journey data={uncertain} plan={journey} canEdit={false} refresh={()=>{}}/>);
  expect(message).toContain("Check the charging cable");
  expect(message).toContain("Check your departure target in Tibber");
  expect(message).not.toContain("Plug in before");

});

test("selected time only claims a price advantage with two known prices", () => {
  setLangForTests("en");
  expect(actionReason("grid_charge", 0.1, 0.3)).toContain("costs less");
  expect(actionReason("grid_charge", 0.1, null)).not.toContain("costs less");
  expect(actionReason("discharge", null, 0.3)).not.toContain("costs more");
});

test("urgent car action appears exactly once and never outranks a home warning", () => {
  const view = (plan:CarPlanResp, prioritize:boolean) => renderToStaticMarkup(
    <MyDay story={null} plan={null} dryRun={false} manual={false} measured={-1.9} expected={null}
      openDay={()=>{}} advice={null} savings={null} moment={null} canPreview={false} facts={null}
      house={()=><div>HOUSE</div>} trip={{data:plan,open:()=>{},prioritize}}/>
  );
  const car = data("planned", "unplugged");
  const urgent = view(car,true);
  expect(urgent.match(/day-departure/g)).toHaveLength(1);
  expect(urgent.indexOf("day-departure")).toBeLessThan(urgent.indexOf("HOUSE"));
  const warning = view(car,false);
  expect(warning.indexOf("day-departure")).toBeGreaterThan(warning.indexOf("HOUSE"));
  const noCar = view({...car,enabled:false},true);
  expect(noCar).not.toContain("day-departure");
  expect(noCar).toContain("HOUSE");
  expect(noCar).toContain("Extra kosten tot nu toe");
});

test("the trial keeps the estimated level, goal and Tibber action together",()=>{
  const d=data("shortfall","charging");
  d.parallel={source:"tibber",declared:true,meter:true,reader:true,tracking:false,balancing:true,sessions:[]};
  d.focus="risk";
  const render=(fresh:boolean)=>renderToStaticMarkup(<DepartureLink data={d} state={readiness(d,fresh)} open={()=>{}}/>);
  expect(render(true)).toContain("68% bij vertrek");
  expect(render(true)).toContain("80%");
  expect(render(true)).toContain("Controleer je vertrek in Tibber");
  expect(render(false)).not.toContain("Tibber");
  expect(render(false)).toContain("Controleer de laadkabel");
});

test("three charges since a manual anchor do not prove readiness", () => {
  const d = data("met","connected",100);
  Object.assign(d.soc!, {age_hours:48, added_kwh:44.55, sessions_since_anchor:3});
  expect(departureTitle("enough", d)).toContain("geschatte accustand");
  Object.assign(d.soc!, {source:"manual",source_label:"Handmatig"});
  expect(departureTitle("enough", d)).toContain("geschatte accustand");
  Object.assign(d.soc!, {source:"tibber",source_label:"Tibber",age_hours:0});
  expect(departureTitle("enough", d)).toContain("gehaald");
});

test("a shortfall keeps the Tibber action and removes earlier departure previews", () => {
  const d = data("shortfall","charging");
  d.parallel = {source:"tibber",declared:true,meter:true,reader:true,tracking:false,balancing:true,sessions:[]};
  const plan = d.journey!;
  plan.simulation = plan.earlier_supported = true;
  plan.recommended.ready_by = new Date(Date.now()+7200000).toISOString();
  const text = renderToStaticMarkup(<Journey data={d} plan={plan} canEdit={false} refresh={()=>{}}/>);
  expect(text).toContain("12 procentpunten tekort");
  expect(text).toContain("Controleer je vertrek in Tibber");
  expect(text).not.toContain("eerder vertrek");
  expect(text).not.toContain("Eerder vertrekken?");
});
