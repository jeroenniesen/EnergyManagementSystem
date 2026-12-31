import type { EnergyStoryData } from "./EnergyStory";

export type Meter = {
  soc_pct?: number | null;
  grid_power_w: number | null;
  solar_power_w: number | null;
  battery_power_w: number | null;
  house_load_w: number | null;
  non_ev_load_w: number | null;
  battery_reachable?: boolean | null;
};
export type Channel = "solar" | "grid" | "battery" | "car" | "home";
export type Flows = Record<Channel, number | null>;

// All lines start at the junction. Negative means towards the junction.
const finite = (v: number | null) => (Number.isFinite(v) ? v : null);
const source = (v: number | null) => (v == null ? null : finite(-v));
const demand = (v: number | null) => (v != null && v >= 0 ? finite(v) : null);

export function exportingSolar({grid, solar, battery}: Partial<Flows>): boolean {
  return (grid ?? 0) >= 1000 && (solar ?? 0) <= -1000 && (battery ?? -1) >= 0;
}

export function currentFlows(m: Meter, freshness: Record<string, string> | null): Flows {
  const available = (name: string) => !freshness?.[name] || freshness[name] === "fresh";
  const solar = available("solar") ? source(demand(m.solar_power_w)) : null;
  const grid = available("grid") ? source(m.grid_power_w) : null;
  const battery = available("battery") && m.battery_reachable !== false ? source(m.battery_power_w) : null;
  // Both loads are reconstructed from the same three readings.
  const total = solar != null && grid != null && battery != null ? demand(m.house_load_w) : null;
  const home = available("ev") && total != null ? demand(m.non_ev_load_w) : null;
  const car = total != null && home != null ? demand(total - home) : null;
  return { solar, grid, battery, car, home: car == null ? total : home };
}

export type Frame = {
  time: number;
  kind: "measured" | "forecast";
  action?: string;
  flows: Flows;
  soc: number | null;
  price: number | null;
};
export function flowFrames(story: EnergyStoryData | null): Frame[] {
  if (story?.window !== "next") return [];
  const byTime = new Map<number, Frame>();
  // A projection stores the level at quarter end. The house shows the start
  // of the selected quarter. Never carry the level across a missing interval.
  const ends = new Map<number, number | null>();
  const quarter = 15 * 60_000;
  const now = Date.parse(story.now);
  // The recorded part wins at the join. Never infer an EV split from combined load.
  for (const kind of ["forecast", "measured"] as const) {
    for (const slot of (kind === "forecast" ? story.slots : story.recent) ?? []) {
      const time = Date.parse(slot.start);
      if (!Number.isFinite(time)) continue;
      const measured = kind === "measured";
      if (!measured) ends.set(time + quarter, finite(slot.soc_pct));
      const initial = time <= now && now < time + quarter ? finite(story.current_soc_pct) : null;
      byTime.set(time, {
        time,
        kind,
        action: slot.action,
        soc: measured ? finite(slot.soc_pct) : (ends.get(time) ?? initial),
        price: finite(slot.eur_per_kwh),
        flows: {
          solar: source(demand(slot.solar_w)),
          grid: source(slot.grid_w),
          battery: source(slot.battery_w),
          home: demand(slot.load_w),
          car: null,
        },
      });
    }
  }
  return [...byTime.values()].sort((a, b) => a.time - b.time);
}
