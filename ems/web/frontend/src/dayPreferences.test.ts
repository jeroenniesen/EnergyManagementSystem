import { describe, expect, it } from "vitest";
import type { BatteryPlanData } from "./EnergyStory";
import { defaults, moveSection, preferences, upcoming } from "./dayPreferences";

describe("personal dashboard", () => {
  it("recovers corrupt preferences and preserves new cards", () => {
    expect(preferences("not json")).toEqual(defaults);
    expect(preferences('{"order":["advice","advice","other"],"hidden":["other","summary"]}')).toEqual({
      order: ["advice","decisions","summary","savings"], hidden: ["summary"],
    });
  });
  it("only moves an existing section within the list", () => {
    const order = moveSection(defaults.order,"summary",-1);
    expect(order[0]).toBe("summary");
    expect(moveSection(order,"summary",-1)).toBe(order);
    expect(defaults.order[0]).toBe("decisions");
    const saved = ["summary", "decisions", "advice", "savings"];
    expect(preferences(JSON.stringify({order: saved})).order).toEqual(saved);
  });
  it("excludes elapsed, invalid and paused forecasts", () => {
    const step = (hour: string) => ({ start: "2026-06-05T" + hour + ":00:00Z", end: "2026-06-05T14:00:00Z", action: "hold" });
    const plan = { status: "on_track", current_action: "hold",
      graph: { planned_actions: ["15","10","xx","12","11"].map(step) } } as BatteryPlanData;
    const now = Date.parse("2026-06-05T10:00:00Z");
    expect(upcoming(plan, now)).toEqual([step("11"),step("12")]);
    expect(upcoming({ ...plan, status:"data_stale" },now)).toEqual([]);
    expect(upcoming({ ...plan, current_action:"paused" },now)).toEqual([]);
  });
});
