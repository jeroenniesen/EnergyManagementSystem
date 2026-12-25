import type { Page } from "@playwright/test";
import { expect, test } from "./test";

const CHECKLIST_BASE = {
  headline: "Nog 1 stap tot EMS kan meekijken",
  steps_remaining: 1,
  watch_ready: false,
  readiness: { control_ready: false, sensing_ready: false },
};

function batteryItem(status: "Werkt" | "Ontbreekt") {
  return {
    key: "battery",
    sentence: "EMS ziet je batterij en weet hoe vol ze is.",
    status,
    button_label: "Batterij instellen",
    settings_section: "battery",
  };
}

function p1Item(status: "Werkt" | "Ontbreekt") {
  return {
    key: "p1",
    sentence: "De stroommeter op je meterkast stuurt actuele metingen door.",
    status,
    button_label: "Meter instellen",
    settings_section: "meters",
  };
}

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

function mockSettings(page: Page, p1Ip = "192.168.1.10") {
  return page.route("**/api/settings", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        schema: [],
        values: { "meters.p1_ip": p1Ip },
      }),
    });
  });
}

function installRestartPollInit(page: Page) {
  return page.addInitScript(() => {
    (window as unknown as { __EMS_RESTART_POLL__: { intervalMs: number; timeoutMs: number } })
      .__EMS_RESTART_POLL__ = { intervalMs: 80, timeoutMs: 3000 };
  });
}

async function clearWizardSession(page: Page) {
  await page.goto("/");
  await page.evaluate(() => sessionStorage.clear());
}

test.describe("Setup wizard battery (#291)", () => {
  test.beforeEach(async ({ page }) => {
    await installRestartPollInit(page);
    await clearWizardSession(page);
  });

  test("unreachable IP: one restart, error with IP, retry visible", async ({ page }) => {
    await mockAuthMe(page);
    await mockSettings(page);
    let checklistStatus: "Werkt" | "Ontbreekt" = "Ontbreekt";
    await page.route("**/api/setup/checklist", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          ...CHECKLIST_BASE,
          items: [batteryItem(checklistStatus)],
        }),
      });
    });
    await page.route("**/api/setup/settings", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ values: {}, restart_required: true }),
      });
    });
    let restartPosts = 0;
    await page.route("**/api/system/restart", async (route) => {
      restartPosts += 1;
      await route.fulfill({
        status: 202,
        contentType: "application/json",
        body: JSON.stringify({ restarting: true, boot_id: "boot-a" }),
      });
    });
    let healthCalls = 0;
    await page.route("**/health/live", async (route) => {
      healthCalls += 1;
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          status: "alive",
          boot_id: healthCalls >= 2 ? "boot-b" : "boot-a",
        }),
      });
    });

    await page.goto("/#setup");
    await page.getByTestId("setup-btn-battery").click();
    await page.getByTestId("setup-battery-ip").fill("192.168.99.50");
    const loadPromise = page.waitForEvent("load");
    await page.getByTestId("setup-battery-save").click();
    await expect(page.getByTestId("setup-battery-restarting")).toBeVisible();
    await loadPromise;

    await expect(page.getByTestId("setup-battery-wizard")).toBeVisible();
    await expect(page.getByTestId("setup-item-battery")).toContainText("Ontbreekt");
    await expect(page.getByTestId("setup-battery-error")).toContainText("192.168.99.50");
    await expect(page.getByTestId("setup-battery-retry")).toBeVisible();
    expect(restartPosts).toBe(1);
    await page.waitForTimeout(500);
    expect(restartPosts).toBe(1);
  });

  test("happy path: save, restart text, reload, battery Werkt", async ({ page }) => {
    await mockAuthMe(page);
    await mockSettings(page);
    let checklistStatus: "Werkt" | "Ontbreekt" = "Ontbreekt";
    await page.route("**/api/setup/checklist", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          ...CHECKLIST_BASE,
          headline: checklistStatus === "Werkt" ? "EMS kan meekijken" : CHECKLIST_BASE.headline,
          items: [batteryItem(checklistStatus)],
        }),
      });
    });
    await page.route("**/api/setup/settings", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ values: {}, restart_required: true }),
      });
    });
    await page.route("**/api/system/restart", async (route) => {
      checklistStatus = "Werkt";
      await route.fulfill({
        status: 202,
        contentType: "application/json",
        body: JSON.stringify({ restarting: true, boot_id: "boot-x" }),
      });
    });
    let healthCalls = 0;
    await page.route("**/health/live", async (route) => {
      healthCalls += 1;
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          status: "alive",
          boot_id: healthCalls >= 2 ? "boot-y" : "boot-x",
        }),
      });
    });

    await page.goto("/#setup");
    await page.getByTestId("setup-btn-battery").click();
    await page.getByTestId("setup-battery-ip").fill("192.168.1.60");
    const loadPromise = page.waitForEvent("load");
    await page.getByTestId("setup-battery-save").click();
    await expect(page.getByTestId("setup-battery-restarting")).toBeVisible();
    await loadPromise;

    await expect(page.getByTestId("setup-battery-success")).toBeVisible();
    await expect(page.getByTestId("setup-item-battery")).toContainText("Werkt");
  });
});

test.describe("Setup wizard P1 (#292)", () => {
  test.beforeEach(async ({ page }) => {
    await installRestartPollInit(page);
    await clearWizardSession(page);
  });

  test("unreachable IP: one restart, error with IP, retry visible", async ({ page }) => {
    await mockAuthMe(page);
    await mockSettings(page, "");
    let p1Status: "Werkt" | "Ontbreekt" = "Ontbreekt";
    await page.route("**/api/setup/checklist", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          ...CHECKLIST_BASE,
          items: [batteryItem("Werkt"), p1Item(p1Status)],
        }),
      });
    });
    await page.route("**/api/setup/settings", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ values: {}, restart_required: true }),
      });
    });
    let restartPosts = 0;
    await page.route("**/api/system/restart", async (route) => {
      restartPosts += 1;
      await route.fulfill({
        status: 202,
        contentType: "application/json",
        body: JSON.stringify({ restarting: true, boot_id: "boot-p1a" }),
      });
    });
    let healthCalls = 0;
    await page.route("**/health/live", async (route) => {
      healthCalls += 1;
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          status: "alive",
          boot_id: healthCalls >= 2 ? "boot-p1b" : "boot-p1a",
        }),
      });
    });

    await page.goto("/#setup");
    await page.getByTestId("setup-btn-p1").click();
    await page.getByTestId("setup-p1-wizard-ip").fill("192.168.88.20");
    const loadPromise = page.waitForEvent("load");
    await page.getByTestId("setup-p1-save").click();
    await expect(page.getByTestId("setup-p1-restarting")).toHaveText(
      "EMS start opnieuw om je P1-meter te zoeken. Dit duurt even, laat dit scherm open.",
    );
    await loadPromise;

    await expect(page.getByTestId("setup-p1-wizard")).toBeVisible();
    await expect(page.getByTestId("setup-item-p1")).toContainText("Ontbreekt");
    await expect(page.getByTestId("setup-p1-error")).toHaveText(
      "P1-meter niet gevonden op 192.168.88.20. Staan de meter en EMS op hetzelfde netwerk?",
    );
    await expect(page.getByTestId("setup-p1-retry")).toHaveText("Opnieuw proberen");
    expect(restartPosts).toBe(1);
  });

  test("preconfigured IP: form prefilled, restart only, no settings POST (#292 B3)", async ({
    page,
  }) => {
    await mockAuthMe(page);
    await mockSettings(page, "192.168.1.20");
    await page.route("**/api/setup/checklist", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          ...CHECKLIST_BASE,
          items: [batteryItem("Werkt"), p1Item("Ontbreekt")],
        }),
      });
    });
    let setupPosts = 0;
    await page.route("**/api/setup/settings", async (route) => {
      setupPosts += 1;
      await route.fulfill({ status: 500, body: "unexpected" });
    });
    let restartPosts = 0;
    await page.route("**/api/system/restart", async (route) => {
      restartPosts += 1;
      await route.fulfill({
        status: 202,
        contentType: "application/json",
        body: JSON.stringify({ restarting: true, boot_id: "boot-p1pref" }),
      });
    });
    let healthCalls = 0;
    await page.route("**/health/live", async (route) => {
      healthCalls += 1;
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          status: "alive",
          boot_id: healthCalls >= 2 ? "boot-p1pref2" : "boot-p1pref",
        }),
      });
    });

    await page.goto("/#setup");
    await page.getByTestId("setup-btn-p1").click();
    await expect(page.getByTestId("setup-p1-wizard-ip")).toHaveValue("192.168.1.20");
    await expect(page.getByTestId("setup-p1-error")).toHaveCount(0);
    const loadPromise = page.waitForEvent("load");
    await page.getByTestId("setup-p1-save").click();
    await expect(page.getByTestId("setup-p1-restarting")).toBeVisible();
    await loadPromise;
    expect(setupPosts).toBe(0);
    expect(restartPosts).toBe(1);
  });

  test("happy path: save, restart text, reload, p1 Werkt", async ({ page }) => {
    await mockAuthMe(page);
    await mockSettings(page, "");
    let p1Status: "Werkt" | "Ontbreekt" = "Ontbreekt";
    await page.route("**/api/setup/checklist", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          ...CHECKLIST_BASE,
          headline: p1Status === "Werkt" ? "EMS kan meekijken" : CHECKLIST_BASE.headline,
          items: [batteryItem("Werkt"), p1Item(p1Status)],
        }),
      });
    });
    await page.route("**/api/setup/settings", async (route) => {
      const body = JSON.parse(route.request().postData() || "{}");
      expect(body).toEqual({ "meters.p1_ip": "192.168.1.70" });
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ values: {}, restart_required: true }),
      });
    });
    await page.route("**/api/system/restart", async (route) => {
      p1Status = "Werkt";
      await route.fulfill({
        status: 202,
        contentType: "application/json",
        body: JSON.stringify({ restarting: true, boot_id: "boot-px" }),
      });
    });
    let healthCalls = 0;
    await page.route("**/health/live", async (route) => {
      healthCalls += 1;
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          status: "alive",
          boot_id: healthCalls >= 2 ? "boot-py" : "boot-px",
        }),
      });
    });

    await page.goto("/#setup");
    await page.getByTestId("setup-btn-p1").click();
    await page.getByTestId("setup-p1-wizard-ip").fill("192.168.1.70");
    const loadPromise = page.waitForEvent("load");
    await page.getByTestId("setup-p1-save").click();
    await expect(page.getByTestId("setup-p1-restarting")).toHaveText(
      "EMS start opnieuw om je P1-meter te zoeken. Dit duurt even, laat dit scherm open.",
    );
    await loadPromise;

    await expect(page.getByTestId("setup-p1-success")).toBeVisible();
    await expect(page.getByTestId("setup-item-p1")).toContainText("Werkt");
  });
});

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

test.describe("Setup wizard LAN discovery", () => {
  test.beforeEach(async ({ page }) => {
    await clearWizardSession(page);
  });

  test("found devices prefill the battery and P1 steps", async ({ page }) => {
    await mockAuthMe(page);
    await mockSettings(page, "");
    const state: Record<string, Status> = {
      battery: "Ontbreekt", p1: "Ontbreekt", prices: "Ontbreekt", forecast: "Ontbreekt", ev: "Optioneel",
    };
    await page.route("**/api/setup/checklist", (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(checklistFrom(state)) }));
    await page.route("**/api/setup/discover", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          devices: [
            { kind: "battery", ip: "192.168.1.50", brand: "Indevolt", model: "SolidFlex / PowerFlex", detail: "5.4 kWh · master" },
            { kind: "p1", ip: "192.168.1.10", brand: "HomeWizard", model: "P1 meter", detail: "" },
            { kind: "kwh", ip: "192.168.1.12", brand: "HomeWizard", model: "kWh meter", detail: "" },
          ],
          subnets: ["192.168.1.0/24"],
          duration_ms: 900,
        }),
      }));
    await page.goto("/#setup");
    await page.getByTestId("setup-discover").click();
    await expect(page.getByTestId("setup-discover-count")).toHaveText("3 apparaten gevonden");
    await page.getByTestId("setup-use-battery-192.168.1.50").click();
    await expect(page.getByTestId("setup-battery-ip")).toHaveValue("192.168.1.50");
    await page.getByTestId("setup-use-p1-192.168.1.10").click();
    await expect(page.getByTestId("setup-p1-wizard-ip")).toHaveValue("192.168.1.10");
    await page.getByTestId("setup-use-solar-192.168.1.12").click();
    await expect(page.getByTestId("setup-solar-ip")).toHaveValue("192.168.1.12");
  });

  test("nothing found explains what to check", async ({ page }) => {
    await mockAuthMe(page);
    await mockSettings(page);
    await page.route("**/api/setup/checklist", (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(checklistFrom({
        battery: "Ontbreekt", p1: "Ontbreekt", prices: "Ontbreekt", forecast: "Ontbreekt", ev: "Optioneel",
      })) }));
    await page.route("**/api/setup/discover", (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ devices: [], subnets: [], duration_ms: 1 }) }));
    await page.goto("/#setup");
    await page.getByTestId("setup-discover").click();
    await expect(page.getByTestId("setup-discover-none")).toContainText("Geen apparaten gevonden");
  });
});

test.describe("Setup wizard finish + restart (#295 / #296)", () => {
  test.beforeEach(async ({ page }) => {
    await clearWizardSession(page);
  });

  test("full mock flow: zero control.* requests, end screen, watch-only badge", async ({ page }) => {
    await mockAuthMe(page);
    const state: Record<string, Status> = {
      battery: "Ontbreekt", p1: "Ontbreekt", prices: "Ontbreekt", forecast: "Ontbreekt", ev: "Optioneel",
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
    await page.route("**/api/setup/discover", (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({
        devices: [
          { kind: "battery", ip: "192.168.1.50", brand: "Indevolt", model: "SolidFlex / PowerFlex", detail: "" },
          { kind: "p1", ip: "192.168.1.10", brand: "HomeWizard", model: "P1 meter", detail: "" },
        ],
        subnets: ["192.168.1.0/24"], duration_ms: 5,
      }) }));
    await page.route("**/api/setup/settings", async (route) => {
      const body = route.request().postDataJSON() as Record<string, unknown>;
      Object.assign(settingsValues, body);
      if ("battery.indevolt_ip" in body) state.battery = "Werkt";
      if ("meters.p1_ip" in body) state.p1 = "Werkt";
      if ("prices.tibber_token" in body) state.prices = "Werkt";
      if ("site.lat" in body) state.forecast = "Werkt";
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ok: true, restart_required: false, values: {} }) });
    });

    await page.goto("/#setup");
    await page.getByTestId("setup-discover").click();
    await page.getByTestId("setup-use-battery-192.168.1.50").click();
    await page.getByTestId("setup-battery-save").click();
    await expect(page.getByTestId("setup-battery-success")).toBeVisible();

    await page.getByTestId("setup-use-p1-192.168.1.10").click();
    await page.getByTestId("setup-p1-save").click();
    await expect(page.getByTestId("setup-p1-success")).toBeVisible();

    await page.getByTestId("setup-btn-prices").click();
    await page.getByLabel("Tibber-token").fill("tibber-test-token");
    await page.getByTestId("setup-prices-wizard").getByRole("button", { name: "Opslaan en testen" }).click();
    await expect(page.getByTestId("setup-item-prices").getByText("Werkt", { exact: true })).toBeVisible();

    await page.getByTestId("setup-btn-forecast").click();
    await page.getByTestId("setup-lat").fill("52.37");
    await page.getByTestId("setup-lon").fill("4.9");
    await page.getByTestId("setup-location-save").click();

    // EV is optional: "Later doen" keeps it Optioneel and it does not block the end screen.
    await page.getByTestId("setup-btn-ev").click();
    await page.getByTestId("setup-ev-later").click();
    await expect(page.getByTestId("setup-ev-later-note")).toBeVisible();
    await expect(page.getByTestId("setup-item-ev").getByText("Optioneel")).toBeVisible();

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
    await expect(page.getByTestId("setup-battery-wizard")).toHaveCount(0);
  });
});

test("New battery towers require a preview of the exact addresses", async ({ page }) => {
  await clearWizardSession(page);
  await mockAuthMe(page);
  await mockSettings(page);
  await page.route("**/api/setup/checklist", route => route.fulfill({
    json: { ...CHECKLIST_BASE, items: [batteryItem("Ontbreekt")] },
  }));
  const addresses: string[][] = [];
  let saves = 0;
  await page.route("**/api/settings/house", route => {
    const body = route.request().postDataJSON();
    addresses.push(body.addresses);
    return route.fulfill({ json: {
      towers: body.addresses.map((ip: string, index: number) => ({
        ip, role: index ? "slave" : "master", capacity_kwh: 5.4, soc_pct: 0,
      })),
      total_kwh: 10.8, ems: {},
    } });
  });
  await page.route("**/api/setup/settings", route => {
    saves++;
    expect(route.request().postDataJSON()["battery.indevolt_ips_extra"]).toBe("192.168.1.23");
    return route.fulfill({ json: { restart_required: false } });
  });
  await page.goto("/#setup");
  await page.getByTestId("setup-btn-battery").click();
  await page.getByTestId("setup-battery-ip").fill("192.168.1.20");
  await page.locator("#setup-extra-towers").fill("192.168.1.22");
  await page.getByRole("button", { name: "Instellingen uitlezen" }).click();
  await expect(page.locator(".hh-wrap")).toContainText("10.8 kWh");
  await page.locator("#setup-extra-towers").fill("192.168.1.23");
  await page.getByTestId("setup-battery-save").click();
  await expect(page.locator(".hh-wrap")).toContainText("192.168.1.23");
  expect(saves).toBe(0);
  expect(addresses.at(-1)).toEqual(["192.168.1.20", "192.168.1.23"]);
  await page.getByTestId("setup-battery-save").click();
  await expect.poll(() => saves).toBe(1);
});
