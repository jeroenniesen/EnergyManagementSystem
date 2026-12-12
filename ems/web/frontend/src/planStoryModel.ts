import type { EnergyStoryData, StorySlot } from "./EnergyStory";
import { HOME_PLAN_STORY, HOME_WHY_NOT_BUY, PLAN_ACTION_META } from "./labels";

export const SLOT_MS = 15 * 60 * 1000;

export type BuyPoolCheapestSlot = {
  start: string;
  eur_per_kwh: number;
};

export type BuyPool = {
  state: string;
  max_buy_eur_per_kwh: number;
  cheapest_slot: BuyPoolCheapestSlot | null;
  shortfall_kwh: number;
  next_chance: { start: string } | null;
  pool_size: number;
  auto_max_buy_eur_per_kwh?: number;
  resident_cap_eur_per_kwh?: number;
};

function eurNl(value: number): string {
  return `€${value.toFixed(2).replace(".", ",")}`;
}

function kwhNl(value: number): string {
  return `${value.toFixed(1).replace(".", ",")} kWh`;
}

/**
 * Wall clock of an API timestamp. Price slots are already in the site timezone
 * (`isoformat` carries that offset); converting again with the browser zone turns
 * 13:15+02 into 11:15 on a UTC runner.
 */
export function clockFromIso(iso: string): string {
  const match = /T(\d{2}):(\d{2})/.exec(iso);
  return match ? `${match[1]}:${match[2]}` : "—";
}

export function shouldShowWhyNotBuy(
  pool: BuyPool | null | undefined,
  dataQuality?: string | null,
): pool is BuyPool {
  // Backup/mock prices are not a buy decision (#313). The fail-safe line owns that case.
  return pool?.state === "empty" && dataQuality !== "price_fallback";
}

function residentCapLimitsPool(pool: BuyPool): boolean {
  const cap = pool.resident_cap_eur_per_kwh ?? 0;
  const auto = pool.auto_max_buy_eur_per_kwh;
  return cap > 0 && auto !== undefined && cap < auto;
}

/** One line for the Home tile (#315 AC3). */
export function formatWhyNotBuyLine(pool: BuyPool): string {
  const resident = residentCapLimitsPool(pool);
  const parts = [
    resident
      ? HOME_WHY_NOT_BUY.residentLimit(eurNl(pool.resident_cap_eur_per_kwh!))
      : HOME_WHY_NOT_BUY.maxBuy(eurNl(pool.max_buy_eur_per_kwh)),
  ];
  if (pool.cheapest_slot) {
    parts.push(HOME_WHY_NOT_BUY.cheapest(
      clockFromIso(pool.cheapest_slot.start),
      eurNl(pool.cheapest_slot.eur_per_kwh),
    ));
  }
  if (pool.shortfall_kwh > 1e-9) {
    parts.push(HOME_WHY_NOT_BUY.shortfall(kwhNl(pool.shortfall_kwh)));
  }
  if (pool.next_chance?.start) {
    parts.push(HOME_WHY_NOT_BUY.nextChance(clockFromIso(pool.next_chance.start)));
  } else {
    parts.push(HOME_WHY_NOT_BUY.noChanceInHorizon);
  }
  return parts.join(" · ");
}

export type TimedStorySlot = StorySlot & { startMs: number };

/** Chart window for a plan that can see through the end of tomorrow (#329). */
export const PLAN_STORY_HORIZON_MS = 48 * 60 * 60 * 1000;

export function clipPlanStoryHorizon(
  slots: readonly TimedStorySlot[],
  nowMs: number,
): TimedStorySlot[] {
  if (slots.length === 0) return [];
  const origin = Number.isFinite(nowMs) ? nowMs : slots[0].startMs;
  return slots.filter((slot) => slot.startMs < origin + PLAN_STORY_HORIZON_MS);
}

function axisTickGapMs(slots: readonly TimedStorySlot[]): number {
  if (slots.length < 2) return 4 * 60 * 60 * 1000;
  const span = slots[slots.length - 1].startMs + SLOT_MS - slots[0].startMs;
  return span > 26 * 60 * 60 * 1000 ? 8 * 60 * 60 * 1000 : 4 * 60 * 60 * 1000;
}
export type SlotPointMetric = "soc" | "solar";

/**
 * Anchor point values where their measurements apply, not at the slot start.
 * `ems/planner/projection.py` defines forecast SoC as the END-of-slot state, while
 * `ems/retrospect.py` defines recorded SoC and power as slot means. Solar power is
 * a slot mean in both windows. Those backend definitions are the sources of truth:
 * means use the midpoint, while forecast SoC uses the end.
 */
export function slotValueAnchorMs(
  startMs: number,
  nowMs: number,
  metric: SlotPointMetric,
): number {
  const isForecast = startMs >= nowMs;
  return metric === "soc" && isForecast
    ? startMs + SLOT_MS
    : startMs + SLOT_MS / 2;
}

export function normaliseSlots(
  recent: readonly StorySlot[],
  planned: readonly StorySlot[],
): TimedStorySlot[] {
  const byStart = new Map<number, TimedStorySlot>();

  for (const slot of planned) {
    const startMs = Date.parse(slot.start);
    if (Number.isFinite(startMs)) byStart.set(startMs, { ...slot, startMs });
  }
  for (const slot of recent) {
    const startMs = Date.parse(slot.start);
    if (Number.isFinite(startMs)) byStart.set(startMs, { ...slot, startMs });
  }

  return [...byStart.values()].sort((a, b) => a.startMs - b.startMs);
}

export type TimeScale = {
  t0: number;
  t1: number;
  padLeft: number;
  plotWidth: number;
  x: (timeMs: number) => number;
  invert: (px: number) => number;
};

export type SlotSpan = {
  index: number;
  startMs: number;
  endMs: number;
  x: number;
  width: number;
};

export function createTimeScale(
  slots: readonly TimedStorySlot[],
  padLeft: number,
  plotWidth: number,
): TimeScale | null {
  if (slots.length === 0) return null;
  const t0 = slots[0].startMs;
  const t1 = slots[slots.length - 1].startMs + SLOT_MS;
  const duration = t1 - t0;
  const x = (timeMs: number) =>
    padLeft + ((timeMs - t0) / duration) * plotWidth;
  const invert = (px: number) =>
    t0 + ((px - padLeft) / plotWidth) * duration;
  return { t0, t1, padLeft, plotWidth, x, invert };
}

export function slotSpan(
  scale: TimeScale,
  slot: TimedStorySlot,
  index: number,
): SlotSpan {
  const x = scale.x(slot.startMs);
  return {
    index,
    startMs: slot.startMs,
    endMs: slot.startMs + SLOT_MS,
    x,
    width: scale.x(slot.startMs + SLOT_MS) - x,
  };
}

export function slotSpans(
  scale: TimeScale,
  slots: readonly TimedStorySlot[],
): SlotSpan[] {
  return slots.map((slot, index) => slotSpan(scale, slot, index));
}

export function findSlotAtTime(
  slots: readonly TimedStorySlot[],
  timeMs: number,
): number | null {
  const index = slots.findIndex(
    (slot) => timeMs >= slot.startMs && timeMs < slot.startMs + SLOT_MS,
  );
  return index < 0 ? null : index;
}

export function hoverIndexAtX(
  scale: TimeScale,
  slots: readonly TimedStorySlot[],
  px: number,
): number | null {
  return findSlotAtTime(slots, scale.invert(px));
}

export function nowX(scale: TimeScale, now: string): number | null {
  const timeMs = Date.parse(now);
  if (!Number.isFinite(timeMs) || timeMs < scale.t0 || timeMs > scale.t1) return null;
  return scale.x(timeMs);
}

export function tickTimes(
  slots: readonly TimedStorySlot[],
  minimumGapMs = 4 * 60 * 60 * 1000,
): number[] {
  const ticks: number[] = [];
  for (const slot of slots) {
    if (ticks.length === 0 || slot.startMs - ticks[ticks.length - 1] >= minimumGapMs) {
      ticks.push(slot.startMs);
    }
  }
  return ticks;
}

const GAP_LIMIT_MS = 1.5 * SLOT_MS;

export type PlanAction =
  | "solar_charge"
  | "grid_charge"
  | "discharge"
  | "self_consume"
  | "hold"
  | "idle";

type ActionMeta = { label: string; phrase: string; className: string };

const PLAN_ACTIONS: readonly PlanAction[] = [
  "solar_charge",
  "grid_charge",
  "discharge",
  "self_consume",
  "hold",
  "idle",
];

/** Per-action label/phrase (localized) + legend class. Each entry is a getter so the label is
 * read at access time and follows a language switch made after this module was imported. */
export const ACTION_META = {} as Record<PlanAction, ActionMeta>;
for (const action of PLAN_ACTIONS) {
  Object.defineProperty(ACTION_META, action, {
    enumerable: true,
    get: (): ActionMeta => ({
      ...PLAN_ACTION_META[action],
      className: `plan-story-legend-action action-${action}`,
    }),
  });
}

export function canonicalAction(action: string): PlanAction {
  // Max-power export uses the same amber ribbon as house-power discharge; Nu/waarom keep the
  // distinct `full_speed_discharge` token via batteryActionLabel / formatBatteryActionWhy.
  if (action === "full_speed_discharge") return "discharge";
  if (action in ACTION_META) return action as PlanAction;
  // Unknown values fall back to "idle", never "hold". `action` is typed `string`
  // server-side, so an unrecognised value is possible. "Hold" is a deliberate
  // planned intent; claiming it for a value we failed to understand invents intent
  // from ignorance — the same error as folding `idle` into `hold`. "Idle" asserts
  // nothing, which is the honest reading of "we do not recognise this".
  return "idle";
}

export type GapWindow = {
  start: number;
  end: number;
  kind: "recorded" | "forecast";
};

export type SocPoint = { timeMs: number; socPct: number };
export type SocRun = {
  kind: "recorded" | "forecast";
  points: SocPoint[];
};
export type SolarPoint = {
  startMs: number;
  timeMs: number;
  solarW: number;
};

export type ActionWindow = {
  action: PlanAction;
  start: number;
  end: number;
  startSocPct: number | null;
  endSocPct: number | null;
};

export type PriceTierBand = {
  tier: "cheap" | "expensive";
  startMs: number;
  endMs: number;
  x: number;
  width: number;
};

/** Contiguous cheap / expensive runs (server labels) as chart bands; normal hours get none. */
export function priceTierBands(
  scale: TimeScale,
  slots: readonly TimedStorySlot[],
): PriceTierBand[] {
  const bands: PriceTierBand[] = [];
  for (const slot of slots) {
    const tier = slot.price_tier;
    if (tier !== "cheap" && tier !== "expensive") continue;
    const last = bands[bands.length - 1];
    if (last && last.tier === tier && last.endMs === slot.startMs) {
      last.endMs = slot.startMs + SLOT_MS;
    } else {
      bands.push({ tier, startMs: slot.startMs, endMs: slot.startMs + SLOT_MS, x: 0, width: 0 });
    }
  }
  for (const band of bands) {
    band.x = scale.x(band.startMs);
    band.width = scale.x(band.endMs) - band.x;
  }
  return bands;
}

export type SlotTipRow = {
  label: string;
  value: string;
  color?: string;
  className?: string;
};

export type PlanStoryModel = {
  slots: TimedStorySlot[];
  scale: TimeScale;
  spans: SlotSpan[];
  tierBands: PriceTierBand[];
  gaps: GapWindow[];
  soc: SocRun[];
  solar: SolarPoint[][];
  actions: ActionWindow[];
  ticks: number[];
  nowMs: number;
  nowX: number | null;
  minPrice: number;
  maxPrice: number;
  priceScaleMin: number;
  priceScaleMax: number;
  maxSolar: number;
  summary: string;
  label: string;
};

function finiteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

export function formatClock(timeMs: number): string {
  return new Date(timeMs).toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

export function gapWindows(
  slots: readonly TimedStorySlot[],
  nowMs: number,
): GapWindow[] {
  const gaps: GapWindow[] = [];
  for (let index = 1; index < slots.length; index += 1) {
    const previousEnd = slots[index - 1].startMs + SLOT_MS;
    if (slots[index].startMs - slots[index - 1].startMs > GAP_LIMIT_MS) {
      gaps.push({
        start: previousEnd,
        end: slots[index].startMs,
        kind: previousEnd < nowMs ? "recorded" : "forecast",
      });
    }
  }
  return gaps;
}

export function socRuns(
  slots: readonly TimedStorySlot[],
  nowMs: number,
): SocRun[] {
  const runs: SocRun[] = [];
  let current: SocRun | null = null;
  let previousStart: number | null = null;

  for (const slot of slots) {
    if (!finiteNumber(slot.soc_pct)) {
      current = null;
      previousStart = slot.startMs;
      continue;
    }
    const kind = slot.startMs < nowMs ? "recorded" : "forecast";
    const separated =
      previousStart != null && slot.startMs - previousStart > GAP_LIMIT_MS;
    const point = {
      timeMs: slotValueAnchorMs(slot.startMs, nowMs, "soc"),
      socPct: slot.soc_pct,
    };
    if (!current || separated) {
      current = { kind, points: [point] };
      runs.push(current);
    } else if (current.kind !== kind) {
      const previous: SocPoint = current.points[current.points.length - 1];
      const joinTimeMs = Math.max(previous.timeMs, Math.min(nowMs, point.timeMs));
      const ratio = (joinTimeMs - previous.timeMs) / (point.timeMs - previous.timeMs);
      const join: SocPoint = {
        timeMs: joinTimeMs,
        socPct: previous.socPct + (point.socPct - previous.socPct) * ratio,
      };
      if (join.timeMs !== previous.timeMs) current.points.push(join);
      current = { kind, points: [join, point] };
      runs.push(current);
    } else {
      current.points.push(point);
    }
    previousStart = slot.startMs;
  }
  return runs;
}

export function solarRuns(
  slots: readonly TimedStorySlot[],
  nowMs: number,
): SolarPoint[][] {
  const runs: SolarPoint[][] = [];
  for (const slot of slots) {
    if (!finiteNumber(slot.solar_w)) continue;
    const point = {
      startMs: slot.startMs,
      timeMs: slotValueAnchorMs(slot.startMs, nowMs, "solar"),
      solarW: slot.solar_w,
    };
    const previous = runs.at(-1)?.at(-1);
    if (!previous || slot.startMs - previous.startMs > GAP_LIMIT_MS) runs.push([point]);
    else runs[runs.length - 1].push(point);
  }
  return runs;
}

export function actionWindows(
  slots: readonly TimedStorySlot[],
): ActionWindow[] {
  const windows: ActionWindow[] = [];
  for (const slot of slots) {
    const action = canonicalAction(slot.action);
    const previous = windows.at(-1);
    if (
      previous?.end === slot.startMs &&
      finiteNumber(slot.soc_pct)
    ) {
      previous.endSocPct = slot.soc_pct;
    }
    if (previous?.action === action && previous.end === slot.startMs) {
      previous.end = slot.startMs + SLOT_MS;
      previous.endSocPct = finiteNumber(slot.soc_pct) ? slot.soc_pct : previous.endSocPct;
    } else {
      windows.push({
        action,
        start: slot.startMs,
        end: slot.startMs + SLOT_MS,
        startSocPct: finiteNumber(slot.soc_pct) ? slot.soc_pct : null,
        endSocPct: finiteNumber(slot.soc_pct) ? slot.soc_pct : null,
      });
    }
  }
  return windows;
}

function watts(value: number): string {
  return `${Math.round(Math.abs(value)).toLocaleString()} W`;
}

export function slotTipRows(slot: StorySlot): SlotTipRow[] {
  const rows: SlotTipRow[] = [];
  if (finiteNumber(slot.soc_pct)) {
    rows.push({
      label: HOME_PLAN_STORY.tipBattery,
      value: `${Math.round(slot.soc_pct)}%`,
      color: "var(--accent)",
    });
  }
  if (finiteNumber(slot.eur_per_kwh)) {
    rows.push({
      label: HOME_PLAN_STORY.tipPrice,
      value: `€${slot.eur_per_kwh.toFixed(2)}/kWh`,
      color: "var(--winter)",
    });
  }
  if (finiteNumber(slot.solar_w)) {
    rows.push({
      label: HOME_PLAN_STORY.tipSolar,
      value: watts(slot.solar_w),
      color: "var(--summer)",
    });
  }
  const action = canonicalAction(slot.action);
  rows.push({
    label: HOME_PLAN_STORY.tipAction,
    value: ACTION_META[action].label,
    className: ACTION_META[action].className,
  });
  if (finiteNumber(slot.grid_w)) {
    rows.push({
      label: HOME_PLAN_STORY.tipGridFlow,
      value: `${watts(slot.grid_w)} ${
        slot.grid_w >= 0 ? HOME_PLAN_STORY.tipImport : HOME_PLAN_STORY.tipExport
      }`,
      color: "var(--winter)",
    });
  }
  return rows.slice(0, 5);
}

function actionSentence(window: ActionWindow): string {
  const boundary =
    window.startSocPct != null && window.endSocPct != null
      ? `, batterij ${Math.round(window.startSocPct)}%–${Math.round(window.endSocPct)}%`
      : window.endSocPct == null
        ? ""
        : `, eindigt rond ${Math.round(window.endSocPct)}%`;
  return `${ACTION_META[window.action].phrase} ${formatClock(window.start)}–${formatClock(window.end)}${boundary}.`;
}

function gapSentence(gap: GapWindow): string {
  const prefix =
    gap.kind === "recorded"
      ? HOME_PLAN_STORY.noRecordedData
      : HOME_PLAN_STORY.noForecastData;
  return `${prefix} ${formatClock(gap.start)}–${formatClock(gap.end)}.`;
}

export function describeCombinedPlan(story: EnergyStoryData | null): string {
  if (!story) return HOME_PLAN_STORY.loading;
  const nowMs = Date.parse(story.now);
  const slots = clipPlanStoryHorizon(
    normaliseSlots(story.recent ?? [], story.slots),
    nowMs,
  );
  const current = story.current_soc_pct ?? slots.find((slot) => finiteNumber(slot.soc_pct))?.soc_pct;
  const events: Array<{ start: number; text: string }> = [
    ...actionWindows(slots).map((window) => ({ start: window.start, text: actionSentence(window) })),
    ...gapWindows(slots, nowMs).map((gap) => ({ start: gap.start, text: gapSentence(gap) })),
  ].sort((a, b) => a.start - b.start);
  const parts = [
    finiteNumber(current)
      ? HOME_PLAN_STORY.batteryAtNow(Math.round(current))
      : HOME_PLAN_STORY.batteryUnavailable,
    ...events.map((event) => event.text),
  ];
  if (finiteNumber(story.target_soc_pct)) {
    const deadline = story.target_deadline ? Date.parse(story.target_deadline) : NaN;
    parts.push(
      HOME_PLAN_STORY.nightTarget(
        Math.round(story.target_soc_pct),
        Number.isFinite(deadline) ? formatClock(deadline) : "",
      ),
    );
  }
  parts.push(HOME_PLAN_STORY.minReserve(Math.round(story.reserve_soc_pct)));
  return parts.join(" ");
}

export function describeCombinedPlanLabel(story: EnergyStoryData | null): string {
  if (!story) return HOME_PLAN_STORY.loading;
  const nowMs = Date.parse(story.now);
  const slots = clipPlanStoryHorizon(
    normaliseSlots(story.recent ?? [], story.slots),
    nowMs,
  );
  const events = [
    ...actionWindows(slots).map((window) => ({
      start: window.start,
      text: `${ACTION_META[window.action].label} ${formatClock(window.start)}–${formatClock(window.end)}`,
    })),
    ...gapWindows(slots, nowMs).map((gap) => ({
      start: gap.start,
      text: `${
        gap.kind === "recorded"
          ? HOME_PLAN_STORY.noRecordedData
          : HOME_PLAN_STORY.noForecastData
      } ${formatClock(gap.start)}–${formatClock(gap.end)}`,
    })),
  ].sort((a, b) => a.start - b.start);
  return `${HOME_PLAN_STORY.labelPrefix} ${events.map((event) => event.text).join("; ")}.`;
}

export function buildPlanStoryModel(
  story: EnergyStoryData | null,
  padLeft: number,
  plotWidth: number,
): PlanStoryModel | null {
  if (!story) return null;
  const slots = clipPlanStoryHorizon(
    normaliseSlots(story.recent ?? [], story.slots),
    Date.parse(story.now),
  );
  const scale = createTimeScale(slots, padLeft, plotWidth);
  if (!scale) return null;
  const nowMs = Date.parse(story.now);
  const prices = slots.map((slot) => slot.eur_per_kwh).filter(finiteNumber);
  const solar = slots.map((slot) => slot.solar_w).filter(finiteNumber);
  return {
    slots,
    scale,
    spans: slotSpans(scale, slots),
    tierBands: priceTierBands(scale, slots),
    gaps: gapWindows(slots, nowMs),
    soc: socRuns(slots, nowMs),
    solar: solarRuns(slots, nowMs),
    actions: actionWindows(slots),
    ticks: tickTimes(slots, axisTickGapMs(slots)),
    nowMs,
    nowX: nowX(scale, story.now),
    minPrice: prices.length ? Math.min(...prices) : 0,
    maxPrice: prices.length ? Math.max(...prices) : 0,
    priceScaleMin: prices.length ? Math.min(0, ...prices) : 0,
    priceScaleMax: prices.length ? Math.max(0, ...prices) : 0,
    maxSolar: solar.length ? Math.max(1, ...solar) : 1,
    summary: describeCombinedPlan(story),
    label: describeCombinedPlanLabel(story),
  };
}
