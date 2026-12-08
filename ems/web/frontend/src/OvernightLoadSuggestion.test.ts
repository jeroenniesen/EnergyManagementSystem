import { describe, expect, test } from "vitest";

import {
  overnightSettingsBody,
  shouldShowOvernight,
  type OvernightSuggestion,
} from "./OvernightLoadSuggestion";

const base: OvernightSuggestion = {
  configured_kwh: 6,
  nights: 9,
  measured_avg_w: 1077,
  night_hours: 16,
  season: "winter",
  proposed_kwh: 13,
  suggest: true,
};

describe("overnight-load suggestion (#82)", () => {
  test("one tap posts exactly the proposed overnight load", () => {
    expect(overnightSettingsBody(base)).toEqual({ "battery.overnight_load_kwh": 13 });
  });

  test("no card and no body without a real suggestion", () => {
    for (const s of [
      null,
      { ...base, suggest: false },
      { ...base, proposed_kwh: null },
      { ...base, measured_avg_w: null },
      { ...base, proposed_kwh: Number.NaN },
    ]) {
      expect(shouldShowOvernight(s)).toBe(false);
      expect(overnightSettingsBody(s)).toBeNull();
    }
  });
});
