import { describe, expect, it } from "vitest";

import { selectionText, shadowVerdict } from "./PlannerEvidence";

const fmt = () => "di 17:00";

describe("selectionText", () => {
  it("says rule-based by default", () => {
    expect(selectionText(undefined, fmt)).toMatch(/Rule-based/);
  });
  it("names the trial end while the selected planner runs in shadow", () => {
    const t = selectionText(
      { selected: "dp_optimizer", acting: "rule_based", trial_until: "2026-12-11T16:00:00Z", reason: "trial" },
      fmt,
    );
    expect(t).toContain("di 17:00");
    expect(t).toMatch(/DP/);
  });
  it("is honest when the selected planner cannot act", () => {
    expect(
      selectionText({ selected: "ml", acting: "rule_based", trial_until: null, reason: "not_available" }, fmt),
    ).toMatch(/rule-based/i);
  });
});

describe("shadowVerdict", () => {
  it("treats sub-cent differences as equal and signs the rest", () => {
    expect(shadowVerdict(0.004)).not.toMatch(/goedkoper|cheaper/);
    expect(shadowVerdict(0.35)).toMatch(/DP/);
    expect(shadowVerdict(-0.35)).toMatch(/Rule-based/);
    expect(shadowVerdict(undefined)).toBeNull();
  });
});
