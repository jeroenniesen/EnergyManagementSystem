import { expect, test } from "vitest";
import { siteInstant, siteClock } from "./softwareTime";

test("scheduling uses the installation clock and rejects both DST edge cases", () => {
  const zone = "Europe/Amsterdam";
  expect(siteInstant("2026-03-29T02:15", zone)).toBeNull();
  expect(siteInstant("2026-10-25T02:15", zone)).toBeNull();
  expect(siteInstant("", zone)).toBeNull();
  const t = Date.parse("2026-07-14T16:00Z") / 1000;
  expect(siteClock(t, zone)).toBe("2026-07-14T18:00");
  expect(siteInstant("2026-07-14T18:00", zone)).toBe(t);
});
