/** Pure rules of the page of one device. No DOM and no requests. */
import type { HomeDevice } from "./AllDevices";

const LIST = "manage/settings/devices";

export function deviceHash(id: string): string {
  return id ? `${LIST}/${encodeURIComponent(id)}` : LIST;
}
export function deviceFromHash(hash: string): string {
  const raw = hash.replace(/^#\/?/, "");
  if (!raw.startsWith(LIST + "/")) return "";
  try {
    return decodeURIComponent(raw.slice(LIST.length + 1));
  } catch {
    return "";
  }
}

/** The usual choices plus the value that is set now, so a special value never gets lost. */
export function choices(usual: number[], now: unknown, min = -Infinity, max = Infinity): number[] {
  const value = Number(now);
  const all = now == null || now === "" || !Number.isFinite(value) ? usual : [...usual, value];
  return [...new Set(all)].filter((n) => n === value || (n >= min && n <= max)).sort((a, b) => a - b);
}

/** A typed number with a comma or a point. Undefined when it is no number or out of range. */
export function typed(text: string, min = -Infinity, max = Infinity): number | undefined {
  // 5.400 and 5,400 are five thousand. 0.125 is not.
  const plain = text.trim().replace(/^([1-9]\d{0,2})(?:[.,](\d{3}))+(?![\d])/, (s) => s.replace(/[.,]/g, ""));
  const clean = plain.replace(",", ".");
  const value = Number(clean);
  return clean && Number.isFinite(value) && value >= min && value <= max ? value : undefined;
}

const GROUPS = [
  ["control.grid_fuse", "control.grid_limit_w", "ev.circuit_a"],
  ["ev.charger_kw", "house.charger_load_balancing"],
];
/** Limits go with what this screen knew, so a change from elsewhere is never overwritten. */
export function expectedLimits(key: string, values: Record<string, unknown>, configured?: string[]): string | undefined {
  const group = GROUPS.find((g) => g.includes(key));
  if (!group || !configured) return undefined;
  return JSON.stringify(Object.fromEntries(group.map((k) => [k, configured.includes(k) ? values[k] : null])));
}

/** What a reader sees large: the charge level of a battery or car, else the power. */
export function headline(d: HomeDevice): string {
  return d.kind === "battery" || d.kind === "car" ? "soc" : "power";
}
