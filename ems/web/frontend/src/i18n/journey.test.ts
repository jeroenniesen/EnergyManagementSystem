import { afterEach, describe, expect, it } from "vitest";

import { batteryActionLabel, formatBatteryActionWhy, type DecisionReason } from "../decisionWhy";
import { HOME_ACT, HOME_TILE, formatLaatstBekend, homeConfidenceReasonNl, homeHeadlineNl } from "../labels";
import { scoreCaption } from "../scoreCopy";
import { frameSavedToday } from "../savingsFraming";
import { setLangForTests } from "./index";

const reason = {
  summary: "",
  chosen_window: null,
  rejected_alternative: null,
  expected_benefit: { eur: 0.42 },
  risk: null,
  safety_constraint: { action: "proceed", code: "", message: "" },
  gates: {},
} as unknown as DecisionReason;

describe("journey screens follow the UI language", () => {
  afterEach(() => setLangForTests("nl"));

  it("Home tiles, act line and hero headline", () => {
    expect(HOME_TILE.savings.label).toBe("Bespaard");
    expect(homeHeadlineNl("All good — topping up the battery")).toBe("Alles goed — Batterij bijladen");
    setLangForTests("en");
    expect(HOME_TILE.savings.label).toBe("Saved");
    expect(HOME_ACT.calm).toBe("You don't need to do anything.");
    expect(homeHeadlineNl("All good — topping up the battery")).toBe("All good — topping up the battery");
    expect(frameSavedToday({ status: "measuring" } as never).value).toBe("Still measuring");
    expect(formatLaatstBekend(null)).toBe("Last known —");
  });

  it("English UI shows the API's own confidence reason", () => {
    const r = "Still learning your roof — few forecast days yet.";
    expect(homeConfidenceReasonNl(r)).toMatch(/^EMS heeft nog weinig metingen/);
    setLangForTests("en");
    expect(homeConfidenceReasonNl(r)).toBe(r);
  });

  it("battery 'why' sentences and score captions", () => {
    expect(batteryActionLabel("grid_charge")).toBe("Laden van het net");
    expect(scoreCaption("co2", 90)).toBe("Nauwelijks fossiele stroom");
    setLangForTests("en");
    expect(batteryActionLabel("grid_charge")).toBe("Charging from the grid");
    expect(scoreCaption("co2", 90)).toBe("Barely any fossil power");
    expect(formatBatteryActionWhy(reason, "grid_charge", { dryRun: false })).toBe(
      "We're charging from the grid now. Expected benefit ≈ €0.42.",
    );
  });
});

describe("module-level copy follows a language switch made after import (review fix)", () => {
  afterEach(() => setLangForTests("nl"));

  it("plan action labels, trust marker and hero fallback are read at call time", async () => {
    const { ACTION_META } = await import("../planStoryModel");
    const { eveningPeakTrustMarker } = await import("../EveningPeakCoverage");
    const { buildHeroSynthesis } = await import("../heroSynthesis");
    expect(ACTION_META.grid_charge.label).toBe("Laden van het net");
    expect(eveningPeakTrustMarker()).toBe("Batterij dekt de avondpiek");
    setLangForTests("en");
    expect(ACTION_META.grid_charge.label).not.toBe("Laden van het net");
    expect(ACTION_META.grid_charge.className).toBe("plan-story-legend-action action-grid_charge");
    expect("hold" in ACTION_META).toBe(true);
    expect(eveningPeakTrustMarker()).toBe("Battery covers the evening peak");
    expect(buildHeroSynthesis({})).toBe("Battery is following the current plan.");
  });

  it("English UI passes API copy through and still recognises the backend fail-safe text", async () => {
    const { buildHeroSynthesis } = await import("../heroSynthesis");
    setLangForTests("en");
    expect(homeHeadlineNl("Watching your home")).toBe("Watching your home");
    expect(buildHeroSynthesis({ currentReason: "Charging from the grid at €0.12" })).toBe(
      "Charging from the grid at €0.12",
    );
    expect(buildHeroSynthesis({ currentReason: "Geen live Tibber — inkopen uit (fail-safe)" })).toBe(
      HOME_ACT.priceFallback,
    );
  });
});
