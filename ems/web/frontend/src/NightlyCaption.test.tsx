import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, expect, test } from "vitest";
import { currentLang, setLangForTests } from "./i18n";
import { goalTime, NightlyCaption } from "./ChargeGoal";
import type { NightlyForecast } from "./EnergyStory";

const original = currentLang();
afterEach(() => setLangForTests(original));
const deadline = "2026-01-16T06:00:00Z";
const start = "2026-01-16T04:00:00Z";
const render = (night: NightlyForecast) => renderToStaticMarkup(createElement(NightlyCaption, { night }));

test("de nachtprognose toont het laadblok en benoemt de meekijkstand", () => {
  setLangForTests("nl");
  const html = render({ deadline, state: "planned", watch_only: true, windows: [{ start, end: deadline }] });
  expect(html).toContain("Elke nacht vol · 100% om " + goalTime(deadline));
  expect(html).toContain(goalTime(start) + "–" + goalTime(deadline));
  expect(html).toContain("Alleen advies");
});

test("unknown prices and limited charge never promise a full battery", () => {
  setLangForTests("en");
  const pending = render({ deadline, state: "pending", watch_only: false });
  expect(pending).toContain("waiting for overnight prices");
  expect(pending).not.toContain("Planned grid charging");
  expect(render({ deadline, state: "limited", projected_pct: 69, watch_only: false })).toContain("Expected 69%");
});

test("reserve is not a full charge", () => {
  setLangForTests("nl");
  const html = render({ deadline, state: "planned", watch_only: false, mode: "safe", target_pct: 65 });
  expect(html).toContain("Extra reserve · 65%");
  expect(html).not.toContain("100%");
});
