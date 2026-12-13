import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, test } from "vitest";

import { setLangForTests } from "./i18n";
import { VacationBanner, vacationTitle } from "./VacationCard";

afterEach(() => setLangForTests("nl"));

const AWAY = { start: "2026-12-24", end: "2026-12-28", active: false, days_until: 11,
  pause_car_advice: true };

describe("vacation banner", () => {
  test("upcoming and active titles in Dutch", () => {
    setLangForTests("nl");
    expect(vacationTitle(AWAY)).toBe("Vakantiestand van 24 december tot en met 28 december");
    expect(vacationTitle({ ...AWAY, active: true })).toBe("Vakantiestand tot en met 28 december");
  });

  test("mentions the car only when its advice is paused, and hides without a window", () => {
    setLangForTests("nl");
    expect(renderToStaticMarkup(<VacationBanner away={AWAY} />)).toContain("Geen laadadvies");
    expect(renderToStaticMarkup(<VacationBanner away={{ ...AWAY, pause_car_advice: false }} />))
      .not.toContain("Geen laadadvies");
    expect(renderToStaticMarkup(<VacationBanner away={null} />)).toBe("");
  });
});
