import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, test } from "vitest";

import { type ExportChange, SalderingCard } from "./SalderingCard";

const base: ExportChange = {
  date: "2027-01-01", days_left: 12, phase: "upcoming", will_switch: true, show_on_home: true,
  export_model: "net_metering", energy_tax_eur_per_kwh: 0.1065, export_fee_eur_per_kwh: 0,
  fixed_feed_in_eur_per_kwh: 0.01, battery_tax_refund: false,
};

describe("saldering card (homeowner review gap 1)", () => {
  test("counts down and says EMS switches by itself", () => {
    const html = renderToStaticMarkup(createElement(SalderingCard, { change: base }));
    expect(html).toContain("Saldering stopt over 12 dagen");
    expect(html).toContain("vanzelf over");
    expect(html).toContain("0,1065");
    expect(html).toContain("twee keer energiebelasting");
  });

  test("after the switch it points to the fixed tariff, and hides when not on Home", () => {
    const html = renderToStaticMarkup(createElement(SalderingCard, {
      change: { ...base, phase: "switched", days_left: 0, will_switch: false,
        export_model: "spot_minus_tax", switched_at: "2027-01-01T00:05:00+00:00" },
    }));
    expect(html).toContain("We rekenen nu zonder saldering");
    expect(html).toContain("vaste vergoeding");
    expect(renderToStaticMarkup(createElement(SalderingCard, {
      change: { ...base, show_on_home: false } }))).toBe("");
    expect(renderToStaticMarkup(createElement(SalderingCard, { change: null }))).toBe("");
  });
});

test("a fixed tariff stays fixed even after a previous automatic switch", () => {
  const html = renderToStaticMarkup(createElement(SalderingCard, {
    change:{...base,phase:"switched",will_switch:false,days_left:0,export_model:"fixed"},
  }));
  expect(html).toContain("vaste terugleververgoeding");
  expect(html).toContain("Energiecontract");
  expect(html).not.toContain("beursprijs");
  expect(html).not.toContain("Je hoeft niets te doen");
});
