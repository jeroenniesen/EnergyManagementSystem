/** Pure rules of the one route that adds a device. No DOM and no requests. */
export type DeviceType = "p1" | "battery" | "kwh" | "plug" | "charger" | "car" | "ha";

export type Discovered = {
  kind: string;
  ip: string;
  brand: string;
  model: string;
  detail?: string;
  needs_local_api?: boolean;
  used?: boolean;
};

/** One row in the list. A battery with several towers is one device with several addresses. */
export type Candidate = {
  type: DeviceType;
  ips: string[];
  brand: string;
  model: string;
  used: boolean;
  /** The Local API switch of this HomeWizard meter is still off. */
  localApi: boolean;
};

const TYPES = ["p1", "battery", "kwh", "charger", "plug"];

export function candidates(found: Discovered[]): Candidate[] {
  const one = (d: Discovered, ips = [d.ip]): Candidate => ({
    type: d.kind as DeviceType,
    ips,
    brand: d.brand,
    model: d.model,
    used: !!d.used,
    localApi: !!d.needs_local_api,
  });
  const towers = found.filter((d) => d.kind === "battery");
  const role = (d: Discovered, name: string) => (d.detail ?? "").split(" · ").includes(name);
  const main = towers.filter((d) => role(d, "master"));
  const extra = towers.filter((d) => role(d, "slave"));
  // With two main towers nobody can tell which extra tower belongs where, so never guess.
  const grouped = main.length === 1 && extra.length > 0;
  const batteries = towers
    .filter((d) => !(grouped && extra.includes(d)))
    .map((d) => {
      const all = grouped && d === main[0] ? [d, ...extra] : [d];
      return { ...one(d, all.map((t) => t.ip)), used: all.every((t) => t.used) };
    });
  return [...batteries, ...found.filter((d) => d.kind !== "battery" && TYPES.includes(d.kind)).map((d) => one(d))]
    .sort((a, b) => Number(a.used) - Number(b.used) || TYPES.indexOf(a.type) - TYPES.indexOf(b.type));
}

/** A Shelly with two outlets can have one linked and one free. The next step shows which. */
export const selectable = (c: Candidate) =>
  !c.localApi && (!c.used || (c.type === "plug" && c.brand === "Shelly"));

export function splitAddresses(text: string): string[] {
  return text.split(/[\s,;]+/).filter(Boolean);
}

export function privateAddress(ip: string): boolean {
  const parts = ip.split(".").map((p) => (/^\d{1,3}$/.test(p) ? Number(p) : 999));
  if (parts.length !== 4 || parts.some((n) => n > 255)) return false;
  const [a, b] = parts;
  return a === 10 || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168);
}

/** Settings for the devices that EMS calculates with. Other devices have their own storage. */
export function roleSettings(
  role: "p1" | "battery" | "solar" | "car",
  ips: string[],
): Record<string, string | boolean> {
  const live = { "connection.use_live_devices": true };
  if (role !== "battery") return { ...live, [`meters.${role}_ip`]: ips[0] };
  return {
    ...live,
    "battery.indevolt_ip": ips[0],
    // Always sent: another battery must not keep the extra towers of the previous one.
    "battery.indevolt_ips_extra": ips.slice(1).join(", "),
  };
}

/** A device EMS calculates with has an address, but gives no reading until the restart. */
export function waitsForRestart(values: Record<string, unknown>, power: Record<string, number | null> = {}): boolean {
  return ([["meters.solar_ip", "solar"], ["meters.car_ip", "ev"], ["battery.indevolt_ip", "battery"]] as const)
    .some(([key, source]) => !!values[key] && power[source] == null);
}

const BACK = "ems.add.back";
/** Every button that adds a device ends up here. */
export function openAddDevice(back = "manage/settings/devices") {
  try {
    sessionStorage.setItem(BACK, back);
  } catch {
    /* private mode: return to the device list */
  }
  window.location.hash = "manage/settings/add-device";
}
export function backFromAddDevice(): string {
  try {
    return sessionStorage.getItem(BACK) || "manage/settings/devices";
  } catch {
    return "manage/settings/devices";
  }
}
