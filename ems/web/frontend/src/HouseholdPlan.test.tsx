import {renderToStaticMarkup} from "react-dom/server";
import {expect, test} from "vitest";
import {ChargeBreakdown} from "./HouseholdPlan";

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
