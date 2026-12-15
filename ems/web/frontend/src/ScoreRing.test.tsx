import { describe, expect, test } from "vitest";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { ScoreRing } from "./ScoreRing";

// The '100' clipping fix: a 3-digit value gets the narrower fit class. The home score pills that
// used to cover this were removed in the dashboard redesign; the ring lives on in Insights.
describe("ScoreRing", () => {
  test("a 3-digit value gets the fit class", () => {
    const html = renderToStaticMarkup(createElement(ScoreRing, { value: 100, label: "Slim ingekocht" }));
    expect(html).toContain("ring-value ring-value-3");
    expect(html).toContain("100");
  });

  test("a 2-digit value keeps the normal class", () => {
    const html = renderToStaticMarkup(createElement(ScoreRing, { value: 99.4, label: "x" }));
    expect(html).not.toContain("ring-value-3");
  });
});
