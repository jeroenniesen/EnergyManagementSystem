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
  expect(text).toContain("more with EMS");
  expect(text).toContain("1 excluded");
  expect(text).not.toContain("trial-track");
  const sessions = [valid, {...valid,departure:"2026-12-20T13:00:00Z",measured_eur:40,reason:"gap"},
    {...valid,departure:"2026-12-21T13:00:00Z",measured_eur:40,planned_eur:null}];
  const summary=renderToStaticMarkup(<CarTrial page={1} data={{
    enabled:true,plan:null,soc:null,parallel:{...config,sessions}
  }}/>);
  expect(summary).toContain("0 / 1 departures");
  expect(summary).toContain("2 excluded");
  expect(summary).toContain("more with EMS");
});
test("clear distinction between declaration and connection",()=>{
  setLangForTests("nl");
  expect(render({...config,declared:false})).toContain("Bevestig dit");
  expect(render({...config,needs_read_only:true})).toContain("Alleen lezen");
  expect(render(config)).not.toContain("lager met EMS");
});
