import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, test } from "vitest";

import type {
  EnergyStoryData,
  PlanProvenance,
  StorySlot,
  StoryTotals,
} from "./EnergyStory";
import { COMMIT_SOLAR_P10_LABEL } from "./labels";
import { PlanStory } from "./PlanStory";

const BASE = Date.parse("2026-07-18T06:00:00Z");

function storySlot(minute: number, overrides: Partial<StorySlot> = {}): StorySlot {
  return {
    start: new Date(BASE + minute * 60_000).toISOString(),
    soc_pct: 50 + minute / 15,
    grid_w: 100,
    solar_w: 400,
    battery_w: 0,
    load_w: 500,
    eur_per_kwh: 0.2,
    action: "hold",
    ...overrides,
  };
}

const totals: StoryTotals = {
  import_kwh: 1,
  export_kwh: 0,
  solar_kwh: 2,
  charge_kwh: 1,
  discharge_kwh: 1,
  load_kwh: 3,
  grid_cost_eur: 0.3,
  self_sufficiency_pct: 70,
  soc_start_pct: 50,
  soc_end_pct: 70,
  soc_min_pct: 48,
  soc_max_pct: 72,
};

function storyData(
  recent: StorySlot[],
  slots: StorySlot[],
  nowMinute = 60,
): EnergyStoryData {
  return {
    window: "next",
    now: new Date(BASE + nowMinute * 60_000).toISOString(),
    current_soc_pct: 54,
    reserve_soc_pct: 10,
    target_soc_pct: 88,
    target_kwh: 9,
    target_deadline: new Date(BASE + 180 * 60_000).toISOString(),
    current_price_eur_per_kwh: 0.2,
    recent,
    recent_hours: 3,
    slots,
    totals,
    headline: "The approved hero owns this headline.",
  };
}

function svgAttr(markup: string, name: string): string | null {
  return markup.match(new RegExp(`${name}="([^"]+)"`))?.[1] ?? null;
}

describe("PlanStory rendering", () => {
  test("renders the six ordered layers and the text alternative without a second headline", () => {
    const story = storyData(
      [
        storySlot(0, { action: "discharge", soc_pct: 52 }),
        storySlot(15, { action: "hold", soc_pct: 51 }),
      ],
      [
        storySlot(60, { action: "solar_charge", soc_pct: 62 }),
        storySlot(75, { action: "grid_charge", soc_pct: 68 }),
      ],
      45,
    );
    const html = renderToStaticMarkup(createElement(PlanStory, { story }));

    expect(html).toContain('data-testid="plan-story"');
    expect(html.indexOf("plan-story-prices")).toBeLessThan(html.indexOf("plan-story-solar"));
    expect(html.indexOf("plan-story-solar")).toBeLessThan(html.indexOf("plan-story-soc-scale"));
    expect(html.indexOf("plan-story-soc-scale")).toBeLessThan(html.indexOf('data-testid="plan-story-soc"'));
    expect(html.indexOf('data-testid="plan-story-soc"')).toBeLessThan(html.indexOf("plan-story-references"));
    expect(html.indexOf("plan-story-references")).toBeLessThan(html.indexOf("plan-story-now"));
    expect(html.indexOf("plan-story-now")).toBeLessThan(html.indexOf("plan-story-actions"));
    expect(html).toContain('data-testid="plan-story-soc-scale"');
    expect(html).toContain('data-testid="plan-story-soc-scale-100"');
    expect(html).toContain('data-testid="plan-story-soc-scale-50"');
    expect(html).toContain('data-testid="plan-story-soc-scale-0"');
    expect(html).toContain('data-testid="plan-story-soc-recorded-0"');
    expect(html).toContain('data-testid="plan-story-soc-forecast-1"');
    expect(html).toContain('data-testid="plan-story-target-label"');
    expect(html).toContain('data-testid="plan-story-reserve-label"');
    expect(html).toContain('data-testid="plan-story-action-segment"');
    expect(html).toContain('aria-hidden="true"');
    expect(html).toContain("Voedt de woning");
    expect(html).toContain("Geen gemeten data");
    expect(html).not.toContain("<h2");
    expect(html).not.toContain("warning");
  });

  test("gives singleton SoC dots distinct test IDs from their polylines", () => {
    const recorded = renderToStaticMarkup(createElement(PlanStory, {
      story: storyData(
        [storySlot(0), storySlot(15), storySlot(45)],
        [],
        120,
      ),
    }));
    const forecast = renderToStaticMarkup(createElement(PlanStory, {
      story: storyData(
        [],
        [storySlot(0), storySlot(15), storySlot(45)],
        -15,
      ),
    }));

    expect(recorded).toContain('data-testid="plan-story-soc-recorded-0"');
    expect(recorded).toContain('data-testid="plan-story-soc-dot-recorded-1"');
    expect(forecast).toContain('data-testid="plan-story-soc-forecast-0"');
    expect(forecast).toContain('data-testid="plan-story-soc-dot-forecast-1"');
  });

  // B-97: SoC / Saved live in OutcomeTiles — PlanStory must not repeat them as a footer KPI strip.
  test("omits the footer KPI strip that duplicated OutcomeTiles SoC and Saved", () => {
    const html = renderToStaticMarkup(createElement(PlanStory, {
      story: storyData([], [storySlot(0)], 0),
    }));

    expect(html).toContain('data-testid="plan-story-plot"');
    expect(html).toContain('data-testid="plan-story-legend"');
    expect(html).not.toContain("story-footer");
    expect(html).not.toContain("Saved today");
    expect(html).not.toContain("see each battery");
    expect(html).not.toContain(">Mode<");
  });

  test("#335: plan-reason shows override badge only when learned differs >25%", () => {
    const withBadge = renderToStaticMarkup(createElement(PlanStory, {
      story: storyData([], [storySlot(0)], 0),
      nightReserveConfiguredKwh: 3,
      nightReserveLearnedKwh: 2,
    }));
    expect(withBadge).toContain('data-testid="plan-story-override-learned-badge"');
    expect(withBadge).toContain("Instelling overschrijft geleerd");
    expect(withBadge).toContain("Je nacht-reserve staat op 3.0 kWh");

    const withoutBadge = renderToStaticMarkup(createElement(PlanStory, {
      story: storyData([], [storySlot(0)], 0),
      nightReserveConfiguredKwh: 2,
      nightReserveLearnedKwh: 2.2,
    }));
    expect(withoutBadge).toContain('data-testid="plan-story-night-reserve-reason"');
    expect(withoutBadge).not.toContain('data-testid="plan-story-override-learned-badge"');
  });

  test("EMS-42: omitting night-reserve props (winter) hides plan-reason line", () => {
    const html = renderToStaticMarkup(createElement(PlanStory, {
      story: storyData([], [storySlot(0)], 0),
      nightReserveConfiguredKwh: null,
      nightReserveLearnedKwh: null,
    }));
    expect(html).not.toContain('data-testid="plan-story-night-reserve-reason"');
    expect(html).not.toContain("nacht-reserve");
  });

  test("B-96: recent review renders as a collapsed plan-header disclosure", () => {
    const html = renderToStaticMarkup(createElement(PlanStory, {
      story: storyData([], [storySlot(0)], 0),
      recentReview: "Last 3h solar reached 80% of forecast.",
    }));

    expect(html).toContain('data-testid="recent-review"');
    expect(html).toContain("Laatste 3 uur");
    expect(html).toContain("Last 3h solar reached 80% of forecast.");
    expect(html).toContain("<details");
    // Chart still present — disclosure does not replace PlanStory.
    expect(html).toContain('data-testid="plan-story-plot"');
  });

  test("renders a recorded idle action as Inactief and never as Vasthouden", () => {
    const html = renderToStaticMarkup(createElement(PlanStory, {
      story: storyData([storySlot(0, { action: "idle" })], [], 15),
    }));

    expect(html).toContain(">Inactief<");
    expect(html).toContain("Staat stil");
    expect(html).not.toContain(">Vasthouden<");
    expect(html).not.toContain("Houdt vast");
    expect(html).not.toContain(">Hold<");
    expect(html).not.toContain("Holds");
  });

  test("renders point values at semantic anchors while action bands stay at slot starts", () => {
    const html = renderToStaticMarkup(createElement(PlanStory, {
      story: storyData(
        [storySlot(0, { soc_pct: 50, solar_w: 400 })],
        [storySlot(15, { soc_pct: 60, solar_w: 800 })],
        15,
      ),
    }));
    const recordedPoints = html.match(
      /data-testid="plan-story-soc-recorded-\d+"[^>]*points="([^"]+)"/,
    )?.[1];
    const forecastPoints = html.match(
      /data-testid="plan-story-soc-forecast-\d+"[^>]*points="([^"]+)"/,
    )?.[1];
    const solarPoints = html.match(
      /<polygon[^>]*points="([^"]+)"/,
    )?.[1];

    expect(recordedPoints?.split(" ").map((point) => Number(point.split(",")[0]))).toEqual([
      278,
      498,
    ]);
    expect(forecastPoints?.split(" ").map((point) => Number(point.split(",")[0]))).toEqual([
      498,
      938,
    ]);
    expect(solarPoints?.split(" ").slice(1, -1).map((point) => Number(point.split(",")[0]))).toEqual([
      278,
      718,
    ]);
    expect(html).toContain(`data-start-ms="${BASE}"`);
    expect(html).toContain(`data-end-ms="${BASE + 30 * 60_000}"`);
  });

  test("renders one native SVG action ribbon per merged window", () => {
    const html = renderToStaticMarkup(createElement(PlanStory, {
      story: storyData([], [
        storySlot(0, { action: "hold" }),
        storySlot(15, { action: "hold" }),
        storySlot(30, { action: "hold" }),
        storySlot(45, { action: "idle" }),
        storySlot(60, { action: "idle" }),
      ], 0),
    }));
    const ribbons = [...html.matchAll(
      /<rect[^>]*data-testid="plan-story-action-segment"[^>]*>/g,
    )].map((match) => match[0]);

    expect(ribbons).toHaveLength(2);
    expect(ribbons.map((ribbon) => svgAttr(ribbon, "data-action"))).toEqual([
      "hold",
      "idle",
    ]);
    expect(ribbons.map((ribbon) => Number(svgAttr(ribbon, "width")))).toEqual([
      528,
      352,
    ]);
    expect(ribbons.map((ribbon) => svgAttr(ribbon, "class"))).toEqual([
      "plan-story-action-ribbon action-hold",
      "plan-story-action-ribbon action-idle",
    ]);
    expect(html).not.toContain("<foreignObject");
  });

  test("Dagbaan: solid ribbons named in place, no hatch patterns, legend keeps only the rest", () => {
    const html = renderToStaticMarkup(createElement(PlanStory, {
      story: storyData([], [
        ...Array.from({ length: 12 }, (_, i) => storySlot(i * 15, { action: "grid_charge" })),
        storySlot(180, { action: "self_consume" }),
      ], 0),
    }));
    expect(html).not.toContain("<pattern");
    expect(html).not.toContain("url(#plan-story-ribbon-");
    const labels = [...html.matchAll(/data-testid="plan-story-action-label"[^>]*>([^<]+)</g)]
      .map((m) => m[1]);
    expect(labels).toEqual(["Laden van het net"]);
    // A window too narrow to name stays in the legend; the named one is hidden there on desktop.
    expect(html).toMatch(/class="legend-item legend-item-inplace" data-action-cue="grid_charge"/);
    expect(html).toMatch(/class="legend-item" data-action-cue="self_consume"/);
  });

  test("renders available plan provenance clauses after the legend without a KPI footer", () => {
    const provenance: PlanProvenance = {
      forecast_source: "Forecast.Solar",
      solar_confidence_pct: 100,
      planner: "rule_based",
      intelligence: {
        state: "not_active",
        last_evaluated_at: null,
        last_result: null,
        reason: "not wired into the live path",
      },
    };
    const full = renderToStaticMarkup(createElement(PlanStory, {
      story: storyData([], [storySlot(0)], 0),
      provenance,
    }));
    const partial = renderToStaticMarkup(createElement(PlanStory, {
      story: storyData([], [storySlot(0)], 0),
      provenance: { planner: "adaptive" },
    }));

    expect(full).toContain(
      "Gepland met <span title=\"De zonvoorspelling waarop het plan van vandaag rust.\">" +
      "Forecast.Solar (100% zeker)</span> · ",
    );
    expect(full).toContain("winterplanner");
    expect(full).toContain("scenario&#x27;s: nog niet actief");
    expect(full.indexOf("battery-plan-provenance")).toBeGreaterThan(
      full.indexOf("plan-story-legend"),
    );
    expect(full).not.toContain("story-footer");
    expect(partial).toContain("Gepland met <span");
    expect(partial).toContain("zomerplanner (lerend)");
    expect(partial).not.toContain("% zeker");
    expect(partial).not.toContain("scenario&#x27;s:");
  });

  test("keeps provenance visible while the energy story has no plottable slots", () => {
    const html = renderToStaticMarkup(createElement(PlanStory, {
      story: storyData([], [], 0),
      provenance: { planner: "rule_based" },
    }));

    expect(html).toContain("Batterijplan niet beschikbaar.");
    expect(html).toContain("Gepland met");
    expect(html).toContain("winterplanner");
  });

  test("#323: shows Voorzorgslading tile with cost estimate from buy_pool", () => {
    const html = renderToStaticMarkup(createElement(PlanStory, {
      story: storyData([], [storySlot(0, { action: "grid_charge" })], 0),
      buyPool: {
        state: "empty",
        max_buy_eur_per_kwh: 0.27,
        cheapest_slot: null,
        shortfall_kwh: 5.0,
        next_chance: null,
        pool_size: 0,
        must_charge_summary:
          "Voorzorgslading: circa 2,0 kWh × €0,37/kWh (plafond €0,40/kWh)",
      },
    }));
    expect(html).toContain('data-testid="must-charge-summary"');
    expect(html).toContain("Voorzorgslading");
    expect(html).toContain("kWh");
    expect(html).toContain("plafond");
  });

  test("draws negative prices below a zero baseline while captioning the observed range", () => {
    const html = renderToStaticMarkup(createElement(PlanStory, {
      story: storyData([], [
        storySlot(0, { eur_per_kwh: -0.2 }),
        storySlot(15, { eur_per_kwh: -0.1 }),
      ], 0),
    }));
    const zeroLine = html.match(/<line[^>]*data-price-zero="true"[^>]*>/)?.[0] ?? "";
    const bars = [...html.matchAll(
      /<rect[^>]*data-testid="plan-story-price"[^>]*>/g,
    )].map((match) => match[0]);
    const zeroY = Number(svgAttr(zeroLine, "y1"));

    expect(zeroY).toBeCloseTo(238.24);
    expect(svgAttr(zeroLine, "y2")).toBe(String(zeroY));
    expect(bars).toHaveLength(2);
    expect(bars.map((bar) => svgAttr(bar, "data-price-negative"))).toEqual([
      "true",
      "true",
    ]);
    expect(bars.map((bar) => Number(svgAttr(bar, "y")))).toEqual([zeroY, zeroY]);
    const heights = bars.map((bar) => Number(svgAttr(bar, "height")));
    expect(heights[0]).toBeCloseTo(65.76);
    expect(heights[1]).toBeCloseTo(32.88);
    for (const width of bars.map((bar) => Number(svgAttr(bar, "width")))) {
      expect(width).toBeCloseTo(237.6);
    }
    expect(bars.every((bar) => svgAttr(bar, "opacity") == null)).toBe(true);
    expect(html).toContain("Prijs −€\u00a00,20–−€\u00a00,10");
    expect(html).not.toContain("Prijs −€\u00a00,20–€\u00a00,00");
  });

  test("#330 shows the P10 sizing label only when solarBasis is p10", () => {
    const story = storyData([], [storySlot(0)], 0);
    const onP10 = renderToStaticMarkup(createElement(PlanStory, {
      story,
      solarBasis: "p10",
    }));
    const onP50 = renderToStaticMarkup(createElement(PlanStory, {
      story,
      solarBasis: "p50",
    }));
    const hidden = renderToStaticMarkup(createElement(PlanStory, {
      story,
      solarBasis: null,
    }));
    const omitted = renderToStaticMarkup(createElement(PlanStory, { story }));

    expect(onP10).toContain(COMMIT_SOLAR_P10_LABEL);
    expect(onP10).toContain('data-testid="plan-story-solar-basis"');
    expect(onP50).not.toContain(COMMIT_SOLAR_P10_LABEL);
    expect(onP50).not.toContain('data-testid="plan-story-solar-basis"');
    expect(hidden).not.toContain(COMMIT_SOLAR_P10_LABEL);
    expect(omitted).not.toContain(COMMIT_SOLAR_P10_LABEL);
  });

  test("renders a 48h horizon without breaking the chart frame", () => {
    const slots = Array.from({ length: 192 }, (_, index) => storySlot(index * 15));
    const html = renderToStaticMarkup(createElement(PlanStory, {
      story: storyData([], slots, 0),
    }));
    expect(html).toContain('data-testid="plan-story"');
    expect(html).toContain("plan-story-axis");
    expect(html).toContain("plan-story-chart-wrap");
    const prices = html.split('data-testid="plan-story-price"').length - 1;
    expect(prices).toBe(192);
    expect(html).not.toContain("NaN");
  });
});

describe("PlanStory price tiers (dashboard alignment)", () => {
  const nowMinute = 0;
  const future = [0, 15, 30, 45, 60, 75, 90, 105].map((m, i) =>
    storySlot(m, { price_tier: i < 3 ? "cheap" : i < 6 ? "normal" : "expensive" }),
  );

  test("shades cheap and expensive runs and adds them to the legend", () => {
    const html = renderToStaticMarkup(
      createElement(PlanStory, { story: storyData([], future, nowMinute) }),
    );
    expect(html.match(/data-testid="plan-story-tier-band"/g)?.length).toBe(2);
    expect(html).toContain('data-tier="cheap"');
    expect(html).toContain('data-tier="expensive"');
    expect(html).toContain('data-tier-cue="cheap"');
    expect(html).toContain('data-tier-cue="expensive"');
    // The price at the now line.
    expect(html).toMatch(/(nu|now) · €\u00a00,20/);
  });

  test("older servers without price_tier render no bands", () => {
    const plain = future.map(({ price_tier: _drop, ...rest }) => rest);
    const html = renderToStaticMarkup(
      createElement(PlanStory, { story: storyData([], plain, nowMinute) }),
    );
    expect(html).not.toContain("plan-story-tier-band");
    expect(html).not.toContain("data-tier-cue");
  });

  test("two ribbons with the same label get distinct legend words", () => {
    const slots = [
      storySlot(0, { action: "discharge" }),
      storySlot(15, { action: "self_consume" }),
      storySlot(30, { action: "self_consume" }),
    ];
    const html = renderToStaticMarkup(createElement(PlanStory, { story: storyData([], slots, 0) }));
    const legend = html.slice(html.indexOf('data-testid="plan-story-legend"'));
    const discharge = legend.match(/data-action-cue="discharge">.*?<\/span>([^<]+)</)?.[1];
    const self = legend.match(/data-action-cue="self_consume">.*?<\/span>([^<]+)</)?.[1];
    expect(discharge).toBeTruthy();
    expect(discharge).not.toBe(self);
  });
});
