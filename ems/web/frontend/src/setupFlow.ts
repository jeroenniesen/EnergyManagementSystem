/** Onboarding wizard helpers (#291) — pure logic for unit tests. */

export const SETUP_STEP_STORAGE_KEY = "ems.setup.step";
export function persistSetupStep(step: string | null): void {
  try {
    if (step) sessionStorage.setItem(SETUP_STEP_STORAGE_KEY, step);
    else sessionStorage.removeItem(SETUP_STEP_STORAGE_KEY);
  } catch {
    /* private mode / quota — best effort */
  }
}

/** Drop wizard persistence after a terminal outcome so a later #setup visit stays fresh. */
export function clearSetupPersistence(): void {
  persistSetupStep(null);
  try {
    // Left behind by versions that asked for an address here.
    sessionStorage.removeItem("ems.setup.batteryIp");
    sessionStorage.removeItem("ems.setup.p1Ip");
  } catch {
    /* best effort */
  }
}

export function readPersistedSetupStep(): string | null {
  try {
    return sessionStorage.getItem(SETUP_STEP_STORAGE_KEY);
  } catch {
    return null;
  }
}

export type BatteryWizardPhase =
  | "form"
  | "restarting"
  | "success"
  | "error"
  | "manual_restart";

export const RESTART_POLL_MS = 1500;
export const RESTART_POLL_TIMEOUT_MS = 60000;

export function restartPollConfig(): { intervalMs: number; timeoutMs: number } {
  const inj =
    typeof window !== "undefined"
      ? (window as unknown as {
          __EMS_RESTART_POLL__?: { intervalMs?: number; timeoutMs?: number };
        }).__EMS_RESTART_POLL__
      : undefined;
  return {
    intervalMs: typeof inj?.intervalMs === "number" ? inj.intervalMs : RESTART_POLL_MS,
    timeoutMs: typeof inj?.timeoutMs === "number" ? inj.timeoutMs : RESTART_POLL_TIMEOUT_MS,
  };
}

export type RestartDispatch =
  | { kind: "started"; bootId: string }
  | { kind: "busy" }
  | { kind: "not_supervised" }
  | { kind: "error"; message: string };

/** Map POST /api/system/restart response for the battery wizard (#291 AC 11). */
export function interpretRestartResponse(
  status: number,
  body: Record<string, unknown>,
): RestartDispatch {
  if (status === 202 && typeof body.boot_id === "string") {
    return { kind: "started", bootId: body.boot_id };
  }
  if (status === 409) {
    if (body.reason === "not_supervised") {
      return { kind: "not_supervised" };
    }
    return { kind: "busy" };
  }
  const detail = typeof body.detail === "string" ? body.detail : `HTTP ${status}`;
  return { kind: "error", message: detail };
}

// ---- #294 location step -------------------------------------------------------------------------

export const SETUP_FOCUS_KEY = "ems.setup.focusFirstOpen";
export const SETUP_AUTO_OPENED_KEY = "ems.setup.autoOpened";

/** Parse + range-check a coordinate pair. Server validation (schema min/max) stays authoritative. */
export function parseLatLon(
  latRaw: string,
  lonRaw: string,
): { lat: number; lon: number } | { error: "lat" | "lon" } {
  const lat = Number(String(latRaw).trim().replace(",", "."));
  const lon = Number(String(lonRaw).trim().replace(",", "."));
  if (String(latRaw).trim() === "" || !Number.isFinite(lat) || lat < -90 || lat > 90) {
    return { error: "lat" };
  }
  if (String(lonRaw).trim() === "" || !Number.isFinite(lon) || lon < -180 || lon > 180) {
    return { error: "lon" };
  }
  return { lat: Math.round(lat * 1e5) / 1e5, lon: Math.round(lon * 1e5) / 1e5 };
}

/** Web-Mercator world pixel (256-px tiles) for a coordinate at zoom `z`. */
export function lonLatToWorld(lon: number, lat: number, z: number): { x: number; y: number } {
  const scale = 256 * 2 ** z;
  const clamped = Math.max(-85.05112878, Math.min(85.05112878, lat));
  const s = Math.sin((clamped * Math.PI) / 180);
  return {
    x: ((lon + 180) / 360) * scale,
    y: (0.5 - Math.log((1 + s) / (1 - s)) / (4 * Math.PI)) * scale,
  };
}

export function worldToLonLat(x: number, y: number, z: number): { lon: number; lat: number } {
  const scale = 256 * 2 ** z;
  const lon = (x / scale) * 360 - 180;
  const n = Math.PI - (2 * Math.PI * y) / scale;
  const lat = (180 / Math.PI) * Math.atan(0.5 * (Math.exp(n) - Math.exp(-n)));
  return { lon, lat };
}

export type SetupChecklistLike = {
  complete?: boolean;
  first_open_step?: string | null;
};

/**
 * #295: open the wizard by itself only right after an interactive login (or first-admin onboarding),
 * only for an admin, only once per browser session, and only while the checklist is not complete.
 */
export function shouldAutoOpenSetup(opts: {
  justLoggedIn: boolean;
  role: string | null | undefined;
  checklist: SetupChecklistLike | null;
  alreadyOpenedThisSession: boolean;
}): boolean {
  if (!opts.justLoggedIn || opts.alreadyOpenedThisSession) return false;
  if (opts.role && opts.role !== "admin") return false;
  if (!opts.checklist) return false;
  return opts.checklist.complete === false;
}

export function readSessionFlag(key: string): boolean {
  try {
    return sessionStorage.getItem(key) === "1";
  } catch {
    return false;
  }
}

export function writeSessionFlag(key: string, on: boolean): void {
  try {
    if (on) sessionStorage.setItem(key, "1");
    else sessionStorage.removeItem(key);
  } catch {
    /* best effort */
  }
}
