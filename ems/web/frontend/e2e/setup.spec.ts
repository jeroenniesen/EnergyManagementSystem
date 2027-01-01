import type { Page } from "@playwright/test";
import { expect, test } from "./test";

function mockAuthMe(page: Page) {
  return page.route("**/api/auth/me", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        username: "e2e-admin",
        role: "admin",
        kind: "session",
        restart_available: { available: true, reason: "ok" },
        restart_pending: false,
      }),
    });
  });
}

async function clearWizardSession(page: Page) {
  await page.goto("/");
  await page.evaluate(() => sessionStorage.clear());
}

// ---- #294 / #295 / #296 + LAN discovery ---------------------------------------------------------

type Status = "Werkt" | "Ontbreekt" | "Optioneel" | "Nodig om te sturen";
const ITEM_META: Record<string, { sentence: string; button: string; section: string }> = {
  battery: { sentence: "EMS ziet je batterij en weet hoe vol ze is.", button: "Batterij instellen", section: "battery" },
  p1: { sentence: "De stroommeter op je meterkast stuurt actuele metingen door.", button: "Meter instellen", section: "meters" },
  prices: { sentence: "Je dynamische stroomprijzen komen binnen van Tibber.", button: "Prijzen instellen", section: "prices" },
  forecast: { sentence: "Je locatie staat goed, zodat EMS je zonne-opbrengst kan voorspellen.", button: "Locatie instellen", section: "site" },
  ev: { sentence: "De laadpaal van je elektrische auto wordt apart gemeten.", button: "Auto instellen", section: "meters" },
};
const REQUIRED = ["battery", "p1", "prices", "forecast"];

function checklistFrom(state: Record<string, Status>, forecastKwh: number | null = null) {
  const open = REQUIRED.filter((k) => state[k] !== "Werkt");
  return {
    headline: open.length ? `Nog ${open.length} stappen tot EMS kan meekijken` : "EMS kan meekijken",
    steps_remaining: open.filter((k) => k === "battery" || k === "p1").length,
    watch_ready: !open.includes("battery") && !open.includes("p1"),
    complete: open.length === 0,
    first_open_step: open[0] ?? null,
    forecast_tomorrow_kwh: forecastKwh,
    readiness: { control_ready: false, sensing_ready: false },
    items: Object.keys(ITEM_META).map((key) => ({
      key,
      sentence: ITEM_META[key].sentence,
      status: state[key],
      button_label: ITEM_META[key].button,
      settings_section: ITEM_META[key].section,
      optional: key === "ev",
    })),
  };
}

const DONE_TEXT =
  "Alles gekoppeld. EMS kijkt nu mee en stuurt je batterij nog niet. Na een paar dagen zie je " +
  "in Inzichten wat slim sturen had opgeleverd. Sturen zet je zelf aan in Instellingen.";

test.describe("Setup wizard location + forecast (#294)", () => {
  test.beforeEach(async ({ page }) => {
    await clearWizardSession(page);
  });

  test("no forecast yet: 'volgt binnen een uur'; a real forecast shows the number", async ({ page }) => {
    await mockAuthMe(page);
    const state: Record<string, Status> = {
      battery: "Werkt", p1: "Werkt", prices: "Werkt", forecast: "Ontbreekt", ev: "Optioneel",
    };
    let kwh: number | null = null;
    const posts: Record<string, unknown>[] = [];
    await page.route("**/api/setup/checklist", (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(checklistFrom(state, kwh)) }));
    await page.route("**/api/settings", (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ schema: [], values: { "site.kwp": 3 } }) }));
    await page.route("**/api/setup/settings", async (route) => {
      posts.push(route.request().postDataJSON());
      state.forecast = "Werkt";
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ok: true, restart_required: false, values: {} }) });
    });
    await page.goto("/#setup");
    await page.getByTestId("setup-btn-forecast").click();
    const wizard = page.getByTestId("setup-location-wizard");
    await expect(wizard.getByTestId("setup-forecast-note")).toHaveText("Verwachting volgt binnen een uur");
    await expect(wizard.getByTestId("setup-map")).toBeVisible();
    // Clicking the map drops a pin and fills both coordinates.
    await wizard.getByTestId("setup-map").click({ position: { x: 120, y: 120 } });
    await expect(wizard.getByTestId("setup-map-pin")).toBeVisible();
    await expect(wizard.getByTestId("setup-lat")).not.toHaveValue("");
    await expect(wizard.getByTestId("setup-lon")).not.toHaveValue("");
    // Out of range is caught before anything is sent.
    await wizard.getByTestId("setup-lat").fill("95");
    await wizard.getByTestId("setup-lon").fill("4.9");
    await wizard.getByTestId("setup-location-save").click();
    await expect(wizard.getByRole("alert")).toHaveText("Vul een breedtegraad in tussen -90 en 90.");
    expect(posts).toHaveLength(0);
    await wizard.getByTestId("setup-lat").fill("52.37");
    await wizard.getByTestId("setup-location-save").click();
    await expect.poll(() => posts.length).toBe(1);
    expect(posts[0]).toEqual({ "site.lat": 52.37, "site.lon": 4.9, "site.kwp": 3 });
    await expect(page.getByTestId("setup-item-forecast").getByText("Werkt")).toBeVisible();

    kwh = 12.4;
    await page.reload();
    await expect(page.getByTestId("setup-item-forecast").getByTestId("setup-forecast-note"))
      .toHaveText("Verwachting morgen: ~12,4 kWh");
  });
});

test.describe("Setup wizard finish + restart (#295 / #296)", () => {
  test.beforeEach(async ({ page }) => {
    await clearWizardSession(page);
  });

  test("prices and location: zero control.* requests, end screen, watch-only badge", async ({ page }) => {
    await mockAuthMe(page);
    const state: Record<string, Status> = {
      battery: "Werkt", p1: "Werkt", prices: "Ontbreekt", forecast: "Ontbreekt", ev: "Optioneel",
    };
    const settingsValues: Record<string, unknown> = {};
    const sent: string[] = [];
    page.on("request", (req) => {
      if (req.url().includes("/api/")) sent.push(`${req.method()} ${req.url()} ${req.postData() ?? ""}`);
    });
    await page.route("**/api/setup/checklist", (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(checklistFrom(state)) }));
    await page.route("**/api/settings", (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ schema: [], values: settingsValues }) }));
    await page.route("**/api/setup/settings", async (route) => {
      const body = route.request().postDataJSON() as Record<string, unknown>;
      Object.assign(settingsValues, body);
      if ("prices.tibber_token" in body) state.prices = "Werkt";
      if ("site.lat" in body) state.forecast = "Werkt";
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ok: true, restart_required: false, values: {} }) });
    });

    await page.goto("/#setup");
    await page.getByTestId("setup-btn-prices").click();
    await page.getByLabel("Tibber-token").fill("tibber-test-token");
    await page.getByTestId("setup-prices-wizard").getByRole("button", { name: "Opslaan en testen" }).click();
    await expect(page.getByTestId("setup-item-prices").getByText("Werkt", { exact: true })).toBeVisible();

    await page.getByTestId("setup-btn-forecast").click();
    await page.getByTestId("setup-lat").fill("52.37");
    await page.getByTestId("setup-lon").fill("4.9");
    await page.getByTestId("setup-location-save").click();

    // EV is optional and does not block the end screen.
    await expect(page.getByTestId("setup-done-text")).toHaveText(DONE_TEXT);
    // The end screen offers no control switch: its only button leads to the overview.
    await expect(page.getByTestId("setup-done").getByRole("button")).toHaveText(["Naar het overzicht"]);

    await page.getByTestId("setup-done-dashboard").click();
    await expect(page.getByTestId("run-mode-badge")).toHaveAttribute("data-state", "no");

    const controlHits = sent.filter((line) => line.includes("control."));
    expect(controlHits).toEqual([]);
  });

  test("Settings 'Setup opnieuw doorlopen' opens the first step that is not green", async ({ page }) => {
    await mockAuthMe(page);
    await page.route("**/api/setup/checklist", (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(checklistFrom({
        battery: "Werkt", p1: "Werkt", prices: "Ontbreekt", forecast: "Werkt", ev: "Optioneel",
      })) }));
    await page.goto("/#manage/settings/meters");
    await expect(page.getByTestId("settings-setup-link")).toBeVisible();
    // Commissioning-only fields are no longer editable in Settings.
    await expect(page.getByTestId("field-meters.p1_ip")).toHaveCount(0);
    await page.getByTestId("settings-rerun-setup").click();
    await expect(page).toHaveURL(/#setup$/);
    await expect(page.getByTestId("setup-prices-wizard")).toBeVisible();
  });
});

test("device steps and the add button open the one route and return to setup", async ({ page }) => {
  await clearWizardSession(page);
  await page.route("**/api/setup/checklist", (route) => route.fulfill({ json: checklistFrom({
    battery: "Ontbreekt", p1: "Ontbreekt", prices: "Ontbreekt", forecast: "Ontbreekt", ev: "Optioneel",
  }) }));
  for (const id of ["setup-add-device", "setup-btn-battery", "setup-btn-p1", "setup-btn-ev"]) {
    await page.goto("/#setup");
    await page.getByTestId(id).click();
    await expect(page).toHaveURL(/#manage\/settings\/add-device$/);
    await page.getByTestId("add-device").getByRole("button", { name: /Annuleren|Terug/ }).click();
    await expect(page).toHaveURL(/#setup$/);
  }
});
