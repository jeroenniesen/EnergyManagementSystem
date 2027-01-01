import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, test } from "vitest";

import { setLangForTests } from "./i18n";
import { exportFee, wireFee, presetPatch, type SupplierList, SupplierCardView } from "./SupplierCard";

afterEach(() => setLangForTests("nl"));

test("shows the actual fee and preserves the combined field for earlier clients", () => {
  const values = { "prices.supplier": "other", "prices.supplier_markup_eur_per_kwh": .0248,
    "grid_fees.export_fee_eur_per_kwh": .0348 };
  expect(exportFee(values)).toBe(.01);
  expect(wireFee(values, .01)).toBe(.0348);
  expect(wireFee(values, 0)).toBe(.0248);
});

const LIST: SupplierList = {
  last_checked: "2026-11-23",
  origin: "bundled",
  suppliers: [
    { id: "tibber", name: "Tibber", price_source: "tibber", markup_eur_per_kwh: 0.0248,
      export_fee_eur_per_kwh: 0, battery_tax_refund: null },
    { id: "zonneplan", name: "Zonneplan", price_source: "dayahead", markup_eur_per_kwh: 0.02,
      export_fee_eur_per_kwh: 0, battery_tax_refund: null },
    { id: "other", name: "Andere leverancier", price_source: "dayahead",
      markup_eur_per_kwh: 0.02, export_fee_eur_per_kwh: 0, battery_tax_refund: null },
  ],
};

describe("supplier card", () => {
  test("a preset writes markup, export cost and all-in flag; refund only when known", () => {
    const p = presetPatch(LIST.suppliers[1]);
    expect(p).toEqual({
      "prices.supplier": "zonneplan", "prices.supplier_markup_eur_per_kwh": 0.02,
      "grid_fees.export_fee_eur_per_kwh": 0.02, "grid_fees.price_includes_all_fees": true,
      "connection.use_live_prices": true,
    });
    expect(presetPatch(LIST.suppliers[0])["connection.use_live_prices"]).toBeUndefined();
    expect(presetPatch(LIST.suppliers[2], 0.031)["grid_fees.export_fee_eur_per_kwh"]).toBe(0.031);
    expect(presetPatch({ ...LIST.suppliers[1], battery_tax_refund: true })["prices.battery_tax_refund"])
      .toBe(true);
  });

  test("shows the checked date and the day-ahead explanation", () => {
    setLangForTests("nl");
    const html = renderToStaticMarkup(
      <SupplierCardView list={LIST} values={{ "prices.supplier": "zonneplan",
        "prices.supplier_markup_eur_per_kwh": 0.02 }} canOperate onPatch={() => {}} />,
    );
    expect(html).toContain("Bedragen gecontroleerd op");
    expect(html).toContain("2026");
    expect(html).toContain("beursprijs per kwartier");
    expect(html).toContain("readonly"); // preset markup is not hand-edited
  });

  test("other supplier: markup is editable", () => {
    const html = renderToStaticMarkup(
      <SupplierCardView list={LIST} values={{ "prices.supplier": "other",
        "prices.supplier_markup_eur_per_kwh": 0.03 }} canOperate onPatch={() => {}} />,
    );
    expect(html).not.toContain("readonly");
  });
});

test("not live yet after choosing a day-ahead supplier: says so", () => {
  setLangForTests("nl");
  const html = renderToStaticMarkup(
    <SupplierCardView list={{ ...LIST, current: { supplier: "zonneplan", live_provider: null } }}
      values={{ "prices.supplier": "zonneplan" }} canOperate onPatch={() => {}} />,
  );
  expect(html).toContain("voorbeeldprijzen");
});

test("no list: the current choice and a notice instead of nothing", () => {
  setLangForTests("nl");
  const html = renderToStaticMarkup(
    <SupplierCardView list={{ last_checked: "", origin: "bundled", suppliers: [] }}
      values={{ "prices.supplier": "" }} canOperate onPatch={() => {}} />,
  );
  expect(html).toContain("niet te laden");
  expect(html).toContain("Tibber (zoals tot nu toe)");
});
