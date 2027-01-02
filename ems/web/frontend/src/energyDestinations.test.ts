import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { DestinationsView, summary } from "./EnergyDestinations";
import { biggest, destinationsModel, layout, type PlugReport, type PlugUse } from "./energyDestinationsModel";

const DAY = {
  has_data: true, period: "day", unit: "kWh",
  solar_to_home: 3.6, solar_to_car: 0.6, solar_to_battery: 4.8, solar_to_grid: 2.2,
  battery_to_home: 4.6, battery_to_car: 0, battery_to_grid: 0,
  grid_to_home: 2.2, grid_to_car: 6.9, grid_to_battery: 0.3,
};
const plug = (name: string, value: number | null, more: Partial<PlugUse> = {}): PlugUse => ({ id: name, name, value, ...more });
const plugs = (devices: PlugUse[], more: Partial<PlugReport> = {}): PlugReport => ({ devices, ...more });

describe("destinationsModel", () => {
  it("adds up to the same total on both sides, biggest device first and the rest last", () => {
    const m = destinationsModel(DAY, plugs([plug("TV", 0.5), plug("Droger", 2.1)]))!;
    expect(m.total).toBeCloseTo(25.2);
    expect(m.destinations.map((d) => d.id)).toEqual(["device:Droger", "device:TV", "rest", "car", "battery", "grid"]);
    expect(m.destinations.reduce((sum, d) => sum + d.value, 0)).toBeCloseTo(m.total);
    expect(m.share).toBeCloseTo(2.6 / 10.4);
    expect(biggest(m)?.id).toBe("car");
  });

  it("shows the home as one whole without plugs, and compares nothing", () => {
    for (const none of [null, plugs([])]) {
      const m = destinationsModel(DAY, none)!;
      expect(m.destinations.map((d) => d.id)).toEqual(["home", "car", "battery", "grid"]);
      expect(biggest(m)).toBeNull();
    }
  });

  it("does not split the home when the plugs say more than the whole home", () => {
    const m = destinationsModel(DAY, plugs([plug("Droger", 14)]))!;
    expect(m.note).toBe("over");
    expect(m.destinations[0].id).toBe("home");
    expect(m.share).toBe(0);
  });

  it("does not blame the plugs for a device that started after the last home sample", () => {
    const m = destinationsModel({ has_data: true, unit: "W", grid_to_home: 300 }, plugs([plug("Droger", 2400)]))!;
    expect(m.note).toBe("apart");
    expect(m.destinations.map((d) => d.id)).toEqual(["home"]);
  });

  it("accepts a rounding excess without inventing a negative rest", () => {
    const m = destinationsModel({ has_data: true, grid_to_home: 0.3 }, plugs([plug("Droger", 0.31)]))!;
    expect(m.destinations.map((d) => d.id)).toEqual(["device:Droger"]);
    expect(m.share).toBe(1);
  });

  it("names gaps instead of hiding them", () => {
    const m = destinationsModel(DAY, plugs([plug("Droger", 2, { partial: true }), plug("TV", null)]))!;
    expect(m.note).toBe("partial");
    expect(m.destinations[0].atLeast).toBe(true);
    expect(m.silent).toEqual(["TV"]);
    expect(destinationsModel(DAY, plugs([plug("Droger", 2)], { conflict: true }))!.note).toBe("loose");
  });

  it("folds the small devices, and opens them on request", () => {
    const nine = plugs(Array.from({ length: 9 }, (_, i) => plug(`D${i}`, 1 - i / 10)));
    const m = destinationsModel(DAY, nine)!;
    expect(m.destinations.find((d) => d.kind === "more")).toMatchObject({ count: 3 });
    expect(destinationsModel(DAY, nine, true)!.destinations.filter((d) => d.kind === "device")).toHaveLength(9);
    // Seven fit: folding one device would not save a row.
    expect(destinationsModel(DAY, plugs(nine.devices.slice(0, 7)))!.destinations.some((d) => d.kind === "more")).toBe(false);
  });

  it("is empty without data", () => {
    expect(destinationsModel(null, null)).toBeNull();
    expect(destinationsModel({ has_data: false }, null)).toBeNull();
    expect(destinationsModel({ has_data: true, grid_to_home: 0.01 }, null)).toBeNull();
    expect(destinationsModel({ has_data: true, unit: "W", grid_to_home: 180 }, null)?.total).toBe(180);
  });
});

describe("layout", () => {
  it("keeps every height to scale and no two rows on top of each other", () => {
    const m = destinationsModel(DAY, plugs(Array.from({ length: 5 }, (_, i) => plug(`D${i}`, 0.1 * (i + 1)))))!;
    const l = layout(m);
    for (const s of l.sources) expect(s.height).toBeCloseTo((400 * s.value) / m.total);
    l.rows.slice(1).forEach((r, i) => expect(r.slotTop).toBeGreaterThanOrEqual(l.rows[i].slotTop + 44));
    const end = l.rows[l.rows.length - 1];
    expect(l.height).toBeGreaterThanOrEqual(end.slotTop + end.slot);
    expect(l.home!.height).toBeCloseTo((400 * 10.4) / m.total);
  });

  it("keeps a source that is almost nothing readable", () => {
    const l = layout(destinationsModel({ has_data: true, solar_to_home: 0.05, battery_to_home: 0.05, grid_to_home: 9 }, null)!);
    const middle = l.sources.map((s) => s.top + s.height / 2);
    expect(middle[1] - middle[0]).toBeGreaterThanOrEqual(44);
    expect(l.height).toBeGreaterThanOrEqual(middle[2] + 22);
  });
});

describe("DestinationsView", () => {
  const view = (wide: boolean, picked: string | null = null) => renderToStaticMarkup(createElement(DestinationsView, {
    model: destinationsModel(DAY, plugs([plug("Droger", 2.1, { cost: 0.58 })]))!,
    wide, picked, pick: () => {}, expanded: false, expand: () => {}, open: { car: () => {} },
  }));

  it("gives the same names and numbers as a diagram and as a list", () => {
    for (const html of [view(true), view(false)])
      for (const text of ["Droger", "2,1\u00a0kWh", "Overig in huis", "Auto", "7,5\u00a0kWh", "Batterij laden", "Terug naar net"])
        expect(html).toContain(text);
  });

  it("explains the picked destination", () => {
    expect(view(false, "device:Droger")).toContain("20% van het verbruik in huis");
    expect(view(true)).toContain("92% van het net en 8% van de zon");
  });

  it("names the home battery when it fed the car, and never more than the whole home", () => {
    const html = (flows: object, devices: PlugUse[], picked: string) => renderToStaticMarkup(createElement(DestinationsView, {
      model: destinationsModel({ has_data: true, ...flows }, plugs(devices))!,
      wide: false, picked, pick: () => {}, expanded: false, expand: () => {}, open: {},
    }));
    expect(html({ battery_to_car: 3, grid_to_car: 1 }, [], "car")).toContain("25% van het net, 75% uit de batterij en 0% van de zon");
    expect(html({ unit: "W", grid_to_home: 40 }, [plug("Lamp", 60)], "device:Lamp")).toContain(", 100% van het verbruik");
    // The bar fills its width below one kWh too.
    expect(html({ grid_to_home: 0.2, battery_to_home: 0.2 }, [], "home").match(/flex-grow:50/g)).toHaveLength(2);
  });

  it("writes the summary for the period", () => {
    const m = destinationsModel(DAY, plugs([plug("Droger", 2.1)]))!;
    expect(summary(m, "day")).toBe("Vandaag gebruikten huis en auto samen tot nu toe 17,9\u00a0kWh. Grootste verbruiker: Auto, 7,5\u00a0kWh.");
  });
});
