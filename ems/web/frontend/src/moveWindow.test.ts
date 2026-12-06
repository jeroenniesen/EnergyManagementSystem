import { describe, expect, it } from "vitest";

import { DURATION_SLOTS, findMove, moveIcs, type PriceSlot } from "./moveWindow";

const T0 = new Date("2026-12-06T10:07:00Z"); // inside the 10:00 quarter
const SLOT = 15 * 60 * 1000;

function curve(prices: number[], from = new Date("2026-12-06T10:00:00Z")): PriceSlot[] {
  return prices.map((p, i) => ({ start: new Date(from.getTime() + i * SLOT).toISOString(), eur_per_kwh: p }));
}

describe("findMove", () => {
  it("suggests the cheapest contiguous 2 h window with the saving vs starting now", () => {
    const prices = [...Array(16).fill(0.3), ...Array(DURATION_SLOTS).fill(0.1), ...Array(8).fill(0.3)];
    const m = findMove({ slots: curve(prices), now: T0 });
    expect(m.kind).toBe("shift");
    if (m.kind !== "shift") return;
    expect(m.start.toISOString()).toBe("2026-12-06T14:00:00.000Z");
    expect(m.end.toISOString()).toBe("2026-12-06T16:00:00.000Z");
    expect(m.savingEur).toBeCloseTo(0.2, 6);
    expect(m.nowAvgEur).toBeCloseTo(0.3, 6);
  });

  it("says now is fine when the gain is too small", () => {
    const prices = [...Array(8).fill(0.3), ...Array(8).fill(0.27)];
    expect(findMove({ slots: curve(prices), now: T0 }).kind).toBe("now");
  });

  it("ignores past slots, windows across a gap, and the fixed backup curve", () => {
    const past = curve(Array(8).fill(0.01), new Date("2026-12-06T06:00:00Z"));
    const now = curve(Array(8).fill(0.3));
    // A cheap block with a missing quarter in the middle can't host a 2 h run.
    const gapped = curve([0.05, 0.05, 0.05, 0.05], new Date("2026-12-06T13:00:00Z")).concat(
      curve([0.05, 0.05, 0.05, 0.05], new Date("2026-12-06T14:15:00Z")),
    );
    const m = findMove({ slots: [...past, ...now, ...gapped], now: T0 });
    expect(m.kind).toBe("now");
    expect(findMove({ slots: curve(Array(32).fill(0.2)), now: T0, fixedBackup: true }).kind).toBe("none");
  });

  it("makes no € claim without a full window from now", () => {
    expect(findMove({ slots: curve([0.3, 0.3]), now: T0 }).kind).toBe("none");
    expect(findMove({ slots: curve(Array(8).fill(0.1), new Date("2026-12-06T12:00:00Z")), now: T0 }).kind).toBe("none");
  });
});

describe("moveIcs", () => {
  it("builds a valid single-event calendar with a reminder and escaped text", () => {
    const m = findMove({ slots: curve([...Array(8).fill(0.3), ...Array(8).fill(0.1)]), now: T0 });
    if (m.kind !== "shift") throw new Error("expected shift");
    const ics = moveIcs(m, "Wasmachine aan", "€0,20 goedkoper; aanname 1 kWh");
    expect(ics).toContain("BEGIN:VEVENT");
    expect(ics).toContain("DTSTART:20261206T120000Z");
    expect(ics).toContain("DTEND:20261206T140000Z");
    expect(ics).toContain("TRIGGER:-PT10M");
    expect(ics).toContain("DESCRIPTION:€0\\,20 goedkoper\\; aanname 1 kWh");
    expect(ics.split("\r\n")[0]).toBe("BEGIN:VCALENDAR");
  });
});

describe("review fixes", () => {
  it("treats fixed_backup slots as gaps, never as advice", () => {
    const live = curve(Array(8).fill(0.3));
    const backup = curve(Array(8).fill(0.01), new Date("2026-12-06T12:00:00Z")).map((s) => ({
      ...s, origin: "fixed_backup",
    }));
    expect(findMove({ slots: [...live, ...backup], now: T0 }).kind).toBe("now");
  });

  it("folds long UTF-8 lines at 75 octets with a leading-space continuation", async () => {
    const { foldIcsLine } = await import("./moveWindow");
    const line = `DESCRIPTION:${"≈€ ".repeat(30)}`;
    const folded = foldIcsLine(line);
    const enc = new TextEncoder();
    for (const part of folded.split("\r\n")) expect(enc.encode(part).length).toBeLessThanOrEqual(75);
    expect(folded.split("\r\n").slice(1).every((p) => p.startsWith(" "))).toBe(true);
    expect(folded.replace(/\r\n /g, "")).toBe(line);
    expect(foldIcsLine("SHORT")).toBe("SHORT");
  });
});
