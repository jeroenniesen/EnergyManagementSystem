// The Car view (feat/ux-batch-3): the dedicated top-level tab assembling the full car-charging
// card, the weekly-schedule editor + car picker (moved here from Settings), and the charging-
// sessions history table. Also covers the dashboard's COMPACT car card and its link into this view.
import type { Page } from "@playwright/test";
import { expect, test } from "./test";

// A full car-charging plan, anchored to "now" (floored to the 15-min grid, matching the card's own
// timeline math) so the mocked slots/deadlines land inside the 48h window whenever the suite runs.
function fullPlanBody() {
  const floor15 = (ms: number) => Math.floor(ms / (15 * 60000)) * (15 * 60000);
  const now = Date.now();
  const s1 = floor15(now + 2 * 3600000);
  const s2 = s1 + 15 * 60000;
  const deadlineIso = new Date(floor15(now + 20 * 3600000)).toISOString();
  return {
    enabled: true,
    skip_today: { active: false },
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
      negative_price_hint: null,
      total_est_cost_eur: 0.42, total_planned_kwh: 3.33,
    },
  };
}

const DEFAULT_SCHEDULE = JSON.stringify({
  mon: { enabled: false, min_pct: 80, ready_by: "07:30" },
  tue: { enabled: false, min_pct: 80, ready_by: "07:30" },
  wed: { enabled: false, min_pct: 80, ready_by: "07:30" },
  thu: { enabled: false, min_pct: 80, ready_by: "07:30" },
  fri: { enabled: false, min_pct: 80, ready_by: "07:30" },
  sat: { enabled: false, min_pct: 80, ready_by: "07:30" },
  sun: { enabled: false, min_pct: 80, ready_by: "07:30" },
});

const CARS_RESP = {
  brands: ["Skoda", "Tesla"],
  cars: [
    { id: "skoda-enyaq-80", brand: "Skoda", model: "Enyaq 80",
      battery_net_kwh: 77, max_ac_kw: 11, years: "2021–present" },
    { id: "tesla-model-y-long-range", brand: "Tesla", model: "Model Y Long Range",
      battery_net_kwh: 75, max_ac_kw: 11, years: "2020–present",
      ac_profiles: [{phases: 1, min_kw: 1.38, max_kw: 7.4}, {phases: 3, min_kw: 4.14, max_kw: 11}] },
    { id: "tesla-model-y-rwd", brand: "Tesla", model: "Model Y RWD",
      battery_net_kwh: 57.5, max_ac_kw: 11, years: "2022–present" },
  ],
};

async function mockCars(page: Page) {
  await page.route("**/api/cars", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(CARS_RESP) }));
}

test.describe("Car view", () => {
  test("assembles the full plan card, the schedule editor + picker, and the sessions table",
    async ({ page }) => {
    await page.route("**/api/car/plan", (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(fullPlanBody()) }));
    await page.route("**/api/car/sessions**", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({
          days: 14,
          sessions: [
            { start: "2026-07-13T23:00:00+02:00", end: "2026-07-14T02:30:00+02:00",
              kwh: 9.5, avg_kw: 3.2, peak_kw: 7.4 },
          ],
        }),
      }));
    await mockCars(page);

    await page.goto("/");
    await page.getByTestId("nav-car").click();
    await page.locator(".ride-settings > summary").click();
    await expect(page.getByTestId("car-view")).toBeVisible();

    // (a) the full card — windows + the 48h timeline are present (full, not compact).
    await expect(page.getByTestId("car-card")).toBeVisible();
    await expect(page.getByTestId("car-advice")).toContainText("Plug in this afternoon");
    await expect(page.getByTestId("car-window-row").first()).toContainText("3.3 kWh");
    await expect(page.getByTestId("car-timeline-cell")).toHaveCount(192);

    // (b) the schedule editor + car picker, moved here from Settings.
    await expect(page.getByTestId("ev-schedule-editor")).toBeVisible();
    await expect(page.getByTestId("ev-schedule-mon-enabled")).toBeVisible();
    await expect(page.getByTestId("car-picker")).toBeVisible();

    // (c) the sessions history table, formatted "day time–time · kWh · avg kW".
    const row = page.getByTestId("car-session-row").first();
    await expect(row).toContainText("9,5 kWh");
    await expect(row).toContainText("gem. 3,2 kW");
  });

  test("the sessions table shows an honest empty state", async ({ page }) => {
    await page.route("**/api/car/sessions**", (route) =>
      route.fulfill({ status: 200, contentType: "application/json",
        body: JSON.stringify({ sessions: [], days: 14 }) }));
    await mockCars(page);
    await page.goto("/");
    await page.getByTestId("nav-car").click();
    await expect(page.getByTestId("car-sessions-empty")).toContainText(
      "Geen laadsessies gemeten in de afgelopen 14 dagen.");
  });

  test("shows the 7-day weekly schedule editor (moved from Settings)", async ({ page }) => {
    await page.route("**/api/settings", async (route) => {
      if (route.request().method() === "GET") {
        await route.fulfill({ status: 200, contentType: "application/json",
          body: JSON.stringify({ schema: [], values: { "ev.schedule": DEFAULT_SCHEDULE } }) });
      } else {
        await route.fulfill({ status: 200, contentType: "application/json", body: "{}" });
      }
    });
    await mockCars(page);
    await page.goto("/");
    await page.getByTestId("nav-car").click();
    await page.locator(".ride-settings > summary").click();
    await expect(page.getByTestId("ev-schedule-editor")).toBeVisible();
    // All 7 days render as a row (day name + an enable switch), not a raw JSON textbox. Every day
    // starts disabled (DEFAULT_SCHEDULE) — a disabled day shows the switch but NO min-%/ready-by
    // inputs (those only mount once the day is enabled; see the dedicated test below).
    for (const day of ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]) {
      const sw = page.getByTestId(`ev-schedule-${day}-enabled`);
      await expect(sw).toBeVisible();
      await expect(sw).toHaveAttribute("role", "switch");
      await expect(sw).not.toBeChecked();
      await expect(page.getByTestId(`ev-schedule-${day}-min-pct`)).toHaveCount(0);
      await expect(page.getByTestId(`ev-schedule-${day}-ready-by`)).toHaveCount(0);
    }
  });

  test("a disabled day shows no min-%/ready-by inputs; enabling reveals them", async ({ page }) => {
    await page.route("**/api/settings", async (route) => {
      if (route.request().method() === "GET") {
        await route.fulfill({ status: 200, contentType: "application/json",
          body: JSON.stringify({ schema: [], values: { "ev.schedule": DEFAULT_SCHEDULE } }) });
      } else {
        await route.fulfill({ status: 200, contentType: "application/json", body: "{}" });
      }
    });
    await mockCars(page);
    await page.goto("/");
    await page.getByTestId("nav-car").click();
    await page.locator(".ride-settings > summary").click();

    const row = page.getByTestId("ev-schedule-row-mon");
    await expect(row).toBeVisible();
    // Disabled: a muted day name + a quiet "–" placeholder in each of the two input columns —
    // never a ghosted-but-present input.
    await expect(row.locator(".ev-schedule-day-muted")).toContainText("Monday");
    await expect(page.getByTestId("ev-schedule-mon-min-pct")).toHaveCount(0);
    await expect(page.getByTestId("ev-schedule-mon-ready-by")).toHaveCount(0);
    await expect(row.locator(".ev-schedule-placeholder")).toHaveCount(2);

    await page.getByTestId("ev-schedule-mon-enabled").check();

    // Enabling mounts the real inputs (with their defaults) and clears the muted styling.
    await expect(page.getByTestId("ev-schedule-mon-min-pct")).toHaveValue("80");
    await expect(page.getByTestId("ev-schedule-mon-ready-by")).toHaveValue("07:30");
    await expect(row.locator(".ev-schedule-day-muted")).toHaveCount(0);
    await expect(row.locator(".ev-schedule-placeholder")).toHaveCount(0);
  });

  test("editing the schedule in the Car view saves a valid ev.schedule via the settings POST",
    async ({ page }) => {
    let saved: Record<string, unknown> = {};
    await page.route("**/api/settings", async (route) => {
      if (route.request().method() === "POST") {
        saved = JSON.parse(route.request().postData() || "{}");
        await route.fulfill({ status: 200, contentType: "application/json",
          body: JSON.stringify({ values: { "ev.schedule": saved["ev.schedule"] } }) });
      } else {
        await route.fulfill({ status: 200, contentType: "application/json",
          body: JSON.stringify({ schema: [], values: { "ev.schedule": DEFAULT_SCHEDULE } }) });
      }
    });
    await mockCars(page);
    await page.goto("/");
    await page.getByTestId("nav-car").click();
    await page.locator(".ride-settings > summary").click();

    // The Car view has its OWN sticky save bar; it only appears once something changes.
    await expect(page.getByTestId("car-save")).toHaveCount(0);
    // The day-enable control is the app's switch (role=switch), reusing .switch-input — still a
    // real checkbox underneath, so .check()/.fill() keep working exactly as before.
    const monEnabled = page.getByTestId("ev-schedule-mon-enabled");
    await expect(monEnabled).toHaveAttribute("role", "switch");
    await monEnabled.check();
    await page.getByTestId("ev-schedule-mon-ready-by").fill("06:15");
    await page.getByTestId("ev-schedule-mon-min-pct").fill("90");
    const save = page.getByTestId("car-save");
    await expect(save).toBeEnabled();
    await save.click();
    await expect(page.getByTestId("car-saved")).toBeVisible();

    expect(typeof saved["ev.schedule"]).toBe("string");
    const posted = JSON.parse(saved["ev.schedule"] as string);
    expect(posted.mon).toEqual({ enabled: true, min_pct: 90, ready_by: "06:15" });
    expect(posted.tue).toEqual({ enabled: false, min_pct: 80, ready_by: "07:30" });
  });

  test("the brand/model picker autofills battery capacity from /api/cars", async ({ page }) => {
    await page.route("**/api/settings", async (route) => {
      if (route.request().method() === "GET") {
        await route.fulfill({ status: 200, contentType: "application/json",
          body: JSON.stringify({ schema: [], values: { "ev.car_id": "", "ev.battery_kwh": 57.5 } }) });
      } else {
        await route.fulfill({ status: 200, contentType: "application/json", body: "{}" });
      }
    });
    await mockCars(page);
    await page.goto("/");
    await page.getByTestId("nav-car").click();
    await page.locator(".ride-settings > summary").click();

    const brandSelect = page.getByTestId("car-brand-select");
    const modelSelect = page.getByTestId("car-model-select");
    await expect(brandSelect).toBeVisible();
    await expect(brandSelect.locator("option")).toContainText(["Custom", "Skoda", "Tesla"]);

    await brandSelect.selectOption("Tesla");
    await modelSelect.selectOption("tesla-model-y-long-range");
    // Autofills battery capacity from the picked model + shows its specs.
    await expect(page.locator("#set-ev\\.battery_kwh")).toHaveValue("75");
    await expect(page.getByTestId("car-picker-specs")).toContainText("75 kWh usable");
    await expect(page.getByTestId("car-config-ac-hint")).toContainText("11 kW");
    await expect(page.getByTestId("car-config-ac-hint")).toContainText(/1[.,]38/);
    await expect(page.getByTestId("car-config-ac-hint")).toContainText(/4[.,]14/);

    // Picking "Custom" clears the car; the (overridden) capacity value stays.
    await brandSelect.selectOption("");
    await expect(page.getByTestId("car-picker-specs")).toHaveCount(0);
    await expect(page.locator("#set-ev\\.battery_kwh")).toHaveValue("75");
  });

  test("the dashboard shows a COMPACT car card that links into the Car view", async ({ page }) => {
    await page.route("**/api/car/plan", (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(fullPlanBody()) }));
    await mockCars(page);
    await page.goto("/");
    await page.getByTestId("home-more-toggle").click();
    await page.getByTestId("home-more-car-toggle").click();

    // Compact: SoC + deadline + advice + "Open Car →" — but NOT the windows or the 48h timeline.
    const card = page.getByTestId("car-card");
    await expect(card).toHaveAttribute("data-compact", "true");
    await expect(page.getByTestId("car-soc-value")).toHaveText("42.3%");
    await expect(page.getByTestId("car-advice")).toBeVisible();
    await expect(page.getByTestId("car-window-row")).toHaveCount(0);
    await expect(page.getByTestId("car-timeline-cell")).toHaveCount(0);

    // "Open Car →" navigates to the Car view, where the full detail appears.
    await page.getByTestId("car-open-full").click();
    await expect(page.getByTestId("nav-car")).toHaveClass(/nav-active/);
    await expect(page.getByTestId("car-view")).toBeVisible();
    await expect(page.getByTestId("car-window-row").first()).toBeVisible();
  });

  test("skip-today toggle posts on and off and shows tot middernacht when active", async ({
    page,
  }) => {
    let skipActive = false;
    await page.route("**/api/ev/skip-today", async (route) => {
      const body = JSON.parse(route.request().postData() || "{}");
      skipActive = Boolean(body.skip);
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          skip_today: { active: skipActive },
          "ev.skip_date": skipActive ? "2026-01-01" : "",
        }),
      });
    });
    await page.route("**/api/car/plan", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ ...fullPlanBody(), skip_today: { active: skipActive } }),
      }));
    await mockCars(page);
    await page.goto("/");
    await page.getByTestId("nav-car").click();

    const toggle = page.getByTestId("car-skip-today-toggle");
    await expect(toggle).toHaveAttribute("role", "switch");
    await expect(page.getByTestId("car-skip-today-status")).toHaveCount(0);

    await toggle.check();
    await expect(page.getByTestId("car-skip-today-status")).toContainText("tot middernacht");
    await expect(toggle).toBeChecked();

    await toggle.uncheck();
    await expect(page.getByTestId("car-skip-today-status")).toHaveCount(0);
    await expect(toggle).not.toBeChecked();
  });

  // The compact dashboard card stays headless when the feature is off (covered in ui.spec.ts) —
  // but the full Car tab must not be left blank on a fresh install with no clue why.
  test("the full Car view shows an honest enable-it card when the charge planner is off", async ({
    page,
  }) => {
    await page.route("**/api/car/plan", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({ enabled: false, plan: null, soc: null, skip_today: { active: false } }),
      }));
    await page.goto("/");
    await page.getByTestId("nav-car").click();
    await expect(page.getByTestId("car-view")).toBeVisible();

    const card = page.getByTestId("car-card-disabled");
    await expect(card).toBeVisible();
    await expect(card).toContainText("Laadadvies staat uit");
    await expect(card).toContainText("Dit verandert niets aan de aansturing.");

    // Its button lands on Manage → Settings, deep-linked straight to the Car section — not just
    // the Settings tab in general.
    const link = page.getByTestId("car-enable-settings-link");
    await expect(link).toBeVisible();
    await link.click();
    await expect(page.getByTestId("manage-tab-settings")).toHaveAttribute("aria-selected", "true");
    await expect(page.getByTestId("group-ev")).toHaveAttribute("aria-current", "page");
    await expect(page.getByTestId("field-ev.advice_enabled")).toBeVisible();
  });
});

// "While the car charges" battery-mode section (feat/car-charge-modes, #365): the home-BATTERY's
// behaviour during a charging session — hold (default) / a fixed discharge wattage / match the
// predicted house load. Mode and wattage are a draft on the same sticky save bar as the schedule:
// a radio tap or wattage edit does not POST; Save posts both keys once; Discard restores them.
test.describe("Car view — while the car charges (battery mode)", () => {
  // A minimal control.* seed merged over the component's own defaults (hold/on/800W) — tests only
  // need to override what they care about. `/api/settings` POST is mocked per-test so every save
  // is deterministic and isolated from the real (mock) backend's persisted state.
  async function mockSettings(
    page: Page,
    controlValues: Record<string, unknown>,
    onPost?: (body: Record<string, unknown>) => void,
  ) {
    await page.route("**/api/settings", async (route) => {
      if (route.request().method() === "GET") {
        await route.fulfill({
          status: 200, contentType: "application/json",
          body: JSON.stringify({ schema: [], values: controlValues }),
        });
      } else {
        onPost?.(JSON.parse(route.request().postData() || "{}"));
        await route.fulfill({ status: 200, contentType: "application/json", body: "{}" });
      }
    });
  }

  test("mode cards render with hold selected by default", async ({ page }) => {
    await mockSettings(page, {});
    await mockCars(page);
    await page.goto("/");
    await page.getByTestId("nav-car").click();
    await page.locator(".ride-settings > summary").click();

    await expect(page.getByTestId("car-battery-mode")).toBeVisible();
    await expect(page.getByTestId("car-mode-hold-toggle")).toHaveAttribute("aria-checked", "true");
    await expect(page.getByTestId("car-mode-hold")).toHaveAttribute("aria-checked", "true");
    await expect(page.getByTestId("car-mode-only_charge")).toHaveAttribute("aria-checked", "false");
    await expect(page.getByTestId("car-mode-static_discharge")).toHaveAttribute("aria-checked", "false");
    await expect(page.getByTestId("car-mode-match_home_load")).toHaveAttribute("aria-checked", "false");
    // The wattage input only mounts once static_discharge is actually selected.
    await expect(page.getByTestId("car-mode-watts")).toHaveCount(0);
    await expect(page.getByTestId("car-mode-consequence")).toContainText(
      "holds and does not discharge",
    );
    await expect(page.getByTestId("car-save")).toHaveCount(0);
  });

  test("Only charge card drafts until Save", async ({ page }) => {
    let saved: Record<string, unknown> = {};
    let posts = 0;
    await mockSettings(page, {
      "control.hold_battery_when_car_charging": true,
      "control.car_charging_battery_mode": "hold",
      "control.car_discharge_w": 800,
    }, (body) => { saved = body; posts += 1; });
    await mockCars(page);
    await page.goto("/");
    await page.getByTestId("nav-car").click();
    await page.locator(".ride-settings > summary").click();

    await page.getByTestId("car-mode-only_charge").click();
    await expect(page.getByTestId("car-mode-only_charge")).toHaveAttribute("aria-checked", "true");
    await expect(page.getByTestId("car-mode-consequence")).toContainText("planned grid buy");
    await expect(page.getByTestId("car-save")).toBeEnabled();
    expect(posts).toBe(0);

    await page.getByTestId("car-save").click();
    await expect.poll(() => posts).toBe(1);
    expect(saved["control.car_charging_battery_mode"]).toBe("only_charge");
    expect(saved["control.car_discharge_w"]).toBe(800);
  });

  test("a radio tap does not POST; Save posts mode and wattage once", async ({ page }) => {
    let saved: Record<string, unknown> = {};
    let posts = 0;
    await mockSettings(page, {
      "control.hold_battery_when_car_charging": true,
      "control.car_charging_battery_mode": "hold",
      "control.car_discharge_w": 800,
    }, (body) => { saved = body; posts += 1; });
    await mockCars(page);
    await page.goto("/");
    await page.getByTestId("nav-car").click();
    await page.locator(".ride-settings > summary").click();

    await expect(page.getByTestId("car-mode-watts")).toHaveCount(0);
    await page.getByTestId("car-mode-static_discharge").click();

    await expect(page.getByTestId("car-mode-static_discharge")).toHaveAttribute("aria-checked", "true");
    await expect(page.getByTestId("car-mode-watts")).toBeVisible();
    await expect(page.getByTestId("car-mode-watts-input")).toHaveValue("800");
    await expect(page.getByTestId("car-mode-consequence")).toContainText(
      "discharges at a fixed 800 W",
    );
    await expect(page.getByTestId("car-save")).toBeEnabled();
    expect(posts).toBe(0);

    await page.getByTestId("car-save").click();
    await expect(page.getByTestId("car-saved")).toBeVisible();
    expect(posts).toBe(1);
    expect(saved).toEqual({
      "control.car_charging_battery_mode": "static_discharge",
      "control.car_discharge_w": 800,
    });
  });

  test("Discard restores the saved mode and wattage without a POST", async ({ page }) => {
    let posts = 0;
    await mockSettings(page, {
      "control.hold_battery_when_car_charging": true,
      "control.car_charging_battery_mode": "hold",
      "control.car_discharge_w": 800,
    }, () => { posts += 1; });
    await mockCars(page);
    await page.goto("/");
    await page.getByTestId("nav-car").click();
    await page.locator(".ride-settings > summary").click();

    await page.getByTestId("car-mode-static_discharge").click();
    await page.getByTestId("car-mode-watts-input").fill("1200");
    await expect(page.getByTestId("car-mode-consequence")).toContainText(
      "discharges at a fixed 1200 W",
    );
    expect(posts).toBe(0);

    await page.getByTestId("car-discard").click();

    await expect(page.getByTestId("car-mode-hold")).toHaveAttribute("aria-checked", "true");
    await expect(page.getByTestId("car-mode-static_discharge")).toHaveAttribute("aria-checked", "false");
    await expect(page.getByTestId("car-mode-watts")).toHaveCount(0);
    await expect(page.getByTestId("car-mode-consequence")).toContainText(
      "holds and does not discharge",
    );
    await expect(page.getByTestId("car-save")).toHaveCount(0);
    expect(posts).toBe(0);
  });

  test("selecting automatic mode still saves mode and wattage in one POST", async ({ page }) => {
    let saved: Record<string, unknown> = {};
    let posts = 0;
    await mockSettings(page, {
      "control.hold_battery_when_car_charging": true,
      "control.car_charging_battery_mode": "hold",
      "control.car_discharge_w": 800,
    }, (body) => { saved = body; posts += 1; });
    await mockCars(page);
    await page.goto("/");
    await page.getByTestId("nav-car").click();
    await page.locator(".ride-settings > summary").click();

    await page.getByTestId("car-mode-match_home_load").click();

    await expect(page.getByTestId("car-mode-match_home_load")).toHaveAttribute("aria-checked", "true");
    await expect(page.getByTestId("car-mode-consequence")).toContainText(
      "covers the house automatically",
    );
    expect(posts).toBe(0);

    await page.getByTestId("car-save").click();
    await expect(page.getByTestId("car-saved")).toBeVisible();
    expect(posts).toBe(1);
    expect(saved).toEqual({
      "control.car_charging_battery_mode": "match_home_load",
      "control.car_discharge_w": 800,
    });
  });

  test("a failed save shows the error in the bar and keeps the draft", async ({ page }) => {
    let posts = 0;
    await page.route("**/api/settings", async (route) => {
      if (route.request().method() === "GET") {
        await route.fulfill({
          status: 200, contentType: "application/json",
          body: JSON.stringify({
            schema: [],
            values: {
              "control.hold_battery_when_car_charging": true,
              "control.car_charging_battery_mode": "hold",
              "control.car_discharge_w": 800,
            },
          }),
        });
        return;
      }
      posts += 1;
      await route.fulfill({
        status: 422, contentType: "application/json",
        body: JSON.stringify({ errors: { "control.car_charging_battery_mode": "Rejected" } }),
      });
    });
    await mockCars(page);
    await page.goto("/");
    await page.getByTestId("nav-car").click();
    await page.locator(".ride-settings > summary").click();

    await page.getByTestId("car-mode-static_discharge").click();
    expect(posts).toBe(0);
    await page.getByTestId("car-save").click();

    await expect(page.getByTestId("car-save-error")).toContainText("Rejected");
    await expect(page.getByTestId("car-mode-static_discharge")).toHaveAttribute("aria-checked", "true");
    page.once("dialog", dialog => dialog.dismiss());
    await page.getByTestId("nav-day").click();
    await expect(page.getByTestId("car-mode-static_discharge")).toHaveAttribute("aria-checked", "true");
    page.once("dialog", dialog => dialog.accept());
    await page.getByTestId("nav-day").click();
    await expect(page.getByTestId("personal-day")).toBeVisible();
    expect(posts).toBe(1);
  });

  test("the fixed-power physics warning appears only above the home's usual draw", async ({ page }) => {
    let posts = 0;
    await mockSettings(page, {
      "control.hold_battery_when_car_charging": true,
      "control.car_charging_battery_mode": "static_discharge",
      "control.car_discharge_w": 400,
    }, () => { posts += 1; });
    await page.route("**/api/status", (route) =>
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({
          dry_run: true, dev_mode: "mock", soc_pct: 50, grid_power_w: 0, solar_power_w: 0,
          battery_power_w: 0, house_load_w: 600, non_ev_load_w: 600,
        }),
      }));
    await mockCars(page);
    await page.goto("/");
    await page.getByTestId("nav-car").click();
    await page.locator(".ride-settings > summary").click();

    const input = page.getByTestId("car-mode-watts-input");
    await expect(input).toHaveValue("400");
    await expect(page.getByTestId("car-mode-watts-warning")).toHaveCount(0);

    // Below the (mocked) 600 W usual draw — still no warning.
    await input.fill("500");
    await expect(page.getByTestId("car-mode-watts-warning")).toHaveCount(0);

    // Above it — the honest physics line appears before Save, while the field still holds 900
    // (no blur-to-commit, and no POST yet).
    await input.fill("900");
    await expect(page.getByTestId("car-mode-watts-warning")).toBeVisible();
    await expect(page.getByTestId("car-mode-watts-warning")).toContainText(
      "Meer dan je huis nu verbruikt. Een deel kan naar de auto gaan.");
    await expect(input).toBeFocused();
    expect(posts).toBe(0);
    await expect(page.getByTestId("car-save")).toBeEnabled();

    // Back below — the warning clears again (it's a live, honest comparison, not a one-shot flag).
    await input.fill("500");
    await expect(page.getByTestId("car-mode-watts-warning")).toHaveCount(0);
  });

  test("mode cards are keyboard-operable: arrow keys move + select, space activates", async ({ page }) => {
    await mockSettings(page, {});
    await mockCars(page);
    await page.goto("/");
    await page.getByTestId("nav-car").click();
    await page.locator(".ride-settings > summary").click();

    // Order matches CAR_MODE_ORDER: hold → only_charge → static_discharge → match_home_load.
    const hold = page.getByTestId("car-mode-hold");
    const onlyCharge = page.getByTestId("car-mode-only_charge");
    const staticOpt = page.getByTestId("car-mode-static_discharge");
    const matchOpt = page.getByTestId("car-mode-match_home_load");

    await expect(hold).toHaveAttribute("aria-checked", "true");
    await expect(hold).toHaveAttribute("tabindex", "0");
    await expect(onlyCharge).toHaveAttribute("tabindex", "-1");
    await expect(staticOpt).toHaveAttribute("tabindex", "-1");

    // Arrow-right from the focused (selected) card moves focus AND selects the next one.
    await hold.focus();
    await hold.press("ArrowRight");
    await expect(onlyCharge).toHaveAttribute("aria-checked", "true");
    await expect(onlyCharge).toBeFocused();

    await onlyCharge.press("ArrowRight");
    await expect(staticOpt).toHaveAttribute("aria-checked", "true");
    await expect(staticOpt).toBeFocused();
    await expect(page.getByTestId("car-mode-watts")).toBeVisible();

    await staticOpt.press("ArrowRight");
    await expect(matchOpt).toHaveAttribute("aria-checked", "true");
    await expect(matchOpt).toBeFocused();

    await matchOpt.press("ArrowLeft");
    await expect(staticOpt).toHaveAttribute("aria-checked", "true");
    await expect(staticOpt).toBeFocused();

    // Space activates a focused card directly (native <button> semantics) — reach `hold` by
    // focusing it programmatically (a screen-reader/keyboard user would arrow back to it; arrow
    // navigation is already covered above) and confirm Space alone selects it.
    await hold.focus();
    await hold.press("Space");
    await expect(hold).toHaveAttribute("aria-checked", "true");
  });
});

test("journey preview shows the selected charge and never sends commands", async ({ page }) => {
  const writes: string[] = [];
  page.on("request", r => {
    if (r.method() !== "GET" && r.url().includes("/api/car/")) writes.push(r.url());
  });
  const body = fullPlanBody();
  body.soc.stale = false;
  const journey = {
    version: "original", simulation: true, efficiency: 0.9,
    "recommended": {
      "ready_by": "2026-06-30T07:30:00+02:00",
      "status": "planned",
      "target_pct": 80,
      "end_pct": 80,
      "solar_kwh": 4,
      "grid_kwh": 20.83,
      "cost_eur": 2.1,
      "finish_at": "2026-06-30T04:15:00+02:00",
      "windows": [
        {
          "start": "2026-06-29T14:00:00+02:00",
          "end": "2026-06-29T15:00:00+02:00",
          "power_w": 4000, pv_w: 5000, house_w: 700, battery_w: 300, solar_kwh: 4, grid_kwh: 0,
          "source": "solar",
          "end_pct": 60,
          "cost_eur": 0
        },
        {
          "start": "2026-06-30T02:00:00+02:00",
          "end": "2026-06-30T04:15:00+02:00",
          "power_w": 9259, pv_w: 0, house_w: 450, battery_w: null, solar_kwh: 0, grid_kwh: 20.83,
          "source": "grid",
          "end_pct": 80,
          "cost_eur": 2.1
        }
      ]
    },
    "immediate": {
      "ready_by": "2026-06-30T07:30:00+02:00",
      "status": "planned",
      "target_pct": 80,
      "end_pct": 80,
      "solar_kwh": 0,
      "grid_kwh": 20.83,
      "cost_eur": 5.2,
      "finish_at": "2026-06-29T14:54:00+02:00",
      "windows": [
        {
          "start": "2026-06-29T13:00:00+02:00",
          "end": "2026-06-29T14:54:00+02:00",
          "power_w": 10964,
          "source": "grid",
          "end_pct": 80,
          "cost_eur": 5.2
        }
      ]
    },
    "prices_complete": true,
    "solar_complete": true,
    "home_complete": true,
    "limited": false,
    "advisory_only": true
  };
  await page.route("**/api/car/plan", route => route.fulfill({ json: {
    ...body, journey, time_zone: "Europe/Amsterdam", next_trip_supported: true,
    parallel:{declared:true,tracking:false,source:"tibber",sessions:[]},
  }}));
  await page.route(/\/api\/car\/plan\?/,route=>{
    const params=new URL(route.request().url()).searchParams;
    const away=params.get("away")==="2026-06-29";
    return route.fulfill({ json: {
      version:params.get("sun_pct")==="125"?"expired":"original",
      option:{...journey.recommended,grid_kwh:away?25:23,solar_kwh:away?0:2,cost_eur:4.5},
    }});
  });
  await mockCars(page);
  await page.goto("/");
  await page.getByTestId("nav-car").click();
  const ride = page.getByTestId("journey");
  await expect(ride).toBeVisible();
  await expect(ride.locator("#evcar")).toHaveCount(1);
  await page.evaluate(() => {
    localStorage.setItem("ems.art.v1","4124");
    window.dispatchEvent(new Event("ems.art.v1"));
  });
  await expect(ride.locator(".personal-car image")).toHaveCount(2);
  await expect(ride.locator(".cable .moving")).toHaveCount(1);
  for (const width of [1150, 360, 730]) {
    await page.setViewportSize({width,height:900});
    await ride.locator(".ride-list button").nth(1).click();
    await expect(ride.locator(".ride-hero strong").first()).toContainText("60%");
    await expect(ride.locator(".scene")).toHaveAttribute("data-sky", "day");
    await ride.locator(".ride-list button").nth(2).click();
    await expect(ride.locator(".scene")).toHaveAttribute("data-sky", "night");
    await ride.locator(".ride-readout button").click();
    await expect(ride.locator(".ride-hero strong").first()).toContainText("42%");
    expect(await ride.evaluate(e => e.scrollWidth <= e.clientWidth+1)).toBe(true);
    if (process.env.EMS_RIDE_SHOTS) await ride.screenshot({path: process.env.EMS_RIDE_SHOTS + width + ".png"});
  }
  await ride.locator(".ride-mode button").last().click();
  await expect(ride.locator(".flow-home")).toContainText("700 W");
  await ride.locator(".ride-mode button").first().click();
  await ride.getByRole("button",{name:"Minder",exact:true}).click();
  await expect(ride).toContainText("net 23 kWh");
  await ride.locator(".away-day").first().click();
  await expect(ride).toContainText("net 25 kWh");
  await ride.getByRole("button",{name:"Meer",exact:true}).click();
  await expect(ride).toContainText("Voorbeeld niet beschikbaar");
  await expect(ride).not.toContainText("net 25 kWh");
  await ride.getByRole("button",{name:"Terug naar mijn plan"}).click();
  await ride.getByRole("button",{name:"Terugblik",exact:true}).click();
  await expect(ride).toContainText("Nog geen vergelijking");
  await ride.getByRole("button",{name:"Meetgegevens",exact:true}).click();
  await expect(ride).toContainText("Praktijkproef");
  await ride.getByRole("button",{name:"Volgende rit",exact:true}).click();
  await ride.locator(".ride-actions button[aria-pressed]").click();
  await expect(ride.locator(".ride-list button")).toHaveCount(3);
  expect(writes).toEqual([]);
});

test("Joulo costs stay separate from the trial and fit narrow or unfolded screens",async ({page})=>{
  const charging_costs={access:"ReadWrite",status:"online",as_of:new Date().toISOString(),year:2026,
    position:{paid:8456,payable:650,reserved:0},months:[
      {month:"2026-12",cost:800,fee:300,net:500,wh:32000,sessions:[
        {end:"2026-12-19T13:00:00Z",state:"matched",charger_wh:32000,homewizard_wh:31990,
          joulo_wh:32000,cost:800,fee:300}]},
      {month:"2026-11",cost:null,fee:null,net:null,wh:null,sessions:[]}]};
  await page.route("**/api/car/plan",r=>r.fulfill({json:{...fullPlanBody(),charging_costs}}));
  await mockCars(page);
  await page.goto("/");
  await page.getByTestId("nav-car").click();
  const panel=page.locator(".ev-bill");
  await expect(panel.locator(".bill-summary")).toContainText(/5[.,]00/);
  for (const width of [320,375,630,852,980,1280]) {
    await page.setViewportSize({width,height:850});
    for (const name of ["Kosten","Sessies","Joulo","Regeling"]) {
      await panel.getByRole("button",{name,exact:true}).click();
      if(name==="Sessies"){
        await panel.locator("summary").click();
        await expect(panel).toContainText("HomeWizard");
      }
      if(name==="Joulo") await expect(panel).toContainText(/84[.,]56/);
      if(name==="Regeling") await expect(panel).toContainText("ReadWrite");
      expect(await panel.evaluate(el=>el.scrollWidth-el.clientWidth)).toBeLessThanOrEqual(1);
    }
  }
  await panel.locator("select").selectOption("2026-11");
  await expect(panel).toContainText("Geen afgeronde sessies");
});

test("installation check uses real read-only evidence and preserves detail across refresh", async ({page})=>{
  const writes:string[] = [];
  page.on("request",r=>{
    if (/\/api\/(car|peblar|settings|house|override)/.test(r.url()) && r.method()!=="GET") writes.push(r.url());
  });
  await page.goto("/");
  await page.getByTestId("nav-car").click();
  await page.getByRole("button",{name:"Installatiecheck",exact:true}).click();
  const panel = page.getByRole("dialog",{name:"Installatiecheck"});
  await expect(panel.locator(".ic-row")).toHaveCount(6);
  for(const width of [320,390,678,852,1280]) {
    await page.setViewportSize({width,height:820});
    expect(await panel.evaluate(el=>el.scrollWidth-el.clientWidth)).toBeLessThanOrEqual(1);
    await panel.locator(".ic-row").first().click();
    await expect(panel).toContainText("Nog niet gekoppeld");
    await panel.getByRole("button",{name:"Je eerste laadsessie"}).click();
    await expect(panel).toContainText("Meters vergelijken");
    await panel.getByRole("button",{name:"Alle controles"}).click();
  }
  await panel.locator(".ic-row").last().click();
  const response = page.waitForResponse(r=>r.url().endsWith("/api/car/plan"));
  await panel.getByRole("button",{name:"Vernieuwen"}).click();
  expect((await response).ok()).toBe(true);
  await expect(panel.getByRole("heading",{name:"EMS en Tibber"})).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(panel).not.toBeVisible();
  expect(writes).toEqual([]);
});
