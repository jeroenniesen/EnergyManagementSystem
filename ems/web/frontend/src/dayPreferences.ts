import type { BatteryPlanData } from "./EnergyStory";

export const sections = ["decisions", "summary", "advice", "savings"] as const;
export type DaySection = typeof sections[number];
export type Preferences = { order: DaySection[]; hidden: DaySection[] };
export const defaults: Preferences = { order: [...sections], hidden: [] };

export function preferences(text: string | null): Preferences {
  try {
    const saved = JSON.parse(text || "{}");
    const valid = (value: unknown) => Array.isArray(value)
      ? value.filter((key): key is DaySection => sections.includes(key)) : [];
    return {
      order: [...new Set([...valid(saved.order), ...sections])],
      hidden: [...new Set(valid(saved.hidden))],
    };
  } catch { return defaults; }
}

export function moveSection(order: DaySection[], key: DaySection, offset: number) {
  const pos = order.indexOf(key);
  if (pos < 0 || pos + offset < 0 || pos + offset >= order.length) return order;
  const next = [...order];
  next.splice(pos, 1);
  next.splice(pos + offset, 0, key);
  return next;
}

export function upcoming(plan: BatteryPlanData | null, now: number) {
  if (!plan || !["on_track", "behind_target", "needs_topup"].includes(plan.status)
      || plan.current_action === "paused") return [];
  return (plan.graph?.planned_actions ?? [])
    .filter(b => Date.parse(b.start) > now && Date.parse(b.end) > Date.parse(b.start))
    .sort((a, b) => Date.parse(a.start) - Date.parse(b.start))
    .slice(0, 3);
}
