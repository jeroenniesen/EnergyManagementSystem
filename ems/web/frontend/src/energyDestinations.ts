// Where the energy goes: recorded flows (/api/energy-distribution) joined with the smart plugs
// (/api/plugs). Pure, so the sums and the honesty rules can be tested without a browser.
export type DestinationPeriod = "now" | "day" | "week";
export type Flows = { has_data?: boolean; period?: string; unit?: string } & Record<string, unknown>;
export type PlugUse = {
  id: string;
  name: string;
  value: number | null;
  cost?: number | null;
  estimated?: boolean;
  partial?: boolean;
  offline?: boolean;
  archived?: boolean;
};
export type PlugReport = { devices: PlugUse[]; conflict?: boolean; editable?: boolean };

export type SourceKey = "solar" | "battery" | "grid";
export type Sink = "home" | "car" | "battery" | "grid";
export type Source = { key: SourceKey; value: number; to: Record<Sink, number> };
export type Destination = {
  id: string;
  kind: "device" | "more" | "rest" | "home" | "car" | "battery" | "grid";
  sink: Sink;
  /** Only for a device. Every other name comes from the dictionary. */
  name?: string;
  value: number;
  cost?: number | null;
  /** Part of the period was not measured: the real use is at least this much. */
  atLeast?: boolean;
  estimated?: boolean;
  archived?: boolean;
  /** kind "more": how many devices it stands for. */
  count?: number;
};
export type DestinationsModel = {
  unit: "W" | "kWh";
  total: number;
  sources: Source[];
  sinks: Record<Sink, number>;
  destinations: Destination[];
  /** Linked devices, and how much of the home use they explain (0..1). */
  devices: number;
  share: number;
  /** Devices without a reading, by name. */
  silent: string[];
  /** partial: some devices missed a part. loose: home and plugs do not line up in time.
   *  over: the plugs say more than the whole home, so the home is not split.
   *  apart: the same, but for "now", where the home and the plugs are read minutes apart. */
  note: "partial" | "loose" | "over" | "apart" | null;
};

const SINKS: Sink[] = ["home", "car", "battery", "grid"];
const LIST = 6;
const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) && v > 0 ? v : 0);

/** Null when there is nothing (or almost nothing) measured to show. */
export function destinationsModel(
  flows: Flows | null,
  plugs: PlugReport | null,
  expanded = false,
): DestinationsModel | null {
  if (!flows || flows.has_data === false) return null;
  const unit = flows.unit === "W" ? "W" : "kWh";
  const sources = (["solar", "battery", "grid"] as const)
    .map((key) => {
      const to = Object.fromEntries(
        SINKS.map((sink) => [sink, sink === key ? 0 : num(flows[`${key}_to_${sink}`])]),
      ) as Record<Sink, number>;
      return { key, to, value: SINKS.reduce((sum, sink) => sum + to[sink], 0) };
    })
    .filter((s) => s.value > 0);
  const total = sources.reduce((sum, s) => sum + s.value, 0);
  if (total < (unit === "W" ? 1 : 0.05)) return null;
  const sinks = Object.fromEntries(
    SINKS.map((sink) => [sink, sources.reduce((sum, s) => sum + s.to[sink], 0)]),
  ) as Record<Sink, number>;

  const linked = plugs?.devices ?? [];
  const used = linked
    .filter((d) => (d.value ?? 0) > 0)
    .sort((a, b) => b.value! - a.value!);
  const measured = used.reduce((sum, d) => sum + d.value!, 0);
  // Rounding and separate clocks make a small excess normal.
  const over = measured > sinks.home * 1.05 + (unit === "W" ? 25 : 0.05);
  const destinations: Destination[] = [];
  if (used.length && !over) {
    // One device more than the limit gets its own row: "1 more device" would take the same room.
    const cut = expanded || used.length <= LIST + 1 ? used.length : LIST;
    for (const d of used.slice(0, cut))
      destinations.push({
        id: `device:${d.id}`, kind: "device", sink: "home", name: d.name, value: d.value!,
        cost: d.cost, atLeast: unit === "kWh" && d.partial, estimated: d.estimated, archived: d.archived,
      });
    const folded = used.slice(cut);
    if (folded.length)
      destinations.push({
        id: "more", kind: "more", sink: "home", count: folded.length,
        value: folded.reduce((sum, d) => sum + d.value!, 0),
      });
    const rest = sinks.home - measured;
    if (rest > sinks.home * 0.005) destinations.push({ id: "rest", kind: "rest", sink: "home", value: rest });
  } else if (sinks.home > 0) {
    destinations.push({ id: "home", kind: "home", sink: "home", value: sinks.home });
  }
  for (const sink of ["car", "battery", "grid"] as const)
    if (sinks[sink] > 0) destinations.push({ id: sink, kind: sink, sink, value: sinks[sink] });

  return {
    unit, total, sources, sinks, destinations,
    devices: linked.length,
    share: sinks.home > 0 && !over ? Math.min(1, measured / sinks.home) : 0,
    silent: linked.filter((d) => d.value == null && !d.archived).map((d) => d.name),
    note: !used.length ? null
      : over ? (unit === "W" ? "apart" : "over")
      : plugs?.conflict ? "loose"
      : unit === "kWh" && used.some((d) => d.partial) ? "partial" : null,
  };
}

/** The biggest single user among the devices and the car. Null without a device to compare. */
export function biggest(model: DestinationsModel): Destination | null {
  const users = model.destinations.filter((d) => d.kind === "device" || d.kind === "car");
  if (!users.some((d) => d.kind === "device")) return null;
  return users.reduce((top, d) => (d.value > top.value ? d : top));
}

export type Ribbon = { id: string; path: string; source?: SourceKey; kind?: Destination["kind"]; sink: Sink };
export type Block = { top: number; height: number };
export type Placed = Destination & Block & { slotTop: number; slot: number };

const FLOW = 400; // px for the whole total
const ROW = 44; // a row is also a button
/** Horizontal positions in the diagram's own 0..1000 scale. */
export const COLUMN = { source: 0, home: 440, end: 990, width: 10 };

function ribbon(x0: number, a: number, x1: number, b: number, t: number): string {
  const m = (x0 + x1) / 2;
  const n = (v: number) => +v.toFixed(2);
  return `M${x0},${n(a)}C${m},${n(a)} ${m},${n(b)} ${x1},${n(b)}L${x1},${n(b + t)}C${m},${n(b + t)} ${m},${n(a + t)} ${x0},${n(a + t)}Z`;
}

/** Places the three columns. Every height is to scale; a row below 44 px gets room around it. */
export function layout(model: DestinationsModel) {
  const k = FLOW / model.total;
  let y = 0;
  const rows: Placed[] = model.destinations.map((d, i, all) => {
    const height = Math.max(d.value * k, 2);
    const slot = Math.max(ROW, height + 4);
    const row = { ...d, height, slot, slotTop: y, top: y + (slot - height) / 2 };
    y += slot + (d.sink === "home" && all[i + 1] && all[i + 1].sink !== "home" ? 16 : 0);
    return row;
  });
  const height = Math.ceil(Math.max(y, FLOW, model.sources.length * ROW));
  const inHome = rows.filter((r) => r.sink === "home");
  const last = inHome[inHome.length - 1];
  const homeHeight = model.sinks.home * k;
  const home: Block | null = last
    ? { top: Math.max(0, (last.slotTop + last.slot - homeHeight) / 2), height: homeHeight }
    : null;

  const into: Record<Sink, number> = { home: home?.top ?? 0, car: 0, battery: 0, grid: 0 };
  for (const r of rows) if (r.sink !== "home") into[r.sink] = r.top;
  const ribbons: Ribbon[] = [];
  const count = model.sources.length;
  // Small sources still need room for their two lines of text.
  const needed = model.sources.map((s) => Math.max(ROW, s.value * k));
  const free = Math.max(0, height - needed.reduce((a, b) => a + b, 0));
  const gap = count > 1 ? Math.min(70, free / (count - 1)) : 0;
  let sy = Math.max(0, (free - gap * (count - 1)) / 2);
  const sources = model.sources.map((s, i) => {
    const h = s.value * k;
    const top = sy + (needed[i] - h) / 2;
    sy += needed[i] + gap;
    let from = top;
    for (const sink of SINKS) {
      const t = s.to[sink] * k;
      if (!t) continue;
      ribbons.push({
        id: `${s.key}-${sink}`, source: s.key, sink,
        path: ribbon(COLUMN.source + COLUMN.width, from, sink === "home" ? COLUMN.home : COLUMN.end, into[sink], t),
      });
      from += t;
      into[sink] += t;
    }
    return { ...s, top, height: h };
  });
  if (home) {
    let from = home.top;
    for (const r of inHome) {
      const t = r.value * k;
      ribbons.push({
        id: r.id, kind: r.kind, sink: "home",
        path: ribbon(COLUMN.home + COLUMN.width, from, COLUMN.end, r.top, t),
      });
      from += t;
    }
  }
  return { height: Math.max(height, Math.ceil(sy - gap)), rows, sources, home, ribbons };
}
