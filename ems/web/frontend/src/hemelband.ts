// Hemelband (dashboard redesign phase 2, 2026-12-13): the pure logic behind the status band at the
// top of Vandaag — which of the six designed states it is in, what the battery ring promises
// ("genoeg tot …") and what the control pill says. No React here, so it is unit-testable.
import { locale, localized } from "./i18n";

/** The six designed states of the band. Order of precedence: fault > stale > manual > firstDay > ok
 *  ("offline" is the app's remote-offline state; the web is served by the home itself). */
export type BandState = "ok" | "stale" | "fault" | "offline" | "manual" | "firstDay";

export function bandState(input: {
  batteryReachable: boolean | null | undefined;
  dataQuality: string | null | undefined;
  manual: boolean;
  hasHistory: boolean;
}): BandState {
  if (input.batteryReachable === false) return "fault";
  if (input.dataQuality === "unsafe" || input.dataQuality === "price_fallback") return "stale";
  if (input.manual) return "manual";
  if (!input.hasHistory) return "firstDay";
  return "ok";
}

export type EnoughUntil = { at: string; kind: "refill" | "reserve" | "horizon" };

const COPY = localized({
  nl: {
    refill: (t: string) => `genoeg tot ${t}`,
    reserve: (t: string) => `tot de reserve om ${t}`,
    horizon: "genoeg voor de komende uren",
    tomorrow: "morgen",
    auto: "Automatisch",
    hold: "Vasthouden",
    charge: "Laaddoel",
    manual: "Handmatig",
    control: "Bedienen",
    pillAria: (mode: string) => `Batterij: ${mode}. Bedienen`,
    remaining: (h: number, m: number) => (h > 0 ? `nog ${h} u ${m} m` : `nog ${m} m`),
    state: {
      ok: "",
      stale: "Even geen verse gegevens. De batterij regelt het zelf.",
      fault: "De batterij reageert niet. Ze draait op haar eigen stand.",
      offline: "Je bent niet thuis verbonden. Dit is de laatst bekende stand.",
      manual: "",
      firstDay: "Dag één: het systeem leert je huis kennen. Morgen weet het meer.",
    } as Record<BandState, string>,
  },
  en: {
    refill: (t: string) => `enough until ${t}`,
    reserve: (t: string) => `down to reserve at ${t}`,
    horizon: "enough for the hours ahead",
    tomorrow: "tomorrow",
    auto: "Automatic",
    hold: "Holding",
    charge: "Charge target",
    manual: "Manual",
    control: "Control",
    pillAria: (mode: string) => `Battery: ${mode}. Control`,
    remaining: (h: number, m: number) => (h > 0 ? `${h} h ${m} m left` : `${m} m left`),
    state: {
      ok: "",
      stale: "No fresh data for a moment. The battery looks after itself.",
      fault: "The battery isn't responding. It runs on its own setting.",
      offline: "You're not connected at home. This is the last known state.",
      manual: "",
      firstDay: "Day one: the system is getting to know your home. It knows more tomorrow.",
    } as Record<BandState, string>,
  },
});

export const BAND_COPY = COPY;

function clock(d: Date): string {
  return d.toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit", hour12: false });
}

function sameLocalDay(a: Date, b: Date): boolean {
  return a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();
}

/** Ring caption: "genoeg tot 07:00" / "genoeg tot morgen 07:00" / "genoeg voor vandaag". */
export function enoughUntilLabel(eu: EnoughUntil | null | undefined, now: Date): string | null {
  if (!eu) return null;
  if (eu.kind === "horizon") return COPY.horizon;
  const at = new Date(eu.at);
  if (Number.isNaN(at.getTime())) return null;
  const t = sameLocalDay(at, now) ? clock(at) : `${COPY.tomorrow} ${clock(at)}`;
  return eu.kind === "refill" ? COPY.refill(t) : COPY.reserve(t);
}

/** What the pill names as the battery's mode right now. */
export type ControlMode =
  | { kind: "auto" }
  | { kind: "hold"; secondsLeft: number }
  | { kind: "charge"; targetSoc: number }
  | { kind: "manual" }; // another manual override (set under Meer → Handmatig)

export function controlModeLabel(mode: ControlMode): string {
  if (mode.kind === "auto") return COPY.auto;
  if (mode.kind === "manual") return COPY.manual;
  if (mode.kind === "charge") return `${COPY.charge} ${Math.round(mode.targetSoc)}%`;
  const mins = Math.max(0, Math.ceil(mode.secondsLeft / 60));
  return `${COPY.hold} · ${COPY.remaining(Math.floor(mins / 60), mins % 60)}`;
}

/** Ring geometry: the fraction of the circle for a percentage, clamped to 0..1. */
export function ringFraction(pct: number | null | undefined): number {
  if (pct == null || !Number.isFinite(pct)) return 0;
  return Math.min(1, Math.max(0, pct / 100));
}
