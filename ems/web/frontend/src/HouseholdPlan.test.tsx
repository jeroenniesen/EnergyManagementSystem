import {renderToStaticMarkup} from "react-dom/server";
import {expect, test} from "vitest";
import {HouseholdPlan, ChargeBreakdown, type Trial} from "./HouseholdPlan";

test("the selected car interval distinguishes purchases from export value",()=>{
  const text=renderToStaticMarkup(<ChargeBreakdown charge={{grid_kwh:0.25,solar_kwh:0.75,grid_eur:0.05,export_eur:-0.03}}/>);
  expect(text).toContain("0,25 kWh");
  expect(text).toContain("0,75 kWh");
  expect(text).toContain("0,05");
  expect(text).toContain("0,03");
  expect(renderToStaticMarkup(<ChargeBreakdown/>)).toBe("");
});

test("daily charge preserves negative export values and hides non-charging days",async()=>{
  const {DayCharge}=await import("./HouseholdPlan");
  const text=renderToStaticMarkup(<DayCharge day={{solar:1.5,grid:0.5,cost:-0.05}}/>);
  expect(text).toContain("75%");
  expect(text).toContain("1,5 kWh");
  expect(text).toContain("0,5 kWh");
  expect(text).toContain("-");
  expect(renderToStaticMarkup(<DayCharge/>)).toBe("");
});

test("21:00 retains the exact projected level inside the 20–22 block",()=>{
  const trial:Trial={as_of:new Date().toISOString(), zone:"Europe/Amsterdam",
    provisional:false,target:null,due:null,home_target:null,battery_due:null,
    replay:{title:"Proef",lines:["Twee laadstarts"]},
    plans:[{mode:"home",title:"Thuis",detail:"",message:null,cost:null,low_cost:null,low_risk:false,
      solar_kwh:null,grid_kwh:null,events:[{
        at:"2027-01-01T19:00:00Z",until:"2027-01-01T21:00:00Z",date:"2027-01-01",day:"vr",
        time:"20:00",end:"22:00",house_w:800,solar_w:0,battery_w:-800,car_w:0,
        car_pct:null,car_end:null,home_pct:80,home_end:50,action:"home_supply",price:0.22,
        title:"Piek",why:"",levels:{"2027-01-01T20:00:00+00:00":{home:64,car:null}}
      }]}]};
  const render=(minute:string)=>renderToStaticMarkup(<HouseholdPlan trial={trial}
    initialTime={Date.parse("2027-01-01T20:"+minute+":00Z")} unavailable={null}/>);
  const at=render("00");
  expect(at).toContain("21:00");
  expect(at).toContain("64%");
  expect(at).toContain("Twee laadstarts");
  expect(render("05")).toContain("Accustanden bij begin blok");
});
