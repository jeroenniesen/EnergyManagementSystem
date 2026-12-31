import { expect, test } from "vitest";
import { exportingSolar, currentFlows, flowFrames } from "./energyFlow";
import type { EnergyStoryData } from "./EnergyStory";

const meter = {
  solar_power_w: 4800,
  grid_power_w: -1200,
  battery_power_w: -2400,
  house_load_w: 1200,
  non_ev_load_w: 1200,
};

test("outward power is positive and the car is counted only once", () => {
  expect(currentFlows(meter, {})).toEqual({ solar: -4800, grid: 1200, battery: 2400, home: 1200, car: 0 });
  expect(
    currentFlows(
      {
        ...meter,
        grid_power_w: 9000,
        battery_power_w: 800,
        solar_power_w: 0,
        house_load_w: 9800,
        non_ev_load_w: 800,
      },
      {},
    ),
  ).toEqual({ solar: -0, grid: -9000, battery: -800, home: 800, car: 9000 });
});
test("stale and missing measurements do not flow", () => {
  expect(currentFlows(meter, { grid: "stale" })).toMatchObject({ grid: null, home: null, car: null });
  expect(currentFlows({ ...meter, battery_reachable: false }, {})).toMatchObject({
    battery: null,
    home: null,
  });
  expect(currentFlows({ ...meter, solar_power_w: null }, {}).solar).toBeNull();
  expect(currentFlows(meter, { ev: "missing" })).toMatchObject({ home: 1200, car: null });
});
test("a recorded reading wins at a join, distinct DST instants remain distinct", () => {
  const slot = { start: "2026-10-25T02:30:00+02:00", grid_w: 500, solar_w: 0, battery_w: 0, load_w: 500 };
  const frames = flowFrames({
    window: "next",
    slots: [{ ...slot, start: "invalid" }, { ...slot, start: "2026-10-25T02:30:00+01:00" }, slot],
    recent: [slot],
  } as EnergyStoryData);
  expect(frames.map((f) => f.kind)).toEqual(["measured", "forecast"]);
  expect(frames[0].flows.car).toBeNull();
});


test("the house shows the level before charging and never bridges a missing quarter", () => {
  const slot = { grid_w: 4000, solar_w: 0, battery_w: -3500, load_w: 500, action: "grid_charge" };
  const frames = flowFrames({
    window: "next", now: "2026-12-17T14:02:00Z", current_soc_pct: 42,
    slots: [
      { ...slot, start: "2026-12-17T14:00:00Z", soc_pct: 49 },
      { ...slot, start: "2026-12-17T14:15:00Z", soc_pct: 57 },
      { ...slot, start: "2026-12-17T14:45:00Z", soc_pct: 70 },
    ],
  } as EnergyStoryData);
  expect(frames.map(f => f.soc)).toEqual([42, 49, null]);
});

test("only recommend an appliance for fresh PV export without battery discharge", () => {
  expect(exportingSolar(currentFlows(meter, null))).toBe(true);
  expect(exportingSolar(currentFlows(meter, {battery:"stale"}))).toBe(false);
  expect(exportingSolar(currentFlows({...meter,grid_power_w:1200}, null))).toBe(false);
  expect(exportingSolar(currentFlows({...meter,battery_power_w:500}, null))).toBe(false);
  expect(exportingSolar(currentFlows({...meter,solar_power_w:0}, null))).toBe(false);
});
