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
