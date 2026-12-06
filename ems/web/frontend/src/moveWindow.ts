// "Jouw zet vandaag" (UX review PR 6): the one thing a resident can do today that the battery
// can't — shift a flexible appliance run (washing machine, dishwasher, dryer) to the cheapest
// window. Pure: price slots in, a suggestion out. Honest by construction:
//  - the run is an explicit ASSUMPTION (ASSUMED_KWH over DURATION_SLOTS), shown in the UI;
//  - only real, contiguous future quarter-hours count (no gaps, no fixed backup curve);
//  - a saving below MIN_SAVING_EUR is "now is fine", never a fake tip;
//  - it compares purchase prices only (own solar can make midday cheaper still — said in the UI).

export const ASSUMED_KWH = 1.0;
export const DURATION_SLOTS = 8; // 2 h of 15-min slots
export const HORIZON_MS = 24 * 60 * 60 * 1000;
export const MIN_SAVING_EUR = 0.05;
const SLOT_MS = 15 * 60 * 1000;

export type PriceSlot = { start: string; eur_per_kwh: number; origin?: string };

export type Move =
  | { kind: "shift"; start: Date; end: Date; avgEur: number; nowAvgEur: number; savingEur: number }
  | { kind: "now"; start: Date; end: Date; avgEur: number }
  | { kind: "none" };

type Window = { start: number; avg: number };

function windows(slots: { t: number; p: number }[]): Window[] {
  const out: Window[] = [];
  for (let i = 0; i + DURATION_SLOTS <= slots.length; i++) {
    let ok = true;
    let sum = 0;
    for (let j = 0; j < DURATION_SLOTS; j++) {
      const s = slots[i + j];
      if (j > 0 && s.t - slots[i + j - 1].t !== SLOT_MS) {
        ok = false;
        break;
      }
      sum += s.p;
    }
    if (ok) out.push({ start: slots[i].t, avg: sum / DURATION_SLOTS });
  }
  return out;
}

export function findMove(input: { slots: PriceSlot[]; now: Date; fixedBackup?: boolean }): Move {
  if (input.fixedBackup) return { kind: "none" };
  const nowMs = input.now.getTime();
  // The quarter-hour we are in counts as "now" (a run started now uses it).
  const nowSlot = Math.floor(nowMs / SLOT_MS) * SLOT_MS;
  const slots = input.slots
    // Defence in depth: a fixed-backup slot is display-only (price_quality.py) — it becomes a gap.
    .filter((s) => s.origin !== "fixed_backup")
    .map((s) => ({ t: new Date(s.start).getTime(), p: s.eur_per_kwh }))
    .filter((s) => Number.isFinite(s.t) && Number.isFinite(s.p) && s.t >= nowSlot && s.t < nowMs + HORIZON_MS)
    .sort((a, b) => a.t - b.t);
  const all = windows(slots);
  if (all.length === 0) return { kind: "none" };
  const best = all.reduce((a, b) => (b.avg < a.avg ? b : a));
  const startNow = all[0].start === nowSlot ? all[0] : null;
  const span = (w: Window) => ({ start: new Date(w.start), end: new Date(w.start + DURATION_SLOTS * SLOT_MS) });
  if (startNow) {
    const saving = (startNow.avg - best.avg) * ASSUMED_KWH;
    if (best.start === startNow.start || saving < MIN_SAVING_EUR) {
      return { kind: "now", ...span(startNow), avgEur: startNow.avg };
    }
    return { kind: "shift", ...span(best), avgEur: best.avg, nowAvgEur: startNow.avg, savingEur: saving };
  }
  // No full window starting right now (gap in prices): no honest "vs now" comparison exists, so
  // no advice at all rather than a € claim without a baseline.
  return { kind: "none" };
}

/** A tiny local calendar file for the reminder (no service, nothing leaves the device). */
/** RFC 5545 §3.1: fold content lines at 75 octets (UTF-8), continuation lines start with a space. */
export function foldIcsLine(line: string): string {
  const enc = new TextEncoder();
  const parts: string[] = [];
  let cur = "";
  let curBytes = 0;
  for (const ch of line) {
    const b = enc.encode(ch).length;
    const limit = parts.length === 0 ? 75 : 74; // continuation lines carry a leading space
    if (curBytes + b > limit) {
      parts.push(cur);
      cur = "";
      curBytes = 0;
    }
    cur += ch;
    curBytes += b;
  }
  parts.push(cur);
  return parts.join("\r\n ");
}

export function moveIcs(move: Extract<Move, { kind: "shift" | "now" }>, title: string, body: string): string {
  const fmt = (d: Date) => d.toISOString().replace(/[-:]/g, "").replace(/\.\d{3}Z$/, "Z");
  const esc = (t: string) =>
    t.replace(/\\/g, "\\\\").replace(/[,;]/g, (c) => `\\${c}`).replace(/\r?\n|\r/g, "\\n");
  const lines = [
    "BEGIN:VCALENDAR",
    "VERSION:2.0",
    "PRODID:-//HEMS//Jouw zet vandaag//NL",
    "BEGIN:VEVENT",
    `UID:move-${fmt(move.start)}@hems.local`,
    `DTSTAMP:${fmt(new Date())}`,
    `DTSTART:${fmt(move.start)}`,
    `DTEND:${fmt(move.end)}`,
    `SUMMARY:${esc(title)}`,
    `DESCRIPTION:${esc(body)}`,
    "BEGIN:VALARM",
    "TRIGGER:-PT10M",
    "ACTION:DISPLAY",
    `DESCRIPTION:${esc(title)}`,
    "END:VALARM",
    "END:VEVENT",
    "END:VCALENDAR",
  ];
  return lines.map(foldIcsLine).join("\r\n") + "\r\n";
}
