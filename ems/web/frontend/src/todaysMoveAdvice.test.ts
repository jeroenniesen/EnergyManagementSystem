import { describe, expect, test } from "vitest";

import { moveFromAdvice, type ApplianceAdvice } from "./TodaysMove";

const now = new Date("2026-12-07T09:07:00Z");
const base: ApplianceAdvice = {
  kind: "shift", start: "2026-12-07T13:00:00Z", end: "2026-12-07T15:00:00Z",
  saving_eur: 0.3, avg_eur_per_kwh: 0.1, assumed_kwh: 2.2, uses_solar: true,
};

describe("moveFromAdvice (server wash advice → card)", () => {
  test("a later window is a shift", () => {
    expect(moveFromAdvice(base, now)).toMatchObject({ kind: "shift", savingEur: 0.3, usesSolar: true, kwh: 2.2, quiet: false });
    expect(moveFromAdvice({ ...base, quiet_hours: "22:00-07:00" }, now)).toMatchObject({ quiet: true });
  });
  test("a window that has started reads as now, one that has ended is gone", () => {
    expect(moveFromAdvice(base, new Date("2026-12-07T13:30:00Z")).kind).toBe("now");
    expect(moveFromAdvice(base, new Date("2026-12-07T15:00:00Z")).kind).toBe("none");
  });
  test("flat and missing advice", () => {
    expect(moveFromAdvice({ ...base, kind: "flat" }, now)).toEqual({ kind: "flat", kwh: 2.2, quiet: false });
    expect(moveFromAdvice(null, now).kind).toBe("none");
  });
});
