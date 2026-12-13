import { describe, expect, it } from "vitest";

import { buildHeroSynthesis } from "./heroSynthesis";
import { HOME_HERO } from "./labels";
import { frameSavedToday } from "./savingsFraming";

describe("money-first Home (PR 3)", () => {
  it("measuring tile shows the plan estimate, labelled, when one exists", () => {
    const f = frameSavedToday({ status: "measuring" } as never, 0.42);
    expect(f.value).toBe("≈ €\u00a00,42 verwacht");
    expect(f.title).toMatch(/verwachting van het plan/);
    expect(f.openFinance).toBe(false);
  });

  it("measuring tile stays calm without (or with a non-positive) estimate", () => {
    expect(frameSavedToday({ status: "measuring" } as never, null).value).not.toMatch(/verwacht/);
    expect(frameSavedToday({ status: "measuring" } as never, 0).value).not.toMatch(/verwacht/);
  });

  it("calm hero fallback gains the expected benefit; real story lines stay untouched", () => {
    expect(buildHeroSynthesis({ expectedTodayEur: 0.42 })).toBe(HOME_HERO.fallbackWithBenefit("€\u00a00,42"));
    expect(buildHeroSynthesis({ expectedTodayEur: 0 })).toBe(HOME_HERO.fallback);
    expect(buildHeroSynthesis({ expectedTodayEur: 0.42, priceFallback: true })).toMatch(/fail-safe/);
    expect(buildHeroSynthesis({ onTrackMessage: "On track for tonight", expectedTodayEur: 0.42 })).toBe(
      buildHeroSynthesis({ onTrackMessage: "On track for tonight" }),
    );
  });
});
