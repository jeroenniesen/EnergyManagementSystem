import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, expect, test } from "vitest";
import { setLangForTests } from "./i18n";
import { CarTrial, type Parallel } from "./CarTrial";
afterEach(()=>setLangForTests("nl"));
const config: Parallel = {source:"tibber",declared:true,meter:true,reader:true,tracking:false,balancing:true,sessions:[]};
function render(p:Parallel){
  return renderToStaticMarkup(<CarTrial data={{enabled:true,plan:null,soc:null,parallel:p}}/>);
}
test("gaps are excluded, negative costs don't produce negative bar widths",()=>{
  setLangForTests("en");
  const valid = {departure:"2026-12-19T13:00:00Z",target:80,reason:null,measured_eur:-1,planned_eur:2,
    measured_kwh:10,planned_kwh:10,measured_solar:2,planned_solar:3,planned_start:null,measured_start:null};
  const text=render({...config,sessions:[valid,{...valid,departure:"2026-12-20T13:00:00Z",measured_eur:40,reason:"gap"}]});
  expect(text).toContain("higher in the trial plan");
  expect(text).toContain("1 excluded");
  expect(text).not.toContain("trial-track");
  const sessions = [valid, {...valid,departure:"2026-12-20T13:00:00Z",measured_eur:40,reason:"gap"},
    {...valid,departure:"2026-12-21T13:00:00Z",measured_eur:40,planned_eur:null}];
  const summary=renderToStaticMarkup(<CarTrial page={1} data={{
    enabled:true,plan:null,soc:null,parallel:{...config,sessions}
  }}/>);
  expect(summary).toContain("0 / 1 departures");
  expect(summary).toContain("2 excluded");
  expect(summary).toContain("higher in the trial plan");
});
test("clear distinction between declaration and connection",()=>{
  setLangForTests("nl");
  expect(render({...config,declared:false})).toContain("Bevestig dit");
  expect(render({...config,needs_read_only:true})).toContain("Alleen lezen");
  expect(render(config)).not.toContain("lager in het proefplan");
});
test("profile counts sessions separately and filters out unrelated or old departures",()=>{
  setLangForTests("en");
  const session={departure:"2026-12-19T13:00:00Z",target:80,reason:null,measured_eur:3,planned_eur:2,
    measured_kwh:10,planned_kwh:10,measured_solar:2,planned_solar:3,planned_start:null,measured_start:null,
    age_days:0,matched:true};
  const parallel={...config,sessions:[session,{...session,departure:"b",matched:false},
      {...session,departure:"c",age_days:28}],
    profile:{days:28,minimum:5,review_minimum:10,departures:1,comparable:1,samples:1,sessions:3,session_kwh:30,wall_kwh:25,pack_kwh:22.5,
      efficiency_pct:90,active_w:9400,low_w:9400,high_w:9400,learned:false,review:false}};
  expect(render(parallel)).toContain("1 / 1 departures");
  const html=renderToStaticMarkup(<CarTrial page={2} data={{enabled:true,plan:null,soc:null,parallel}}/>);
  expect(html).toContain("3 completed charger sessions");
  const noScope={...parallel,profile:{...parallel.profile,scope_known:false,departures:0,comparable:0,samples:0}};
  const unknown=renderToStaticMarkup(<CarTrial page={2} data={{enabled:true,plan:null,soc:null,parallel:noScope}}/>);
  expect(unknown).toContain("cannot yet match the car and charger");
  expect(unknown).not.toContain("No departures");
  expect(html).toContain("9.4 kW");
  expect(html).toContain("Waiting for the charger");
  expect(html).toContain("in the battery");
  expect(html).toContain("1/10");
  expect(html).toContain("Tibber stays in control");
  expect(html).not.toContain("What if EMS had charged?");
  const evaluation={confirmed:1,below:0,unknown:0,compared:1,cheaper:0,dearer:1,
    measured_cents:312,planned_cents:350,excluded:{}};
  function review(changes:Partial<Omit<typeof evaluation,"planned_cents">> & {planned_cents?:number|null}) {
    const profile={...parallel.profile,evaluation:{...evaluation,...changes}};
    return renderToStaticMarkup(<CarTrial page={2} data={{enabled:true,plan:null,soc:null,parallel:{...parallel,profile}}}/>);
  }
  expect(review({})).toContain("more in the trial plan");
  expect(review({planned_cents:312})).toContain("Same cost");
  expect(review({planned_cents:280})).toContain("less in the trial plan");
  expect(review({compared:0,planned_cents:null,excluded:{gap:1}})).toContain("No cost comparison yet");
  expect(review({excluded:{gap:1}})).toContain("1 × Incomplete or inconsistent readings");
});

test("a missed capture never suggests an available plan",()=>{
  setLangForTests("en");
  const capture={code:"started",summary:{nl:"Laden",en:"Already charging"},guide:{nl:"Geen plan",en:"No trial"}};
  const html=render({...config,capture});
  expect(html).toContain("Only plans saved before charging count");
  expect(html).not.toContain("View trial plan");
  expect(html).not.toContain("Waiting for a complete plan");
});

test("the 28-day card never treats missing costs as an equal-cost result",()=>{
  setLangForTests("en");
  const profile={days:28,minimum:5,review_minimum:10,comparable:0,departures:0,
    samples:0,sessions:2,session_kwh:20,efficiency_pct:null,active_w:null,low_w:null,
    high_w:null,learned:false,review:false};
  const empty=render({...config,profile});
  expect(empty).toContain("How smart is our charging?");
  expect(empty).not.toContain("Export ↑");
  expect(empty).not.toContain("Same cost");
  expect(render({...config,profile:{...profile,scope_known:false}})).toContain("Comparison paused");
  expect(render({...config,declared:false,profile})).not.toContain("How smart is our charging?");
  const evaluation={confirmed:1,below:0,unknown:0,compared:1,cheaper:0,dearer:0,
    measured_cents:380,planned_cents:380,excluded:{}};
  const trial={...config,export_available:true,profile:{...profile,comparable:1,departures:1,evaluation}};
  expect(render(trial)).toContain("Export ↑");
  expect(render(trial)).toContain("Same cost");
  evaluation.planned_cents=410;
  expect(render(trial)).toContain("0.30 more");
  evaluation.planned_cents=360;
  expect(render(trial)).toContain("0.20 less");
});

test("a missed charge shows a single route to readings",()=>{
  setLangForTests("nl");
  const capture={code:"started",summary:{nl:"Laden",en:"Already charging"},guide:{nl:"Geen plan",en:"No trial"}};
  const profile={days:28,minimum:5,review_minimum:10,comparable:0,departures:0,samples:0,
    sessions:2,session_kwh:20,efficiency_pct:null,active_w:null,low_w:null,high_w:null,
    learned:false,review:false};
  const html=render({...config,capture,profile});
  expect(html).toContain("Laden al begonnen");
  expect(html.match(/Bekijk meetgegevens/g)).toHaveLength(1);
});

test("the summary labels the estimate, the departures list never assigns a Tibber win",()=>{
  const profile={days:28,minimum:5,review_minimum:10,comparable:10,departures:10,
    samples:5,sessions:10,session_kwh:20,efficiency_pct:null,active_w:null,low_w:null,
    high_w:null,learned:true,review:true,evaluation:{confirmed:10,below:0,unknown:0,
      compared:10,cheaper:0,dearer:10,measured_cents:380,planned_cents:430,excluded:{}}};
  const sessions=[{departure:"2026-12-19T13:00:00Z",age_days:1,matched:true,target:80,reason:null,
    measured_eur:1,planned_eur:2,measured_kwh:10,planned_kwh:10,measured_solar:2,planned_solar:3,
    planned_start:null,measured_start:null}];
  const html=renderToStaticMarkup(<CarTrial page={1} data={{
    enabled:true,plan:null,soc:null,parallel:{...config,profile,sessions}
  }}/>);
  expect(html).toContain("Simulatie");
  expect(html).toContain("Vertrekken tonen");
  expect(html).toContain("hoger in het proefplan");
  expect(html).not.toContain("Tibber goedkoper");
  expect(html).toContain("EMS neemt het laden niet automatisch over");
});
