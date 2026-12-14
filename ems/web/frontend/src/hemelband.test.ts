import { afterEach, describe, expect, test } from "vitest";

import { bandState, controlModeLabel, enoughUntilLabel, ringFraction } from "./hemelband";
import { setLangForTests } from "./i18n";

afterEach(() => setLangForTests("nl"));

describe("bandState", () => {
  const base = { batteryReachable: true, dataQuality: "ok", manual: false, hasHistory: true };
  test("calm by default", () => expect(bandState(base)).toBe("ok"));
  test("a battery that does not answer wins", () =>
    expect(bandState({ ...base, batteryReachable: false, dataQuality: "unsafe", manual: true })).toBe("fault"));
  test("stale data before manual", () =>
    expect(bandState({ ...base, dataQuality: "unsafe", manual: true })).toBe("stale"));
  test("manual", () => expect(bandState({ ...base, manual: true })).toBe("manual"));
  test("first day without history", () => expect(bandState({ ...base, hasHistory: false })).toBe("firstDay"));
  test("unknown reachability is not a fault", () =>
    expect(bandState({ ...base, batteryReachable: null })).toBe("ok"));
});

describe("enoughUntilLabel", () => {
  const now = new Date(2026, 11, 13, 21, 0);
  test("same day", () => {
    setLangForTests("nl");
    expect(enoughUntilLabel({ at: new Date(2026, 11, 13, 23, 15).toISOString(), kind: "refill" }, now))
      .toBe("genoeg tot 23:15");
  });
  test("next day says morgen", () => {
    expect(enoughUntilLabel({ at: new Date(2026, 11, 14, 7, 0).toISOString(), kind: "refill" }, now))
      .toBe("genoeg tot morgen 07:00");
  });
  test("reserve", () => {
    expect(enoughUntilLabel({ at: new Date(2026, 11, 13, 23, 0).toISOString(), kind: "reserve" }, now))
      .toBe("tot de reserve om 23:00");
  });
  test("horizon and none", () => {
    expect(enoughUntilLabel({ at: "x", kind: "horizon" }, now)).toBe("genoeg voor de komende uren");
    expect(enoughUntilLabel(null, now)).toBeNull();
    expect(enoughUntilLabel({ at: "not a date", kind: "refill" }, now)).toBeNull();
  });
  test("english", () => {
    setLangForTests("en");
    expect(enoughUntilLabel({ at: new Date(2026, 11, 14, 7, 0).toISOString(), kind: "refill" }, now))
      .toBe("enough until tomorrow 07:00");
  });
});

describe("controlModeLabel", () => {
  test("modes", () => {
    expect(controlModeLabel({ kind: "auto" })).toBe("Automatisch");
    expect(controlModeLabel({ kind: "hold", secondsLeft: 2 * 3600 + 600 })).toBe("Vasthouden · nog 2 u 10 m");
    expect(controlModeLabel({ kind: "hold", secondsLeft: 300 })).toBe("Vasthouden · nog 5 m");
    expect(controlModeLabel({ kind: "charge", targetSoc: 80 })).toBe("Bijladen 80%");
    expect(controlModeLabel({ kind: "manual" })).toBe("Handmatig");
  });
});

test("ringFraction clamps", () => {
  expect(ringFraction(55)).toBe(0.55);
  expect(ringFraction(140)).toBe(1);
  expect(ringFraction(null)).toBe(0);
});
