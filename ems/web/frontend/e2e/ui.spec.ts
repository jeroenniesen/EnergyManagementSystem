import AxeBuilder from "@axe-core/playwright";
import type { Page } from "@playwright/test";
import { expect, test } from "./test";
import { openInsightsDetail, openKansen } from "./insights-nav";

import { mockInsightsDensity, waitForInsightsDensity } from "./density-fixtures";
import { mockRoute } from "./route-mock";
import { guardRoute, isStaleRouteError } from "./stale-route-helper";

const DASHBOARD_BUDGET = {
  hero: 1,
  tile: 4,
  chart: 1,
  badge: 0,
  number: 4,
  disclosure: 1,
} as const;

const STRUCTURED_ALERTS = {
  data_quality: "degraded",
  alerts: [
    {
      key: "solar_stale",
      severity: "warning",
      message: "Solar meter delayed — solar accounting is less precise; battery control continues.",
      safe: "This only affects solar accounting, not whether EMS can command the battery.",
      action: "Nothing needed — EMS keeps controlling the battery normally.",
      ems_doing: "EMS keeps controlling the battery; only solar totals may be less precise.",
    },
    {
      // Info-level: stays ONE calm line even when safe/action/ems_doing exist — reassurance
      // sub-lines are reserved for warning/critical (calm states stay calm).
      key: "bare_note",
      severity: "info",
      message: "A plain note with no extra fields.",
      safe: "Should never render for info.",
      action: "Should never render for info.",
      ems_doing: "Should never render for info.",
    },
  ],
};

async function assertDensityBudget(page: Page, budget: typeof DASHBOARD_BUDGET) {
  for (const [kind, expected] of Object.entries(budget)) {
    const actual = await page.locator(`[data-density-kind="${kind}"]:visible`).count();
    expect(actual, `visible ${kind} density: expected ${expected}, found ${actual}`).toBe(expected);
  }
}

async function resolvedSvgPalette(
  page: Page,
  tokenNames: readonly string[],
): Promise<Record<string, string>> {
  return page.locator(".plan-story").evaluate((node, tokens) => {
    const probeSvg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    const colors: Record<string, string> = {};
    node.appendChild(probeSvg);
    for (const token of tokens) {
      const probe = document.createElementNS("http://www.w3.org/2000/svg", "rect");
      probe.style.fill = `var(${token})`;
      probeSvg.appendChild(probe);
      colors[token] = getComputedStyle(probe).fill;
      probe.remove();
    }
    probeSvg.remove();
    return colors;
  }, tokenNames);
}

// The browser's zone (playwright.config.ts pins it). Node's local calendar day differs from it
// for an hour or two every night on a UTC runner, so date-keyed mocks must use this, not new Date().
const E2E_TZ = "Europe/Amsterdam";

function amsterdamToday(): string {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: E2E_TZ, year: "numeric", month: "2-digit", day: "2-digit",
  }).format(new Date());
}

// A deterministic day report for specs that only need the score pills to render. The live server's
// report has no samples just after local midnight (its fresh DB only holds what it recorded since
// boot), so a suite that crosses midnight would hide the pills and fail for no product reason.
async function mockScoresReport(page: Page) {
  await page.route("**/api/report?period=day", (route) =>
    route.fulfill({
      contentType: "application/json",
      body: JSON.stringify({
        period: "day", label: "today", partial: true,
        flows: { has_data: true, home_kwh: 5.0, solar_kwh: 6.0, self_sufficiency_pct: 90 },
        scores: [
          { key: "co2", label: "CO2", value: 80, raw: null, unit: "%", explanation: "x" },
          { key: "best_price", label: "Best price", value: 70, raw: null, unit: "%", explanation: "x" },
          { key: "self_consumption", label: "Self consumption", value: 60, raw: null, unit: "%", explanation: "x" },
        ],
      }),
    }),
  );
}

// Keep the real dry-run alert from the mock server. In live watch-only mode
// it must remain visible above the hero, even when the data is complete.
async function mockLiveWatchOnly(page: Page) {
  return mockRoute(page, "**/api/dashboard", async (route) => {
    const response = await route.fetch();
    const dashboard = await response.json();
    await route.fulfill({
      response,
      json: {
        ...dashboard,
        status: {
          ...dashboard.status, dev_mode: "live", dry_run: true,
          dry_run_cause: "settings_dry_run", live_writing: false, live_writing_state: "no",
        },
      },
    });
  });
}

async function openMore(page: Page) {
  const more = page.getByTestId("home-more");
  if ((await more.getAttribute("open")) === null) {
    await page.getByTestId("home-more-toggle").click();
  }
  await expect(page.getByTestId("home-more-body")).toBeVisible();
}

/** The season strategy lives under Home battery. */
async function openStrategy(page: Page) {
  await page.evaluate(() => { window.location.hash = "#manage/settings/strategy"; });
  await expect(page.getByTestId("strategy-card")).toBeVisible();
}

/** B-102: open a nested Manual / Car disclosure inside More. */
async function openMoreNest(page: Page, kind: "manual" | "car") {
  await openMore(page);
  const nest = page.getByTestId(`home-more-${kind}`);
  await expect(nest).toBeVisible();
  if ((await nest.getAttribute("open")) === null) {
    await page.getByTestId(`home-more-${kind}-toggle`).click();
  }
  await expect(page.getByTestId(`home-more-${kind}-body`)).toBeVisible();
}

// The detailed panels (power tiles, Sankey, charge target, controller decision, AI note, data
// status) now live in a collapsed "Advanced" section — open it before asserting on them.
async function openAdvanced(page: Page) {
  await openMore(page);
  await page.getByTestId("advanced-toggle").click();
  await expect(page.getByTestId("advanced-body")).toBeVisible();
}

const DEFAULT_PROVENANCE = {
  forecast_source: "Forecast.Solar",
  solar_confidence_pct: 80,
  planner: "rule_based",
  intelligence: {
    state: "not_active",
    last_evaluated_at: null,
    last_result: null,
    reason: "The dependable deterministic planner produced this plan.",
  },
};

// B-68: a minimal-but-complete /api/battery-plan payload, so a test can mock just the
// `confidence` or `provenance` block without hand-building the rest of the contract.
function batteryPlanReasonFixture(overrides: Record<string, unknown> = {}) {
  return {
    chosen_window: {
      start: "2026-01-15T02:00:00+00:00",
      end: "2026-01-15T04:00:00+00:00",
      intent: "grid_charge_to_target",
      label: "cheap charge window",
      eur_per_kwh_min: 0.08,
      eur_per_kwh_max: 0.12,
    },
    rejected_alternative: {
      intent: "allow_self_consumption",
      reason: "self-consumption only — rejected",
      window_start: null,
      window_end: null,
    },
    expected_benefit: { eur: 1.25, summary: "Estimated net benefit ≈ €1.25 for this plan." },
    risk: { margin_eur_per_kwh: 0.02, summary: "Risk margin €0.020/kWh." },
    safety_constraint: { code: null, message: null, action: "proceed" },
    gates: {
      validator_code: null,
      failsafe: false,
      dwell: false,
      cap_reached: false,
      unconfirmed: false,
    },
    summary: "Grid top-up is planned to reach the battery target.",
    buy_pool: null,
    ...overrides,
  };
}

function buyPoolEmptyFixture() {
  return {
    state: "empty",
    max_buy_eur_per_kwh: 0.35,
    cheapest_slot: { start: "2026-10-16T13:15:00+02:00", eur_per_kwh: 0.37 },
    shortfall_kwh: 4.2,
    next_chance: null,
    pool_size: 0,
  };
}

function batteryPlanFixture(
  confidence: { level: string; reasons: string[] },
  provenance: Record<string, unknown> = DEFAULT_PROVENANCE,
  extras: Record<string, unknown> = {},
) {
  const now = new Date();
  return {
    status: "on_track",
    summary: "Next 24h — plan is on track.",
    current_action: "self_consume",
    current_reason: "Battery is following the current plan.",
    window_start: now.toISOString(),
    window_end: new Date(now.getTime() + 24 * 3600e3).toISOString(),
    current_soc_pct: 60,
    reserve_soc_pct: 10,
    target_soc_pct: 88,
    target_deadline: null,
    planned_grid_topup_kwh: 0,
    deviation: { status: "ok", message: "On track." },
    warnings: [],
    graph: {
      forecast_soc: [],
      actual_soc: [],
      reserve_line: [],
      target_line: [],
      planned_actions: [],
      price_windows: [],
      solar: [],
    },
    confidence,
    provenance,
    reason: batteryPlanReasonFixture(),
    ...extras,
  };
}


// B-76: a minimal-but-complete /api/diagnostics payload, so a test can override just `storage`/
// `recorder` (the Model-health panel's two ops rows) without hand-building the readiness checks.
function diagnosticsFixture(overrides: Record<string, unknown> = {}) {
  return {
    overall: "ok",
    checks: [
      { key: "mode", label: "Run mode", status: "ok", detail: "mock, dry-run on" },
      { key: "history_store", label: "History store", status: "ok", detail: "reachable" },
      { key: "prices", label: "Electricity prices", status: "ok", detail: "price source configured" },
      { key: "battery", label: "Battery driver", status: "ok", detail: "probed; P1 paired" },
      { key: "data_quality", label: "Data quality", status: "ok", detail: "complete" },
      { key: "auth", label: "Write protection", status: "ok", detail: "open" },
    ],
    readiness: { control_ready: true, sensing_ready: true, summary: "Everything's on track." },
    storage: {
      backup: {
        last_backup_ts: null, last_backup_ok: null, last_backup_size: null, backups_kept: 0,
      },
    },
    recorder: {
      last_success_at: new Date().toISOString(), consecutive_failures: 0, last_error: null,
      clamped_samples: 0,
    },
    ...overrides,
  };
}

// B-76: a minimal /api/accuracy payload — pass only the `health` overrides a test cares about.
function accuracyFixture(health: Record<string, unknown> = {}) {
  return {
    solar: { bias_w: -12.0, n_slots: 300 },
    load: { mape_pct: 8.0, n_hours: 120 },
    plan_execution: { hit_rate_pct: 92.0, n_deadlines: 20 },
    health: { solar: "ok", load: "ok", plan_execution: "ok", notes: [], ...health },
  };
}

test.describe("EMS dashboard", () => {
  const planStoryFixture = () => {
    const base = Date.parse("2026-07-18T06:00:00Z");
    const slot = (
      minute: number,
      soc: number,
      action: string,
      overrides: Record<string, unknown> = {},
    ) => ({
      start: new Date(base + minute * 60_000).toISOString(),
      soc_pct: soc,
      grid_w: 100,
      solar_w: 400,
      battery_w: 0,
      load_w: 500,
      eur_per_kwh: 0.2,
      action,
      ...overrides,
    });
    return {
      window: "next",
      now: new Date(base + 60 * 60_000).toISOString(),
      current_soc_pct: 58,
      reserve_soc_pct: 10,
      target_soc_pct: 88,
      target_kwh: 9,
      target_deadline: new Date(base + 180 * 60_000).toISOString(),
      current_price_eur_per_kwh: 0.2,
      recent_hours: 3,
      recent: [
        slot(0, 52, "discharge"),
        slot(15, 51, "idle"),
        slot(45, 56, "idle"),
        slot(60, 58, "idle"),
      ],
      slots: [
        slot(60, 99, "grid_charge"),
        slot(75, 63, "solar_charge", { solar_w: 1642 }),
        slot(90, 68, "grid_charge", { eur_per_kwh: 0.35 }),
      ],
      totals: {
        import_kwh: 1,
        export_kwh: 0,
        solar_kwh: 2,
        charge_kwh: 1,
        discharge_kwh: 1,
        load_kwh: 3,
        grid_cost_eur: 0.3,
        self_sufficiency_pct: 70,
        soc_start_pct: 52,
        soc_end_pct: 68,
        soc_min_pct: 51,
        soc_max_pct: 68,
      },
      headline: "The hero owns the only headline.",
    };
  };

  async function routePlanStory(page: Page) {
    await page.route("**/api/energy-story?window=next", (route) => route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(planStoryFixture()),
    }));
  }

  async function routeDashboardStatus(page: Page) {
    await page.route("**/api/dashboard", (route) => route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        status: {
          dry_run: true,
          dev_mode: "mock",
          soc_pct: 55,
          grid_power_w: 1000,
          solar_power_w: 0,
          battery_power_w: 0,
          house_load_w: 1000,
          non_ev_load_w: 1000,
        },
        freshness: { battery: "fresh" },
        alerts: { data_quality: "complete", alerts: [] },
      }),
    }));
  }

  async function moveToViewBoxX(page: Page, x: number) {
    const plot = page.getByTestId("plan-story-plot");
    await expect(plot).toBeVisible();
    await plot.scrollIntoViewIfNeeded();
    const box = await plot.boundingBox();
    expect(box).not.toBeNull();
    // Hover via the plot locator (not page.mouse) so Playwright retries if layout
    // settles after the device-health strip / outcome tiles finish painting.
    await plot.hover({
      position: { x: (x / 1000) * box!.width, y: box!.height * 0.45 },
      force: true,
    });
  }

  test("phase 1 renders one PlanStory and removes all competing dashboard charts", async ({ page }) => {
    await routePlanStory(page);
    await page.goto("/");

    await expect(page.getByTestId("plan-story")).toBeVisible();
    await expect(page.locator('[data-testid="combined-' + 'plan-chart"]')).toHaveCount(0);
    await expect(page.getByTestId("battery-plan")).toHaveCount(0);
    await expect(page.locator('[data-testid="plan-' + 'disclosure"]')).toHaveCount(0);
    await expect(page.getByTestId("energy-story")).toHaveCount(0);
    await expect(page.locator('[data-density-kind="chart"]:visible')).toHaveCount(1);
  });

  test("PlanStory renders mixed time-based layers, references, actions, and honest prose", async ({ page }) => {
    await routePlanStory(page);
    await page.goto("/");
    const chart = page.getByTestId("plan-story");

    const recordedSoc = page.locator(".plan-story-soc-line.plan-story-soc-recorded");
    const forecastSoc = page.locator(".plan-story-soc-line.plan-story-soc-forecast");
    await expect(recordedSoc).toHaveCount(2);
    await expect(forecastSoc).toHaveCount(1);
    // The SoC polylines must never carry a paint fill. The kind classes are shared with the SoC
    // dot, which DOES need one; when that fill leaked onto the polyline it beat
    // .plan-story-soc-line's `fill: none` on source order and SVG flooded the area between the
    // curve and the chord joining its endpoints, rendering the whole plot as one solid block.
    // Geometry unit tests cannot see this — it is pure cascade — so it is asserted on computed style.
    for (const line of await page.locator(".plan-story-soc-line").all()) {
      await expect(line).toHaveCSS("fill", "none");
    }
    await expect(page.getByTestId("plan-story-now")).toContainText("nu");
    await expect(page.getByTestId("plan-story-target-label")).toHaveText("doel 88%");
    await expect(page.getByTestId("plan-story-reserve-label")).toHaveText("reserve 10%");
    await expect(page.getByTestId("plan-story-action-segment")).toHaveCount(5);
    await expect(page.getByTestId("plan-story-action-segment").first()).toHaveAttribute("aria-hidden", "true");
    await expect(page.getByTestId("plan-story-action-segment").first()).not.toHaveAttribute("aria-label");
    await expect(page.getByTestId("plan-story-legend")).toContainText("Zelfconsumptie");
    await expect(page.getByTestId("plan-story-legend")).toContainText("Inactief");
    await expect(page.getByTestId("plan-story-legend")).not.toContainText("Vasthouden");
    await expect(page.getByTestId("plan-story-legend")).toContainText("Laden van zonnepanelen");
    await expect(page.getByTestId("plan-story-legend")).toContainText("Laden van het net");
    await expect(chart).not.toContainText("The hero owns the only headline");

    const spoken = page.getByTestId("plan-story-summary");
    await expect(spoken).toContainText("Voedt de woning 08:00–08:15");
    await expect(spoken).toContainText("Staat stil 08:15–08:30");
    await expect(spoken).not.toContainText("Houdt vast");
    await expect(spoken).toContainText("Geen gemeten data 08:30–08:45");
    await expect(spoken).toContainText("Laadt van zonnepanelen 09:15–09:30");
    await expect(spoken).toContainText("Nachtdoel 88%");
  });

  test("PlanStory keeps signed price bars and solar paint in their subordinate channels", async ({
    page,
  }) => {
    const story = planStoryFixture();
    const firstStart = Date.parse(story.slots[0].start);
    story.recent = [];
    story.now = new Date(firstStart).toISOString();
    story.slots = [
      {
        ...story.slots[0],
        start: new Date(firstStart).toISOString(),
        eur_per_kwh: -0.2,
        solar_w: 800,
        action: "hold",
      },
      {
        ...story.slots[0],
        start: new Date(firstStart + 15 * 60_000).toISOString(),
        eur_per_kwh: 0.2,
        solar_w: 1642,
        action: "idle",
      },
    ];
    await page.route("**/api/energy-story?window=next", (route) => route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(story),
    }));
    await page.goto("/");

    const bars = page.getByTestId("plan-story-price");
    const zeroLine = page.locator(".plan-story-prices [data-price-zero]");
    await expect(bars).toHaveCount(2);
    await expect(zeroLine).toHaveCount(1);
    const zeroY = Number(await zeroLine.getAttribute("y1"));
    const geometry = await bars.evaluateAll((nodes) => nodes.map((node) => {
      const y = Number(node.getAttribute("y"));
      const height = Number(node.getAttribute("height"));
      return {
        y,
        height,
        bottom: y + height,
        width: Number(node.getAttribute("width")),
        negative: node.getAttribute("data-price-negative"),
      };
    }));

    expect(zeroY).toBeCloseTo(271.12);
    expect(geometry[0].negative).toBe("true");
    expect(geometry[0].y).toBeCloseTo(zeroY);
    expect(geometry[0].bottom).toBeCloseTo(304);
    expect(geometry[1].negative).toBeNull();
    expect(geometry[1].y).toBeCloseTo(238.24);
    expect(geometry[1].bottom).toBeCloseTo(zeroY);
    for (const bar of geometry) {
      expect(bar.y).toBeGreaterThanOrEqual(238.24);
      expect(bar.bottom).toBeLessThanOrEqual(304);
      expect(bar.width).toBeCloseTo(237.6);
    }

    const palette = await resolvedSvgPalette(page, [
      "--accent",
      "--amber",
      "--muted",
      "--summer",
      "--text",
      "--winter",
    ]);
    const negative = page.locator(
      '[data-testid="plan-story-price"][data-price-negative="true"]',
    );
    const positive = page.locator(
      '[data-testid="plan-story-price"]:not([data-price-negative])',
    );
    await expect(negative).toHaveCSS("fill", palette["--amber"]);
    await expect(negative).toHaveCSS("stroke", palette["--text"]);
    await expect(negative).toHaveCSS("opacity", "0.38");
    // A normal-price bar is neutral: blue is kept for cheap hours (dashboard redesign phase 3).
    await expect(positive).toHaveCSS("fill", palette["--muted"]);
    await expect(positive).toHaveCSS("opacity", "0.38");
    const negativeDash = await negative.evaluate((node) =>
      getComputedStyle(node).strokeDasharray.match(/[\d.]+/g)?.map(Number),
    );
    expect(negativeDash).toEqual([2, 2]);

    const zeroStyle = await zeroLine.evaluate((node) => {
      const style = getComputedStyle(node);
      return {
        stroke: style.stroke,
        width: Number.parseFloat(style.strokeWidth),
        dash: style.strokeDasharray.match(/[\d.]+/g)?.map(Number),
      };
    });
    expect(zeroStyle).toEqual({
      stroke: palette["--muted"],
      width: 1,
      dash: [3, 3],
    });

    const solar = page.locator(".plan-story-solar polygon");
    await expect(solar).toHaveCSS("fill", palette["--summer"]);
    await expect(solar).toHaveCSS("stroke", palette["--summer"]);
    await expect(solar).toHaveCSS("stroke-width", "2px");
    await expect(solar).toHaveCSS("opacity", "0.22");
    // Dagbaan: the target is a quiet solid rule; teal belongs to the battery line alone.
    await expect(page.locator(".plan-story-target")).toHaveCSS("stroke", palette["--muted"]);
    await expect(page.locator(".plan-story-target")).toHaveCSS("opacity", "1");
    await expect(page.locator(".plan-story-now line")).toHaveCSS("stroke", palette["--text"]);
    await expect(page.locator(".plan-story-now line")).toHaveCSS("opacity", "0.55");
  });

  test("Dagbaan ribbon: one solid colour per action, legend swatches match", async ({
    page,
  }) => {
    const story = planStoryFixture();
    const actions = ["hold", "solar_charge", "grid_charge", "discharge", "self_consume", "idle"];
    const firstStart = Date.parse(story.slots[0].start);
    story.recent = [];
    story.now = new Date(firstStart).toISOString();
    story.slots = actions.map((action, index) => ({
      ...story.slots[0],
      start: new Date(firstStart + index * 15 * 60_000).toISOString(),
      action,
    }));
    await page.route("**/api/energy-story?window=next", (route) => route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(story),
    }));
    await page.goto("/");

    const segments = page.getByTestId("plan-story-action-segment");
    await expect(segments).toHaveCount(6);
    const cues = await segments.evaluateAll((nodes) => nodes.map((node) => ({
      action: node.getAttribute("data-action"),
      tagName: node.tagName,
      fill: getComputedStyle(node).fill,
      height: Number(node.getAttribute("height")),
      ariaHidden: node.getAttribute("aria-hidden"),
      ariaLabel: node.getAttribute("aria-label"),
      stroke: getComputedStyle(node).stroke,
    })));
    const palette = await resolvedSvgPalette(
      page,
      ["--panel", "--accent", "--grid-charge", "--amber", "--house", "--muted"],
    );
    // Dagbaan (2026-12-14): one solid colour per action, no hatch patterns.
    const expectedColorToken: Record<string, string> = {
      hold: "--muted",
      solar_charge: "--accent",
      grid_charge: "--grid-charge", // magenta: blue means cheap (dashboard redesign phase 3)
      discharge: "--amber",
      self_consume: "--house",
      idle: "--muted",
    };
    for (const cue of cues) {
      expect(cue.tagName).toBe("rect");
      expect(cue.height).toBe(12);
      expect(cue.ariaHidden).toBe("true");
      expect(cue.ariaLabel).toBeNull();
      if (cue.action === "idle") {
        // Idle = nothing planned: an empty outline, so it differs from hold in shape too.
        expect(cue.fill).toBe("none");
        expect(cue.stroke).toBe(palette["--muted"]);
      } else {
        expect(cue.fill).toBe(palette[expectedColorToken[cue.action!]]);
        expect(cue.stroke).toBe(palette["--panel"]);
      }
    }
    await expect(page.locator('pattern[id^="plan-story-ribbon-"]')).toHaveCount(0);

    const legendCues = page.locator("[data-action-cue]");
    await expect(legendCues).toHaveCount(6);
    for (const cue of await legendCues.all()) {
      const action = await cue.getAttribute("data-action-cue");
      const swatch = cue.locator(".plan-story-legend-action");
      if (action === "idle") {
        await expect(swatch).toHaveCSS("border-top-style", "dashed");
      } else {
        await expect(swatch).toHaveCSS("background-color", palette[expectedColorToken[action!]]);
      }
    }
  });

  test("PlanStory annotations remain legible at phone width", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await routePlanStory(page);
    await page.goto("/");

    const target = page.getByTestId("plan-story-target-label");
    await expect(target).toBeVisible();
    const fontSize = await target.evaluate((node) =>
      Number.parseFloat(getComputedStyle(node).fontSize),
    );
    expect(fontSize).toBeGreaterThanOrEqual(26);
  });

  test("mouse hover uses time inversion and clears over a hole or on leave", async ({ page }) => {
    await routePlanStory(page);
    await page.goto("/");
    await expect(page.getByTestId("plan-story-plot")).toBeVisible();

    await moveToViewBoxX(page, 122);
    await expect(page.getByTestId("plan-story-tip")).toContainText("08:00 · gemeten");
    await expect(page.getByTestId("plan-story-tip")).toContainText("52%");
    await expect(page.getByTestId("plan-story-crosshair")).toHaveAttribute("stroke-dasharray", "2 3");

    await moveToViewBoxX(page, 327);
    await expect(page.getByTestId("plan-story-tip")).toHaveCount(0);

    await moveToViewBoxX(page, 738);
    await expect(page.getByTestId("plan-story-tip")).toContainText("09:15 · voorspelling");
    await page.mouse.move(0, 0);
    await expect(page.getByTestId("plan-story-tip")).toHaveCount(0);
  });

  // B-97: SoC / Saved already live in OutcomeTiles — PlanStory must not repeat them.
  test("PlanStory has no footer KPI strip duplicating OutcomeTiles SoC and Saved", async ({ page }) => {
    await routePlanStory(page);
    await routeDashboardStatus(page);
    await page.route("**/api/battery", (route) => route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        current_mode: null,
        capabilities: null,
        aggregate: {
          soc_pct: 49.5,
          power_w: -490,
          capacity_kwh: 10.98,
          online_towers: 2,
          total_towers: 2,
        },
        towers: [
          {
            ip: "192.0.2.53",
            role: "master",
            soc_pct: 50,
            power_w: -250,
            capacity_kwh: 5.38,
            online: true,
          },
          {
            ip: "192.0.2.22",
            role: "slave",
            soc_pct: 49,
            power_w: -240,
            capacity_kwh: 5.6,
            online: true,
          },
        ],
      }),
    }));
    await page.route("**/api/finance**", (route) => route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ totals: { saved_eur: 2.84 } }),
    }));
    await page.goto("/");

    await expect(page.getByTestId("plan-story-plot")).toBeVisible();
    await expect(page.getByTestId("plan-story-legend")).toBeVisible();
    await expect(page.getByTestId("story-footer")).toHaveCount(0);
    await expect(page.getByTestId("plan-story")).not.toContainText("Saved today");
    await expect(page.getByTestId("plan-story")).not.toContainText("Bespaard vandaag");
    await expect(page.getByTestId("plan-story")).not.toContainText("bekijk elke batterij");
    await expect(page.getByTestId("outcome-soc")).toContainText("55%");
    await expect(page.getByTestId("outcome-savings")).toContainText("€\u00a02,84");
  });

  test("cached outcome values become stale after a failed refresh", async ({ page }) => {
    let dashboardCalls = 0;
    let financeCalls = 0;
    const dashboardMock = await mockRoute(page, "**/api/dashboard", async (route) => {
      dashboardCalls += 1;
      if (dashboardCalls === 1) await route.continue();
      else await route.fulfill({ status: 503, body: "offline" });
    });
    const fallbackStatusMock = await mockRoute(page, "**/api/status", (route) =>
      route.fulfill({ status: 503, body: "offline" }),
    );
    // The browser is pinned to Europe/Amsterdam; CI's Node runs in UTC. Key "today" in the
    // browser's zone, or the mock misses the tile's call between 22:00/23:00 UTC and midnight.
    const todayYmd = amsterdamToday();
    const financeMock = await mockRoute(page, "**/api/finance?**", async (route) => {
      // Only the Home tile's own "today" call drives this scenario; the money card's
      // month / yesterday calls are answered but not counted.
      const url = route.request().url();
      if (!url.includes("period=day") || !url.includes(`date=${todayYmd}`)) {
        await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ totals: {} }) });
        return;
      }
      financeCalls += 1;
      if (financeCalls === 1) await route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({ totals: { saved_eur: 2.84 } }),
      });
      else await route.fulfill({ status: 503, body: "offline" });
    });
    await page.goto("/");
    await expect(page.getByTestId("outcome-soc")).toContainText("55%");
    await expect(page.getByTestId("outcome-savings")).toContainText("€\u00a02,84");
    await page.waitForTimeout(10_500);
    await expect(page.getByTestId("outcome-soc")).toContainText("Verouderd");
    await expect(page.getByTestId("outcome-savings")).toContainText("Verouderd");
    await expect(page.getByTestId("outcome-soc")).toContainText("Bijgewerkt");
    dashboardMock.assertRequested();
    fallbackStatusMock.assertRequested();
    financeMock.assertRequested();
  });

  test("battery freshness marks an HTTP-200 state-of-charge value stale", async ({ page }) => {
    const dashboardMock = await mockRoute(page, "**/api/dashboard", async (route) => {
      const response = await route.fetch();
      const dashboard = await response.json();
      await route.fulfill({
        response,
        json: { ...dashboard, freshness: { ...dashboard.freshness, battery: "stale" } },
      });
    });
    await page.goto("/");
    await expect(page.getByTestId("outcome-soc")).toContainText("55%");
    await expect(page.getByTestId("outcome-soc")).toContainText("Verouderd");
    dashboardMock.assertRequested();
  });

  test("state-of-charge outcome renders a whole percentage", async ({ page }) => {
    const dashboardMock = await mockRoute(page, "**/api/dashboard", async (route) => {
      const response = await route.fetch();
      const dashboard = await response.json();
      await route.fulfill({
        response,
        json: {
          ...dashboard,
          status: { ...dashboard.status, soc_pct: 27.489981785063 },
        },
      });
    });
    await page.goto("/");
    const tile = page.getByTestId("outcome-soc");
    await expect(tile).toContainText("27%");
    await expect(tile).not.toContainText("27.489");
    dashboardMock.assertRequested();
  });

  for (const viewport of [
    { name: "desktop", width: 1280, height: 900 },
    { name: "phone", width: 390, height: 844 },
  ]) {
    test(`${viewport.name} density budget stays calm`, async ({ page }) => {
      await page.setViewportSize(viewport);
      await page.route("**/api/battery-plan", (route) => route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify(batteryPlanFixture({ level: "high", reasons: ["Fresh data."] })),
      }));
      await page.goto("/");
      await expect(page.getByTestId("home-state")).toBeVisible();
      await assertDensityBudget(page, DASHBOARD_BUDGET);
      if (viewport.name === "phone") {
        const columns = await page.getByTestId("outcome-tiles").evaluate((node) =>
          getComputedStyle(node).gridTemplateColumns.split(/\s+/).filter(Boolean).length,
        );
        expect(columns, "phone outcome grid should have exactly two columns").toBe(2);
      }
    });
  }

  for (const viewport of [
    { name: "desktop", width: 1280, height: 900 },
    { name: "phone", width: 390, height: 844 },
  ]) {
    test(`${viewport.name} remaining-surface density inventory is repeatable`, async ({ page }) => {
      await page.setViewportSize(viewport);
      const baselines = {
        // 19 → 17: the What-if counterfactual and appliances card moved to Kansen (UX review PR 5).
        // 17 → 10: Insights redesign (2026-12-13) — the bill leads; finance breakdown, charts and
        // flows sit collapsed in "Energie in detail".
        insights: { cards: 3, charts: 0, badges: 0, numbers: 10 },
        manage: { cards: 1, charts: 0, badges: 0, numbers: 0 },
        // 4 → 2: battery mode and schedule sit in the collapsed "Laadinstellingen" (v0.39.0).
        car: { cards: 2, charts: 0, badges: 0, numbers: 0 },
        chat: { cards: 1, charts: 0, badges: 1, numbers: 0 },
      } as const;
      const targets = {
        insights: "≤3 score cards or 1 detailed visualization",
        manage: "1 selected settings section",
        car: "1 plan verdict + ≤3 facts + 1 schedule visualization; details subordinate",
        chat: "1 conversation surface; prompts and diagnostics subordinate",
      } as const;
      const inventory = async (surface: string, expected: Record<string, number>) => {
        const root = page.locator(`[data-density-surface="${surface}"]`);
        await expect(root, `${surface} density root`).toBeVisible();
        for (const [kind, budget] of Object.entries(expected)) {
          const nested = await root.locator(`[data-density-kind="${kind}"]:visible`).count();
          const actual = nested + ((await root.getAttribute("data-density-kind")) === kind ? 1 : 0);
          expect(actual, `${surface} ${kind}: actual ${actual}, inventory budget ${budget}`).toBe(budget);
        }
        const measured = await root.evaluate((node) => {
          const visible = (element: Element) => {
            const box = element.getBoundingClientRect();
            return element.checkVisibility({ visibilityProperty: true }) && box.width > 0 && box.height > 0;
          };
          const all = Array.from(node.querySelectorAll("*"));
          return {
            cards: all.filter((element) => visible(element)
              && ["card", "selected-section"].includes(element.getAttribute("data-density-kind") ?? "")).length
              + (node.getAttribute("data-density-kind") === "card" ? 1 : 0),
            charts: all.filter((element) => visible(element) && element.tagName === "SVG"
              && !element.classList.contains("icon") && !element.closest("button")).length,
            badges: all.filter((element) => visible(element) && element.classList.contains("badge")).length,
            numbers: all.filter((element) => visible(element) && element.children.length === 0
              && /(?:\d[\d.,]*\s*(?:%|kWh|kW|W|€|m³|kg|h|min)|€\s*\d)/.test(element.textContent ?? "")).length,
          };
        });
        const baseline = baselines[surface as keyof typeof baselines];
        expect(measured, `${surface} ${viewport.name}: actual ${JSON.stringify(measured)}; `
          + `non-regression baseline ${JSON.stringify(baseline)}; target ${targets[surface as keyof typeof targets]}`)
          .toEqual(baseline);
      };

      await mockInsightsDensity(page);
      await page.goto("/#insights");
      await waitForInsightsDensity(page);
      await inventory("insights", { card: 3 });

      await page.goto("/#manage");
      await page.getByTestId("topic-personal").click();
      await page.getByTestId("group-ui").click();
      await inventory("manage", { "selected-section": 1 });

      await page.goto("/#car");
      await expect(page.locator('[data-testid="car-card"], [data-testid="car-card-disabled"]')).toBeVisible();
      await inventory("car", { card: 2 });

      await page.goto("/#chat");
      await inventory("chat", { card: 1, subordinate: 0 });
    });
  }

  test("an unavailable story keeps the card honest and draws no invented marks", async ({ page }) => {
    const story = planStoryFixture();
    story.recent = [];
    story.slots = [];
    await page.route("**/api/energy-story?window=next", (route) => route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(story),
    }));
    await page.goto("/");
    await expect(page.getByTestId("plan-story")).toContainText("Batterijplan niet beschikbaar.");
    await expect(page.getByTestId("plan-story-price")).toHaveCount(0);
    await expect(page.getByTestId("plan-story-action-segment")).toHaveCount(0);
  });

  test("approved dashboard hierarchy keeps four primary surfaces above one disclosure", async ({ page }) => {
    await mockScoresReport(page);
    const watchOnly = await mockLiveWatchOnly(page);
    await page.goto("/");
    // B-99: data-quality is attention-only (hidden when complete); run-mode stays.
    for (const id of ["run-mode-badge", "home-state", "outcome-tiles", "energy-destinations",
      "plan-story", "home-more", "alerts"]) {
      await expect(page.getByTestId(id), `panel ${id} should render`).toBeVisible();
    }
    await expect(page.getByTestId("data-quality")).toHaveCount(0);
    watchOnly.assertRequested();
    // Owner, 2027-01-01: home with the battery's plan, then prices and the day, then where the
    // energy goes. Everything else follows. Waarom / evening-peak stay after the chart (B-101).
    const ordered = await Promise.all(["home-state", "plan-story", "energy-destinations", "outcome-tiles", "home-more"]
      .map((id) => page.getByTestId(id).boundingBox()));
    expect(ordered.every(Boolean)).toBe(true);
    for (let i = 1; i < ordered.length; i++) expect(ordered[i - 1]!.y).toBeLessThan(ordered[i]!.y);
    const heroBox = ordered[0]!;
    for (const id of ["run-mode-badge", "alerts"]) {
      const safetyBox = await page.getByTestId(id).boundingBox();
      expect(safetyBox, `${id} should have layout geometry`).not.toBeNull();
      expect(safetyBox!.y, `${id} should remain above the hero`).toBeLessThan(heroBox.y);
    }
    for (const id of ["home-scores", "strategy-card", "car-card", "advanced-body"]) {
      await expect(page.getByTestId(id), `panel ${id} should be hidden`).not.toBeVisible();
    }
    await expect(page.getByTestId("battery-plan")).toHaveCount(0);
    await expect(page.locator('[data-testid="plan-' + 'disclosure"]')).toHaveCount(0);
    await expect(page.getByTestId("home-more")).not.toHaveAttribute("open", "");
    await expect(page.getByTestId("home-more-toggle")).toHaveAttribute("aria-expanded", "false");
    await page.getByTestId("home-more-toggle").click();
    await expect(page.getByTestId("home-more-body")).toBeVisible();
    // Dashboard redesign 2026-12-13: scores live on Inzichten and the season strategy in Beheer.
    await expect(page.getByTestId("home-scores")).toHaveCount(0);
    await expect(page.getByTestId("strategy-card")).toHaveCount(0);
    await expect(page.getByTestId("error")).toHaveCount(0);
  });

  // B-101: Nu/Waarom + evening-peak sit below the chart, never above it.
  for (const viewport of [
    { name: "desktop", width: 1280, height: 900 },
    { name: "phone", width: 390, height: 844 },
  ]) {
    test(`B-101: ${viewport.name} PlanStory sits before Waarom and evening-peak`, async ({ page }) => {
      await page.setViewportSize(viewport);
      await page.route("**/api/battery-plan", (route) => route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(batteryPlanFixture(
          { level: "high", reasons: ["Fresh data."] },
          DEFAULT_PROVENANCE,
          {
            current_action: "grid_charge",
            evening_peak_coverage: {
              probability: 0.667,
              available: true,
              label: "Evening peak may be covered (~67%)",
              reason: "2 of 3 scenarios cover the evening peak.",
              calibrated: true,
              scenarios_covering: 2,
              scenarios_total: 3,
              peak_kwh_expected: 3.2,
              available_kwh: 4.1,
            },
          },
        )),
      }));
      await page.goto("/");
      for (const id of [
        "home-state",
        "plan-story",
        "battery-action-why",
        "evening-peak-coverage",
        "outcome-tiles",
        "home-more",
      ]) {
        await expect(page.getByTestId(id), `${viewport.name} ${id}`).toBeVisible();
      }
      // DOM document order (not just Y) — Nu/Waarom must not park above the chart.
      const domOrder = await page.evaluate((ids) => {
        const nodes = ids.map((id) => document.querySelector(`[data-testid="${id}"]`));
        if (nodes.some((node) => !node)) return null;
        return ids.map((_id, index) => {
          const node = nodes[index]!;
          const earlier = nodes.slice(0, index);
          return earlier.every(
            (prev) => !!(prev!.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_FOLLOWING),
          );
        });
      }, [
        "plan-story",
        "battery-action-why",
        "evening-peak-coverage",
        "outcome-tiles",
        "home-more",
      ]);
      expect(domOrder, `${viewport.name} DOM order`).toEqual([true, true, true, true, true]);
      const boxes = await Promise.all([
        "plan-story",
        "battery-action-why",
        "evening-peak-coverage",
        "outcome-tiles",
        "home-more",
      ].map((id) => page.getByTestId(id).boundingBox()));
      expect(boxes.every(Boolean), `${viewport.name} geometry`).toBe(true);
      for (let i = 0; i < boxes.length - 1; i++) {
        expect(
          boxes[i]!.y,
          `${viewport.name}: surface ${i} above ${i + 1}`,
        ).toBeLessThan(boxes[i + 1]!.y);
      }
      // Waarom? stays one disclosure deeper — closed by default.
      await expect(page.getByTestId("battery-action-why-details")).not.toHaveAttribute("open", "");
      await expect(page.getByTestId("battery-action-why-toggle")).toBeVisible();
    });
  }

  // Polish R4: one smoke group — fold order + ≤2 topbar chips + no PlanStory footer KPI.
  test.describe("polish smoke: fold order / chips / no footer KPI", () => {
    test("PlanStory → Waarom → energy → tiles → More; ≤2 chips; no story-footer", async ({ page }) => {
      await page.setViewportSize({ width: 1280, height: 900 });
      const healthyLive = await mockRoute(page, "**/api/dashboard", async (route) => {
        const response = await route.fetch();
        const dashboard = await response.json();
        const sources = ["battery", "grid", "prices", "forecast"].map((key) => ({
          key,
          label: key,
          state: "fresh",
          updated_hhmm: "12:00",
        }));
        await route.fulfill({
          response,
          json: {
            ...dashboard,
            status: {
              ...dashboard.status,
              dry_run: false,
              dry_run_reason: null,
              dry_run_cause: null,
              live_writing: true,
              live_writing_state: "yes",
              dev_mode: "live",
              soc_pct: 55,
            },
            freshness: {
              battery: "fresh",
              grid: "fresh",
              prices: "fresh",
              forecast: "fresh",
            },
            alerts: { data_quality: "complete", alerts: [] },
            device_health: {
              sources,
              battery_reachable: true,
              forecast_age_seconds: 120,
              summary: {
                badge: "current",
                label: "Alles actueel",
                detail: "Batterij, P1-meter, prijzen en zonvoorspelling zijn bijgewerkt.",
                severity: "ok",
              },
            },
          },
        });
      });
      await page.route("**/api/battery-plan", (route) =>
        route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify(
            batteryPlanFixture(
              { level: "high", reasons: ["Fresh data."] },
              DEFAULT_PROVENANCE,
              { current_action: "grid_charge" },
            ),
          ),
        }),
      );
      await page.route("**/api/finance**", (route) =>
        route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({ totals: { saved_eur: 2.84 } }),
        }),
      );
      await routePlanStory(page);
      await page.goto("/");

      // Fold order (DOM + geometry): chart → Waarom → energy → tiles → More.
      const foldIds = ["plan-story", "battery-action-why", "energy-destinations", "outcome-tiles", "home-more"] as const;
      for (const id of foldIds) {
        await expect(page.getByTestId(id), id).toBeVisible();
      }
      const domOrder = await page.evaluate((ids) => {
        const nodes = ids.map((id) => document.querySelector(`[data-testid="${id}"]`));
        if (nodes.some((node) => !node)) return null;
        return ids.every((_id, index) => {
          if (index === 0) return true;
          const prev = nodes[index - 1]!;
          const node = nodes[index]!;
          return !!(prev.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_FOLLOWING);
        });
      }, [...foldIds]);
      expect(domOrder).toBe(true);
      const boxes = await Promise.all(foldIds.map((id) => page.getByTestId(id).boundingBox()));
      expect(boxes.every(Boolean)).toBe(true);
      for (let i = 0; i < boxes.length - 1; i++) {
        expect(boxes[i]!.y).toBeLessThan(boxes[i + 1]!.y);
      }

      // ≤2 healthy topbar status chips (B-99).
      const statusChipIds = ["run-mode-badge", "run-mode-reason", "data-source", "data-quality"];
      let visibleChips = 0;
      for (const id of statusChipIds) {
        visibleChips += await page.getByTestId(id).count();
      }
      expect(visibleChips).toBeLessThanOrEqual(2);
      await expect(page.getByTestId("run-mode-badge")).toBeVisible();
      await expect(page.getByTestId("data-quality")).toHaveCount(0);

      // No PlanStory footer KPI strip (B-97) — SoC / Saved live on tiles only.
      await expect(page.getByTestId("story-footer")).toHaveCount(0);
      await expect(page.getByTestId("plan-story")).not.toContainText("Saved today");
      await expect(page.getByTestId("plan-story")).not.toContainText("Bespaard vandaag");
      await expect(page.getByTestId("outcome-soc")).toBeVisible();
      await expect(page.getByTestId("outcome-savings")).toContainText("€\u00a02,84");

      healthyLive.assertRequested();
    });
  });

  // B-102: More nest + tile icons + PlanStory SoC scale hint (no second chart).
  test("B-102: More nests Manual / Car; tiles have icons; PlanStory SoC scale", async ({
    page,
  }) => {
    const floor15 = (ms: number) => Math.floor(ms / (15 * 60000)) * (15 * 60000);
    const now = Date.now();
    const deadlineIso = new Date(floor15(now + 20 * 3600000)).toISOString();
    await page.route("**/api/car/plan", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          enabled: true,
          car_meter_configured: true,
          plan: {
            soc: 40,
            slots: [],
            windows: [],
            deadlines: [
              {
                ready_by: deadlineIso,
                min_pct: 80,
                required_kwh: 0,
                planned_kwh: 0,
                pending_kwh: 0,
                shortfall_kwh: 0,
                already_met: true,
                feasible: true,
              },
            ],
            advice: "Quiet day for the car.",
            negative_price_hint: null,
            total_est_cost_eur: 0,
            total_planned_kwh: 0,
          },
          soc: {
            soc_pct: 40,
            anchor_pct: 40,
            anchor_ts: new Date().toISOString(),
            added_kwh: 0,
            sessions_since_anchor: 0,
            age_hours: 1,
            stale: false,
          },
        }),
      }),
    );
    await page.goto("/");
    // Tile icons: solar / battery / grid always; savings when framed.
    await expect(page.getByTestId("outcome-solar-score-icon")).toBeVisible();
    await expect(page.getByTestId("outcome-soc-icon")).toBeVisible();
    await expect(page.getByTestId("outcome-grid-import-icon")).toBeVisible();
    // Single PlanStory chart + subtle SoC scale — no second chart.
    await expect(page.locator('[data-density-kind="chart"]:visible')).toHaveCount(1);
    await expect(page.getByTestId("plan-story-soc-scale")).toBeVisible();
    await expect(page.getByTestId("plan-story-soc-scale-100")).toBeVisible();
    await expect(page.getByTestId("plan-story-soc-scale-50")).toBeVisible();
    await expect(page.getByTestId("plan-story-soc-scale-0")).toBeVisible();

    await openMore(page);
    // Nest summaries are scannable; bodies stay closed until opened.
    for (const kind of ["manual", "car"] as const) {
      await expect(page.getByTestId(`home-more-${kind}`)).toBeVisible();
      await expect(page.getByTestId(`home-more-${kind}`)).not.toHaveAttribute("open", "");
    }
    // The season strategy moved to Beheer (dashboard redesign 2026-12-13).
    await expect(page.getByTestId("home-more-strategy")).toHaveCount(0);
    await expect(page.getByTestId("override")).not.toBeVisible();
    await expect(page.getByTestId("car-card")).not.toBeVisible();

    await openMoreNest(page, "manual");
    await expect(page.getByTestId("override")).toBeVisible();
    await openMoreNest(page, "car");
    await expect(page.getByTestId("car-card")).toBeVisible();
  });

  test("unavailable outcomes remain em dashes and only available drill-downs are actionable", async ({ page }) => {
    const reportMock = await mockRoute(page, "**/api/report**", (route) =>
      route.fulfill({ status: 503, body: "unavailable" }),
    );
    const dashboardMock = await mockRoute(page, "**/api/dashboard", (route) =>
      route.fulfill({ status: 503, body: "unavailable" }),
    );
    const fallbackStatusMock = await mockRoute(page, "**/api/status", (route) =>
      route.fulfill({ status: 503, body: "unavailable" }),
    );
    const batteryMock = await mockRoute(page, "**/api/battery", (route) => route.fulfill({
      status: 200, contentType: "application/json", body: JSON.stringify({
        current_mode: null, capabilities: null,
        aggregate: { soc_pct: 49.5, power_w: 0, capacity_kwh: 10.98, online_towers: 2, total_towers: 2 },
        towers: [],
      }),
    }));
    const financeMock = await mockRoute(page, "**/api/finance**", (route) => route.fulfill({
      status: 200, contentType: "application/json",
      body: JSON.stringify({ period: "day", label: "today", partial: true, days: [], totals: {
        grid_cost_eur: null, battery_cost_eur: null, saved_eur: null,
        days_with_prices: 0, days_with_data: 0,
      } }),
    }));
    const batteryResponse = page.waitForResponse((response) => response.url().endsWith("/api/battery"));
    await page.goto("/");
    await batteryResponse;
    for (const id of ["outcome-solar-score", "outcome-soc", "outcome-grid-import"]) {
      await expect(page.getByTestId(id)).toContainText("—");
      await expect(page.getByTestId(id)).toHaveJSProperty("tagName", "DIV");
      await expect(page.getByTestId(id)).not.toContainText("Bijgewerkt");
      await expect(page.getByTestId(id)).not.toContainText("Updated");
    }
    // B-100: measuring savings use calm "Nog meten", not a bare dash / €0.00.
    await expect(page.getByTestId("outcome-savings")).toContainText("Nog meten");
    await expect(page.getByTestId("outcome-savings")).toHaveJSProperty("tagName", "DIV");
    await expect(page.getByTestId("outcome-savings")).toHaveAttribute("title", /nog meten/);
    await expect(page.getByTestId("outcome-savings")).toHaveAttribute("data-tone", "calm");
    await expect(page.getByTestId("outcome-savings")).not.toContainText("Bijgewerkt");
    await expect(page.getByTestId("outcome-savings")).not.toContainText("Updated");
    await expect(page.getByTestId("outcome-savings")).not.toContainText("€\u00a00,00");
    reportMock.assertRequested();
    dashboardMock.assertRequested();
    fallbackStatusMock.assertRequested();
    batteryMock.assertRequested();
    financeMock.assertRequested();
  });

  for (const theme of ["light", "dark"] as const) {
    test(`${theme} theme preserves the primary hierarchy`, async ({ page }) => {
      await page.route("**/api/settings", (route) => route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({ values: { "ui.theme": theme } }),
      }));
      await page.goto("/");
      await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
      await expect(page.getByTestId("home-state")).toBeVisible();
      await expect(page.getByTestId("plan-story")).toBeVisible();
      const boxes = await Promise.all(["home-state", "plan-story", "energy-destinations", "outcome-tiles", "home-more"]
        .map((id) => page.getByTestId(id).boundingBox()));
      expect(boxes.every(Boolean)).toBe(true);
      for (let i = 1; i < boxes.length; i++) expect(boxes[i - 1]!.y).toBeLessThan(boxes[i]!.y);
    });
  }

  test("interactive tiles and disclosure stay keyboard reachable in reading order", async ({ page }) => {
    await page.goto("/");
    await expect(page.locator('[data-density-kind="tile"]:is(button)').first()).toBeVisible();
    // Mouse-only chart parity: keyboard order contains tiles and disclosure, not SVG slots.
    const controls = page.locator([
      '[data-density-kind="tile"]:is(button)',
      '[data-testid="home-more-toggle"]',
    ].join(", "));
    expect(await controls.count()).toBeGreaterThan(1);
  });

  test("a time-of-day sky backdrop renders behind the app", async ({ page }) => {
    await page.goto("/");
    const sky = page.getByTestId("sky");
    await expect(sky).toBeAttached();
    await expect(sky).toHaveAttribute("data-phase", /night|dawn|day|dusk/);
  });

  test("the sky shows the daytime landscape scene during the day", async ({ page }) => {
    // Mock a daytime window (sunrise 4h ago, sunset in 4h) → the day phase + its illustrated scene.
    await page.route("**/api/sky", (route) => {
      const now = Date.now();
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({
          now: new Date(now).toISOString(),
          sunrise: new Date(now - 4 * 3600e3).toISOString(),
          sunset: new Date(now + 4 * 3600e3).toISOString(),
        }),
      });
    });
    await page.goto("/");
    const sky = page.getByTestId("sky");
    await expect(sky).toHaveAttribute("data-phase", "day");
    // The landscape is an illustrated image (a background-image), not a flat gradient.
    await expect(sky).toHaveCSS("background-image", /url\(.*day.*\.webp.*\)/);
  });

  test("merged hero includes truthful current state without a separate Right now card", async ({ page }) => {
    const dashboardMock = await mockRoute(page, "**/api/dashboard", async (route) => {
      const response = await route.fetch();
      const dashboard = await response.json();
      await route.fulfill({
        response,
        json: { ...dashboard, alerts: { data_quality: "good", alerts: [] } },
      });
    });
    const batteryPlanMock = await mockRoute(page, "**/api/battery-plan", (route) => route.fulfill({
      status: 200, contentType: "application/json",
      body: JSON.stringify(batteryPlanFixture({ level: "high", reasons: ["Fresh data."] })),
    }));
    // B-96: hermetic on-track message so hero synthesis is one plain sentence (not score middots).
    const story = planStoryFixture();
    Object.assign(story, {
      on_track: {
        status: "on_track",
        actual_soc_pct: 58,
        target_soc_pct: 88,
        deficit_kwh: 0,
        message: "On track for tonight's target.",
      },
    });
    await page.route("**/api/energy-story?window=next", (route) => route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(story),
    }));
    await page.goto("/");
    const hero = page.getByTestId("home-state");
    await expect(hero).toBeVisible();
    await expect(hero).toHaveAttribute("data-tone", /good|watching|controlling|attention/);
    // The verdict headline (the old status headline, absorbed into the hero) — Dutch-first (B-98).
    await expect(page.getByTestId("hero-verdict")).toContainText("EMS kijkt mee");
    // One plain-language synthesis sentence (B-96) — Dutch on-track, not English API copy.
    const synth = page.getByTestId("hero-synthesis");
    await expect(synth).toHaveText("Op schema voor het nachtdoel vanavond");
    await expect(synth).not.toContainText("·");
    await expect(synth).not.toContainText("break-even");
    await expect(page.getByTestId("battery-plan")).not.toBeVisible();
    // The explicit answer to "do I need to act?" — calm, because nothing needs attention.
    await expect(page.getByTestId("hero-act")).toHaveText("Je hoeft niets te doen.");
    dashboardMock.assertRequested();
    batteryPlanMock.assertRequested();
  });

  test("B-96: hero keeps jargon out while Waarom? still shows the planner summary", async ({ page }) => {
    const jargon =
      "self-consumption: €0.45/kWh > break-even €0.32 — EV load expected ~8 kWh";
    await page.route("**/api/battery-plan", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(
          batteryPlanFixture(
            { level: "high", reasons: ["Fresh data."] },
            undefined,
            {
              current_reason: jargon,
              reason: batteryPlanReasonFixture({ summary: jargon }),
              current_action: "discharge",
            },
          ),
        ),
      }),
    );
    const story = planStoryFixture();
    Object.assign(story, {
      on_track: {
        status: "on_track",
        actual_soc_pct: 58,
        target_soc_pct: 88,
        deficit_kwh: 0,
        message: "Running the house on your battery tonight.",
      },
    });
    await page.route("**/api/energy-story?window=next", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(story),
      }),
    );
    await page.route("**/api/decision", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          intent: null,
          desired_mode: null,
          applied: false,
          outcome: "dry_run",
          reason: jargon,
          home_state: {
            headline: "Running the house on your battery",
            tone: "controlling",
            simulated: true,
          },
        }),
      }),
    );
    await page.goto("/");
    const synth = page.getByTestId("hero-synthesis");
    await expect(synth).toHaveText("De batterij voedt vanavond de woning");
    await expect(synth).not.toContainText("break-even");
    await expect(synth).not.toContainText("self-consumption:");
    await expect(synth).not.toContainText("EV load expected");
    await expect(page.getByTestId("hero-act")).toHaveText("Je hoeft niets te doen.");
    await expect(page.getByTestId("hero-verdict")).toHaveText("De batterij voedt de woning");
    // Waarom? still carries full explainability (DecisionReasonDetails summary).
    await page.getByTestId("battery-action-why-toggle").click();
    await expect(page.getByTestId("decision-reason-summary")).toContainText("break-even");
    await expect(page.getByTestId("decision-reason-summary")).toContainText("self-consumption");
  });

  test("B-68: high confidence is available under Why without a redundant reason", async ({ page }) => {
    await page.route("**/api/battery-plan", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify(batteryPlanFixture({
          level: "high",
          reasons: ["Fresh data, calibrated forecast, battery responding — nothing is holding this plan back."],
        })),
      }),
    );
    await page.goto("/");
    const chip = page.getByTestId("confidence-chip");
    await expect(chip).toHaveAttribute("data-level", "high");
    await expect(chip).toBeHidden();
    await page.locator(".hero-why summary").click();
    await expect(chip).toBeVisible();
    await expect(chip).toHaveText("Hoog vertrouwen");
    // Calm stays calm: high confidence needs no explanation beyond the chip.
    await expect(page.getByTestId("hero-confidence-reason")).toHaveCount(0);
  });

  test("B-68: a medium-confidence plan shows an amber chip + the leading reason", async ({ page }) => {
    await page.route("**/api/battery-plan", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify(batteryPlanFixture({
          level: "medium",
          reasons: ["Still learning your roof — under 2.0 days of forecast evidence so far."],
        })),
      }),
    );
    await page.goto("/");
    const chip = page.getByTestId("confidence-chip");
    await expect(chip).toHaveAttribute("data-level", "medium");
    await expect(chip).toHaveText("Gemiddeld vertrouwen");
    const reason = page.getByTestId("hero-confidence-reason");
    await expect(reason).toBeVisible();
    await expect(reason).toContainText("nog weinig metingen");
  });

  test("#313 F-13: price_fallback Home shows amber fail-safe copy", async ({ page }) => {
    const pfMsg = "Geen live Tibber — inkopen uit (fail-safe)";
    await mockRoute(page, "**/api/dashboard", async (route) => {
      const response = await route.fetch();
      const dashboard = await response.json();
      await route.fulfill({
        response,
        json: {
          ...dashboard,
          alerts: { data_quality: "price_fallback", alerts: [] },
          freshness: {
            battery: "fresh",
            grid: "fresh",
            prices: "fresh",
            forecast: "fresh",
          },
        },
      });
    });
    await routePlanStory(page);
    await page.route("**/api/battery-plan", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(
          batteryPlanFixture(
            {
              level: "medium",
              reasons: ["Live prices are unavailable, so the plan is running on a fallback price curve."],
            },
            undefined,
            {
              current_action: "paused",
              current_reason: pfMsg,
              reason: batteryPlanReasonFixture({
                summary: pfMsg,
                safety_constraint: {
                  code: "no_live_prices",
                  message: pfMsg,
                  action: "paused",
                },
              }),
            },
          ),
        ),
      }),
    );
    await page.route("**/api/decision", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          intent: "allow_self_consumption",
          desired_mode: "auto",
          applied: false,
          outcome: "idempotent",
          reason: "holding self-consumption",
          home_state: {
            headline: "All good — the battery is running the house",
            tone: "good",
            simulated: true,
          },
          decision_reason: batteryPlanReasonFixture({
            summary: pfMsg,
            safety_constraint: { code: "no_live_prices", message: pfMsg, action: "paused" },
          }),
        }),
      }),
    );
    await page.goto("/");
    const hero = page.getByTestId("home-state");
    await expect(hero).toHaveAttribute("data-tone", "watching");
    await expect(page.getByTestId("hero-synthesis")).toHaveCount(0);
    await expect(page.getByTestId("hero-act")).toBeVisible();
    await expect(page.getByTestId("hero-act")).toHaveText(pfMsg);
    await expect(page.getByText("Alles actueel")).toHaveCount(0);
    await expect(page.getByTestId("plan-story-price-fallback")).toHaveText(pfMsg);
  });

  test("#313 F-13: a manual override wins the hero tone/synthesis over price_fallback", async ({ page }) => {
    const pfMsg = "Geen live Tibber — inkopen uit (fail-safe)";
    await mockRoute(page, "**/api/dashboard", async (route) => {
      const response = await route.fetch();
      const dashboard = await response.json();
      await route.fulfill({
        response,
        json: {
          ...dashboard,
          alerts: { data_quality: "price_fallback", alerts: [] },
          freshness: {
            battery: "fresh",
            grid: "fresh",
            prices: "fresh",
            forecast: "fresh",
          },
        },
      });
    });
    await routePlanStory(page);
    await page.route("**/api/battery-plan", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(batteryPlanFixture({ level: "medium", reasons: [] })),
      }),
    );
    await page.route("**/api/decision", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          intent: "hold_reserve",
          desired_mode: "charge",
          applied: true,
          outcome: "applied",
          reason: "manual override active",
          override_active: true,
          home_state: {
            headline: "You're in manual control",
            tone: "controlling",
            simulated: true,
          },
          decision_reason: batteryPlanReasonFixture({ summary: "manual override active" }),
        }),
      }),
    );
    await page.goto("/");
    // The decision arrives independently. Verify the override after the dashboard
    // mock has actually supplied its fallback status and meter readings.
    await expect(page.getByTestId("energy-home")).toBeVisible();
    const hero = page.getByTestId("home-state");
    await expect(hero).toHaveAttribute("data-tone", "controlling");
    await expect(page.getByTestId("hero-act")).toHaveText("Je stuurt zelf bij. Dat stopt vanzelf, of zet het terug naar automatisch.");
    await expect(page.getByTestId("hero-synthesis")).not.toHaveText(pfMsg);
  });

  test("B-68: a low-confidence plan shows a red chip + the safety-fallback reason", async ({ page }) => {
    await page.route("**/api/battery-plan", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify(batteryPlanFixture({
          level: "low",
          reasons: [
            "Safety fallback active — EMS is holding, not planning.",
            "Some live data is stale, so the plan can't be trusted right now.",
          ],
        })),
      }),
    );
    await page.goto("/");
    const chip = page.getByTestId("confidence-chip");
    await expect(chip).toHaveAttribute("data-level", "low");
    await expect(chip).toHaveText("Laag vertrouwen");
    // The tooltip carries every translated reason, joined.
    await expect(chip).toHaveAttribute("title", /Veiligheidsfallback.*verouderd/);
    // Only the FIRST reason renders as the visible sub-line (Dutch).
    const reason = page.getByTestId("hero-confidence-reason");
    await expect(reason).toHaveText("Veiligheidsfallback actief — EMS houdt vast, plant niet.");
  });

  test("battery-plan data still supplies the hero reason and confidence", async ({ page }) => {
    await page.route("**/api/battery-plan", (route) => route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(batteryPlanFixture({
        level: "medium",
        reasons: ["Still learning your roof."],
      })),
    }));
    // No on_track message → hero falls through to Dutch calm fallback (not EN current_reason).
    const story = planStoryFixture();
    await page.route("**/api/energy-story?window=next", (route) => route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(story),
    }));
    await page.route("**/api/decision", (route) => route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        intent: null,
        desired_mode: null,
        applied: false,
        outcome: "dry_run",
        reason: "Watching the current plan.",
        home_state: {
          headline: "Watching your home",
          tone: "watching",
          simulated: true,
        },
      }),
    }));
    await page.goto("/");
    await expect(page.getByTestId("hero-synthesis")).toHaveText(
      "Batterij volgt het huidige plan",
    );
    await expect(page.getByTestId("hero-verdict")).toContainText("EMS kijkt mee");
    await expect(page.getByTestId("confidence-chip")).toHaveText("Gemiddeld vertrouwen");
    await expect(page.getByTestId("hero-confidence-reason")).toContainText("nog weinig metingen");
    await expect(page.getByTestId("battery-plan")).toHaveCount(0);
  });

  test("battery-plan provenance is rendered inside PlanStory", async ({ page }) => {
    await routePlanStory(page);
    await routeDashboardStatus(page);
    await page.route("**/api/battery-plan", (route) => route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(batteryPlanFixture(
        { level: "high", reasons: ["Fresh data."] },
        {
          forecast_source: "Forecast.Solar",
          solar_confidence_pct: 100,
          planner: "rule_based",
          intelligence: {
            state: "not_active",
            last_evaluated_at: null,
            last_result: null,
            reason: "not wired into the live path",
          },
        },
      )),
    }));
    await page.goto("/");

    const line = page.getByTestId("battery-plan-provenance");
    await expect(line).toBeVisible();
    await expect(line).toContainText("Forecast.Solar (100% zeker)");
    await expect(line).toContainText("winterplanner");
    await expect(line).toContainText("scenario's: nog niet actief");
    await expect(page.getByTestId("plan-story-legend")).toBeVisible();
    await expect(page.getByTestId("story-footer")).toHaveCount(0);
  });

  test("#315: Waarom niet kopen? tile when decision buy_pool is empty", async ({ page }) => {
    const pool = buyPoolEmptyFixture();
    await routePlanStory(page);
    await routeDashboardStatus(page);
    await page.route("**/api/battery-plan", (route) => route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(batteryPlanFixture(
        { level: "high", reasons: ["Fresh data."] },
        DEFAULT_PROVENANCE,
        { reason: batteryPlanReasonFixture({ buy_pool: pool }) },
      )),
    }));
    await page.route("**/api/decision", (route) => route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        intent: "allow_self_consumption",
        desired_mode: "auto",
        applied: false,
        outcome: "idempotent",
        reason: "self-consumption",
        decision_reason: batteryPlanReasonFixture({ buy_pool: pool }),
        buy_pool: pool,
      }),
    }));
    await page.goto("/");
    const tile = page.getByTestId("why-not-buy");
    await expect(tile).toBeVisible();
    await expect(tile).toContainText("Waarom niet kopen?");
    await expect(tile).toContainText("Max inkoopprijs €0,35");
    await expect(tile).toContainText("Goedkoopste moment 13:15 (€0,37)");
    await expect(tile).toContainText("Tekort 4,2 kWh");
    await expect(tile).toContainText("Geen koopmoment in de prijzen van vandaag/morgen");
  });

  // --- B-33 / #85 slice 1: waarom bij laden / vasthouden / zelfconsumptie ---------------------------
  test.describe("#85 slice 1 battery action waarom", () => {
    async function mockWhyPlan(
      page: Page,
      action: string,
      reasonOverrides: Record<string, unknown> = {},
      statusDryRun = true,
    ) {
      await routePlanStory(page);
      await page.route("**/api/dashboard", (route) => route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          status: {
            dry_run: statusDryRun,
            dry_run_cause: statusDryRun ? "config_dry_run" : null,
            dry_run_reason: statusDryRun ? "config.yaml forces dry_run" : null,
            dev_mode: "mock",
            soc_pct: 55,
            grid_power_w: 1000,
            solar_power_w: 0,
            battery_power_w: 0,
            house_load_w: 1000,
            non_ev_load_w: 1000,
          },
          freshness: { battery: "fresh" },
          alerts: { data_quality: "complete", alerts: [] },
        }),
      }));
      await page.route("**/api/battery-plan", (route) => route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(batteryPlanFixture(
          { level: "high", reasons: ["Fresh data."] },
          DEFAULT_PROVENANCE,
          {
            current_action: action,
            reason: batteryPlanReasonFixture(reasonOverrides),
          },
        )),
      }));
    }

    test("explanation is hidden until one tap on Waarom?", async ({ page }) => {
      await mockWhyPlan(page, "grid_charge");
      await page.goto("/");
      const block = page.getByTestId("battery-action-why");
      await expect(block).toBeVisible();
      await expect(page.getByTestId("battery-action-label")).toContainText("Laden van het net");
      const details = page.getByTestId("battery-action-why-details");
      await expect(details).not.toHaveAttribute("open", "");
      // Closed: the why text must not be the default visible explanation.
      await expect(page.getByTestId("battery-action-why-text")).not.toBeVisible();
      await page.getByTestId("battery-action-why-toggle").click();
      await expect(details).toHaveAttribute("open", "");
      await expect(page.getByTestId("battery-action-why-text")).toBeVisible();
      await expect(page.getByTestId("battery-action-why-text")).toContainText("€\u00a01,25");
    });

    test("dry-run wording uses zou, not doet", async ({ page }) => {
      await mockWhyPlan(page, "grid_charge");
      await page.goto("/");
      await page.getByTestId("battery-action-why-toggle").click();
      const text = page.getByTestId("battery-action-why-text");
      await expect(text).toContainText("zou");
      await expect(text).not.toContainText(/doet/i);
    });

    test("hold shows euro benefit from reason after one tap", async ({ page }) => {
      await mockWhyPlan(page, "hold", {
        chosen_window: {
          start: null, end: null, intent: "hold_reserve", label: "hold-reserve window",
          eur_per_kwh_min: null, eur_per_kwh_max: null,
        },
        expected_benefit: { eur: 0.55, summary: "Estimated net benefit ≈ €0.55." },
      });
      await page.goto("/");
      await expect(page.getByTestId("battery-action-label")).toContainText("Reservebescherming");
      await page.getByTestId("battery-action-why-toggle").click();
      await expect(page.getByTestId("battery-action-why-text")).toContainText("€\u00a00,55");
    });

    test("discharge(=zelfconsumptie) shows euro benefit from reason after one tap", async ({ page }) => {
      await mockWhyPlan(page, "discharge", {
        chosen_window: {
          start: null, end: null, intent: "discharge_for_load",
          label: "expensive self-consumption window",
          eur_per_kwh_min: 0.4, eur_per_kwh_max: 0.5,
        },
        expected_benefit: { eur: 0.9, summary: "Estimated net benefit ≈ €0.90." },
      });
      await page.goto("/");
      await expect(page.getByTestId("battery-action-label")).toContainText("Zelfconsumptie");
      await expect(page.getByTestId("battery-action-label")).not.toContainText("Ontladen");
      await page.getByTestId("battery-action-why-toggle").click();
      await expect(page.getByTestId("battery-action-why-text")).toContainText("€\u00a00,90");
      await expect(page.getByTestId("battery-action-why-text")).toContainText("zou");
      await expect(page.getByTestId("battery-action-why-text")).toContainText(/zelfconsumptie/i);
    });

    test("honest safety wording when reason has no positive euro benefit", async ({ page }) => {
      await mockWhyPlan(page, "hold", {
        expected_benefit: { eur: 0, summary: "No positive arbitrage benefit." },
      });
      await page.goto("/");
      await page.getByTestId("battery-action-why-toggle").click();
      await expect(page.getByTestId("battery-action-why-text")).toContainText(/veiligheid/i);
    });

    test("self_consume waarom uses zelfconsumptie wording (#85 slice 2)", async ({ page }) => {
      await mockWhyPlan(page, "self_consume");
      await page.goto("/");
      await expect(page.getByTestId("battery-action-why")).toBeVisible();
      await page.getByTestId("battery-action-why-toggle").click();
      await expect(page.getByTestId("battery-action-why-text")).toContainText(/zelfconsumptie/i);
      await expect(page.getByTestId("decision-reason-details")).toBeVisible();
    });
  });

  // --- B-33 / #85 slice 2: reserve / pause / vermogensgrens waarom --------------------------------
  test.describe("#85 slice 2 pause reserve power waarom", () => {
    async function mockWhyPlan(
      page: Page,
      action: string,
      reasonOverrides: Record<string, unknown> = {},
      statusDryRun = true,
      decisionOverrides: Record<string, unknown> = {},
    ) {
      await routePlanStory(page);
      await page.route("**/api/dashboard", (route) => route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          status: {
            dry_run: statusDryRun,
            dry_run_cause: statusDryRun ? "config_dry_run" : null,
            dry_run_reason: statusDryRun ? "config.yaml forces dry_run" : null,
            dev_mode: "mock",
            soc_pct: 55,
            grid_power_w: 1000,
            solar_power_w: 0,
            battery_power_w: 0,
            house_load_w: 1000,
            non_ev_load_w: 1000,
          },
          freshness: { battery: "fresh" },
          alerts: { data_quality: "complete", alerts: [] },
        }),
      }));
      await page.route("**/api/battery-plan", (route) => route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(batteryPlanFixture(
          { level: "high", reasons: ["Fresh data."] },
          DEFAULT_PROVENANCE,
          {
            current_action: action,
            reason: batteryPlanReasonFixture(reasonOverrides),
          },
        )),
      }));
      await page.route("**/api/decision", (route) => route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          intent: null,
          desired_mode: null,
          applied: false,
          outcome: "dry_run",
          reason: "mock",
          override_active: false,
          home_state: { headline: "Mock", tone: "watching", simulated: true },
          ...decisionOverrides,
        }),
      }));
    }

    test("data_stale pause waarom after one tap", async ({ page }) => {
      await mockWhyPlan(page, "paused", {
        safety_constraint: { code: "stale_inputs", message: "stale", action: "paused" },
        expected_benefit: { eur: null, summary: "No plan." },
      });
      await page.goto("/");
      await page.getByTestId("battery-action-why-toggle").click();
      await expect(page.getByTestId("battery-action-why-text")).toContainText(/meetgegevens/i);
      await expect(page.getByTestId("battery-action-why-text")).toContainText(/zouden pauzeren/i);
    });

    test("validator unsafe pause waarom after one tap", async ({ page }) => {
      await mockWhyPlan(page, "paused", {
        safety_constraint: {
          code: "target_out_of_range",
          message: "bad target",
          action: "paused",
        },
      }, false);
      await page.goto("/");
      await page.getByTestId("battery-action-why-toggle").click();
      const text = page.getByTestId("battery-action-why-text");
      await expect(text).toContainText(/niet veilig/i);
      await expect(text).not.toContainText(/\bzou(den)?\b/);
    });

    test("incomplete prices pause waarom after one tap", async ({ page }) => {
      await mockWhyPlan(page, "paused", {
        safety_constraint: {
          code: "incomplete_prices",
          message: "prices incomplete",
          action: "paused",
        },
      });
      await page.goto("/");
      await page.getByTestId("battery-action-why-toggle").click();
      await expect(page.getByTestId("battery-action-why-text")).toContainText(/prijzen onvolledig/i);
    });

    test("dry-run grid charge zegt zou, niet doet", async ({ page }) => {
      await mockWhyPlan(page, "grid_charge");
      await page.goto("/");
      await page.getByTestId("battery-action-why-toggle").click();
      const text = page.getByTestId("battery-action-why-text");
      await expect(text).toContainText("zou");
      await expect(text).not.toContainText(/doet/i);
    });

    test("override waarom after one tap", async ({ page }) => {
      await mockWhyPlan(
        page,
        "hold",
        {
          chosen_window: {
            start: null, end: null, intent: "hold_reserve", label: "hold-reserve window",
            eur_per_kwh_min: null, eur_per_kwh_max: null,
          },
        },
        false,
        { override_active: true },
      );
      await page.goto("/");
      await page.getByTestId("battery-action-why-toggle").click();
      await expect(page.getByTestId("battery-action-why-text")).toContainText(/zelf bij/i);
      await expect(page.getByTestId("battery-action-why-text")).toContainText(/jouw keuze/i);
    });

    test("known power exceedance uses literal pause copy", async ({ page }) => {
      await mockWhyPlan(page, "paused", {
        safety_constraint: {
          code: "power_exceeds_capability",
          message: "too much power",
          action: "paused",
        },
      }, false);
      await page.goto("/");
      await page.getByTestId("battery-action-why-toggle").click();
      await expect(page.getByTestId("battery-action-why-text")).toHaveText(
        "Gepauzeerd. Het plan vroeg meer vermogen dan je batterij aankan, daarom houdt de batterij haar eigen stand aan.",
      );
    });

    test("unknown capability uses literal slower-charge copy (dry-run)", async ({ page }) => {
      await mockWhyPlan(page, "grid_charge", {
        safety_constraint: {
          code: "capability_unknown_conservative",
          message: "unknown capability",
          action: "proceed",
        },
      }, true);
      await page.goto("/");
      await page.getByTestId("battery-action-why-toggle").click();
      await expect(page.getByTestId("battery-action-why-text")).toHaveText(
        "Zou langzamer laden dan gepland. We weten nu niet zeker hoeveel je batterij aankan, dus zouden we voorzichtig laden.",
      );
    });

    test("unknown capability live wording without zou", async ({ page }) => {
      await mockWhyPlan(page, "grid_charge", {
        safety_constraint: {
          code: "capability_unknown_conservative",
          message: "unknown capability",
          action: "proceed",
        },
      }, false);
      await page.goto("/");
      await page.getByTestId("battery-action-why-toggle").click();
      await expect(page.getByTestId("battery-action-why-text")).toHaveText(
        "Laadt langzamer dan gepland. We weten nu niet zeker hoeveel je batterij aankan, dus laden we voorzichtig.",
      );
    });

    test("reserve hold waarom mentions reserve protection", async ({ page }) => {
      await mockWhyPlan(page, "hold", {
        chosen_window: {
          start: null, end: null, intent: "hold_reserve", label: "hold-reserve window",
          eur_per_kwh_min: null, eur_per_kwh_max: null,
        },
        expected_benefit: { eur: 0, summary: "safety" },
      }, false);
      await page.goto("/");
      await expect(page.getByTestId("battery-action-label")).toContainText("Reservebescherming");
      await page.getByTestId("battery-action-why-toggle").click();
      await expect(page.getByTestId("battery-action-why-text")).toContainText(/reserve/i);
    });
  });

  // --- B-74 / #84 slice 2: structured reason in web + diagnostics ----------------------------
  test.describe("#84 slice 2 structured reason web + diagnostics", () => {
    test("Waarom disclosure shows structured reason fields from battery-plan", async ({ page }) => {
      await routePlanStory(page);
      await page.route("**/api/dashboard", (route) => route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          status: {
            dry_run: true, dry_run_cause: "config_dry_run",
            dry_run_reason: "config.yaml forces dry_run",
            dev_mode: "mock", soc_pct: 55,
            grid_power_w: 1000, solar_power_w: 0, battery_power_w: 0,
            house_load_w: 1000, non_ev_load_w: 1000,
          },
          freshness: { battery: "fresh" },
          alerts: { data_quality: "complete", alerts: [] },
        }),
      }));
      await page.route("**/api/battery-plan", (route) => route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(batteryPlanFixture(
          { level: "high", reasons: ["Fresh data."] },
          DEFAULT_PROVENANCE,
          {
            current_action: "grid_charge",
            reason: batteryPlanReasonFixture({
              summary: "Charging in the cheap night window.",
              rejected_alternative: {
                intent: "allow_self_consumption",
                reason: "self-consumption only — rejected for this charge window",
                window_start: null,
                window_end: null,
              },
            }),
          },
        )),
      }));
      await page.goto("/");
      await page.getByTestId("battery-action-why-toggle").click();
      const details = page.getByTestId("decision-reason-details");
      await expect(details).toBeVisible();
      await expect(page.getByTestId("decision-reason-summary")).toContainText("cheap night window");
      await expect(page.getByTestId("decision-reason-chosen")).toBeVisible();
      await expect(page.getByTestId("decision-reason-rejected")).toContainText("self-consumption");
      await expect(page.getByTestId("decision-reason-benefit")).toBeVisible();
      await expect(page.getByTestId("decision-reason-safety")).toContainText(/proceed/i);
    });

    test("System diagnostics panel renders decision_reason from /api/diagnostics", async ({ page }) => {
      await page.route("**/api/diagnostics", (route) => route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          overall: "ok",
          checks: [
            { key: "mode", label: "Run mode", status: "ok", detail: "mock, dry-run on" },
            { key: "history_store", label: "History store", status: "ok", detail: "reachable" },
            { key: "settings_store", label: "Settings store", status: "ok", detail: "reachable" },
            { key: "prices", label: "Electricity prices", status: "ok", detail: "ok" },
            { key: "forecast", label: "Solar forecast", status: "ok", detail: "ok" },
            { key: "battery", label: "Battery driver", status: "ok", detail: "probed" },
            { key: "data_quality", label: "Data quality", status: "ok", detail: "complete" },
            { key: "planner", label: "Planner", status: "ok", detail: "producing a plan" },
            { key: "auth", label: "Write protection", status: "ok", detail: "open" },
          ],
          decision_reason: batteryPlanReasonFixture({
            summary: "Diagnostics reason summary for export parity.",
            // Gates row only renders when at least one chip is active — exercise that path.
            gates: {
              validator_code: null,
              failsafe: false,
              dwell: true,
              cap_reached: false,
              unconfirmed: false,
            },
          }),
        }),
      }));
      await page.goto("/#manage/system");
      await expect(page.getByTestId("diagnostics-decision-reason")).toBeVisible();
      await expect(page.getByTestId("decision-reason-summary")).toContainText(
        "Diagnostics reason summary",
      );
      await expect(page.getByTestId("decision-reason-safety")).toContainText(/held by dwell/i);
      await expect(page.getByTestId("decision-reason-rejected")).toBeVisible();
      await expect(page.getByTestId("decision-reason-risk")).toBeVisible();
      await expect(page.getByTestId("decision-reason-gates")).toBeVisible();
      await expect(page.getByTestId("decision-reason-gates")).toContainText("dwell");
    });
  });

  // --- B-63 / #88 + B-95: evening peak coverage (one reassurance surface) -------------------
  test.describe("#88 evening peak coverage", () => {
    test("shows risk banner when coverage is below the covered threshold", async ({ page }) => {
      await routePlanStory(page);
      await routeDashboardStatus(page);
      await page.route("**/api/battery-plan", (route) => route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(batteryPlanFixture(
          { level: "high", reasons: ["Fresh data."] },
          DEFAULT_PROVENANCE,
          {
            evening_peak_coverage: {
              probability: 0.667,
              available: true,
              label: "Evening peak may be covered (~67%)",
              reason: "2 of 3 scenarios cover the evening peak.",
              calibrated: true,
              scenarios_covering: 2,
              scenarios_total: 3,
              peak_kwh_expected: 3.2,
              available_kwh: 4.1,
            },
          },
        )),
      }));
      await page.goto("/");
      const block = page.getByTestId("evening-peak-coverage");
      await expect(block).toBeVisible();
      await expect(block).toHaveAttribute("data-calibrated", "true");
      await expect(block).toHaveAttribute("data-risk", "true");
      await expect(page.getByTestId("evening-peak-coverage-label")).toContainText("67%");
      await expect(page.getByTestId("evening-peak-coverage-detail")).toContainText("67%");
    });

    // B-95: API/energy-story may already append "Battery covers the evening peak" for any
    // DISCHARGE_FOR_LOAD plan — that chip must not stack with the amber risk banner below 85%.
    test("at-risk coverage strips the covers trust-marker and keeps only the risk banner", async ({ page }) => {
      const story = planStoryFixture();
      Object.assign(story, {
        trust_markers: [
          "Reserve respected",
          "Battery covers the evening peak",
          "No grid top-up needed",
        ],
      });
      await page.route("**/api/energy-story?window=next", (route) => route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(story),
      }));
      await routeDashboardStatus(page);
      await page.route("**/api/decision", (route) => route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          intent: null,
          desired_mode: null,
          applied: false,
          outcome: "dry_run",
          reason: "Watching the current plan.",
          home_state: {
            headline: "Running the house on your battery",
            tone: "on_battery",
            simulated: true,
          },
        }),
      }));
      await page.route("**/api/battery-plan", (route) => route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(batteryPlanFixture(
          { level: "high", reasons: ["Fresh data."] },
          DEFAULT_PROVENANCE,
          {
            evening_peak_coverage: {
              probability: 0.667,
              available: true,
              label: "Evening peak may be covered (~67%)",
              reason: "2 of 3 scenarios cover the evening peak.",
              calibrated: true,
              scenarios_covering: 2,
              scenarios_total: 3,
              peak_kwh_expected: 3.2,
              available_kwh: 4.1,
            },
          },
        )),
      }));
      await page.goto("/");

      const block = page.getByTestId("evening-peak-coverage");
      await expect(block).toBeVisible();
      await expect(block).toHaveAttribute("data-risk", "true");
      const markers = page.getByTestId("home-state").getByTestId("trust-markers");
      await expect(markers).toContainText("Reserve blijft staan");
      await expect(markers).not.toContainText("Batterij dekt de avondpiek");
      await expect(markers).not.toContainText("Battery covers the evening peak");
      await expect(page.getByText("Batterij dekt de avondpiek")).toHaveCount(0);
      await expect(page.getByText("Battery covers the evening peak")).toHaveCount(0);
    });

    test("hides the coverage strip when the API marks it unavailable", async ({ page }) => {
      await routePlanStory(page);
      await routeDashboardStatus(page);
      await page.route("**/api/battery-plan", (route) => route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(batteryPlanFixture(
          { level: "medium", reasons: ["Still learning."] },
          DEFAULT_PROVENANCE,
          {
            evening_peak_coverage: {
              probability: null,
              available: false,
              label: "Evening peak coverage unavailable",
              reason: "No current plan or forecast is available.",
              calibrated: false,
              scenarios_covering: 0,
              scenarios_total: 0,
              peak_kwh_expected: null,
              available_kwh: null,
            },
          },
        )),
      }));
      await page.goto("/");
      await expect(page.getByTestId("evening-peak-coverage")).toHaveCount(0);
    });

    // B-95: covered/100% → hero trust-marker only; full banner demoted (no double stack).
    test("covered evening peak appears once as a hero trust-marker, not the banner", async ({ page }) => {
      const story = planStoryFixture();
      Object.assign(story, {
        trust_markers: ["Reserve respected"],
      });
      await page.route("**/api/energy-story?window=next", (route) => route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(story),
      }));
      await routeDashboardStatus(page);
      await page.route("**/api/decision", (route) => route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          intent: null,
          desired_mode: null,
          applied: false,
          outcome: "dry_run",
          reason: "Watching the current plan.",
          home_state: {
            headline: "Running the house on your battery",
            tone: "on_battery",
            simulated: true,
          },
        }),
      }));
      await page.route("**/api/battery-plan", (route) => route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(batteryPlanFixture(
          { level: "high", reasons: ["Fresh data."] },
          DEFAULT_PROVENANCE,
          {
            evening_peak_coverage: {
              probability: 1,
              available: true,
              label: "Evening peak likely covered (~100%)",
              reason: "All 3 calibrated scenarios stay above reserve through the evening peak.",
              calibrated: true,
              scenarios_covering: 3,
              scenarios_total: 3,
              peak_kwh_expected: 2.1,
              available_kwh: 5.0,
            },
          },
        )),
      }));
      await page.goto("/");

      await expect(page.getByTestId("evening-peak-coverage")).toHaveCount(0);
      const markers = page.getByTestId("home-state").getByTestId("trust-markers");
      await expect(markers).toContainText("Batterij dekt de avondpiek");
      await expect(markers).toContainText("Reserve blijft staan");
      // No second copy of the covered reassurance elsewhere on the dashboard.
      await expect(page.getByText("Evening peak likely covered")).toHaveCount(0);
      await expect(page.getByText("Batterij dekt de avondpiek")).toHaveCount(1);
      await expect(page.getByText("Battery covers the evening peak")).toHaveCount(0);
    });
  });

  test("car advice stays in its own card instead of adding a sixth chart layer", async ({ page }) => {
    await routePlanStory(page);
    await routeDashboardStatus(page);
    const readyBy = new Date(Date.now() + 20 * 3600_000).toISOString();
    await page.route("**/api/car/plan", (route) => route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        enabled: true,
        car_meter_configured: true,
        soc: {
          soc_pct: 50,
          anchor_pct: 50,
          anchor_ts: new Date().toISOString(),
          added_kwh: 0,
          sessions_since_anchor: 0,
          age_hours: 1,
          stale: false,
        },
        plan: {
          soc: 50,
          deadlines: [
            {
              ready_by: readyBy,
              min_pct: 80,
              required_kwh: 3.33,
              planned_kwh: 3.33,
              pending_kwh: 0,
              shortfall_kwh: 0,
              already_met: false,
              feasible: true,
            },
          ],
          slots: [],
          windows: [],
          advice: "Plug in later.",
          negative_price_hint: null,
          total_est_cost_eur: 0.42,
          total_planned_kwh: 3.33,
        },
      }),
    }));
    await page.goto("/");
    await openMore(page);
    await expect(page.getByTestId("plan-story").locator('[data-testid="bp-car-window"]')).toHaveCount(0);
    await openMoreNest(page, "car");
    await expect(page.getByTestId("car-card")).toBeVisible();
    await expect(page.getByTestId("car-advice")).toHaveText("Plug in later.");
  });

  test("renders the status dashboard with reconstructed load", async ({ page }) => {
    await page.goto("/");
    await openMore(page);
    await expect(page.getByRole("heading", { name: "Smart Energy Manager" })).toBeVisible();

    // #314: one chip. The e2e server is mock/dry-run, so live writing is NEE — demo
    // (replaces the old "Alleen kijken" + separate cause chip).
    await expect(page.getByTestId("run-mode-badge")).toHaveText("Demo · Je bedient geen apparaten");
    await expect(page.getByTestId("run-mode-badge")).toHaveAttribute("data-cause", "mock");
    await expect(page.getByTestId("run-mode-reason")).toHaveCount(0);

    // Live snapshot KPIs live in OutcomeTiles (B-97) — not a PlanStory footer strip.
    await expect(page.getByTestId("outcome-soc")).toContainText("55%");
    await expect(page.getByTestId("outcome-soc")).toContainText("Batterij");
    await expect(page.getByTestId("outcome-savings")).toBeVisible();
    await expect(page.getByTestId("story-footer")).toHaveCount(0);
    // The reconstructed house-load value (1.00 kW) lives with the detail metrics behind Advanced.
    await openAdvanced(page);
    const detail = page.getByTestId("detail-grid");
    await expect(detail).toContainText("Huisverbruik");
    await expect(detail).toContainText("1.00 kW");
  });

  // B-03b: Saved derives from /api/finance (measured), never the old plan-estimate tile
  // — and never a false "€0.00" before any price history exists. Surfaced on OutcomeTiles (B-97).
  // B-100: measuring / ≤€0 use calm Dutch copy + semantic icon — never alarm styling.
  test("B-03b: OutcomeTiles show the MEASURED saved figure from /api/finance", async ({
    page,
  }) => {
    await page.route("**/api/finance**", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          period: "day", label: "today", partial: false, days: [],
          totals: { grid_cost_eur: 1.1, battery_cost_eur: 0.08, saved_eur: 2.34,
                    days_with_prices: 1, days_with_data: 1 },
        }),
      }),
    );
    await page.goto("/");
    const tile = page.getByTestId("outcome-savings");
    await expect(tile).toBeVisible();
    await expect(tile).toContainText("€\u00a02,34");
    await expect(tile).toHaveAttribute("data-tone", "positive");
    await expect(page.getByTestId("outcome-savings-icon")).toBeVisible();
    await expect(page.getByTestId("saved-today")).toHaveCount(0);
  });

  test("B-03b / B-100: no price history yet shows Nog meten, never a false €0.00", async ({ page }) => {
    await page.route("**/api/finance**", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          period: "day", label: "today", partial: true, days: [],
          totals: { grid_cost_eur: null, battery_cost_eur: null, saved_eur: null,
                    days_with_prices: 0, days_with_data: 0 },
        }),
      }),
    );
    await page.goto("/");
    const tile = page.getByTestId("outcome-savings");
    await expect(tile).toBeVisible();
    await expect(tile).toContainText("Nog meten");
    await expect(tile).toHaveAttribute("title", /nog meten/);
    await expect(tile).toHaveAttribute("data-tone", "calm");
    await expect(page.getByTestId("outcome-savings-icon")).toBeVisible();
    await expect(tile).not.toContainText("€\u00a00,00");
    // Calm muted value — never warn-amber / alarm-red family.
    const valueColor = await tile.locator(".outcome-tile-value").evaluate((node) => getComputedStyle(node).color);
    const amber = await page.evaluate(() => {
      const el = document.createElement("span");
      el.style.color = "var(--amber-text)";
      document.body.appendChild(el);
      const rgb = getComputedStyle(el).color;
      el.remove();
      return rgb;
    });
    const danger = await page.evaluate(() => {
      const el = document.createElement("span");
      el.style.color = "var(--danger, var(--red-text, #c0392b))";
      document.body.appendChild(el);
      const rgb = getComputedStyle(el).color;
      el.remove();
      return rgb;
    });
    expect(valueColor).not.toBe(amber);
    expect(valueColor).not.toBe(danger);
  });

  test("B-100: negative measured savings show Nog geen voordeel, not −€ alarm", async ({
    page,
  }) => {
    await page.route("**/api/finance**", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          period: "day", label: "today", partial: true, days: [],
          totals: { grid_cost_eur: 2.1, battery_cost_eur: 0.12, saved_eur: -1.39,
                    days_with_prices: 1, days_with_data: 1 },
        }),
      }),
    );
    await page.goto("/");
    const tile = page.getByTestId("outcome-savings");
    await expect(tile).toBeVisible();
    await expect(tile).toContainText("Nog geen voordeel");
    await expect(tile).not.toContainText("−€\u00a01,39");
    await expect(tile).not.toContainText("€-1.39");
    await expect(tile).toHaveAttribute("title", /−€\u00a01,39/);
    await expect(tile).toHaveAttribute("data-tone", "calm");
    await expect(page.getByTestId("outcome-savings-icon")).toBeVisible();
  });

  test("B-100: positive measured savings stay a plain euro amount", async ({ page }) => {
    await page.route("**/api/finance**", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          period: "day", label: "today", partial: false, days: [],
          totals: { grid_cost_eur: 0.4, battery_cost_eur: 0.05, saved_eur: 2.84,
                    days_with_prices: 1, days_with_data: 1 },
        }),
      }),
    );
    await page.goto("/");
    const tile = page.getByTestId("outcome-savings");
    await expect(tile).toContainText("€\u00a02,84");
    await expect(tile).not.toContainText("Nog meten");
    await expect(tile).not.toContainText("Nog geen voordeel");
    await expect(tile).toHaveAttribute("data-tone", "positive");
    await expect(page.getByTestId("outcome-savings-icon")).toBeVisible();
  });

  test("no API error banner when backend is up", async ({ page }) => {
    await page.goto("/");
    await expect(page.getByTestId("plan-story")).toBeVisible();
    await expect(page.getByTestId("error")).toHaveCount(0);
  });

  // B-99: complete quality is quiet in the topbar; watch-only alert still surfaces.
  test("hides complete data-quality chip; still shows the watch-only alert", async ({ page }) => {
    const watchOnly = await mockLiveWatchOnly(page);
    await page.goto("/");
    await expect(page.getByTestId("run-mode-badge")).toHaveAttribute("data-cause", "settings_dry_run");
    watchOnly.assertRequested();
    await expect(page.getByTestId("data-quality")).toHaveCount(0);
    await expect(page.getByTestId("alert-dry_run_active")).toContainText("Alleen advies. EMS stuurt de batterij niet aan.");
  });

  test("B-99: degraded data-quality chip remains visible as attention", async ({ page }) => {
    const degraded = await mockRoute(page, "**/api/dashboard", async (route) => {
      const response = await route.fetch();
      const dashboard = await response.json();
      await route.fulfill({
        response,
        json: {
          ...dashboard,
          alerts: { data_quality: "degraded", alerts: dashboard.alerts?.alerts ?? [] },
        },
      });
    });
    await page.goto("/");
    await expect(page.getByTestId("data-quality")).toBeVisible();
    await expect(page.getByTestId("data-quality")).toContainText("Deels verouderd");
    degraded.assertRequested();
  });

  // B-99: healthy live topbar ≤2 meaningful status chips (run-mode / attention).
  test("B-99: healthy live session shows ≤2 topbar status chips", async ({ page }) => {
    const healthyLive = await mockRoute(page, "**/api/dashboard", async (route) => {
      const response = await route.fetch();
      const dashboard = await response.json();
      const sources = ["battery", "grid", "prices", "forecast"].map((key) => ({
        key,
        label: key,
        state: "fresh",
        updated_hhmm: "12:00",
      }));
      await route.fulfill({
        response,
        json: {
          ...dashboard,
          status: {
            ...dashboard.status,
            dry_run: false,
            dry_run_reason: null,
            dry_run_cause: null,
            live_writing: true,
            live_writing_state: "yes",
            dev_mode: "live",
          },
          freshness: {
            battery: "fresh",
            grid: "fresh",
            prices: "fresh",
            forecast: "fresh",
          },
          alerts: { data_quality: "complete", alerts: [] },
          device_health: {
            sources,
            battery_reachable: true,
            forecast_age_seconds: 120,
            summary: {
              badge: "current",
              label: "Alles actueel",
              detail: "Batterij, P1-meter, prijzen en zonvoorspelling zijn bijgewerkt.",
              severity: "ok",
            },
          },
        },
      });
    });
    await page.goto("/");
    await expect(page.getByTestId("run-mode-badge")).toBeVisible();
    await expect(page.getByTestId("data-source")).toHaveCount(0);
    await expect(page.getByTestId("data-quality")).toHaveCount(0);
    await expect(page.getByTestId("run-mode-reason")).toHaveCount(0);
    const statusChipIds = ["run-mode-badge", "run-mode-reason", "data-source", "data-quality"];
    let visible = 0;
    for (const id of statusChipIds) {
      visible += await page.getByTestId(id).count();
    }
    expect(visible).toBeLessThanOrEqual(2);
    expect(visible).toBe(1);
    await expect(page.getByTestId("run-mode-badge")).toHaveText("Live schrijven: JA");
    await expect(page.getByTestId("run-mode-badge")).toHaveAttribute("data-state", "yes");
    healthyLive.assertRequested();
  });

  // #314 F-29/F-47: one chip, one cause, grace copy ≠ Watch-only, never JA while observing.
  test("#314 live-writing chip shows JA/NEE/grace with data-cause", async ({ page }) => {
    const cases: Array<{
      status: Record<string, unknown>;
      text: string;
      cause: string | null;
      state: string;
      title?: string;
    }> = [
      {
        status: { dry_run: true, dry_run_cause: "mock", dry_run_reason: "demo", dev_mode: "mock", live_writing: false, live_writing_state: "no" },
        text: "Demo · Je bedient geen apparaten", cause: "mock", state: "no",
      },
      {
        status: { dry_run: true, dry_run_cause: "mock", dry_run_reason: "replay", dev_mode: "replay", live_writing: false, live_writing_state: "no" },
        text: "Live schrijven: NEE — demo", cause: "mock", state: "no",
      },
      {
        status: { dry_run: true, dry_run_cause: "config_dry_run", dry_run_reason: "yaml", dev_mode: "live", live_writing: false, live_writing_state: "no" },
        text: "Live schrijven: NEE — config.yaml", cause: "config_dry_run", state: "no",
      },
      {
        status: { dry_run: true, dry_run_cause: "settings_dry_run", dry_run_reason: "watch", dev_mode: "live", live_writing: false, live_writing_state: "no" },
        text: "Live schrijven: NEE — Instellingen (Alleen kijken)", cause: "settings_dry_run", state: "no",
        title: "Laatste idle: batterij blijft op zelfgebruik.",
      },
      {
        status: { dry_run: true, dry_run_cause: "unarmed", dry_run_reason: "off", dev_mode: "live", live_writing: false, live_writing_state: "no" },
        text: "Live schrijven: NEE — niet bewapend", cause: "unarmed", state: "no",
      },
      {
        status: { dry_run: true, dry_run_cause: "no_live_prices", dry_run_reason: "prices", dev_mode: "live", live_writing: false, live_writing_state: "no" },
        text: "Live schrijven: NEE — geen live prijzen", cause: "no_live_prices", state: "no",
      },
      {
        status: { dry_run: true, dry_run_cause: "no_live_devices", dry_run_reason: "devices", dev_mode: "live", live_writing: false, live_writing_state: "no" },
        text: "Live schrijven: NEE — geen live apparaten", cause: "no_live_devices", state: "no",
      },
      {
        status: { dry_run: false, dry_run_cause: "observing", dry_run_reason: "Opstarten (1–2 min) — nog niet sturend", dev_mode: "live", live_writing: false, live_writing_state: "starting" },
        text: "Opstarten (1–2 min) — nog niet sturend", cause: "observing", state: "starting",
      },
      {
        status: { dry_run: false, dry_run_cause: null, dry_run_reason: null, dev_mode: "live", live_writing: true, live_writing_state: "yes" },
        text: "Live schrijven: JA", cause: null, state: "yes",
      },
      {
        status: { dry_run: null, dry_run_cause: null, dry_run_reason: null, dev_mode: "live", live_writing: null, live_writing_state: null },
        text: "Live schrijven: NEE", cause: null, state: "no",
      },
    ];
    let current = cases[0];
    try {
      // #378: 10× goto while the app polls /api/dashboard. A navigation or page
      // close between route.fetch() and response.json() disposes the APIResponse.
      await page.route("**/api/dashboard", (route) => guardRoute(route, async () => {
        const response = await route.fetch();
        const dashboard = await response.json();
        await route.fulfill({
          response,
          json: { ...dashboard, status: { ...dashboard.status, ...current.status } },
        });
      }));
      await page.route("**/api/decision", (route) => guardRoute(route, async () => {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            intent: "allow_self_consumption",
            desired_mode: "auto",
            applied: false,
            outcome: "dry_run",
            reason: current.title ?? "Watching only — not commanding.",
          }),
        });
      }));
      for (const row of cases) {
        current = row;
        const dashboardReady = page.waitForResponse(
          (response) => new URL(response.url()).pathname === "/api/dashboard",
        );
        await page.goto("/");
        await dashboardReady;
        const badge = page.getByTestId("run-mode-badge");
        await expect(badge).toHaveText(row.text);
        await expect(badge).toHaveAttribute("data-state", row.state);
        if (row.cause) await expect(badge).toHaveAttribute("data-cause", row.cause);
        else await expect(badge).not.toHaveAttribute("data-cause");
        await expect(badge).not.toContainText("Stuurt batterij");
        if (row.state !== "yes") await expect(badge).not.toContainText("Live schrijven: JA");
        if (row.state === "starting") {
          await expect(badge).not.toContainText("Instellingen (Alleen kijken)");
        }
        if (row.title) await expect(badge).toHaveAttribute("title", row.title);
        await expect(page.getByTestId("run-mode-reason")).toHaveCount(0);
      }
    } finally {
      // Drop in-flight handlers before the page closes, so a disposed poll
      // cannot reject into the next test (#378, dry-run panel).
      try {
        await page.unrouteAll({ behavior: "ignoreErrors" });
      } catch (error) {
        if (!isStaleRouteError(error)) throw error;
      }
    }
  });

  test("shows the controller decision (dry-run) panel", async ({ page }) => {
    await page.goto("/");
    await openAdvanced(page);
    const dec = page.getByTestId("decision");
    await expect(dec).toBeVisible();
    await expect(dec).toContainText("dry-run");
  });

  test("dashboard fetches only the next story window", async ({ page }) => {
    const storyRequests: string[] = [];
    await page.route("**/api/energy-story**", async (route) => {
      storyRequests.push(route.request().url());
      if (route.request().url().includes("window=next")) {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify(planStoryFixture()),
        });
      } else {
        await route.continue();
      }
    });
    await page.goto("/");
    await expect(page.getByTestId("plan-story")).toBeVisible();
    await page.waitForTimeout(100);
    expect(storyRequests.some((url) => url.includes("window=past"))).toBe(false);
    expect(storyRequests.some((url) => url.includes("window=next"))).toBe(true);
    await expect(page.getByTestId("story-past")).toHaveCount(0);
    await expect(page.getByTestId("story-next")).toHaveCount(0);
    await expect(page.getByTestId("quiet-marker-night")).toHaveCount(0);
    await expect(page.getByTestId("quiet-marker-cheap")).toHaveCount(0);
  });

  test("a behind verdict suppresses only No grid top-up needed while other hero evidence remains", async ({ page }) => {
    const story = planStoryFixture();
    Object.assign(story, {
      on_track: {
        status: "behind",
        actual_soc_pct: 58,
        target_soc_pct: 88,
        deficit_kwh: 6.2,
        message: "Short of the 88% target with no grid top-up planned.",
      },
      recent_review: {
        message: "Last 3h solar reached 80% of forecast.",
        solar_actual_kwh: 3.2,
        solar_forecast_kwh: 4,
        solar_pct_of_forecast: 80,
      },
      trust_markers: ["Reserve respected", "No grid top-up needed"],
    });
    await page.route("**/api/energy-story?window=next", (route) => route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(story),
    }));
    await page.goto("/");

    const hero = page.getByTestId("home-state");
    await expect(hero.getByTestId("hero-synthesis")).toContainText("Nog niet op het doel");
    // B-96: Last-3h review demoted to PlanStory plan-header disclosure (not hero body).
    await expect(hero.getByTestId("recent-review")).toHaveCount(0);
    const review = page.getByTestId("plan-story").getByTestId("recent-review");
    await expect(review).toBeVisible();
    await expect(review).toContainText("Laatste 3 uur");
    await review.locator("summary").click();
    await expect(review).toContainText("80% of forecast");
    await expect(hero.getByTestId("trust-markers")).toContainText("Reserve blijft staan");
    await expect(hero.getByTestId("trust-markers")).not.toContainText("Geen bijladen van het net nodig");
    await expect(page.getByText("Geen bijladen van het net nodig")).toHaveCount(0);
    await expect(page.locator(".plan-story-soc-line.plan-story-soc-recorded")).toHaveCount(2);
    await expect(page.locator(".plan-story-soc-line.plan-story-soc-forecast")).toHaveCount(1);
  });

  test("an on-track story keeps its non-redundant comfort marker in the hero", async ({ page }) => {
    const story = planStoryFixture();
    Object.assign(story, {
      on_track: {
        status: "ahead",
        actual_soc_pct: 58,
        target_soc_pct: 88,
        deficit_kwh: 0,
        message: "On track for tonight's target.",
      },
      trust_markers: ["Reserve respected", "No grid top-up needed"],
    });
    await page.route("**/api/energy-story?window=next", (route) => route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(story),
    }));
    await page.goto("/");

    const markers = page.getByTestId("home-state").getByTestId("trust-markers");
    await expect(markers).toContainText("Reserve blijft staan");
    await expect(markers).toContainText("Geen bijladen van het net nodig");
  });

  test("deeper numbers remain available through Insights and All the details", async ({ page }) => {
    await page.goto("/");
    await page.getByTestId("nav-insights").click();
    await expect(page.getByTestId("insights")).toBeVisible();
    await page.getByTestId("nav-dashboard").click();
    await openAdvanced(page);
    await expect(page.getByTestId("detail-grid")).toBeVisible();
  });

  test("shows the strategy card with a season picker and explanation", async ({ page }) => {
    await page.goto("/");
    await openStrategy(page);
    const card = page.getByTestId("strategy-card");
    await expect(card).toBeVisible();
    await expect(page.getByTestId("strategy-auto")).toBeVisible();
    await expect(page.getByTestId("strategy-summer")).toBeVisible();
    await expect(page.getByTestId("strategy-winter")).toBeVisible();
    await expect(page.getByTestId("strategy-summary")).not.toHaveText("");
    // Default is Auto -> the Auto option is selected and the resolved season is shown.
    await expect(page.getByTestId("strategy-auto")).toHaveAttribute("aria-checked", "true");
    await expect(page.getByTestId("strategy-active")).toContainText("Auto");
  });

  test("season hold chip shows 2/3 and force-switches to solar-first (#345)", async ({ page }) => {
    let mode = "auto";
    const posted: string[] = [];
    const hold = { committed: "winter", pending: "summer", count: 2, days: 3 };
    await page.route("**/api/strategy", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          mode,
          active: mode === "summer" ? "summer" : "winter",
          auto: mode === "auto",
          summary: mode === "summer"
            ? "Solar-first — fill the battery from your panels."
            : "Arbitrage — charge in the cheapest hours.",
          reason: "Holding price-smart.",
          grid_topup: true,
          max_topup_price: 0.3,
          hysteresis: mode === "auto"
            ? hold
            : { committed: mode === "summer" ? "summer" : "winter", pending: null, count: 0, days: 3 },
        }),
      }),
    );
    await page.route("**/api/settings", async (route) => {
      if (route.request().method() === "POST") {
        const body = JSON.parse(route.request().postData() || "{}");
        if (typeof body["strategy.mode"] === "string") {
          mode = body["strategy.mode"];
          posted.push(mode);
        }
        await route.fulfill({ status: 200, contentType: "application/json", body: "{\"values\":{}}" });
      } else {
        await route.continue();
      }
    });
    await page.goto("/");
    await openStrategy(page);
    const chip = page.getByTestId("strategy-hold-chip");
    await expect(chip).toHaveText("Winter vasthouden 2/3");
    await expect(chip).toHaveAttribute("role", "status");
    const force = page.getByTestId("strategy-force-summer");
    await expect(force).toHaveText("Nu zon eerst");
    await expect(page.getByTestId("strategy-back-auto")).toHaveCount(0);

    async function axeHold() {
      await page.evaluate(() => {
        for (const anim of document.getAnimations()) anim.finish();
      });
      const results = await new AxeBuilder({ page }).include(".strategy-hold").analyze();
      expect(results.violations).toEqual([]);
    }
    for (const scheme of ["light", "dark"] as const) {
      await page.emulateMedia({ colorScheme: scheme });
      await expect(page.locator("html")).toHaveAttribute("data-theme", scheme);
      await axeHold();
    }

    await force.focus();
    await page.keyboard.press("Enter");
    const back = page.getByTestId("strategy-back-auto");
    await expect(back).toBeVisible();
    await expect(back).toHaveText("Terug naar automatisch");
    await expect(chip).toHaveCount(0);
    await expect(page.getByTestId("strategy-summer")).toHaveAttribute("aria-checked", "true");
    for (const scheme of ["light", "dark"] as const) {
      await page.emulateMedia({ colorScheme: scheme });
      await expect(page.locator("html")).toHaveAttribute("data-theme", scheme);
      await axeHold();
    }

    await back.focus();
    await page.keyboard.press("Enter");
    await expect(page.getByTestId("strategy-auto")).toHaveAttribute("aria-checked", "true");
    await expect(chip).toHaveText("Winter vasthouden 2/3");
    expect(posted).toEqual(["summer", "auto"]);
  });

  test("strategy card switches the running strategy", async ({ page }) => {
    let mode = "auto";
    await page.route("**/api/strategy", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({
          mode, active: mode === "winter" ? "winter" : "summer", auto: mode === "auto",
          summary: mode === "winter"
            ? "Arbitrage — charge in the cheapest hours and discharge the peaks."
            : "Solar-first — fill the battery from your panels.",
          grid_topup: true, max_topup_price: 0.3,
        }),
      }),
    );
    await page.route("**/api/settings", async (route) => {
      if (route.request().method() === "POST") {
        mode = JSON.parse(route.request().postData() || "{}")["strategy.mode"] ?? mode;
        await route.fulfill({ status: 200, contentType: "application/json", body: "{\"values\":{}}" });
      } else {
        await route.continue();
      }
    });
    await page.goto("/");
    await openStrategy(page);
    await expect(page.getByTestId("strategy-summary")).toContainText("Solar-first");
    await page.getByTestId("strategy-winter").click();
    await expect(page.getByTestId("strategy-winter")).toHaveAttribute("aria-checked", "true");
    await expect(page.getByTestId("strategy-summary")).toContainText("Arbitrage");
  });

  test("strategy card shows effective floor and below-reserve hint (#310)", async ({ page }) => {
    await routeDashboardStatus(page);
    await page.route("**/api/dashboard", (route) => route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        status: {
          dry_run: true,
          dev_mode: "mock",
          soc_pct: 8,
          grid_power_w: 1000,
          solar_power_w: 0,
          battery_power_w: 0,
          house_load_w: 1000,
          non_ev_load_w: 1000,
        },
        freshness: { battery: "fresh" },
        alerts: { data_quality: "complete", alerts: [] },
      }),
    }));
    await page.route("**/api/strategy", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          mode: "auto",
          active: "summer",
          auto: true,
          summary: "Solar-first — fill the battery from your panels.",
          grid_topup: true,
          max_topup_price: 0.3,
        }),
      }),
    );
    await page.route("**/api/battery", (route) => route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        current_mode: "auto",
        capabilities: { services: ["charge"], p1_paired: true },
        aggregate: {
          soc_pct: 8,
          power_w: 0,
          capacity_kwh: 10,
          online_towers: 1,
          total_towers: 1,
        },
        towers: [],
        effective_floor_soc: 10,
        reserve_setting_soc: 10,
        device_min_target_soc: 5,
      }),
    }));
    await page.goto("/");
    await openStrategy(page);
    const floor = page.getByTestId("strategy-battery-floor");
    await expect(floor).toContainText("Vloer 10% (jouw reserve)");
    await expect(floor).toContainText("apparaat ≥ 5%");
    await expect(floor).toContainText("Onder je reserve");
  });

  test("strategy card is operable with the keyboard (arrow keys)", async ({ page }) => {
    let mode = "auto";
    await page.route("**/api/strategy", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({
          mode, active: mode === "winter" ? "winter" : "summer", auto: mode === "auto",
          summary: "x", grid_topup: true, max_topup_price: 0.3,
        }),
      }),
    );
    await page.route("**/api/settings", async (route) => {
      if (route.request().method() === "POST") {
        mode = JSON.parse(route.request().postData() || "{}")["strategy.mode"] ?? mode;
        await route.fulfill({ status: 200, contentType: "application/json", body: "{\"values\":{}}" });
      } else {
        await route.continue();
      }
    });
    await page.goto("/");
    await openStrategy(page);
    await page.getByTestId("strategy-auto").focus();
    await page.keyboard.press("ArrowRight"); // Auto -> Summer
    await expect(page.getByTestId("strategy-summer")).toHaveAttribute("aria-checked", "true");
    await page.keyboard.press("ArrowRight"); // Summer -> Winter
    await expect(page.getByTestId("strategy-winter")).toHaveAttribute("aria-checked", "true");
  });

  test("summer shows an inline grid-top-up switch that toggles", async ({ page }) => {
    let topup = true;
    await page.route("**/api/strategy", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({
          mode: "summer", active: "summer", auto: false, summary: "Solar-first.",
          grid_topup: topup, max_topup_price: 0.3,
        }),
      }),
    );
    await page.route("**/api/settings", async (route) => {
      if (route.request().method() === "POST") {
        const body = JSON.parse(route.request().postData() || "{}");
        if ("strategy.summer_grid_topup" in body) topup = body["strategy.summer_grid_topup"];
        await route.fulfill({ status: 200, contentType: "application/json", body: "{\"values\":{}}" });
      } else {
        await route.continue();
      }
    });
    await page.goto("/");
    await openStrategy(page);
    const sw = page.getByTestId("strategy-grid-topup");
    await expect(sw).toBeVisible();
    await expect(sw).toHaveAttribute("aria-label", "Bijladen van het net als de zon tekortschiet");
    await expect(sw).toHaveAttribute("aria-checked", "true");
    await sw.click();
    await expect(sw).toHaveAttribute("aria-checked", "false");
  });

  test("the strategy card's Advanced link opens Settings", async ({ page }) => {
    await page.goto("/");
    await openStrategy(page);
    await page.getByTestId("strategy-more").click();
    await expect(page.getByTestId("settings")).toBeVisible();
    await expect(page.getByTestId("settings")).toContainText("Strategie");
  });

  test("shows a 'car charging — battery held' badge when the car is charging", async ({ page }) => {
    await page.route("**/api/decision", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({
          intent: "hold_reserve", desired_mode: "idle", applied: false, outcome: "dry_run",
          reason: "dry-run: would set idle",
          plan_reason: "car charging — holding the battery so it won't discharge into the car",
          override_active: false, car_charging: true,
        }),
      }),
    );
    await page.goto("/");
    await openAdvanced(page);
    await expect(page.getByTestId("car-charging")).toContainText("Auto laadt");
    await expect(page.getByTestId("decision")).toContainText("won't discharge into the car");
  });

  // feat/car-charge-modes moved the master switch (+ the mode picker + the discharge wattage) out
  // of Settings' "Control & safety" group into the Car tab's own "While the car charges" section —
  // same idiom as the ev.* fields before it (see car.spec.ts for full coverage of that section).
  test("the hold-battery-when-car-charging setting is no longer in the Settings panel", async ({
    page,
  }) => {
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("group-control").click();
    await expect(page.getByTestId("field-control.hold_battery_when_car_charging")).toHaveCount(0);
    await expect(page.getByTestId("field-control.car_charging_battery_mode")).toHaveCount(0);
    await expect(page.getByTestId("field-control.car_discharge_w")).toHaveCount(0);
  });

  test("shows a per-tower breakdown for a multi-battery cluster", async ({ page }) => {
    // Live-only data — route-mock /api/battery to a two-tower cluster.
    await page.route("**/api/battery", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          current_mode: null,
          capabilities: null,
          aggregate: {
            soc_pct: 49.5, power_w: -490, capacity_kwh: 10.98,
            online_towers: 2, total_towers: 2,
          },
          towers: [
            { ip: "192.0.2.53", role: "master", soc_pct: 50, power_w: -250,
              capacity_kwh: 5.38, online: true },
            { ip: "192.0.2.22", role: "slave", soc_pct: 49, power_w: -240,
              capacity_kwh: 5.6, online: true },
          ],
        }),
      }),
    );
    await page.goto("/");
    // B-97: per-tower breakdown opens from the OutcomeTiles battery level tile.
    const tile = page.getByTestId("outcome-soc");
    await expect(tile).toContainText("%");
    await tile.click();
    await expect(page.getByTestId("battery-modal")).toBeVisible();
    await expect(page.getByTestId("tower-chip-aggregate")).toContainText("cluster avg");
    await expect(page.getByTestId("tower-chip")).toHaveCount(2);
    await expect(page.getByTestId("tower-chips")).toContainText("master");
    await expect(page.getByTestId("tower-chips")).toContainText("slave");
    // Escape closes the dialog.
    await page.keyboard.press("Escape");
    await expect(page.getByTestId("battery-modal")).toHaveCount(0);
  });

  test("the Battery (power) tile opens a per-tower power breakdown", async ({ page }) => {
    // Same cluster data, but clicked from the POWER tile — the breakdown emphasises each tower's
    // power (with direction) instead of its SoC.
    await page.route("**/api/battery", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          current_mode: null,
          capabilities: null,
          aggregate: {
            soc_pct: 49.5, power_w: -490, capacity_kwh: 10.98,
            online_towers: 2, total_towers: 2,
          },
          towers: [
            { ip: "192.0.2.53", role: "master", soc_pct: 50, power_w: -250,
              capacity_kwh: 5.38, online: true },
            { ip: "192.0.2.22", role: "slave", soc_pct: 49, power_w: 600,
              capacity_kwh: 5.6, online: true },
          ],
        }),
      }),
    );
    await page.goto("/");
    // The power tile lives with the detail metrics behind Advanced.
    await openAdvanced(page);
    const tile = page.getByTestId("battery-power-tile");
    await expect(tile).toContainText("bekijk elke batterij");
    await tile.click();
    const modal = page.getByTestId("battery-modal");
    await expect(modal).toBeVisible();
    await expect(modal).toContainText("Batterijvermogen — per toren");
    // Per-tower power with direction: one charging ("in"), one discharging ("out").
    await expect(page.getByTestId("tower-chips")).toContainText("250 W in");
    await expect(page.getByTestId("tower-chips")).toContainText("600 W out");
    await page.keyboard.press("Escape");
    await expect(modal).toHaveCount(0);
  });

  test("the daily energy-distribution Sankey renders and the day can be changed", async ({
    page,
  }) => {
    const FLOWS = {
      date: "2026-06-28", has_data: true, partial: false,
      solar_to_home: 4.0, solar_to_car: 1.0, solar_to_battery: 3.0, solar_to_grid: 2.0,
      grid_to_home: 1.0, grid_to_car: 0.5, grid_to_battery: 0.5,
      battery_to_home: 2.5, battery_to_car: 0.0,
      solar_kwh: 10.0, grid_import_kwh: 2.0, grid_export_kwh: 2.0,
      battery_charge_kwh: 3.5, battery_discharge_kwh: 2.5, home_kwh: 7.5, car_kwh: 1.5,
      self_sufficiency_pct: 86.7,
    };
    await page.route("**/api/energy-distribution**", (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(FLOWS) }),
    );
    await page.goto("/");
    await openAdvanced(page);
    const card = page.getByTestId("energy-distribution");
    await expect(card).toBeVisible();
    await expect(page.getByTestId("sankey")).toBeVisible();
    await expect(page.getByTestId("band-s-h")).toBeVisible(); // a solar→home band
    await expect(page.getByTestId("band-s-c")).toBeVisible(); // solar→car band (the new sink)
    await expect(page.getByTestId("dist-selfsuff")).toContainText("87%");
    // Day navigation: starts at Today (next disabled); stepping back enables it.
    await expect(page.getByTestId("dist-day")).toHaveText("Today");
    await expect(page.getByTestId("dist-next")).toBeDisabled();
    await page.getByTestId("dist-prev").click();
    await expect(page.getByTestId("dist-day")).toHaveText("Yesterday");
    await expect(page.getByTestId("dist-next")).toBeEnabled();
  });

  test("the energy-distribution card shows an empty state for a day with no data", async ({
    page,
  }) => {
    await page.route("**/api/energy-distribution**", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({ date: "2026-06-28", has_data: false, partial: false,
          solar_to_home: 0, solar_to_battery: 0, solar_to_grid: 0, grid_to_home: 0,
          grid_to_battery: 0, battery_to_home: 0, solar_kwh: 0, grid_import_kwh: 0,
          grid_export_kwh: 0, battery_charge_kwh: 0, battery_discharge_kwh: 0, home_kwh: 0,
          self_sufficiency_pct: null }),
      }),
    );
    await page.goto("/");
    await openAdvanced(page);
    await expect(page.getByTestId("dist-empty")).toBeVisible();
    await expect(page.getByTestId("sankey")).toHaveCount(0);
  });

  test("shows tonight's charge target with an explanation", async ({ page }) => {
    await page.goto("/");
    await openAdvanced(page);
    const cn = page.getByTestId("charge-need");
    await expect(cn).toBeVisible();
    await expect(cn).toContainText("Laaddoel voor vannacht");
    // MockSource SoC 55% vs default target ~84% -> a non-empty, explanatory reason.
    await expect(page.getByTestId("charge-need-reason")).not.toHaveText("");
    await expect(page.getByTestId("charge-need-status")).toBeVisible();
  });

  test("shows per-signal freshness chips", async ({ page }) => {
    await page.goto("/");
    await openAdvanced(page);
    const fr = page.getByTestId("freshness");
    await expect(fr).toBeVisible();
    await expect(fr).toContainText("P1-meter: actueel");
  });

  // Issue #79 / B-38 — consumer device-health strip + Demo / Deels verouderd labels.
  test("device health: mock shows Demo; forecast stale shows Deels verouderd on the strip", async ({
    page,
  }) => {
    await page.goto("/");
    await expect(page.getByTestId("data-source")).toHaveCount(0);
    await expect(page.getByTestId("run-mode-badge")).toHaveText("Demo · Je bedient geen apparaten");
    await expect(page.getByTestId("device-health")).toBeVisible();
    await expect(page.getByTestId("device-health")).toHaveAttribute("data-quiet", "false");
    await expect(page.getByTestId("device-health-summary")).toContainText("Demo");
    await expect(page.getByTestId("device-health-battery")).toBeVisible();
    await expect(page.getByTestId("device-health-grid")).toBeVisible();
    await expect(page.getByTestId("device-health-prices")).toBeVisible();
    await expect(page.getByTestId("device-health-forecast")).toBeVisible();

    // Deels verouderd on the strip (non-critical forecast) — header badge stays §8.11.
    const forecastStale = await mockRoute(page, "**/api/dashboard", async (route) => {
      const response = await route.fetch();
      const dashboard = await response.json();
      await route.fulfill({
        response,
        json: {
          ...dashboard,
          freshness: { ...dashboard.freshness, forecast: "stale" },
          device_health: {
            ...(dashboard.device_health ?? {}),
            sources: (dashboard.device_health?.sources ?? []).map(
              (s: { key: string; state: string }) =>
                s.key === "forecast" ? { ...s, state: "stale", updated_hhmm: "08:00" } : s,
            ),
            summary: {
              badge: "partially_stale",
              label: "Deels verouderd",
              detail: "zonvoorspelling van 08:00",
              severity: "warning",
            },
          },
        },
      });
    });
    await page.reload();
    await expect(page.getByTestId("device-health")).toHaveAttribute("data-quiet", "false");
    await expect(page.getByTestId("device-health-summary")).toContainText("Deels verouderd");
    await expect(page.getByTestId("device-health-forecast")).toHaveAttribute("data-state", "stale");
    forecastStale.assertRequested();
  });

  // B-94: healthy DeviceHealth collapses; outcome-tile timestamps only when stale.
  test("device health: healthy collapses to quiet line; tiles omit Updated when fresh", async ({
    page,
  }) => {
    const healthy = await mockRoute(page, "**/api/dashboard", async (route) => {
      const response = await route.fetch();
      const dashboard = await response.json();
      const sources = ["battery", "grid", "prices", "forecast"].map((key) => ({
        key,
        label: key,
        state: "fresh",
        updated_hhmm: "12:00",
      }));
      await route.fulfill({
        response,
        json: {
          ...dashboard,
          status: { ...dashboard.status, dev_mode: "live", dry_run: true },
          freshness: {
            battery: "fresh",
            grid: "fresh",
            prices: "fresh",
            forecast: "fresh",
          },
          device_health: {
            sources,
            battery_reachable: true,
            forecast_age_seconds: 120,
            summary: {
              badge: "current",
              label: "Alles actueel",
              detail: "Batterij, P1-meter, prijzen en zonvoorspelling zijn bijgewerkt.",
              severity: "ok",
            },
          },
        },
      });
    });
    await page.goto("/");
    await expect(page.getByTestId("device-health")).toBeVisible();
    await expect(page.getByTestId("device-health")).toHaveAttribute("data-quiet", "true");
    await expect(page.getByTestId("device-health-summary")).toContainText("Alles actueel");
    await expect(page.getByTestId("device-health-quiet")).toBeVisible();
    // Four-source grid stays closed until the quiet disclosure is opened.
    await expect(page.getByTestId("device-health-sources")).not.toBeVisible();
    await page.getByTestId("device-health-summary").click();
    await expect(page.getByTestId("device-health-sources")).toBeVisible();
    await expect(page.getByTestId("device-health-battery")).toBeVisible();
    for (const id of ["outcome-solar-score", "outcome-soc", "outcome-savings", "outcome-grid-import"]) {
      await expect(page.getByTestId(id)).not.toContainText("Bijgewerkt");
      await expect(page.getByTestId(id)).not.toContainText("Updated");
    }
    healthy.assertRequested();
  });

  test("device health: stale P1 keeps unsafe header badge (Gepauzeerd — zelfgebruik)", async ({
    page,
  }) => {
    const gridStale = await mockRoute(page, "**/api/dashboard", async (route) => {
      const response = await route.fetch();
      const dashboard = await response.json();
      await route.fulfill({
        response,
        json: {
          ...dashboard,
          freshness: { ...dashboard.freshness, grid: "stale" },
          alerts: {
            ...(dashboard.alerts ?? {}),
            data_quality: "unsafe",
            alerts: dashboard.alerts?.alerts ?? [],
          },
        },
      });
    });
    await page.goto("/");
    await expect(page.getByTestId("data-quality")).toContainText("Gepauzeerd — zelfgebruik");
    gridStale.assertRequested();
  });

  test("System tab shows the readiness checks", async ({ page }) => {
    await page.route("**/api/incidents", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({
          incidents: {
            total: 2, by_type: { cluster_mismatch: 1, command_failed: 1 },
            by_type_last_7_days: { cluster_mismatch: 1, command_failed: 1 },
            by_day: { "2026-06-28": 2 }, most_recent: "2026-06-28T18:00:00+00:00",
            last_7_days: 2,
          },
        }),
      }),
    );
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("manage-tab-system").click();
    await expect(page.getByTestId("system")).toBeVisible();
    await expect(page.getByTestId("checks")).toBeVisible();
    // Fully wired mock backend -> history store reachable, battery probed, and the auth row is
    // identity-aware (the e2e app server wires the identity store, so every request requires a
    // signed-in user or an access token — the row reports that truthful state at OK).
    await expect(page.getByTestId("check-history_store")).toContainText("reachable");
    await expect(page.getByTestId("check-battery")).toBeVisible();
    await expect(page.getByTestId("check-auth")).toContainText("identity auth active");
    // Per-signal live sensor checks (the "senses"): mock backend reports all signals fresh.
    await expect(page.getByTestId("check-sensor.grid")).toContainText("fresh");
    await expect(page.getByTestId("system-overall")).toBeVisible();
    // Control-incident rollup (mocked): 2 incidents in the last 7 days, broken down by type.
    await expect(page.getByTestId("incidents")).toBeVisible();
    await expect(page.getByTestId("incidents")).toContainText("2 incidents in the last 7 days");
    await expect(page.getByTestId("incident-types")).toContainText("Cluster mismatch");
    await expect(page.getByTestId("incident-types")).toContainText("Command failed");
    // Export links present with the right download hrefs.
    await expect(page.getByTestId("export-package")).toHaveAttribute(
      "href",
      "/api/export/package",
    );
    await expect(page.getByTestId("export-raw")).toHaveAttribute(
      "href",
      "/api/export?kind=raw&format=csv",
    );
    await expect(page.getByTestId("export-derived")).toBeVisible();
    await expect(page.getByTestId("export-replay")).toHaveAttribute("href", "/api/replay");
    // Dashboard panels hidden while on the System view.
    await expect(page.getByTestId("plan-story")).toHaveCount(0);
  });

  // Trust-bug regression: the headline ("N incidents in the last 7 days") and the by-type
  // breakdown must describe the SAME window. The full-window `by_type` (which can span months —
  // the export manifest's rollup) must never leak into this panel's breakdown, even though it's
  // present in the payload for the export.
  test("System tab's incident breakdown matches the 7-day headline, not the full audit window", async ({
    page,
  }) => {
    await page.route("**/api/incidents", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({
          incidents: {
            total: 28, last_7_days: 15,
            // Full window (e.g. months of audit history) — sums to 28, must NOT appear here.
            by_type: { cluster_mismatch: 20, command_failed: 8 },
            // Same trailing 7 days as `last_7_days` — sums to 15, must be what's shown.
            by_type_last_7_days: { cluster_mismatch: 10, command_failed: 5 },
            by_day: {}, most_recent: "2026-06-28T18:00:00+00:00",
          },
        }),
      }),
    );
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("manage-tab-system").click();
    const incidents = page.getByTestId("incidents");
    await expect(incidents).toContainText("15 incidents in the last 7 days");
    const types = page.getByTestId("incident-types");
    await expect(types).toContainText("10");
    await expect(types).toContainText("5");
    await expect(types).not.toContainText("20");
    await expect(types).not.toContainText("28");
    // The windowed by-type rows sum to the SAME 15 the headline says — no more trust bug.
  });

  // Production feedback ("don't know what action I need to take here"): every incident TYPE gets a
  // short "what to do" line under its count row (B-37 parity) — one per type covered by
  // INCIDENT_TYPE_LABEL/INCIDENT_TYPE_ACTION in labels.ts.
  test("Incidents panel shows a what-to-do action line per incident type present (mocked)", async ({
    page,
  }) => {
    await page.route("**/api/incidents", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({
          incidents: {
            total: 4, last_7_days: 4,
            by_type: { command_failed: 1, cluster_mismatch: 1, fallback: 1, revert: 1 },
            by_type_last_7_days: { command_failed: 1, cluster_mismatch: 1, fallback: 1, revert: 1 },
            by_day: { "2026-06-28": 4 }, most_recent: "2026-06-28T18:00:00+00:00",
          },
        }),
      }),
    );
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("manage-tab-system").click();
    await expect(page.getByTestId("incident-type-action-command_failed")).toContainText(
      "check the Indevolt gateway's power/network",
    );
    await expect(page.getByTestId("incident-type-action-cluster_mismatch")).toContainText(
      "power-cycle it",
    );
    // fallback/revert: honest "EMS protected itself" copy, never inventing a fix to chase.
    await expect(page.getByTestId("incident-type-action-fallback")).toContainText(
      "no action needed unless this keeps recurring",
    );
    await expect(page.getByTestId("incident-type-action-revert")).toContainText(
      "own safe mode to protect your home",
    );
    // Muted, one line each — never the alarming warn-amber used for readiness checks.
    for (const type of ["command_failed", "cluster_mismatch", "fallback", "revert"]) {
      await expect(
        page.getByTestId(`incident-type-action-${type}`),
      ).toHaveClass(/incident-type-action/);
    }
  });

  test("Incidents panel renders an action line only for the types actually present (mocked)", async ({
    page,
  }) => {
    await page.route("**/api/incidents", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({
          incidents: {
            total: 1, last_7_days: 1,
            by_type: { command_failed: 1 },
            by_type_last_7_days: { command_failed: 1 },
            by_day: { "2026-06-28": 1 }, most_recent: "2026-06-28T18:00:00+00:00",
          },
        }),
      }),
    );
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("manage-tab-system").click();
    await expect(page.getByTestId("incident-type-action-command_failed")).toBeVisible();
    await expect(page.getByTestId("incident-type-action-cluster_mismatch")).toHaveCount(0);
    await expect(page.getByTestId("incident-type-action-fallback")).toHaveCount(0);
    await expect(page.getByTestId("incident-type-action-revert")).toHaveCount(0);
  });

  test("the Chat tab shows the assistant, off until AI is enabled", async ({ page }) => {
    await page.goto("/");
    await page.getByTestId("nav-chat").click();
    await expect(page.getByTestId("chat")).toBeVisible();
    // The mock backend has AI off by default → the chat shows the enable-in-Settings hint.
    await expect(page.getByTestId("chat-disabled")).toBeVisible();
  });

  test("grounded FAQ answers work even with AI off", async ({ page }) => {
    await page.goto("/");
    await page.getByTestId("nav-chat").click();
    await expect(page.getByTestId("faq")).toBeVisible();
    // Clicking a question reveals a deterministic answer (no AI needed).
    await page.getByTestId("faq-battery_safe").click();
    await expect(page.getByTestId("faq-answer-battery_safe")).toBeVisible();
  });

  test("System tab groups checks with a readiness sentence", async ({ page }) => {
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("manage-tab-system").click();
    await expect(page.getByTestId("system-readiness")).toBeVisible();
    await expect(page.getByTestId("check-group-Battery & control")).toBeVisible();
  });

  // S5 (security review): open writes are benign only while EMS is WATCHING. Once control is
  // ARMED (operational — run-mode reads "dry-run off") and no token is set, the Write-protection
  // row must escalate from OK to a warning naming the risk.
  test("Write-protection row warns when control is armed AND writes are open", async ({ page }) => {
    await page.route("**/api/diagnostics", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify(diagnosticsFixture({
          checks: [
            { key: "mode", label: "Run mode", status: "ok", detail: "live, dry-run off" },
            { key: "history_store", label: "History store", status: "ok", detail: "reachable" },
            { key: "battery", label: "Battery driver", status: "ok", detail: "probed; P1 paired" },
            { key: "data_quality", label: "Data quality", status: "ok", detail: "complete" },
            { key: "auth", label: "Write protection", status: "ok", detail: "open — set a token" },
          ],
        })),
      }),
    );
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("manage-tab-system").click();
    const authRow = page.getByTestId("check-auth");
    await expect(authRow.locator(".check-status")).toHaveAttribute("data-status", "warn");
    await expect(authRow).toContainText(
      "writes are open and battery control is armed — set a Web access token",
    );
  });

  // The reassuring counterpart: while EMS is WATCHING (dry-run on), open writes stay OK — no scary
  // warning on the common, intended observe-only install.
  test("Write-protection row stays OK when watching-only and writes are open", async ({ page }) => {
    await page.route("**/api/diagnostics", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify(diagnosticsFixture({
          checks: [
            { key: "mode", label: "Run mode", status: "ok", detail: "mock, dry-run on" },
            { key: "history_store", label: "History store", status: "ok", detail: "reachable" },
            { key: "auth", label: "Write protection", status: "ok", detail: "open — set a token" },
          ],
        })),
      }),
    );
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("manage-tab-system").click();
    const authRow = page.getByTestId("check-auth");
    await expect(authRow.locator(".check-status")).toHaveAttribute("data-status", "ok");
    await expect(authRow).toContainText("open");
  });

  // feat/ux-batch-3: the "Planning intelligence" row — the scenario/ML layer is built but not
  // wired into the live path. Muted/unknown styling, links nowhere.
  test("Model health panel shows the muted Planning intelligence row (mocked)", async ({ page }) => {
    await page.route("**/api/accuracy", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json", body: JSON.stringify(accuracyFixture()),
      }),
    );
    await page.route("**/api/intelligence", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({
          state: "not_active", last_evaluated_at: null, last_result: null,
          reason:
            "The scenario/ML intelligence layer is built but not wired into the live path; the " +
            "dependable deterministic planner produced this plan.",
        }),
      }),
    );
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("manage-tab-system").click();
    const row = page.getByTestId("health-planning-intelligence");
    await expect(row).toBeVisible();
    await expect(row).toContainText("Planning intelligence");
    await expect(page.getByTestId("planning-intelligence-note")).toContainText(
      "not active; the dependable baseline plans today",
    );
    // Muted, unknown-style dot — the same visual language as "still collecting evidence" rows.
    await expect(row.locator(".dot-unknown")).toBeVisible();
    // Links nowhere: no anchor/button inside the row.
    await expect(row.locator("a, button")).toHaveCount(0);
  });

  // B-76: Model and optimization health — synthesized ok/warn/unknown verdict per accuracy track.
  test("Model health panel shows OK rows with headline numbers and the ops rows (mocked)", async ({
    page,
  }) => {
    await page.route("**/api/diagnostics", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify(diagnosticsFixture({
          storage: {
            backup: {
              last_backup_ts: "2026-07-10T08:00:00+00:00", last_backup_ok: true,
              last_backup_size: 123456, backups_kept: 3,
            },
          },
          recorder: {
            last_success_at: new Date().toISOString(), consecutive_failures: 0,
            last_error: null, clamped_samples: 3,
          },
        })),
      }),
    );
    await page.route("**/api/accuracy", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json", body: JSON.stringify(accuracyFixture()),
      }),
    );
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("manage-tab-system").click();
    await expect(page.getByTestId("model-health")).toBeVisible();

    // Each row shows a status DOT plus a plain-language STATUS TEXT (never colour-only).
    await expect(page.getByTestId("health-solar")).toContainText("Working well");
    await expect(page.getByTestId("health-solar")).toContainText("-12");
    await expect(page.getByTestId("health-load")).toContainText("Working well");
    await expect(page.getByTestId("health-load")).toContainText("8");
    await expect(page.getByTestId("health-plan_execution")).toContainText("Working well");
    await expect(page.getByTestId("model-health-summary")).toContainText(
      "Recent forecasts and plans are tracking well",
    );
    await expect(page.getByTestId("health-plan_execution")).toContainText("92");
    // Nothing to flag -> no warn notes anywhere.
    await expect(page.locator('[data-testid^="health-note-"]')).toHaveCount(0);

    // The two ops rows, reusing the diagnostics data already fetched on this page.
    await expect(page.getByTestId("health-backups")).toContainText("ok");
    await expect(page.getByTestId("health-clamped-samples")).toContainText("3");

    await expect(page.getByTestId("model-health")).toContainText(
      "Detailed measurements are available in the export package.",
    );
  });

  test("the solar action names the advisor's suggested setting when it has one", async ({
    page,
  }) => {
    await page.route("**/api/accuracy", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({
          solar: { bias_w: 270.0, n_slots: 300 },
          solar_advice: { recommended_pct: 95, current_pct: 85 },
          load: null,
          plan_execution: null,
          health: { solar: "warn", load: "unknown", plan_execution: "unknown", notes: ["x"] },
        }),
      }),
    );
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("manage-tab-system").click();
    const action = page.getByTestId("health-action-solar");
    // The user's exact production question was "what setting should I adjust?" — the answer is
    // now IN the row: the suggested value, their current value, and where the Apply lives.
    await expect(action).toContainText("suggests 95% solar confidence");
    await expect(action).toContainText("you're at 85%");
    await expect(action).toContainText("Apply next to the Solar forecast confidence slider");
  });

  test("Model health panel shows a warn row with its plain-language note (mocked)", async ({
    page,
  }) => {
    await page.route("**/api/accuracy", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({
          solar: { bias_w: -300.0, n_slots: 300 },
          load: { mape_pct: 8.0, n_hours: 120 },
          plan_execution: null,
          health: {
            solar: "warn", load: "ok", plan_execution: "unknown",
            notes: ["Solar forecast bias is beyond 25% of typical output, or fewer than 60% of "
              + "readings landed inside its forecast band, over the last 14 days."],
          },
        }),
      }),
    );
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("manage-tab-system").click();
    await expect(page.getByTestId("model-health")).toBeVisible();

    // Sentence-case "Check", not the shouty "NEEDS A LOOK" chip.
    await expect(page.getByTestId("health-solar")).toContainText("Check");
    await expect(page.getByTestId("health-solar")).not.toContainText("Needs a look");
    // Primary line = plain verdict (bias_w = -300 -> over-predicted -> "ran hot"); the technical
    // threshold text moves to a title tooltip instead of appearing as visible wall-of-text.
    const solarNote = page.getByTestId("health-note-solar");
    await expect(solarNote).toContainText("Forecasts ran hot by ~300 W");
    await expect(solarNote).not.toContainText("beyond 25%");
    await expect(solarNote).toHaveAttribute("title", /beyond 25% of typical output/);
    // The new B-37 ACTION line: without an advisor suggestion yet, be honest about it —
    // no more "it suggests a calibrated setting" scavenger hunt (production feedback).
    await expect(page.getByTestId("health-action-solar")).toContainText(
      "needs a few more sunny days of evidence",
    );
    await expect(page.getByTestId("health-action-solar")).toContainText("Settings → Home battery → Planner");
    await expect(page.getByTestId("health-load")).toContainText("Working well");
    await expect(page.getByTestId("health-action-load")).toHaveCount(0); // only warn rows get one
    // The unmeasurable track reads as an honest, non-alarming empty state, not a false OK/warn.
    await expect(page.getByTestId("health-plan_execution")).toContainText("Still collecting evidence");
    await expect(page.getByTestId("health-note-plan_execution")).toHaveCount(0);
    await expect(page.getByTestId("health-action-plan_execution")).toHaveCount(0);
    await expect(page.getByTestId("model-health-summary")).toContainText(
      "safe planning continues",
    );
  });

  test("Model health panel: plan-execution and load warn rows show their B-37 action lines (mocked)", async ({
    page,
  }) => {
    await page.route("**/api/accuracy", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({
          solar: { bias_w: -12.0, n_slots: 300 },
          load: { mape_pct: 55.0, n_hours: 120 },
          plan_execution: { hit_rate_pct: 40.0, n_deadlines: 10 },
          health: {
            solar: "ok", load: "warn", plan_execution: "warn",
            notes: [
              "Household load has been harder to predict than a simple weekly baseline lately.",
              "The plan has been missing its SoC-by-deadline targets more than expected.",
            ],
          },
        }),
      }),
    );
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("manage-tab-system").click();
    await expect(page.getByTestId("model-health")).toBeVisible();

    // Load: no dial to tune, so the action stays in "collecting evidence" register, not a command.
    await expect(page.getByTestId("health-load")).toContainText("Check");
    await expect(page.getByTestId("health-action-load")).toContainText(
      "more weeks of your routine are recorded",
    );
    // Plan-execution: points at a concrete place to look.
    await expect(page.getByTestId("health-plan_execution")).toContainText("Check");
    await expect(page.getByTestId("health-action-plan_execution")).toContainText("Audit log");
  });

  // Production feedback ("don't know what action I need to take here"): the destination phrase in
  // each warn-row action line is a real, clickable link now — not just plain text naming a place to
  // go. Clicking navigates straight to that Manage sub-tab.
  test("the solar action's link navigates to Manage → Settings, deep-linked to Planner (mocked)", async ({
    page,
  }) => {
    await page.route("**/api/accuracy", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify(accuracyFixture({
          solar: "warn", load: "ok", plan_execution: "ok",
          notes: ["Solar forecast bias is beyond 25% of typical output over the last 14 days."],
        })),
      }),
    );
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("manage-tab-system").click();
    const link = page.getByTestId("health-action-link-solar");
    await expect(link).toBeVisible();
    await expect(link).toHaveText("Settings → Home battery → Planner");
    // The sentence around the link is preserved — only the destination phrase is clickable.
    // (No solar_advice in this mock → the honest needs-more-evidence wording.)
    await expect(page.getByTestId("health-action-solar")).toContainText(
      "needs a few more sunny days of evidence",
    );
    await link.click();
    await expect(page.getByTestId("settings")).toBeVisible();
    await expect(page.getByTestId("system")).toHaveCount(0);
    // The deep-link lands straight on the Planner section (not just the Settings tab in general) —
    // its own nav item is active and one of its real fields is already on screen.
    await expect(page.getByTestId("topic-storage")).toHaveAttribute("aria-current", "page");
    await expect(page.getByTestId("field-planner.solar_confidence")).toBeVisible();
  });

  test("the plan-execution action's link navigates to the Audit sub-tab (mocked)", async ({
    page,
  }) => {
    await page.route("**/api/accuracy", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify(accuracyFixture({
          solar: "ok", load: "ok", plan_execution: "warn",
          notes: ["The plan has been missing its SoC-by-deadline targets more than expected."],
        })),
      }),
    );
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("manage-tab-system").click();
    const link = page.getByTestId("health-action-link-plan_execution");
    await expect(link).toBeVisible();
    await expect(link).toHaveText("Audit log");
    await link.click();
    await expect(page.getByTestId("audit")).toBeVisible();
    await expect(page).toHaveURL(/#manage\/audit$/);
    await expect(page.getByTestId("system")).toHaveCount(0);
  });

  // The load row has nowhere to send you ("no dial to tune") — its action line must stay plain
  // text, never grow a link of its own.
  test("the load action never renders a link (mocked)", async ({ page }) => {
    await page.route("**/api/accuracy", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify(accuracyFixture({
          solar: "ok", load: "warn", plan_execution: "ok",
          notes: ["Household load has been harder to predict than a simple weekly baseline lately."],
        })),
      }),
    );
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("manage-tab-system").click();
    await expect(page.getByTestId("health-action-load")).toBeVisible();
    await expect(page.getByTestId("health-action-link-load")).toHaveCount(0);
  });

  // Production feedback: "One part of the picture needs a look" was rendered above TWO flagged
  // rows — the sentence must count the warn rows, not hardcode "One".
  test("Model health headline says 'One part' for exactly one flagged row (mocked)", async ({
    page,
  }) => {
    await page.route("**/api/accuracy", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify(accuracyFixture({
          solar: "warn", load: "ok", plan_execution: "ok",
          notes: ["Solar forecast bias is beyond 25% of typical output over the last 14 days."],
        })),
      }),
    );
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("manage-tab-system").click();
    await expect(page.getByTestId("model-health-summary")).toHaveText(
      "One part of the picture needs a look; safe planning continues in the meantime.",
    );
  });

  test("Model health headline says 'Two parts ... need' for exactly two flagged rows (mocked)", async ({
    page,
  }) => {
    await page.route("**/api/accuracy", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify(accuracyFixture({
          solar: "warn", load: "warn", plan_execution: "ok",
          notes: [
            "Solar forecast bias is beyond 25% of typical output over the last 14 days.",
            "Household load has been harder to predict than a simple weekly baseline lately.",
          ],
        })),
      }),
    );
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("manage-tab-system").click();
    await expect(page.getByTestId("model-health-summary")).toHaveText(
      "Two parts of the picture need a look; safe planning continues in the meantime.",
    );
  });

  test("Model health headline says 'Three parts ... need' when every row is flagged (mocked)", async ({
    page,
  }) => {
    await page.route("**/api/accuracy", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify(accuracyFixture({
          solar: "warn", load: "warn", plan_execution: "warn",
          notes: ["note one", "note two", "note three"],
        })),
      }),
    );
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("manage-tab-system").click();
    await expect(page.getByTestId("model-health-summary")).toHaveText(
      "Three parts of the picture need a look; safe planning continues in the meantime.",
    );
  });

  test("Model health panel's empty state reads 'still collecting evidence', never alarming (mocked)", async ({
    page,
  }) => {
    await page.route("**/api/accuracy", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({
          solar: { bias_w: null, n_slots: 0 },
          load: null,
          plan_execution: null,
          health: { solar: "unknown", load: "unknown", plan_execution: "unknown", notes: [] },
        }),
      }),
    );
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("manage-tab-system").click();
    await expect(page.getByTestId("model-health")).toBeVisible();

    for (const row of ["health-solar", "health-load", "health-plan_execution"]) {
      await expect(page.getByTestId(row)).toContainText("Still collecting evidence");
    }
    await expect(page.locator('[data-testid^="health-note-"]')).toHaveCount(0);
    await expect(page.locator('[data-testid^="health-action-"]')).toHaveCount(0);
    // Never a false-positive OK or an alarming warn word when there's no evidence yet.
    await expect(page.getByTestId("model-health")).not.toContainText("Needs a look");
    await expect(page.getByTestId("model-health")).not.toContainText("Check");
  });

  test("Model health panel's backups row nudges toward tonight's maintenance when never run (mocked)", async ({
    page,
  }) => {
    // diagnosticsFixture() defaults to last_backup_ts: null (never run).
    await page.route("**/api/diagnostics", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json", body: JSON.stringify(diagnosticsFixture()),
      }),
    );
    await page.route("**/api/accuracy", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json", body: JSON.stringify(accuracyFixture()),
      }),
    );
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("manage-tab-system").click();
    await expect(page.getByTestId("health-backups")).toContainText("No backup has run yet");
    await expect(page.getByTestId("health-backups")).toContainText(
      "first run happens with tonight's maintenance (~03:00)",
    );
  });

  test("the chat answers a question when AI is enabled (mocked)", async ({ page }) => {
    await page.route("**/api/explainer", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({ mode: "external_llm", active: true, language: "English" }),
      }),
    );
    await page.route("**/api/chat", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({ answer: "Your battery is full and running the house.", source: "external_llm" }),
      }),
    );
    await page.goto("/");
    await page.getByTestId("nav-chat").click();
    await expect(page.getByTestId("chat-input")).toBeVisible();
    await page.getByTestId("chat-input").fill("why isn't it charging?");
    await page.getByTestId("chat-send").click();
    await expect(page.getByTestId("chat-log")).toContainText("running the house");
  });

  test("the Audit tab shows the change log", async ({ page }) => {
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("manage-tab-audit").click();
    await expect(page.getByTestId("audit")).toBeVisible();
    await expect(page.getByTestId("audit")).toContainText("Wijzigingslog");
    await expect(page.getByTestId("audit-filter")).toBeVisible();
  });

  test("the audit log renders decision + config entries (mocked)", async ({ page }) => {
    await page.route("**/api/audit**", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({
          entries: [
            { id: 2, ts: "2026-06-28T18:00:00+00:00", category: "battery_decision",
              summary: "Would set battery to charge — cheap window", detail: {} },
            { id: 1, ts: "2026-06-28T17:00:00+00:00", category: "config_change",
              summary: "Changed 1 setting(s): battery.min_reserve_soc", detail: {} },
          ],
        }),
      }),
    );
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("manage-tab-audit").click();
    await expect(page.getByTestId("audit-list")).toContainText("Would set battery to charge");
    await expect(page.getByTestId("audit-list")).toContainText("Changed 1 setting");
  });

  test("the audit filter offers an AI checks option and requests that category", async ({ page }) => {
    await page.route("**/api/audit**", (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ entries: [] }) }),
    );
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("manage-tab-audit").click();
    const filter = page.getByTestId("audit-filter");
    await expect(filter.locator('option[value="ai_validation"]')).toHaveText("AI-controles");
    const [req] = await Promise.all([
      page.waitForRequest("**/api/audit?limit=200&category=ai_validation"),
      filter.selectOption("ai_validation"),
    ]);
    expect(req.url()).toContain("category=ai_validation");
  });

  test("the AI second-opinion card is hidden when AI is off", async ({ page }) => {
    await page.goto("/");
    await openMore(page);
    await expect(page.getByTestId("plan-story")).toBeVisible();
    // Even inside Advanced, the card renders nothing while AI is off.
    await openAdvanced(page);
    await expect(page.getByTestId("ai-validation")).toHaveCount(0);
  });

  test("the AI second-opinion card shows a review when enabled (mocked)", async ({ page }) => {
    await page.route("**/api/ai/validation", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({
          latest: { text: "The plan looks sound — charging cheap and covering the peak.",
            ts: "2026-06-28T18:00:00+00:00", source: "external_llm" },
          active: true,
        }),
      }),
    );
    await page.goto("/");
    await openAdvanced(page);
    await expect(page.getByTestId("ai-validation-text")).toContainText("plan looks sound");
    await expect(page.getByTestId("ai-check")).toBeVisible();
  });

  test("the car card is absent when the EV feature is off", async ({ page }) => {
    await page.route("**/api/car/plan", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({ enabled: false, plan: null, soc: null }),
      }),
    );
    await page.goto("/");
    await openMore(page);
    await expect(page.getByTestId("plan-story")).toBeVisible();
    await expect(page.getByTestId("car-card")).toHaveCount(0);
    // B-102: empty Car nest stays hidden when compact CarCard returns null.
    await expect(page.getByTestId("home-more-car")).not.toBeVisible();
  });

  test("the car card asks for the car's charge level when there's no SoC anchor yet", async ({ page }) => {
    await page.route("**/api/car/plan", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({ enabled: true, plan: null, soc: null, needs_anchor: true }),
      }),
    );
    await page.route("**/api/car/soc", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({
          soc: {
            soc_pct: 55, anchor_pct: 55, anchor_ts: new Date().toISOString(),
            added_kwh: 0, sessions_since_anchor: 0, age_hours: 0, stale: false,
          },
        }),
      }),
    );
    await page.goto("/");
    await openMoreNest(page, "car");
    const card = page.getByTestId("car-card");
    await expect(card).toBeVisible();
    await expect(card).toContainText("What's the car's charge now?");
    // A styled range slider (0-100, step 5), not a bare number spinner — targeted by its slider
    // role, with a live "N%" read-out beside it.
    const slider = page.getByRole("slider", { name: "Car charge level (%)" });
    await expect(slider).toHaveAttribute("type", "range");
    await expect(slider).toHaveAttribute("min", "0");
    await expect(slider).toHaveAttribute("max", "100");
    await expect(slider).toHaveAttribute("step", "5");
    await slider.fill("55");
    await expect(page.getByTestId("car-anchor-form")).toContainText("55%");
    const [req] = await Promise.all([
      page.waitForRequest("**/api/car/soc"),
      page.getByTestId("car-soc-set").click(),
    ]);
    expect(JSON.parse(req.postData() || "{}")).toEqual({ pct: 55 });
  });

  test("the car card explains manual-only SoC when no EV meter is configured", async ({ page }) => {
    await page.route("**/api/car/plan", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({
          enabled: true,
          car_meter_configured: false,
          plan: null,
          soc: null,
          needs_anchor: true,
        }),
      }),
    );
    await page.goto("/");
    await openMoreNest(page, "car");
    await expect(page.getByTestId("car-meter-missing")).toContainText("No EV meter");
    await expect(page.getByTestId("car-meter-missing")).toContainText("after driving or charging");
  });

  test("the car card explains manual-only SoC in the needs-schedule state too", async ({ page }) => {
    // Parity: the no-EV-meter warning must also show when a schedule is missing (not only in the
    // needs-anchor state), matching the iOS card which shows it in every enabled state.
    await page.route("**/api/car/plan", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({
          enabled: true,
          car_meter_configured: false,
          plan: null,
          soc: { pct: 55, source: "manual" },
          needs_schedule: true,
        }),
      }),
    );
    await page.goto("/");
    await openMoreNest(page, "car");
    await expect(page.getByTestId("car-meter-missing")).toContainText("No EV meter");
    await expect(page.getByTestId("car-schedule-link")).toBeVisible();
  });

  test("the Car view shows the full plan (SoC, advice, windows, timeline)", async ({ page }) => {
    // Slot/deadline times are anchored to "now" (floored to the 15-min grid, matching the
    // card's own timeline math) so the mocked plan lands inside the card's 48h window regardless
    // of when the suite happens to run.
    const floor15 = (ms: number) => Math.floor(ms / (15 * 60000)) * (15 * 60000);
    const now = Date.now();
    const s1 = floor15(now + 2 * 3600000);
    const s2 = s1 + 15 * 60000;
    const deadlineIso = new Date(floor15(now + 20 * 3600000)).toISOString();

    await page.route("**/api/car/plan", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({
          enabled: true,
          car_meter_configured: true,
          soc: {
            soc_pct: 42.3, anchor_pct: 40, anchor_ts: new Date(now - 80 * 3600000).toISOString(),
            added_kwh: 1.2, sessions_since_anchor: 1, age_hours: 80, stale: true,
          },
          plan: {
            soc: 42.3,
            deadlines: [
              { ready_by: deadlineIso, min_pct: 80, required_kwh: 3.33, planned_kwh: 3.33,
                pending_kwh: 0, shortfall_kwh: 0, already_met: false, feasible: true },
            ],
            slots: [
              { start: new Date(s1).toISOString(), kw: 7.4, ac_kwh: 1.85, battery_kwh: 1.67,
                eur_per_kwh_effective: 0.18, est_cost_eur: 0.33, solar_surplus: false,
                for_deadline: deadlineIso },
              { start: new Date(s2).toISOString(), kw: 7.4, ac_kwh: 1.85, battery_kwh: 1.67,
                eur_per_kwh_effective: 0.05, est_cost_eur: 0.09, solar_surplus: true,
                for_deadline: deadlineIso },
            ],
            windows: [
              { start: new Date(s1).toISOString(), end: new Date(s2 + 15 * 60000).toISOString(),
                ac_kwh: 3.7, battery_kwh: 3.33, est_cost_eur: 0.42, solar_share_pct: 50,
                reason: "Cheapest slots to reach 80%." },
            ],
            advice: "Plug in this afternoon to reach 80% by tomorrow.",
            negative_price_hint:
              "Prices go negative Tue 13:00–14:30 — you would be PAID to top up beyond the " +
              "weekly minimum.",
            total_est_cost_eur: 0.42, total_planned_kwh: 3.33,
          },
        }),
      }),
    );
    await page.goto("/");
    // The full plan (windows + 48h timeline) lives in the dedicated Car view; the dashboard shows
    // only the compact card (SoC + deadline + advice + "Open Car →").
    await page.getByTestId("nav-car").click();
    const card = page.getByTestId("car-card");
    await expect(card).toBeVisible();
    await expect(page.getByTestId("car-soc-value")).toHaveText("42.3%");
    await expect(page.getByTestId("car-soc-stale")).toBeVisible();
    await expect(page.getByTestId("car-next-deadline")).toContainText("≥80%");
    await expect(page.getByTestId("car-advice")).toContainText("Plug in this afternoon");
    await expect(page.getByTestId("car-negative-price-hint")).toContainText(
      "Prices go negative Tue 13:00–14:30",
    );
    await expect(page.getByTestId("car-window-row").first()).toContainText("3.3 kWh");
    await expect(page.getByTestId("car-window-row").first()).toContainText("50% sun");
    // The 48h strip is always the full 192-cell grid; allocated slots are overlaid on it, a solar
    // slot distinguished from a plain one by class (each also carries a title/tooltip — never
    // color alone).
    await expect(page.getByTestId("car-timeline-cell")).toHaveCount(192);
    await expect(page.locator(".car-cell-solar")).toHaveCount(1);
    await expect(page.locator(".car-cell-fill")).toHaveCount(1);
  });

  test("the demo home shows a persistent nudge into real onboarding that dismisses", async ({
    page,
  }) => {
    // The mock backend runs on simulated data (home_state.simulated = true) → the demo CTA shows.
    await page.goto("/");
    const cta = page.getByTestId("demo-cta");
    await expect(cta).toBeVisible();
    await expect(page.getByTestId("run-mode-badge")).toHaveText("Demo · Je bedient geen apparaten");
    await expect(page.getByTestId("alert-dry_run_active")).toHaveCount(0);
    await expect(page.getByTestId("demo-cta-link")).toHaveText("Gebruik mijn echte huis →");
    // The link opens Manage → Settings (which lands on the Connection section by default).
    await page.getByTestId("demo-cta-link").click();
    await expect(page.getByTestId("nav-manage")).toHaveClass(/nav-active/);
    await expect(page.getByTestId("settings")).toBeVisible();
    // Back to the dashboard: still there (dismiss is per-session, not per-navigation).
    await page.getByTestId("nav-dashboard").click();
    await expect(page.getByTestId("demo-cta")).toBeVisible();
    // Dismiss → gone for the session.
    await page.getByTestId("demo-cta-dismiss").click();
    await expect(page.getByTestId("demo-cta")).toHaveCount(0);
    // Still gone after navigating away and back (sessionStorage holds within the session).
    await page.getByTestId("nav-insights").click();
    await page.getByTestId("nav-dashboard").click();
    await expect(page.getByTestId("demo-cta")).toHaveCount(0);
  });

  test("the dashboard shows four outcome tiles for today so far", async ({ page }) => {
    const dashboardMock = await mockRoute(page, "**/api/dashboard", async (route) => {
      const response = await route.fetch();
      const dashboard = await response.json();
      await route.fulfill({
        response,
        json: { ...dashboard, status: { ...dashboard.status, soc_pct: 60 } },
      });
    });
    const reportMock = await mockRoute(page, "**/api/report?period=day", (route) =>
      route.fulfill({
        contentType: "application/json",
        body: JSON.stringify({
          partial: true,
          flows: { has_data: true, home_kwh: 5.1, grid_import_kwh: 3.2, solar_self_consumption_pct: 91 },
          scores: [
            {
              key: "self_consumption",
              label: "Solar score",
              value: 91,
              explanation: "Most solar was used at home.",
            },
          ],
        }),
      }),
    );
    const financeMock = await mockRoute(page, "**/api/finance?period=day&date=*", (route) =>
      route.fulfill({
        contentType: "application/json",
        body: JSON.stringify({ totals: { saved_eur: 2.84 } }),
      }),
    );

    await page.goto("/");

    await expect(page.getByTestId("outcome-tiles")).toBeVisible();
    await expect(page.getByTestId("outcome-solar-score")).toContainText("91");
    await expect(page.getByTestId("outcome-soc")).toContainText("60%");
    await expect(page.getByTestId("outcome-savings")).toContainText("€\u00a02,84");
    await expect(page.getByTestId("outcome-grid-import")).toContainText("3.2 kWh");
    dashboardMock.assertRequested();
    reportMock.assertRequested();
    financeMock.assertRequested();
  });

  test("money-first Home: month-to-date card, pace, yesterday, estimate and € grid tile", async ({ page }) => {
    // Pin "today" to the 10th so the pace (≥3 measured days) is deterministic.
    await page.clock.setFixedTime(new Date("2026-03-10T12:00:00"));
    const monthMock = await mockRoute(page, "**/api/finance?period=month&date=*", (route) =>
      route.fulfill({
        contentType: "application/json",
        body: JSON.stringify({
          totals: { saved_eur: 9.3, grid_cost_eur: 40, days_with_data: 10 },
          // 9 completed days at €1.00 + today's partial €0.30 (excluded from the pace).
          days: [
            ...Array.from({ length: 9 }, (_, i) => ({ day: `2026-03-0${i + 1}`, saved_eur: 1 })),
            { day: "2026-03-10", saved_eur: 0.3 },
          ],
        }),
      }),
    );
    await mockRoute(page, "**/api/finance?period=day&date=*", (route) =>
      route.fulfill({
        contentType: "application/json",
        body: JSON.stringify({ totals: { saved_eur: 1.05, grid_cost_eur: 0.87 } }),
      }),
    );
    await page.route("**/api/savings", (route) =>
      route.fulfill({ contentType: "application/json", body: JSON.stringify({ today_eur: 0.42 }) }),
    );
    await mockRoute(page, "**/api/report?period=day", (route) =>
      route.fulfill({
        contentType: "application/json",
        body: JSON.stringify({
          partial: true,
          flows: { has_data: true, home_kwh: 5.1, grid_import_kwh: 3.2, solar_self_consumption_pct: 74.6 },
          scores: [{ key: "self_consumption", label: "Solar score", value: 91, explanation: "x" }],
        }),
      }),
    );

    await page.goto("/");

    const card = page.getByTestId("money-card");
    await expect(card).toBeVisible();
    await expect(page.getByTestId("money-card-mtd")).toHaveText("€\u00a09,30 bespaard");
    // €1.00 per completed day × 31 days in March.
    await expect(page.getByTestId("money-card-pace")).toContainText("€\u00a031,00");
    await expect(page.getByTestId("money-card-yesterday")).toContainText("€\u00a01,05");
    await expect(page.getByTestId("money-card-expected")).toContainText("€\u00a00,42");
    await expect(page.getByTestId("money-card-expected")).toContainText("schatting");
    // Tiles: net power cost in € before kWh, and the measured share of own solar used.
    await expect(page.getByTestId("outcome-grid-import")).toContainText("Stroomkosten");
    await expect(page.getByTestId("outcome-grid-import")).toContainText("€\u00a00,87");
    await expect(page.getByTestId("outcome-solar-score")).toContainText("75%");
    monthMock.assertRequested();

    await page.getByTestId("money-card-open").click();
    await expect(page).toHaveURL(/#insights/);
    // The card summarises the month, so Insights opens on the month view.
    await expect(page.getByTestId("period-month")).toHaveAttribute("aria-pressed", "true");
  });

  test("money card frames a negative month calmly and shows a negative grid cost as money back", async ({ page }) => {
    await mockRoute(page, "**/api/finance?period=month&date=*", (route) =>
      route.fulfill({
        contentType: "application/json",
        body: JSON.stringify({ totals: { saved_eur: -0.4, days_with_data: 2 }, days: [] }),
      }),
    );
    await mockRoute(page, "**/api/finance?period=day&date=*", (route) =>
      route.fulfill({
        contentType: "application/json",
        body: JSON.stringify({ totals: { saved_eur: -0.1, grid_cost_eur: -0.85 } }),
      }),
    );
    await page.goto("/");
    await expect(page.getByTestId("money-card-mtd")).toHaveText("Nog geen voordeel deze maand");
    await expect(page.getByTestId("money-card-mtd")).not.toContainText("−");
    await expect(page.getByTestId("money-card-yesterday")).toHaveText("Gisteren geen voordeel");
    await expect(page.getByTestId("money-card-pace")).toHaveCount(0);
    await expect(page.getByTestId("outcome-grid-import")).toContainText("€\u00a00,85 terug");
  });

  test("money card says amounts are coming when nothing is recorded this month", async ({ page }) => {
    await mockRoute(page, "**/api/finance?period=month&date=*", (route) =>
      route.fulfill({
        contentType: "application/json",
        body: JSON.stringify({ totals: { saved_eur: null, days_with_data: 0 } }),
      }),
    );
    await page.goto("/");
    await expect(page.getByTestId("money-card-none")).toBeVisible();
    await expect(page.getByTestId("money-card-pace")).toHaveCount(0);
  });

  test("an alert with safe + action fields renders structured sub-lines", async ({ page }) => {
    // B-37 / B-09 contract: alerts may carry optional `safe`, `action`, and `ems_doing` fields;
    // when present the UI renders them as sub-lines, defensively skipping any that are absent.
    const dashboardMock = await mockRoute(page, "**/api/dashboard", async (route) => {
      const response = await route.fetch();
      const dashboard = await response.json();
      await route.fulfill({
        response,
        json: { ...dashboard, alerts: STRUCTURED_ALERTS },
      });
    });
    await page.goto("/");
    const alert = page.getByTestId("alert-solar_stale");
    await expect(alert).toContainText("Solar meter delayed");
    await expect(alert.getByTestId("alert-ems-doing")).toContainText("keeps controlling");
    await expect(alert.getByTestId("alert-safe")).toContainText(
      "only affects solar accounting",
    );
    await expect(alert.getByTestId("alert-action")).toContainText("Nothing needed");
    // Info-level stays ONE calm line — no structured sub-lines.
    const bare = page.getByTestId("alert-bare_note");
    await expect(bare).toContainText("A plain note with no extra fields.");
    await expect(bare.getByTestId("alert-safe")).toHaveCount(0);
    await expect(bare.getByTestId("alert-action")).toHaveCount(0);
    await expect(bare.getByTestId("alert-ems-doing")).toHaveCount(0);
    dashboardMock.assertRequested();
  });

  test("fallback fan-out renders structured alerts when the dashboard snapshot is unavailable",
    async ({ page }) => {
      const dashboardMock = await mockRoute(page, "**/api/dashboard", (route) =>
        route.fulfill({ status: 404, body: "snapshot unavailable" }),
      );
      const alertsMock = await mockRoute(page, "**/api/alerts", (route) =>
        route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify(STRUCTURED_ALERTS),
        }),
      );
      await page.goto("/");
      const alert = page.getByTestId("alert-solar_stale");
      await expect(alert).toContainText("Solar meter delayed");
      await expect(alert.getByTestId("alert-ems-doing")).toContainText("keeps controlling");
      await expect(alert.getByTestId("alert-safe")).toContainText(
        "only affects solar accounting",
      );
      await expect(alert.getByTestId("alert-action")).toContainText("Nothing needed");
      const bare = page.getByTestId("alert-bare_note");
      await expect(bare).toContainText("A plain note with no extra fields.");
      await expect(bare.getByTestId("alert-safe")).toHaveCount(0);
      await expect(bare.getByTestId("alert-action")).toHaveCount(0);
      await expect(bare.getByTestId("alert-ems-doing")).toHaveCount(0);
      dashboardMock.assertRequested();
      alertsMock.assertRequested();
    });

  test("shows the error banner when the snapshot and fallback status APIs fail", async ({ page }) => {
    // B-09 / #73: cold fail → emotionally complete banner; Laatst bekend is "—" (never fabricated).
    const dashboardMock = await mockRoute(page, "**/api/dashboard", (route) =>
      route.fulfill({
        status: 500,
        contentType: "application/json",
        body: '{"detail":"snapshot boom"}',
      }),
    );
    const fallbackStatusMock = await mockRoute(page, "**/api/status", (route) =>
      route.fulfill({
        status: 500,
        contentType: "application/json",
        body: '{"detail":"status boom"}',
      }),
    );
    await page.goto("/");
    const banner = page.getByTestId("error");
    await expect(banner).toBeVisible();
    const unreachable = page.getByTestId("alert-ems_unreachable");
    await expect(unreachable).toBeVisible();
    await expect(unreachable.getByTestId("alert-ems-doing")).toContainText("kijkmodus");
    await expect(unreachable.getByTestId("alert-ems-doing")).not.toContainText("network loss");
    // Cold fail: phrase present, no invented clock.
    await expect(page.getByTestId("alert-laatst-bekend")).toHaveText("Laatst bekend —");
    await expect(banner).not.toContainText("Cannot reach EMS API");
    // Stale live surfaces must not sit under the outage banner.
    await expect(page.getByTestId("alerts")).toHaveCount(0);
    await expect(page.getByTestId("home-state")).toHaveCount(0);
    await expect(page.getByTestId("advanced")).toHaveCount(0);
    dashboardMock.assertRequested();
    fallbackStatusMock.assertRequested();
  });

  test("reachable then fail keeps prior Laatst bekend time and hides stale live state", async ({
    page,
  }) => {
    // B-09 / #73: after a successful contact, a later outage shows that earlier hh:mm — not now.
    let failCore = false;
    const dashboardMock = await mockRoute(page, "**/api/dashboard", async (route) => {
      if (!failCore) {
        const response = await route.fetch();
        const dashboard = await response.json();
        await route.fulfill({
          response,
          json: {
            ...dashboard,
            status: {
              ...dashboard.status,
              dry_run: false,
              dry_run_cause: null,
              dev_mode: "live",
              live_writing: true,
              live_writing_state: "yes",
            },
          },
        });
        return;
      }
      await route.fulfill({
        status: 500,
        contentType: "application/json",
        body: '{"detail":"snapshot boom"}',
      });
    });
    const statusMock = await mockRoute(page, "**/api/status", async (route) => {
      if (!failCore) {
        await route.continue();
        return;
      }
      await route.fulfill({
        status: 500,
        contentType: "application/json",
        body: '{"detail":"status boom"}',
      });
    });
    await page.goto("/");
    // Wait until the first successful dashboard paint (hero is enough; alerts may also be present).
    await expect(page.getByTestId("home-state")).toBeVisible({ timeout: 15_000 });
    await expect(page.getByTestId("run-mode-badge")).toHaveText("Live schrijven: JA");
    failCore = true;
    // Remount the dashboard poll immediately (interval is 10s).
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("nav-dashboard").click();
    await expect(page.getByTestId("error")).toBeVisible({ timeout: 15_000 });
    await expect(page.getByTestId("alert-laatst-bekend")).toHaveText(/Laatst bekend \d{2}:\d{2}/);
    await expect(page.getByTestId("alerts")).toHaveCount(0);
    await expect(page.getByTestId("home-state")).toHaveCount(0);
    await expect(page.getByTestId("run-mode-badge")).toHaveText("Live schrijven: NEE");
    dashboardMock.assertRequested();
    statusMock.assertRequested();
  });

  // B-20: the header bell — an in-app surface for the notification outbox.
  test("the header bell shows an unread dot and opens a dropdown with recent notifications", async ({
    page,
  }) => {
    await page.route(/\/api\/notifications(\?.*)?$/, (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({
          unread: 1,
          items: [
            {
              id: 2, ts: new Date().toISOString(), key: "backup_failed", title: "Backup failed",
              body: "Today's scheduled backup didn't complete. Your data is safe.",
              confidence: null, read: false, delivered: ["in_app"], dedupe_key: "backup_failed:x",
            },
            {
              id: 1, ts: new Date(Date.now() - 3600e3).toISOString(), key: "backup_failed",
              title: "Backup failed", body: "An earlier failure.", confidence: null, read: true,
              delivered: ["in_app", "ntfy"], dedupe_key: "backup_failed:y",
            },
          ],
        }),
      }),
    );
    await page.goto("/");
    const bell = page.getByTestId("notif-bell");
    await expect(bell).toBeVisible();
    await expect(page.getByTestId("notif-unread-dot")).toBeVisible();
    await expect(page.getByTestId("notif-panel")).toHaveCount(0);

    await bell.click();
    const panel = page.getByTestId("notif-panel");
    await expect(panel).toBeVisible();
    await expect(bell).toHaveAttribute("aria-expanded", "true");
    await expect(page.getByTestId("notif-item-2")).toContainText("Backup failed");
    await expect(page.getByTestId("notif-item-1")).toContainText("An earlier failure.");

    // Stacking regression: the frosted .hero used to paint over the panel (topbar isolation
    // trapped z-index). Sample an overlap point — the panel must win elementFromPoint.
    const hero = page.getByTestId("home-state");
    if (await hero.count()) {
      await expect(hero).toBeVisible();
      const stacking = await page.evaluate(() => {
        const panelEl = document.querySelector<HTMLElement>("[data-testid='notif-panel']");
        const heroEl = document.querySelector<HTMLElement>("[data-testid='home-state']");
        if (!panelEl || !heroEl) return { ok: false, reason: "missing" };
        const pr = panelEl.getBoundingClientRect();
        const hr = heroEl.getBoundingClientRect();
        const x = Math.min(pr.right, hr.right) - 8;
        const y = Math.max(pr.top, hr.top) + 12;
        const overlaps =
          x >= pr.left && x <= pr.right && y >= pr.top && y <= pr.bottom &&
          x >= hr.left && x <= hr.right && y >= hr.top && y <= hr.bottom;
        if (!overlaps) {
          // No geometric overlap (e.g. narrow layout) — still require the topbar context above hero.
          const topbarZ = Number.parseInt(getComputedStyle(
            document.querySelector(".topbar") as Element,
          ).zIndex, 10);
          return { ok: Number.isFinite(topbarZ) && topbarZ > 0, reason: "no-overlap", topbarZ };
        }
        const hit = document.elementFromPoint(x, y);
        const panelWins = !!hit && !!hit.closest("[data-testid='notif-panel']");
        return { ok: panelWins, reason: panelWins ? "panel-on-top" : "hero-on-top", x, y };
      });
      expect(stacking.ok, `notif panel stacking: ${JSON.stringify(stacking)}`).toBe(true);
    }

    // Esc closes the dropdown.
    await page.keyboard.press("Escape");
    await expect(panel).toHaveCount(0);
    await expect(bell).toHaveAttribute("aria-expanded", "false");
  });

  test("marking all notifications read POSTs and clears the unread dot", async ({ page }) => {
    await page.route(/\/api\/notifications(\?.*)?$/, (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({
          unread: 1,
          items: [{
            id: 1, ts: new Date().toISOString(), key: "backup_failed", title: "Backup failed",
            body: "Today's scheduled backup didn't complete.", confidence: null, read: false,
            delivered: ["in_app"], dedupe_key: "backup_failed:x",
          }],
        }),
      }),
    );
    let readRequestBody: string | null = null;
    await page.route("**/api/notifications/read", async (route) => {
      readRequestBody = route.request().postData();
      await route.fulfill({ status: 200, contentType: "application/json", body: '{"unread":0}' });
    });
    await page.goto("/");
    await page.getByTestId("notif-bell").click();
    await page.getByTestId("notif-mark-all-read").click();
    await expect(page.getByTestId("notif-unread-dot")).toHaveCount(0);
    expect(JSON.parse(readRequestBody ?? "{}")).toEqual({ all: true });
  });

  test("the bell shows no unread dot when there are no notifications", async ({ page }) => {
    await page.route(/\/api\/notifications(\?.*)?$/, (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({ unread: 0, items: [] }),
      }),
    );
    await page.goto("/");
    await expect(page.getByTestId("notif-bell")).toBeVisible();
    await expect(page.getByTestId("notif-unread-dot")).toHaveCount(0);
    await page.getByTestId("notif-bell").click();
    await expect(page.getByTestId("notif-empty")).toContainText("Nog geen meldingen.");
  });

  test("home shows the switch-cap banner when charge_blocked_by_cap is alerted", async ({ page }) => {
    // #316 AC4: mocked /api/alerts (snapshot unavailable, so the fan-out path is what renders).
    const dashboardMock = await mockRoute(page, "**/api/dashboard", (route) =>
      route.fulfill({ status: 404, body: "snapshot unavailable" }),
    );
    const alertsMock = await mockRoute(page, "**/api/alerts", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          data_quality: "complete",
          alerts: [{
            key: "charge_blocked_by_cap",
            severity: "warning",
            message: "server copy ignored",
            safe: "De batterij blijft op de laatst bevestigde stand.",
            action: "Nothing needed — EMS hervat automatically.",
            ems_doing: "EMS houdt de huidige stand aan.",
          }],
        }),
      }),
    );
    await page.goto("/");
    const banner = page.getByTestId("alert-charge_blocked_by_cap");
    await expect(banner).toBeVisible();
    await expect(banner).toContainText("Geplande lading geblokkeerd door de schakellimiet");
    await expect(banner).not.toContainText("server copy ignored");
    dashboardMock.assertRequested();
    alertsMock.assertRequested();
  });

  // #341 / F-11: export-model banner — main content only (B-99 topbar chip budget).
  test.describe("export model confirmation banner (#341)", () => {
    const SCHEMA_EXPORT = [
      {
        key: "prices.export_price_model", label: "Export (feed-in) value", type: "enum",
        default: "spot_minus_tax", group: "prices", help: "",
        min: null, max: null, options: ["net_metering", "spot_minus_tax", "fixed"],
        step: null, unit: "", advanced: false, applies: "live",
      },
    ];

    // A dashboard poll can still be in flight when a test ends.
    test.afterEach(({ page }) => page.unrouteAll({ behavior: "ignoreErrors" }));

    async function mockUnconfirmedExport(page: Page, model = "spot_minus_tax") {
      // Keep the mock server on the same side of the cutoff as the browser.
      // A real post-cutoff dashboard correctly overrides the older browser clock.
      const dashboard = await (await page.request.get("/api/dashboard")).json();
      delete dashboard.export_change;
      await page.route("**/api/dashboard", route => route.fulfill({ json: dashboard }));
      await page.clock.setFixedTime(new Date("2026-12-20T12:00:00"));
      // The mock server runs on the real date, and its word overrides the browser date.
      await page.route("**/api/dashboard", async (route) => {
        const response = await route.fetch();
        await route.fulfill({ response, json: { ...(await response.json()), export_change: null } });
      });
      let saved: Record<string, unknown> = {};
      await page.route("**/api/settings", async (route) => {
        if (route.request().method() === "POST") {
          saved = JSON.parse(route.request().postData() || "{}");
          const nextModel = String(saved["prices.export_price_model"] ?? model);
          await route.fulfill({
            status: 200, contentType: "application/json",
            body: JSON.stringify({
              values: {
                "prices.export_price_model": nextModel,
                "prices.export_model_confirmed": true,
              },
            }),
          });
        } else {
          await route.fulfill({
            status: 200, contentType: "application/json",
            body: JSON.stringify({
              schema: SCHEMA_EXPORT,
              values: {
                "prices.export_price_model": model,
                "prices.export_model_confirmed": false,
              },
            }),
          });
        }
      });
      return () => saved;
    }

    test("shows on Home while export model is not confirmed", async ({ page }) => {
      await mockUnconfirmedExport(page);
      await page.goto("/");
      const banner = page.getByTestId("export-model-banner");
      await expect(banner).toBeVisible();
      await expect(banner).toContainText("Hoe rekenen we je teruglevering?");
      await expect(page.locator(".topbar")).not.toContainText("Saldering stopt");
    });

    test("can defer without writing or confirming a tariff", async ({ page }) => {
      const readSaved = await mockUnconfirmedExport(page);
      await page.goto("/");
      await page.getByRole("button", {name: "Weet ik nog niet", exact: true}).click();
      await expect(page.getByRole("status").filter({hasText: "EMS rekent voorlopig"})).toContainText("Dynamisch");
      await page.getByRole("button", {name: "Vergoeding kiezen"}).click();
      await expect(page.getByTestId("export-model-fixed")).toBeVisible();
      expect(readSaved()).toEqual({});
    });

    test("hides after choosing saldering and posts export model + confirmed", async ({ page }) => {
      const readSaved = await mockUnconfirmedExport(page);
      await page.goto("/");
      await page.getByTestId("export-model-saldering").click();
      await expect(page.getByTestId("export-model-banner")).toBeHidden();
      expect(readSaved()["prices.export_price_model"]).toBe("net_metering");
      expect(readSaved()["prices.export_model_confirmed"]).toBe(true);
    });

    test("hides after choosing the 2027 model and posts export model + confirmed", async ({ page }) => {
      const readSaved = await mockUnconfirmedExport(page, "net_metering");
      await page.goto("/");
      await page.getByTestId("export-model-from2027").click();
      await expect(page.getByTestId("export-model-banner")).toBeHidden();
      expect(readSaved()["prices.export_price_model"]).toBe("spot_minus_tax");
      expect(readSaved()["prices.export_model_confirmed"]).toBe(true);
    });

    test("choice on Settings stays hidden on Home", async ({ page }) => {
      const readSaved = await mockUnconfirmedExport(page);
      await page.goto("/");
      await page.getByTestId("nav-manage").click();
      await page.getByTestId("topic-contract").click();
      await expect(page.getByTestId("export-model-banner")).toBeVisible();
      await page.getByTestId("export-model-saldering").click();
      await expect(page.getByTestId("export-model-banner")).toBeHidden();
      expect(readSaved()["prices.export_price_model"]).toBe("net_metering");
      expect(readSaved()["prices.export_model_confirmed"]).toBe(true);
      await page.getByTestId("nav-dashboard").click();
      await expect(page.getByTestId("export-model-banner")).toBeHidden();
    });
  });
});

test.describe("F-48 voorlopig badge", () => {
  test("shows voorlopig on a provisional finance day and stays accessible", async ({ page }) => {
    await page.route("**/api/report**", (route) => route.fulfill({
      status: 200, contentType: "application/json",
      body: JSON.stringify({
        period: "day", label: "2026-06-28", partial: false,
        flows: {
          has_data: true, partial: false,
          solar_kwh: 1, grid_import_kwh: 1, grid_export_kwh: 0,
          battery_charge_kwh: 0, battery_discharge_kwh: 0,
          home_kwh: 2, car_kwh: 0, car_guard_leak_kwh: 0,
          self_sufficiency_pct: 50, solar_self_consumption_pct: 50,
        },
        scores: [],
        series: [],
      }),
    }));
    await page.route("**/api/finance**", (route) => route.fulfill({
      status: 200, contentType: "application/json",
      body: JSON.stringify({
        period: "day", label: "2026-06-28", partial: false,
        days: [{
          day: "2026-06-28", has_data: true, price_coverage: 1, sample_coverage: 0.4,
          provisional: true, grid_cost_eur: 1.2, battery_cost_eur: 0.1,
          baseline_cost_eur: 2, saved_eur: 0.7, grid_import_kwh: 1, grid_export_kwh: 0,
        }],
        totals: {
          grid_cost_eur: 1.2, battery_cost_eur: 0.1, saved_eur: 0.7,
          days_with_prices: 1, days_with_data: 1,
        },
      }),
    }));
    await page.goto("/");
    await page.getByTestId("nav-insights").click();
    await openInsightsDetail(page);
    const badge = page.getByTestId("fin-provisional-badge");
    await expect(badge).toBeVisible();
    await expect(badge).toHaveText("voorlopig");
    await expect(badge).toHaveAttribute("role", "status");
    for (const theme of ["light", "dark"] as const) {
      await page.evaluate(async (value) => {
        document.documentElement.setAttribute("data-theme", value);
        // Measure the settled palette, not a transition between light and dark.
        await new Promise(requestAnimationFrame);
        await Promise.allSettled(document.getAnimations()
          .filter(animation => animation instanceof CSSTransition)
          .map(animation => animation.finished));
      }, theme);
      expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
    }
  });
});

// #337 / F-36 + F-38 — appended. One-click digest apply and what-if live confirm both POST
// /api/settings (mocked here so the shared e2e DB is never written).
const APPLY_REPORT = {
  period: "day",
  window_start: "2026-06-28T00:00:00+00:00",
  window_end: "2026-06-29T00:00:00+00:00",
  label: "2026-06-28",
  partial: false,
  flows: {
    date: "2026-06-28", has_data: true, partial: false,
    solar_to_home: 4, solar_to_car: 1, solar_to_battery: 3, solar_to_grid: 2,
    grid_to_home: 1, grid_to_car: 0.5, grid_to_battery: 0.5,
    battery_to_home: 2.5, battery_to_car: 0, battery_to_grid: 0,
    solar_kwh: 10, grid_import_kwh: 2, grid_export_kwh: 2,
    battery_charge_kwh: 3.5, battery_discharge_kwh: 2.5, home_kwh: 7.5, car_kwh: 1.5,
    self_sufficiency_pct: 80, solar_self_consumption_pct: 80, car_guard_leak_kwh: 0,
  },
  scores: [
    { key: "self_consumption", label: "Self-consumption", value: 80, raw: 80, unit: "%",
      explanation: "Kept 80% of your solar on-site." },
  ],
};

const APPLY_DIGEST = {
  week_label: "Week of 2026-06-22",
  saved_eur: 12.34,
  best_day: null,
  self_sufficiency_pct: 78,
  solar_kwh: 24.5,
  co2_avoided_note: null,
  actions: { mode_switches: 1, negative_soaks: 0, overrides: 0 },
  tweak: "Apply the advisor suggestion — set solar confidence to 70% (from 80%).",
  tweak_apply: { key: "planner.solar_confidence", value: 70, current: 80 },
  headline: "You saved €12.34 this week. One tweak worth a look below.",
  days_measured: 7,
  days_total: 7,
};

const APPLY_SETTINGS = {
  schema: [
    { key: "planner.solar_confidence", label: "Solar forecast confidence", type: "number" },
    { key: "planner.negative_price_soak", label: "Charge on negative prices", type: "bool" },
  ],
  values: {
    "planner.solar_confidence": 80,
    "planner.negative_price_soak": false,
    "control.dry_run": true,
    "control.operational": false,
    "prices.export_price_model": "spot_minus_tax",
    "prices.export_model_confirmed": true,
    "ui.theme": "auto",
  },
};

test.describe("#337 one-click apply (F-36, F-38)", () => {
  test("Pas X% toe posts exactly planner.solar_confidence", async ({ page }) => {
    const posts: { url: string; body: unknown; header: string | undefined }[] = [];
    await page.route("**/api/digest**", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json", body: JSON.stringify(APPLY_DIGEST),
      }),
    );
    await page.route("**/api/settings", async (route) => {
      if (route.request().method() === "POST") {
        posts.push({
          url: route.request().url(),
          body: JSON.parse(route.request().postData() || "{}"),
          header: route.request().headers()["x-ems-whatif-apply"],
        });
        await route.fulfill({
          status: 200, contentType: "application/json",
          body: JSON.stringify({ values: APPLY_SETTINGS.values, restart_required: false }),
        });
        return;
      }
      await route.fulfill({
        status: 200, contentType: "application/json", body: JSON.stringify(APPLY_SETTINGS),
      });
    });
    await page.goto("/");
    await page.getByTestId("nav-insights").click();
    const button = page.getByTestId("week-digest-apply-solar");
    await expect(button).toBeEnabled();
    await expect(button).toHaveText("Pas 70% toe");
    await button.click();
    await expect.poll(() => posts.length).toBe(1);
    expect(posts[0].url).toContain("/api/settings");
    expect(posts[0].body).toEqual({ "planner.solar_confidence": 70 });
    expect(posts[0].header).toBeUndefined();
    expect(posts[0].body).not.toHaveProperty("control.dry_run");
    expect(posts[0].body).not.toHaveProperty("control.operational");
  });

  test("Gebruik deze knoppen live shows old → new and posts only after confirm", async ({ page }) => {
    const posts: { body: unknown; header: string | undefined }[] = [];
    await page.route("**/api/report**", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json", body: JSON.stringify(APPLY_REPORT),
      }),
    );
    await page.route("**/api/whatif", async (route) => {
      const req = JSON.parse(route.request().postData() || "{}");
      await route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({
          simulation: true,
          days: req.days ?? 14,
          days_used: 14,
          days_skipped: 0,
          overrides: req.overrides,
          baseline: { cost_eur: 24.2 },
          variant: { cost_eur: 23.0 },
          delta_eur: 1.2,
          per_day: [],
          note: "saved",
        }),
      });
    });
    await page.route("**/api/settings", async (route) => {
      if (route.request().method() === "POST") {
        posts.push({
          body: JSON.parse(route.request().postData() || "{}"),
          header: route.request().headers()["x-ems-whatif-apply"],
        });
        await route.fulfill({
          status: 200, contentType: "application/json",
          body: JSON.stringify({ values: APPLY_SETTINGS.values, restart_required: false }),
        });
        return;
      }
      await route.fulfill({
        status: 200, contentType: "application/json", body: JSON.stringify(APPLY_SETTINGS),
      });
    });
    await page.goto("/");
    await openKansen(page);
    await page.getByTestId("whatif-preset-cautious-forecast").click();
    await expect(page.getByTestId("whatif-verdict")).toBeVisible();
    await page.getByTestId("whatif-apply-live").click();
    const dialog = page.getByTestId("whatif-apply-dialog");
    await expect(dialog).toBeVisible();
    await expect(page.getByTestId("whatif-apply-diff-planner.solar_confidence"))
      .toContainText("80 → 60");
    expect(posts).toEqual([]);
    await page.getByTestId("whatif-apply-cancel").click();
    await expect(dialog).toHaveCount(0);
    expect(posts).toEqual([]);
    await page.getByTestId("whatif-apply-live").click();
    await expect(dialog).toBeVisible();
    await page.getByTestId("whatif-apply-confirm").click();
    await expect.poll(() => posts.length).toBe(1);
    expect(posts[0].body).toEqual({ "planner.solar_confidence": 60 });
    expect(posts[0].header).toBe("1");
    expect(posts[0].body).not.toHaveProperty("control.dry_run");
    expect(posts[0].body).not.toHaveProperty("control.operational");
    await expect(page.getByTestId("whatif-apply-saved")).toBeVisible();
  });

  test("a reader gets both apply controls disabled, with a reason", async ({ page }) => {
    const posts: unknown[] = [];
    await page.route("**/api/auth", async (route) => {
      await route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({
          required: true,
          authenticated: true,
          onboarding_needed: false,
          user: { username: "reader-e2e", role: "reader" },
          shared_token_required: false,
        }),
      });
    });
    await page.route("**/api/digest**", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json", body: JSON.stringify(APPLY_DIGEST),
      }),
    );
    await page.route("**/api/report**", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json", body: JSON.stringify(APPLY_REPORT),
      }),
    );
    await page.route("**/api/whatif", async (route) => {
      const req = JSON.parse(route.request().postData() || "{}");
      await route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({
          simulation: true, days: 14, days_used: 14, days_skipped: 0,
          overrides: req.overrides, baseline: { cost_eur: 1 }, variant: { cost_eur: 1 },
          delta_eur: 0, per_day: [], note: "same",
        }),
      });
    });
    await page.route("**/api/settings", async (route) => {
      if (route.request().method() === "POST") posts.push(route.request().postData());
      await route.fulfill({
        status: 200, contentType: "application/json", body: JSON.stringify(APPLY_SETTINGS),
      });
    });
    await page.goto("/");
    await page.getByTestId("nav-insights").click();
    const digestBtn = page.getByTestId("week-digest-apply-solar");
    await expect(digestBtn).toBeDisabled();
    await expect(page.getByTestId("week-digest-apply-readonly")).toBeVisible();
    // What-if lives on Kansen since UX review PR 5.
    await openKansen(page);
    await page.getByTestId("whatif-preset-cautious-forecast").click();
    const liveBtn = page.getByTestId("whatif-apply-live");
    await expect(liveBtn).toBeDisabled();
    await expect(page.getByTestId("whatif-apply-readonly")).toBeVisible();
    await expect(page.getByTestId("whatif-apply-dialog")).toHaveCount(0);
    expect(posts).toEqual([]);
  });
});
