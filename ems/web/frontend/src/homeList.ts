/** One list for the home: the layout and the devices EMS reads, side by side. No DOM. */
import type { HomeDevice } from "./AllDevices";

type Node = { id: string; kind: string; source: string };

const HOUSE = "manage/settings/house";
const OLD = "manage/settings/devices"; // bookmarks from before the two lists became one

/** What is open at the side is part of the address, so back and a copied link work. */
export function houseHash(key = ""): string {
  return key ? `${HOUSE}/${encodeURIComponent(key)}` : HOUSE;
}
export function keyFromHash(hash: string): string {
  const raw = hash.replace(/^#\/?/, "");
  const base = [HOUSE, OLD].find((b) => raw.startsWith(b + "/"));
  if (!base) return "";
  try {
    return decodeURIComponent(raw.slice(base.length + 1));
  } catch {
    return "";
  }
}
/** Settings without a section opens the home as well. */
export function isHouseHash(hash: string): boolean {
  const raw = hash.replace(/^#\/?/, "");
  return ["manage", "manage/settings", "manage/settings/home", HOUSE, OLD].includes(raw)
    || [HOUSE, OLD].some((b) => raw.startsWith(b + "/"));
}

/** The same rule as `nodes_of` in ems/house_devices.py. */
export function belongs(node: Node, d: HomeDevice): boolean {
  if (d.id.startsWith("meter-")) return node.id === d.id.slice(6);
  if (d.kind === "charger" || d.kind === "car-meter") return node.kind === "charger" && ["ev", "charger"].includes(node.source);
  return ["grid", "solar", "battery"].includes(d.id) && node.kind === d.id && node.source === d.id;
}
/** The device behind this part. Of two parts with the same device only the first one counts. */
export function deviceOf(node: Node, devices: HomeDevice[], nodes: Node[]): HomeDevice | undefined {
  return devices.find((d) => belongs(node, d) && nodes.find((n) => belongs(n, d)) === node);
}
export const keyOf = (node: Node, devices: HomeDevice[], nodes: Node[]) =>
  deviceOf(node, devices, nodes)?.id ?? "node-" + node.id;

/** Devices without a place in the layout, per heading. The car goes with the charger. */
export function loose(nodes: Node[], devices: HomeDevice[]) {
  const rest = devices.filter((d) => !nodes.some((n) => belongs(n, d)));
  const is = (...kinds: string[]) => rest.filter((d) => kinds.includes(d.kind));
  return { plugs: is("plug"), appliances: is("appliance"), energy: rest.filter((d) => !["plug", "appliance"].includes(d.kind)) };
}

/** When does the layout still need the eyes of the resident? A silent meter alone is no reason. */
export function needsCheck(s: { dirty: boolean; draft: boolean; active: unknown; issues: { code: string }[] }):
  "" | "changed" | "unconfirmed" | "mismatch" {
  if (s.dirty) return "changed";
  if (s.draft || !s.active) return "unconfirmed";
  return s.issues.some((i) => i.code !== "missing") ? "mismatch" : "";
}
