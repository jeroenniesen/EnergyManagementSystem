import { afterEach, describe, expect, test } from "vitest";

import { eur, eurPerKwh, eurWhole } from "./format";
import { setLangForTests } from "./i18n";
import { digestEurNl } from "./labels";

describe("euro notation (#325, Insights redesign)", () => {
  afterEach(() => setLangForTests("nl"));

  test("Dutch: symbol, space, decimal comma and a real minus", () => {
    setLangForTests("nl");
    expect(digestEurNl(-1.2)).toBe("−€ 1,20");
    expect(eur(0.7)).toBe("€ 0,70");
    expect(eur(0)).toBe("€ 0,00");
    expect(eur(-0.001)).toBe("€ 0,00");
    expect(eur(1234.5)).toBe("€ 1.234,50");
    expect(eurWhole(231.4)).toBe("€ 231");
    expect(eurPerKwh(0.384)).toBe("€ 0,38 per kWh");
  });

  test("English keeps €0.23", () => {
    setLangForTests("en");
    expect(eur(-1.2)).toBe("−€1.20");
    expect(eur(0.7)).toBe("€0.70");
    expect(eurWhole(231.4)).toBe("€231");
  });
});
