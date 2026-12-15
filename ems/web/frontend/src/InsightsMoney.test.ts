import { describe, expect, it } from "vitest";

import { shiftAnchor } from "./InsightsMoney";

describe("bill hero previous-period anchor", () => {
  it("steps back one period without rolling into the current month", () => {
    expect(shiftAnchor("2026-12-13", "day")).toBe("2026-12-12");
    expect(shiftAnchor("2026-12-13", "week")).toBe("2026-12-06");
    expect(shiftAnchor("2026-12-31", "month")).toBe("2026-11-30");
    expect(shiftAnchor("2026-03-31", "month")).toBe("2026-02-28");
    expect(shiftAnchor("2028-02-29", "year")).toBe("2027-02-28");
  });
});
