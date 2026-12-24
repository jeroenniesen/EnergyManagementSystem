import { afterEach, expect, test } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import type { Parallel } from "./CarTrial";
import { confirmedTrips, homeHour, homeWeek } from "./homeWeek";
import { setLangForTests } from "./i18n";
import HomeGuide, { GuideWeek } from "./HomeGuide";

afterEach(()=>setLangForTests("nl"));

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
