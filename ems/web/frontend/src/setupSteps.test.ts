import { describe, expect, test } from "vitest";

import { setLangForTests } from "./i18n";
import { forecastNote } from "./SetupSteps";
import { lonLatToWorld, parseLatLon, shouldAutoOpenSetup, worldToLonLat } from "./setupFlow";

describe("location step (#294)", () => {
  test("parseLatLon validates the valid range and accepts a decimal comma", () => {
    expect(parseLatLon("52,37", "4.9")).toEqual({ lat: 52.37, lon: 4.9 });
    expect(parseLatLon("91", "4.9")).toEqual({ error: "lat" });
    expect(parseLatLon("-90.5", "4.9")).toEqual({ error: "lat" });
    expect(parseLatLon("", "4.9")).toEqual({ error: "lat" });
    expect(parseLatLon("52", "181")).toEqual({ error: "lon" });
    expect(parseLatLon("52", "abc")).toEqual({ error: "lon" });
    expect(parseLatLon("-90", "180")).toEqual({ lat: -90, lon: 180 });
  });

  test("map projection round-trips", () => {
    const w = lonLatToWorld(4.9, 52.37, 12);
    const back = worldToLonLat(w.x, w.y, 12);
    expect(back.lon).toBeCloseTo(4.9, 6);
    expect(back.lat).toBeCloseTo(52.37, 6);
  });

  test("forecast note shows a number only when the server sent one", () => {
    setLangForTests("nl");
    expect(forecastNote(12.4)).toBe("Verwachting morgen: ~12,4 kWh");
    expect(forecastNote(null)).toBe("Verwachting volgt binnen een uur");
    expect(forecastNote(undefined)).toBe("Verwachting volgt binnen een uur");
    setLangForTests("en");
    expect(forecastNote(null)).toBe("Forecast arrives within an hour");
    setLangForTests("nl");
  });
});

describe("auto-open after login (#295)", () => {
  const base = {
    justLoggedIn: true,
    role: "admin",
    checklist: { complete: false, first_open_step: "battery" },
    alreadyOpenedThisSession: false,
  };

  test("opens for an admin right after login when setup is incomplete", () => {
    expect(shouldAutoOpenSetup(base)).toBe(true);
  });

  test("a complete installation never opens it", () => {
    expect(shouldAutoOpenSetup({ ...base, checklist: { complete: true } })).toBe(false);
  });

  test("no redirect without an interactive login, for non-admins, or twice", () => {
    expect(shouldAutoOpenSetup({ ...base, justLoggedIn: false })).toBe(false);
    expect(shouldAutoOpenSetup({ ...base, role: "user" })).toBe(false);
    expect(shouldAutoOpenSetup({ ...base, alreadyOpenedThisSession: true })).toBe(false);
    expect(shouldAutoOpenSetup({ ...base, checklist: null })).toBe(false);
  });
});
