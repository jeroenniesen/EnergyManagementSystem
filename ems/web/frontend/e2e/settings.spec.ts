import type { Page } from "@playwright/test";
import { expect, test } from "./test";

import { mockRoute } from "./route-mock";

async function signInAdmin(page: Page) {
  const login = await page.request.post("/api/auth/login", {
    data: { username: "e2e-admin", password: "e2e-password-1234" },
  });
  expect(login.ok()).toBeTruthy();
  const { token } = await login.json();
  await page.context().setExtraHTTPHeaders({});
  await page.addInitScript((t) => localStorage.setItem("ems.token", t), token);
  return token;
}

// A small stand-in schema for the mocked-API tests (so they never touch the shared dev DB
// or race other workers). The real schema is exercised by the read-only tests below.
const SCHEMA = [
  {
    key: "planner.charge_slots", label: "Charge window", type: "int", default: 12,
    group: "planner", help: "", min: 1, max: 96, options: null, step: null, unit: "slots",
  },
  {
    key: "ui.theme", label: "Theme", type: "enum", default: "auto",
    group: "ui", help: "", min: null, max: null,
    options: ["auto", "dark", "light"], step: null, unit: "",
  },
];
const BASE_VALUES: Record<string, number | string> = {
  "planner.charge_slots": 12,
  "ui.theme": "auto",
};

test.describe("EMS settings", () => {
  test("GET /api/settings returns schema and effective values", async ({ request }) => {
    const r = await request.get("/api/settings");
    expect(r.ok()).toBeTruthy();
    const b = await r.json();
    expect(Array.isArray(b.schema)).toBeTruthy();
    expect(b.schema.some((f: { key: string }) => f.key === "ui.theme")).toBeTruthy();
    // Keys contain dots; toHaveProperty would treat them as nested paths, so check keys directly.
    expect(Object.keys(b.values)).toContain("planner.charge_slots");
  });

  // auth slice 3 web: the "app" project is authenticated with a migrated shared-token ACCESS
  // token (see auth.setup.ts / e2e-auth.ts) — kind "access", not "session". The API tokens panel
  // must render its quiet sign-in hint here, never the manage UI (design §5: the whole
  // /api/auth/tokens* surface is interactive-session-only) — this is exactly the scenario the
  // requirement calls out: a real access-token caller must see the hint, not a 403-driven mess.
  test("account tokens panel shows the sign-in hint (not the manage UI) for an access-token caller", async ({
    page,
  }) => {
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    // Account / API tokens live under Access & security — not above the Settings menu.
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("group-access").click();
    const panel = page.getByTestId("account-tokens");
    await expect(panel).toBeVisible();
    await expect(page.getByTestId("account-tokens-hint")).toBeVisible();
    await expect(page.getByTestId("account-tokens-list")).toHaveCount(0);
    await expect(page.getByLabel("Name", { exact: true })).toHaveCount(0);
  });

  test("the solar-confidence planner setting renders as a drag slider", async ({ page }) => {
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    // Sidebar → open the Planner section in the content pane (one section at a time now).
    await page.getByTestId("topic-storage").click();
    await page.getByTestId("group-planner").click();
    const field = page.getByTestId("field-planner.solar_confidence");
    await expect(field).toBeVisible();
    // It's a drag slider (range input) with a live read-out, not a plain number box.
    await expect(field.locator("input[type=range]")).toBeVisible();
  });

  // #246 / B-35 slice 1: read-only "What EMS may do" card atop Control & safety.
  test("control section shows a read-only automation-bounds overview", async ({ page }) => {
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("group-control").click();
    const card = page.getByTestId("automation-bounds");
    await expect(card).toBeVisible();
    await expect(card.getByTestId("automation-bounds-summary")).toBeVisible();
    await expect(page.getByTestId("automation-bound-grid_fuse")).toBeVisible();
    await expect(page.getByTestId("automation-bound-min_reserve_soc")).toBeVisible();
    // Unset fuse must say so honestly — never invent a confirmed fuse.
    await expect(page.getByTestId("automation-bound-grid_fuse")).toContainText("Not confirmed");
  });

  // #197: main fuse must be chosen explicitly — unset shows a hint; custom reveals watts.
  test("main fuse picker defaults to unset with a hint; custom reveals watts", async ({ page }) => {
    await signInAdmin(page);
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-home").click();
    await page.getByTestId("group-grid").click();
    const fuse = page.getByTestId("field-control.grid_fuse");
    await expect(fuse).toBeVisible();
    await expect(fuse.locator("select")).toHaveValue("unset");
    await expect(page.getByTestId("grid-fuse-unset-hint")).toBeVisible();
    await expect(page.getByTestId("field-control.grid_limit_w")).toHaveCount(0);
    await fuse.locator("select").selectOption("3x25");
    await expect(page.getByTestId("grid-fuse-unset-hint")).toHaveCount(0);
    await expect(page.getByTestId("field-control.grid_limit_w")).toHaveCount(0);
    await fuse.locator("select").selectOption("custom");
    await expect(page.getByTestId("field-control.grid_limit_w")).toBeVisible();
  });

  // feat/ux-batch-3 (CLAUDE.md honesty ask): a read-only info callout under solar_confidence,
  // never a fake toggle — scenario-based planning isn't live yet.
  test("a read-only scenario-intelligence callout sits under solar confidence (no fake toggle)", async ({
    page,
  }) => {
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-storage").click();
    await page.getByTestId("group-planner").click();
    const hint = page.getByTestId("scenario-intelligence-hint");
    await expect(hint).toBeVisible();
    await expect(hint).toContainText("forecast dial the planner actually uses today");
    await expect(hint).toContainText("Scenario-based planning");
    await expect(hint).toContainText("pessimistic/expected/optimistic futures");
    // Informational only — no input/toggle inside the callout itself.
    await expect(hint.locator("input, button")).toHaveCount(0);
  });

  test("the sidebar groups sections; a section opens in the content pane on click", async ({
    page,
  }) => {
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    const s = page.getByTestId("settings");
    await expect(s).toBeVisible();
    // The sidebar lists the section titles (grouped under the settings headers).
    await expect(s).toContainText("Netaansluiting en laadgroep");
    await expect(s.getByTestId("group-meters")).toBeVisible();
    await expect(s).toContainText("Je installatie");
    await expect(s).toContainText("Persoonlijk");
    await expect(s).toContainText("Beheer");
    // Account / API tokens must not clutter the top of Settings — they live under Access.
    await expect(page.getByTestId("account-tokens")).toHaveCount(0);
    await expect(page.getByTestId("settings-access")).toHaveCount(0);
    // Opening a section shows its fields in the (single-column) content pane.
    await page.getByTestId("topic-personal").click();
    await page.getByTestId("group-ui").click();
    await expect(page.getByTestId("field-ui.theme")).toBeVisible();
    // The dashboard panels must be hidden while the Settings view is active.
    await expect(page.getByTestId("status-grid")).toHaveCount(0);
  });

  test("advanced fields hide behind an in-place Advanced divider (no global toggle)", async ({
    page,
  }) => {
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-storage").click();
    await page.getByTestId("group-planner").click();
    // The advanced planner economics are collapsed by default...
    await expect(page.getByTestId("field-planner.round_trip_efficiency")).toHaveCount(0);
    // ...and revealed by the section's own Advanced disclosure.
    await page.getByTestId("settings-advanced-toggle").click();
    await expect(page.getByTestId("settings-advanced-body")).toBeVisible();
    await expect(page.getByTestId("field-planner.round_trip_efficiency")).toBeVisible();
  });

  test("Settings shows meter addresses, all battery towers and coordinates without editing setup", async ({
    page, request,
  }) => {
    const settings = await (await request.get("/api/settings")).json();
    settings.installation_admin = true;
    Object.assign(settings.values, {
      "meters.p1_ip": "192.0.2.10", "meters.solar_ip": "192.0.2.11", "meters.car_ip": "",
      "battery.indevolt_ip": "192.0.2.20", "battery.indevolt_port": 8091,
      "battery.indevolt_ips_extra": "192.0.2.21, 192.0.2.22, ",
      "site.lat": 0, "site.lon": -4.125,
    });
    await page.route("**/api/settings", route => route.fulfill({ json: settings }));
    await page.goto("/#manage/settings/charger");
    const balancing = page.getByTestId("field-house.charger_load_balancing");
    await expect(balancing).toContainText("Dynamische load balancing");
    await expect(balancing.getByRole("switch")).not.toBeChecked();
    await balancing.getByRole("switch").click();
    await expect(balancing.getByRole("switch")).toBeChecked();
    await balancing.getByRole("switch").click();
    await page.goto("/#manage/settings/meters");
    const summary = page.getByTestId("settings-setup-link");
    await expect(summary.locator("dd")).toHaveText(["192.0.2.10", "192.0.2.11", "Niet ingesteld"]);
    await page.getByTestId("topic-storage").click();
    await page.getByTestId("group-battery").click();
    await expect(summary.locator("dd")).toHaveText(["192.0.2.20", "192.0.2.21", "192.0.2.22", "8091"]);
    const layout = () => summary.locator("dl > div").evaluateAll(items =>
      items.map(item => item.getBoundingClientRect().top)
    );
    expect(new Set(await layout()).size).toBe(2);
    await expect(page.getByTestId("field-battery.usable_kwh")).toBeVisible();
    await page.setViewportSize({ width: 320, height: 700 });
    expect(new Set(await layout()).size).toBe(4);
    expect(await summary.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
    await page.setViewportSize({ width: 1280, height: 720 });
    await page.getByTestId("topic-home").click();
    await page.getByTestId("group-site").click();
    await expect(summary.locator("dd")).toHaveText(["0°", "-4,125°"]);
    await expect(summary).not.toContainText("standaardwaarden");
    await expect(summary.locator("input")).toHaveCount(0);
  });

  test("installation fields reflow, remain searchable and save only edited values", async ({ page, request }) => {
    const settings = await (await request.get("/api/settings")).json();
    settings.installation_admin = true;
    Object.assign(settings.values, { "battery.usable_kwh": 10.8, "solar.forecast_provider": "solcast" });
    const posts: unknown[] = [];
    await page.route("**/api/settings", async route => {
      if (route.request().method() === "POST") {
        const patch = route.request().postDataJSON();
        posts.push(patch);
        Object.assign(settings.values, patch);
      }
      await route.fulfill({ json: settings });
    });
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.goto("/#manage/settings/battery");
    const fields = page.locator(".installation-block").first().locator(".field");
    await expect(fields).toHaveCount(2);
    const rows = () => fields.evaluateAll(nodes => new Set(nodes.map(n => n.getBoundingClientRect().top)).size);
    expect(await rows()).toBe(1);
    await page.setViewportSize({ width: 320, height: 680 });
    expect(await rows()).toBe(2);
    expect(await page.evaluate(() => document.body.scrollWidth)).toBeLessThanOrEqual(320);
    await page.setViewportSize({ width: 1280, height: 800 });
    const capacity = page.getByTestId("field-battery.usable_kwh").locator("input");
    await capacity.fill("11");
    await capacity.blur();
    await page.getByTestId("settings-save").click();
    await expect(page.getByTestId("settings-saved")).toBeVisible();
    expect(posts).toEqual([{ "battery.usable_kwh": 11 }]);
    await page.getByTestId("settings-search").fill("hellingshoek");
    await page.getByTestId("group-site").click();
    await expect(page.getByTestId("field-site.tilt")).toBeVisible();
    await expect(page.getByTestId("field-solar.solcast_api_key")).toHaveCount(1);
  });

  test("mobile location flags matching defaults and distinguishes missing data", async ({ page, request }) => {
    const settings = await (await request.get("/api/settings")).json();
    for (const field of settings.schema) {
      if (["site.lat", "site.lon"].includes(field.key)) settings.values[field.key] = field.default;
    }
    await page.route("**/api/settings", route => route.fulfill({ json: settings }));
    await page.setViewportSize({ width: 320, height: 700 });
    await page.goto("/#manage/settings/site");
    const summary = page.getByTestId("settings-setup-link");
    await expect(summary).toContainText("standaardwaarden");
    expect(await summary.evaluate(el => el.getBoundingClientRect().right)).toBeLessThanOrEqual(320);
    delete settings.values["site.lon"];
    await page.reload();
    await expect(summary.locator("dd").last()).toHaveText("Niet beschikbaar");
    await expect(summary).not.toContainText("standaardwaarden");
  });

  test("device IPs live in the guided setup; the Tibber token stays in Settings (#296)", async ({
    page,
  }) => {
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    // Commissioning-only fields are not editable here; the section points to Setup instead.
    await page.getByTestId("topic-home").click();
    await page.getByTestId("group-meters").click();
    await expect(page.getByTestId("settings-setup-link")).toBeVisible();
    await expect(page.getByTestId("field-meters.p1_ip")).toHaveCount(0);
    await page.getByTestId("topic-storage").click();
    await page.getByTestId("group-battery").click();
    await expect(page.getByTestId("field-battery.indevolt_ip")).toHaveCount(0);
    await page.getByTestId("topic-home").click();
    await page.getByTestId("group-site").click();
    await expect(page.getByTestId("field-site.lat")).toHaveCount(0);
    await expect(page.getByTestId("field-site.kwp")).toBeVisible();
    await page.getByTestId("topic-contract").click();
    await expect(page.getByTestId("field-prices.tibber_token")).toBeVisible();
    // Connection fields are flagged as needing a restart (#178: explicit apply badge).
    await expect(page.getByTestId("apply-prices.tibber_token")).toHaveText("needs restart");
  });

  test("live planner knobs show active-now apply badge", async ({ page }) => {
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-storage").click();
    await page.getByTestId("group-planner").click();
    await expect(page.getByTestId("apply-planner.solar_confidence")).toHaveText("Direct na opslaan");
  });

  test("watch-only and operational toggles are present, fail-safe defaults, restart-tagged", async ({
    page,
  }) => {
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("group-control").click();
    const watch = page.getByTestId("field-control.dry_run");
    await expect(watch).toBeVisible();
    await expect(watch).toContainText("Alleen meekijken");
    await expect(page.getByTestId("apply-control.dry_run")).toHaveText("needs restart");
    // Default ON (fail-safe watch-only) — #171.
    await expect(watch.locator("#set-control\\.dry_run")).toBeChecked();
    const op = page.getByTestId("field-control.operational");
    await expect(op).toBeVisible();
    await expect(op).toContainText("Batterijbediening toestaan");
    await expect(page.getByTestId("apply-control.operational")).toHaveText("needs restart");
    // Default OFF — the switch is unchecked, so the battery is never commanded.
    await expect(op.locator("#set-control\\.operational")).not.toBeChecked();
  });

  test("nightly full is opt-in and keeps the selected season", async ({ page, request }) => {
    const key = "strategy.nightly_full";
    const original = await (await request.get("/api/strategy")).json();
    expect(original.nightly_full).toBe(false);
    const token = await signInAdmin(page);
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-storage").click();
    await page.getByTestId("group-strategy").click();
    const toggle = page.getByRole("switch", { name: /Elke nacht vol/ });
    await expect(toggle).not.toBeChecked();
    await toggle.check();
    try {
      await page.getByTestId("settings-save").click();
      await expect(page.getByTestId("settings-saved")).toBeVisible();
      const saved = await (await request.get("/api/strategy")).json();
      expect(saved).toMatchObject({ nightly_full: true, mode: original.mode });
      await page.reload();
      await expect(toggle).toBeChecked();
      await expect(page.getByTestId("strategy-nightly")).toContainText("Elke nacht vol");
    } finally {
      const reset = await request.post("/api/settings", {
        headers: { Authorization: `Bearer ${token}` }, data: { [key]: false },
      });
      expect(reset.ok()).toBeTruthy();
    }
  });

  test("a boolean setting renders as a toggle switch that stays keyboard-togglable", async ({
    page,
  }) => {
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-storage").click();
    await page.getByTestId("group-strategy").click();
    const sw = page.locator("#set-strategy\\.summer_grid_topup");
    await expect(sw).toBeVisible();
    // Styled as a switch (role=switch) but still an <input type=checkbox> under the hood.
    await expect(sw).toHaveAttribute("role", "switch");
    await expect(sw).toHaveAttribute("type", "checkbox");
    await expect(sw).toBeChecked(); // default ON
    await sw.click();
    await expect(sw).not.toBeChecked(); // still togglable
  });

  test("search filters the sidebar and jumps to (and highlights) the matching field", async ({
    page,
  }) => {
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("settings-search").fill("efficiency");
    // The Planner section surfaces as a match, with a matched-field count.
    await expect(page.getByTestId("nav-count-planner")).toHaveText("1");
    // Selecting the result opens that section (auto-revealing its Advanced group) and highlights
    // the matched field — even though round_trip_efficiency is an advanced field.
    await page.getByTestId("group-planner").click();
    const field = page.getByTestId("field-planner.round_trip_efficiency");
    await expect(field).toBeVisible();
    await expect(
      page.locator(".field-highlight").getByTestId("field-planner.round_trip_efficiency"),
    ).toBeVisible();
    // Esc clears the search.
    await page.getByTestId("settings-search").press("Escape");
    await expect(page.getByTestId("settings-search")).toHaveValue("");
  });

  // EMS-50 / PR #451 Grok: under identity auth, Access has no visible schema fields, so field
  // search alone would drop group-access for every query — including "token" / "log out" that
  // should still find Account logout + API tokens now that they live in that section.
  test("signed-in search still finds Access for token and log out", async ({ page }) => {
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    const search = page.getByTestId("settings-search");

    await search.fill("token");
    await expect(page.getByTestId("group-access")).toBeVisible();

    await search.fill("log out");
    await expect(page.getByTestId("group-access")).toBeVisible();
    await page.getByTestId("group-access").click();
    await expect(page.getByTestId("account-tokens")).toBeVisible();
    // App project is an access-token caller → hint, not mint UI; logout still present.
    await expect(page.getByTestId("account-tokens-hint")).toBeVisible();
    await expect(page.getByTestId("logout")).toBeVisible();

    // Unrelated queries must not pin Access forever.
    await search.fill("efficiency");
    await expect(page.getByTestId("group-access")).toHaveCount(0);
    await expect(page.getByTestId("group-planner")).toBeVisible();
  });

  test("the sticky save bar appears on edit with the change count and saves", async ({ page }) => {
    let saved: Record<string, unknown> = {};
    await page.route("**/api/settings", async (route) => {
      if (route.request().method() === "POST") {
        saved = JSON.parse(route.request().postData() || "{}");
        await route.fulfill({
          status: 200, contentType: "application/json",
          body: JSON.stringify({ values: { ...BASE_VALUES, ...saved } }),
        });
      } else {
        await route.fulfill({
          status: 200, contentType: "application/json",
          body: JSON.stringify({ schema: SCHEMA, values: BASE_VALUES }),
        });
      }
    });
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-personal").click();
    await page.getByTestId("group-ui").click();
    // No save bar until something is dirty.
    await expect(page.getByTestId("settings-savebar")).toHaveCount(0);
    await page.locator("#set-ui\\.theme").selectOption("dark");
    const bar = page.getByTestId("settings-savebar");
    await expect(bar).toBeVisible();
    await expect(bar).toContainText("1 niet-opgeslagen wijziging");
    await page.getByTestId("settings-save").click();
    await expect(page.getByTestId("settings-saved")).toBeVisible();
    expect(saved["ui.theme"]).toBe("dark");
  });

  test("Discard reverts pending edits and hides the save bar", async ({ page }) => {
    await page.route("**/api/settings", async (route) => {
      if (route.request().method() === "GET") {
        await route.fulfill({
          status: 200, contentType: "application/json",
          body: JSON.stringify({ schema: SCHEMA, values: BASE_VALUES }),
        });
      } else {
        await route.fulfill({ status: 200, contentType: "application/json", body: "{}" });
      }
    });
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-personal").click();
    await page.getByTestId("group-ui").click();
    await page.locator("#set-ui\\.theme").selectOption("dark");
    await expect(page.getByTestId("settings-savebar")).toBeVisible();
    await page.getByTestId("settings-discard").click();
    await expect(page.getByTestId("settings-savebar")).toHaveCount(0);
    await expect(page.locator("#set-ui\\.theme")).toHaveValue("auto");
  });

  test("changing a planner setting shows a before/after plan-impact preview", async ({ page }) => {
    const SCHEMA_ADV = [
      {
        key: "planner.charge_slots", label: "Charge window", type: "int", default: 12,
        group: "planner", help: "", min: 1, max: 96, options: null, step: null, unit: "slots",
        advanced: true, applies: "live",
      },
    ];
    await page.route("**/api/settings", async (route) => {
      if (route.request().method() === "GET") {
        await route.fulfill({
          status: 200, contentType: "application/json",
          body: JSON.stringify({ schema: SCHEMA_ADV, values: { "planner.charge_slots": 12 } }),
        });
      } else {
        await route.fulfill({ status: 200, contentType: "application/json", body: "{}" });
      }
    });
    await page.route("**/api/plan-preview", async (route) => {
      const body = JSON.parse(route.request().postData() || "{}");
      const proposed = body["planner.charge_slots"] ?? 12;
      await route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({
          current: { summary: "charge 12×15m", savings_eur: 1.2, charge_slots: 12, discharge_slots: 8 },
          proposed: {
            summary: `charge ${proposed}×15m`, savings_eur: 0.7,
            charge_slots: proposed, discharge_slots: 8,
          },
        }),
      });
    });
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-storage").click();
    await page.getByTestId("group-planner").click();
    // charge_slots is advanced here — reveal it, then edit.
    await page.getByTestId("settings-advanced-toggle").click();
    const input = page.locator("#set-planner\\.charge_slots");
    await input.fill("4");
    await input.blur();
    // The impact panel appears (debounced) and shows the proposed plan.
    await expect(page.getByTestId("settings-impact")).toBeVisible();
    await expect(page.getByTestId("impact-proposed")).toContainText("charge 4×15m");
  });

  test("editing enables Save and shows a saved confirmation", async ({ page }) => {
    let saved: Record<string, unknown> = {};
    await page.route("**/api/settings", async (route) => {
      if (route.request().method() === "POST") {
        saved = JSON.parse(route.request().postData() || "{}");
        await route.fulfill({
          status: 200, contentType: "application/json",
          body: JSON.stringify({ values: { ...BASE_VALUES, ...saved } }),
        });
      } else {
        await route.fulfill({
          status: 200, contentType: "application/json",
          body: JSON.stringify({ schema: SCHEMA, values: BASE_VALUES }),
        });
      }
    });
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-personal").click();
    await page.getByTestId("group-ui").click();
    // The Save button lives in the sticky bar, which only exists once something is dirty.
    await expect(page.getByTestId("settings-save")).toHaveCount(0);
    await page.locator("#set-ui\\.theme").selectOption("dark");
    const save = page.getByTestId("settings-save");
    await expect(save).toBeEnabled();
    await save.click();
    await expect(page.getByTestId("settings-saved")).toBeVisible();
    expect(saved["ui.theme"]).toBe("dark");
  });

  test("mobile: the sidebar is a drill-in list (list → section → back)", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    // Starts on the section list: the sidebar is shown, the content pane hidden.
    await expect(page.getByTestId("topic-personal")).toBeVisible();
    await expect(page.getByTestId("settings-back")).toBeHidden();
    // Drill into a section: the content pane shows, the back button appears.
    await page.getByTestId("topic-personal").click();
    await page.getByTestId("group-ui").click();
    await expect(page.getByTestId("field-ui.theme")).toBeVisible();
    await expect(page.locator(".task-parent")).toBeVisible();
    // Back returns to the list.
    await page.locator(".task-parent").click();
    await expect(page.getByTestId("group-ui")).toBeVisible();
    await page.getByTestId("settings-back").click();
    await expect(page.getByTestId("field-ui.theme")).toBeHidden();
  });

  test("enum selects show humanised labels while submitting the raw token", async ({ page }) => {
    const SCHEMA_ENUM = [
      {
        key: "prices.export_price_model", label: "Export (feed-in) value", type: "enum",
        default: "net_metering", group: "prices", help: "",
        min: null, max: null, options: ["net_metering", "spot_minus_tax", "fixed"],
        step: null, unit: "", advanced: false, applies: "live",
      },
    ];
    let saved: Record<string, unknown> = {};
    await page.route("**/api/settings", async (route) => {
      if (route.request().method() === "POST") {
        saved = JSON.parse(route.request().postData() || "{}");
        await route.fulfill({
          status: 200, contentType: "application/json",
          body: JSON.stringify({ values: { "prices.export_price_model": saved["prices.export_price_model"] } }),
        });
      } else {
        await route.fulfill({
          status: 200, contentType: "application/json",
          body: JSON.stringify({
            schema: SCHEMA_ENUM, values: { "prices.export_price_model": "net_metering" },
          }),
        });
      }
    });
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-contract").click();
    const sel = page.locator("#set-prices\\.export_price_model");
    // No raw snake_case tokens on screen — options are humanised.
    await expect(sel.locator("option")).toContainText(["Net metering", "Spot minus tax", "Fixed"]);
    // The submitted VALUE stays the token.
    await sel.selectOption("spot_minus_tax");
    await page.getByTestId("settings-save").click();
    await expect(page.getByTestId("settings-saved")).toBeVisible();
    expect(saved["prices.export_price_model"]).toBe("spot_minus_tax");
  });

  test("an invalid value surfaces a per-field error from the API", async ({ page }) => {
    await page.route("**/api/settings", async (route) => {
      if (route.request().method() === "POST") {
        await route.fulfill({
          status: 422, contentType: "application/json",
          body: JSON.stringify({
            detail: "invalid settings",
            errors: { "ui.theme": "must be one of: auto, dark, light" },
          }),
        });
      } else {
        await route.fulfill({
          status: 200, contentType: "application/json",
          body: JSON.stringify({ schema: SCHEMA, values: BASE_VALUES }),
        });
      }
    });
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-personal").click();
    await page.getByTestId("group-ui").click();
    await page.locator("#set-ui\\.theme").selectOption("dark");
    await page.getByTestId("settings-save").click();
    await expect(page.getByTestId("err-ui.theme")).toBeVisible();
  });

  // B-60: advisor suggestions gain a one-tap "Apply" — still one confirm (the existing sticky
  // save bar), still reversible (Discard), still audit-logged server-side like any settings save.
  test.describe("night reserve learned vs configured (#335)", () => {
    const BATTERY_SCHEMA = [
      {
        key: "battery.min_reserve_soc",
        label: "Min reserve",
        type: "number",
        default: 10,
        group: "battery",
        help: "",
        min: 5,
        max: 50,
        options: null,
        step: 1,
        unit: "%",
        advanced: false,
        applies: "live",
      },
      {
        key: "battery.night_reserve_kwh",
        label: "Night reserve",
        type: "number",
        default: 2,
        group: "battery",
        help: "",
        min: 0,
        max: 20,
        options: null,
        step: 0.5,
        unit: "kWh",
        advanced: false,
        applies: "live",
      },
      {
        key: "battery.overnight_load_kwh",
        label: "Overnight load",
        type: "number",
        default: 6,
        group: "battery",
        help: "",
        min: 0,
        max: 50,
        options: null,
        step: 0.5,
        unit: "kWh",
        advanced: false,
        applies: "live",
      },
    ];

    test("battery settings show learned kWh, configured value and comfort-hours example", async ({
      page,
    }) => {
      await page.route("**/api/settings", async (route) => {
        if (route.request().method() === "GET") {
          await route.fulfill({
            status: 200,
            contentType: "application/json",
            body: JSON.stringify({
              schema: BATTERY_SCHEMA,
              values: {
                "battery.min_reserve_soc": 10,
                "battery.night_reserve_kwh": 2,
                "battery.overnight_load_kwh": 6,
              },
            }),
          });
        } else {
          await route.fulfill({ status: 200, contentType: "application/json", body: "{}" });
        }
      });
      // Explicit summer so EMS-42 winter gate does not hide summer hints.
      await page.route("**/api/strategy", async (route) => {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            mode: "summer",
            active: "summer",
            auto: false,
            summary: "summer",
            grid_topup: true,
            max_topup_price: 0.1,
          }),
        });
      });
      await page.route("**/api/advisor/reserve", async (route) => {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            advice: {
              recommended_soc_pct: 55,
              min_reserve_soc: 10,
              current_night_reserve_kwh: 2,
              current_target_soc_pct: 50,
              night_demand_kwh: 5.5,
              label: null,
              reason: "mock",
              automatic: false,
            },
            automatic: false,
          }),
        });
      });
      await page.goto("/");
      await page.getByTestId("nav-manage").click();
      await page.getByTestId("topic-storage").click();
      await page.getByTestId("group-battery").click();

      const hints = page.getByTestId("night-reserve-hints");
      await expect(hints).toBeVisible();
      await expect(page.getByTestId("night-reserve-learned")).toContainText(
        "Geleerd vannacht ≈ 5.5 kWh",
      );
      await expect(page.getByTestId("night-reserve-learned")).toContainText("Jouw instelling: 2.0 kWh");
      await expect(page.getByTestId("night-reserve-example")).toContainText(
        "Bij een nacht van 12 uur houdt 2.0 kWh nacht-reserve het huis nog ongeveer 4 uur aan.",
      );
      await expect(page.getByTestId("min-reserve-vs-night-hint")).toContainText("noodrem");
      await expect(hints).not.toContainText("SoC");

      await page.route("**/api/advisor/reserve", (route) =>
        route.fulfill({ status: 503, contentType: "application/json", body: "{}" }),
      );
      await page.reload();
      await page.getByTestId("nav-manage").click();
      await page.getByTestId("topic-storage").click();
      await page.getByTestId("group-battery").click();
      await expect(page.getByTestId("night-reserve-learned")).toContainText("onvoldoende meetdata");
      await expect(page.getByTestId("night-reserve-example")).toContainText("2.0 kWh nacht-reserve");
    });

    test("EMS-42: winter active disables night-reserve control with peak+min-reserve explainer", async ({
      page,
    }) => {
      await page.route("**/api/settings", async (route) => {
        if (route.request().method() === "GET") {
          await route.fulfill({
            status: 200,
            contentType: "application/json",
            body: JSON.stringify({
              schema: BATTERY_SCHEMA,
              values: {
                "battery.min_reserve_soc": 10,
                "battery.night_reserve_kwh": 2,
                "battery.overnight_load_kwh": 6,
              },
            }),
          });
        } else {
          await route.fulfill({ status: 200, contentType: "application/json", body: "{}" });
        }
      });
      await page.route("**/api/strategy", async (route) => {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            mode: "winter",
            active: "winter",
            auto: false,
            summary: "winter",
            grid_topup: false,
            max_topup_price: 0.1,
          }),
        });
      });
      await page.route("**/api/advisor/reserve", async (route) => {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            advice: {
              recommended_soc_pct: 55,
              min_reserve_soc: 10,
              current_night_reserve_kwh: 2,
              current_target_soc_pct: 50,
              night_demand_kwh: 5.5,
              label: null,
              reason: "mock",
              automatic: false,
            },
            automatic: false,
          }),
        });
      });
      await page.goto("/");
      await page.getByTestId("nav-manage").click();
      await page.getByTestId("topic-storage").click();
      await page.getByTestId("group-battery").click();

      await expect(page.getByTestId("night-reserve-winter-inactive")).toBeVisible();
      await expect(page.getByTestId("night-reserve-winter-inactive")).toContainText("piekverbruik");
      await expect(page.getByTestId("night-reserve-winter-inactive")).toContainText(
        "minimumreserve",
      );
      await expect(page.getByTestId("night-reserve-winter-inactive")).toContainText(
        "niet uit nacht-reserve",
      );
      await expect(page.getByTestId("night-reserve-hints")).toHaveCount(0);
      await expect(page.locator("#set-battery\\.night_reserve_kwh")).toBeDisabled();
    });

    test("EMS-42: saving strategy.mode to winter in the same visit locks night-reserve", async ({
      page,
    }) => {
      let strategyActive = "summer";
      let mode = "summer";
      await page.route("**/api/settings", async (route) => {
        if (route.request().method() === "GET") {
          await route.fulfill({
            status: 200,
            contentType: "application/json",
            body: JSON.stringify({
              schema: [
                {
                  key: "strategy.mode",
                  label: "Strategy",
                  type: "enum",
                  default: "auto",
                  group: "strategy",
                  help: "",
                  min: null,
                  max: null,
                  options: ["auto", "summer", "winter"],
                  step: null,
                  unit: "",
                  advanced: false,
                  applies: "live",
                },
                ...BATTERY_SCHEMA,
              ],
              values: {
                "strategy.mode": mode,
                "battery.min_reserve_soc": 10,
                "battery.night_reserve_kwh": 2,
                "battery.overnight_load_kwh": 6,
              },
            }),
          });
          return;
        }
        const body = route.request().postDataJSON() as Record<string, string>;
        if (typeof body["strategy.mode"] === "string") {
          mode = body["strategy.mode"];
          strategyActive = mode === "auto" ? strategyActive : mode;
        }
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            values: {
              "strategy.mode": mode,
              "battery.min_reserve_soc": 10,
              "battery.night_reserve_kwh": 2,
              "battery.overnight_load_kwh": 6,
            },
          }),
        });
      });
      await page.route("**/api/strategy", async (route) => {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            mode,
            active: strategyActive,
            auto: mode === "auto",
            summary: strategyActive,
            grid_topup: false,
            max_topup_price: 0.1,
          }),
        });
      });
      await page.goto("/");
      await page.getByTestId("nav-manage").click();
      await page.getByTestId("topic-storage").click();
      await page.getByTestId("group-battery").click();
      await expect(page.getByTestId("night-reserve-hints")).toBeVisible();
      await expect(page.locator("#set-battery\\.night_reserve_kwh")).toBeEnabled();

      await page.getByTestId("topic-storage").click();
      await page.getByTestId("group-strategy").click();
      await page.locator("#set-strategy\\.mode").selectOption("winter");
      await page.getByTestId("settings-save").click();
      await expect(page.getByTestId("settings-saved")).toBeVisible();

      await page.getByTestId("topic-storage").click();
      await page.getByTestId("group-battery").click();
      await expect(page.getByTestId("night-reserve-winter-inactive")).toBeVisible();
      await expect(page.locator("#set-battery\\.night_reserve_kwh")).toBeDisabled();
    });
  });

  test.describe("advisor 'Apply' (B-60)", () => {
    const SCHEMA_SOLAR = [
      {
        key: "planner.solar_confidence", label: "Solar forecast confidence", type: "number",
        default: 80, group: "planner", help: "", min: 30, max: 100, options: null, step: 5,
        unit: "%", advanced: false, applies: "live", slider: true,
      },
    ];

    test("a differing suggestion shows an Apply button; applying it dirties the field (same "
      + "set() as the slider) and Save posts the suggested value", async ({ page }) => {
      let saved: Record<string, unknown> = {};
      await page.route("**/api/settings", async (route) => {
        if (route.request().method() === "POST") {
          saved = JSON.parse(route.request().postData() || "{}");
          await route.fulfill({
            status: 200, contentType: "application/json",
            body: JSON.stringify({
              values: { "planner.solar_confidence": saved["planner.solar_confidence"] },
            }),
          });
        } else {
          await route.fulfill({
            status: 200, contentType: "application/json",
            body: JSON.stringify({
              schema: SCHEMA_SOLAR, values: { "planner.solar_confidence": 80 },
            }),
          });
        }
      });
      await page.route("**/api/advisor/solar-confidence", async (route) => {
        await route.fulfill({
          status: 200, contentType: "application/json",
          body: JSON.stringify({
            advice: {
              recommended_pct: 65, n_slots: 96, median_ratio_pct: 78.4, p25_ratio_pct: 63.2,
              current_pct: 80, delta_pct: -15,
            },
          }),
        });
      });
      await page.goto("/");
      await page.getByTestId("nav-manage").click();
      await page.getByTestId("topic-storage").click();
      await page.getByTestId("group-planner").click();

      await expect(page.getByTestId("advisor-solar-confidence")).toBeVisible();
      const applyBtn = page.getByRole("button", {
        name: "Apply suggested solar confidence 65 percent",
      });
      await expect(applyBtn).toBeVisible();
      await expect(applyBtn).toHaveText("Apply 65%");
      await expect(page.getByTestId("settings-savebar")).toHaveCount(0);

      await applyBtn.click();

      // The field's own value updates — it's the SAME set() the slider control uses.
      const field = page.getByTestId("field-planner.solar_confidence");
      await expect(field).toContainText("65");
      // The button becomes a muted "applied — save to confirm" state.
      await expect(page.getByTestId("advisor-solar-confidence-applied")).toBeVisible();
      await expect(page.getByTestId("advisor-solar-confidence-apply")).toHaveCount(0);
      // Nothing bypasses the normal path: the existing sticky save bar is the one confirm.
      const bar = page.getByTestId("settings-savebar");
      await expect(bar).toBeVisible();
      await expect(bar).toContainText("1 niet-opgeslagen wijziging");

      await page.getByTestId("settings-save").click();
      await expect(page.getByTestId("settings-saved")).toBeVisible();
      expect(saved["planner.solar_confidence"]).toBe(65);
    });

    test("editing the field manually after Apply returns the hint to normal", async ({ page }) => {
      await page.route("**/api/settings", async (route) => {
        if (route.request().method() === "GET") {
          await route.fulfill({
            status: 200, contentType: "application/json",
            body: JSON.stringify({
              schema: SCHEMA_SOLAR, values: { "planner.solar_confidence": 80 },
            }),
          });
        } else {
          await route.fulfill({ status: 200, contentType: "application/json", body: "{}" });
        }
      });
      await page.route("**/api/advisor/solar-confidence", async (route) => {
        await route.fulfill({
          status: 200, contentType: "application/json",
          body: JSON.stringify({
            advice: {
              recommended_pct: 65, n_slots: 96, median_ratio_pct: 78.4, p25_ratio_pct: 63.2,
              current_pct: 80, delta_pct: -15,
            },
          }),
        });
      });
      await page.goto("/");
      await page.getByTestId("nav-manage").click();
      await page.getByTestId("topic-storage").click();
      await page.getByTestId("group-planner").click();

      await page.getByRole("button", { name: "Apply suggested solar confidence 65 percent" })
        .click();
      await expect(page.getByTestId("advisor-solar-confidence-applied")).toBeVisible();

      // A manual edit (arrow-key nudge on the slider) reverts the hint to its normal state.
      const slider = page.locator("#set-planner\\.solar_confidence");
      await slider.focus();
      await slider.press("ArrowLeft");
      await expect(slider).not.toHaveValue("65");

      await expect(page.getByTestId("advisor-solar-confidence-applied")).toHaveCount(0);
      await expect(
        page.getByRole("button", { name: "Apply suggested solar confidence 65 percent" }),
      ).toBeVisible();
    });

    test("a suggestion matching the current value shows a check note and no Apply button", async ({
      page,
    }) => {
      await page.route("**/api/settings", async (route) => {
        if (route.request().method() === "GET") {
          await route.fulfill({
            status: 200, contentType: "application/json",
            body: JSON.stringify({
              schema: SCHEMA_SOLAR, values: { "planner.solar_confidence": 65 },
            }),
          });
        } else {
          await route.fulfill({ status: 200, contentType: "application/json", body: "{}" });
        }
      });
      await page.route("**/api/advisor/solar-confidence", async (route) => {
        await route.fulfill({
          status: 200, contentType: "application/json",
          body: JSON.stringify({
            advice: {
              recommended_pct: 65, n_slots: 96, median_ratio_pct: 78.4, p25_ratio_pct: 63.2,
              current_pct: 65, delta_pct: 0,
            },
          }),
        });
      });
      await page.goto("/");
      await page.getByTestId("nav-manage").click();
      await page.getByTestId("topic-storage").click();
      await page.getByTestId("group-planner").click();

      const match = page.getByTestId("advisor-solar-confidence-match");
      await expect(match).toBeVisible();
      await expect(match).toContainText("matches your setting");
      await expect(page.getByTestId("advisor-solar-confidence-apply")).toHaveCount(0);
      await expect(page.getByTestId("settings-savebar")).toHaveCount(0);
    });
  });

  // #314 F-29: read-only Live schrijven checklist. Links open a section; nothing is POSTed.
  test("#314 live-writing panel shows met/missing and does not POST", async ({ page }) => {
    const posts: string[] = [];
    page.on("request", (req) => {
      if (req.method() === "POST") posts.push(new URL(req.url()).pathname);
    });
    await page.route("**/api/settings", async (route) => {
      if (route.request().method() !== "GET") {
        await route.fulfill({ status: 500, contentType: "application/json", body: "{\"error\":\"no write\"}" });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          schema: [
            ...SCHEMA,
            {
              key: "control.dry_run", label: "Watch only", type: "bool", default: true,
              group: "control", help: "Watch only.", min: null, max: null, options: null, step: null, unit: "",
            },
            {
              key: "control.operational", label: "Let the system control the battery", type: "bool",
              default: false, group: "control", help: "", min: null, max: null, options: null, step: null, unit: "",
            },
            {
              key: "connection.use_live_devices", label: "Use live devices", type: "bool", default: false,
              group: "connection", help: "", min: null, max: null, options: null, step: null, unit: "",
            },
            {
              key: "prices.tibber_token", label: "Tibber access token", type: "secret", default: "",
              group: "prices", help: "", min: null, max: null, options: null, step: null, unit: "",
            },
          ],
          values: {
            ...BASE_VALUES,
            "control.dry_run": true,
            "control.operational": false,
            "connection.use_live_devices": true,
            "meters.p1_ip": "192.0.2.10",
            "battery.indevolt_ip": "192.0.2.20",
            "connection.use_live_prices": true,
            "prices.tibber_token": "",
            "prices.tibber_token.__set": true,
          },
        }),
      });
    });
    await page.route("**/api/status", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          dry_run: true,
          dry_run_cause: "settings_dry_run",
          dev_mode: "live",
          live_writing: false,
          live_writing_state: "no",
        }),
      });
    });
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("group-overview").click();
    const panel = page.getByTestId("live-writing-panel");
    await expect(panel).toBeVisible();
    await expect(panel.getByRole("heading", { name: "Live schrijven" })).toBeVisible();
    await expect(page.getByTestId("live-writing-row-yaml")).toHaveAttribute("data-ok", "yes");
    await expect(page.getByTestId("live-writing-row-yaml")).toContainText("voldaan");
    await expect(page.getByTestId("live-writing-row-watch_only")).toHaveAttribute("data-ok", "no");
    await expect(page.getByTestId("live-writing-row-watch_only")).toContainText("ontbreekt");
    await expect(page.getByTestId("live-writing-row-operational")).toHaveAttribute("data-ok", "no");
    await expect(page.getByTestId("live-writing-row-devices")).toHaveAttribute("data-ok", "yes");
    await expect(page.getByTestId("live-writing-row-prices")).toHaveAttribute("data-ok", "yes");
    const before = posts.length;
    await page.getByTestId("live-writing-link-watch_only").click();
    await expect(page.getByRole("heading", { name: "Bediening & veiligheid" })).toBeVisible();
    expect(posts.slice(before)).toEqual([]);
    expect(posts.filter((path) => path.includes("/api/settings"))).toEqual([]);
  });

  // #317 / F-03 / F-32: daily grid-charge cap is a Strategy slider, visible without Advanced.
  test("#323: must-charge strategy fields visible (basic + advanced)", async ({ page }) => {
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-storage").click();
    await page.getByTestId("group-strategy").click();
    await expect(page.getByTestId("field-planner.must_charge_enabled")).toBeVisible();
    await expect(page.getByTestId("field-planner.must_charge_target_soc")).toBeVisible();
    await page.getByTestId("settings-advanced-toggle").click();
    await expect(page.getByTestId("field-planner.must_charge_max_price_eur_per_kwh")).toBeVisible();
    await expect(page.getByTestId("field-planner.must_charge_buffer_pp")).toBeVisible();
  });

  test("#324: max buy price field is on Strategy without Advanced", async ({ page }) => {
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-storage").click();
    await page.getByTestId("group-strategy").click();
    const field = page.getByTestId("field-planner.max_buy_eur_per_kwh");
    await expect(field).toBeVisible();
    await expect(field.getByText("Max. inkoopprijs")).toBeVisible();
    await expect(page.getByTestId("settings-advanced-body")).toHaveCount(0);
  });

  // EMS-49: commitment switch budget sits next to routine max switches (not Advanced-only).
  test("commitment switch cap is on Control without Advanced", async ({ page }) => {
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("group-control").click();
    const field = page.getByTestId("field-control.max_commitment_switches_per_day");
    await expect(field).toBeVisible();
    await expect(field.getByText("Max commitment switches/day")).toBeVisible();
    await expect(page.getByTestId("settings-advanced-body")).toHaveCount(0);
  });

  test("daily grid-charge cap slider is on Strategy without Advanced", async ({ page }) => {
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-storage").click();
    await page.getByTestId("group-strategy").click();
    const field = page.getByTestId("field-planner.max_daily_grid_charge_kwh");
    await expect(field).toBeVisible();
    await expect(field.getByText("Max. netinkoop per dag")).toBeVisible();
    await expect(field.locator("input[type=range]")).toBeVisible();
    await expect(field.locator("output")).toContainText("12");
    await expect(field.locator("output")).toContainText("kWh");
    await expect(page.getByTestId("settings-advanced-body")).toHaveCount(0);
  });
});

// #366 — limit fields keep their draft when cleared, show the unit in the field, and ignore the wheel.
const RESERVE_FIELD = {
  key: "battery.min_reserve_soc",
  label: "Minimum reserve",
  type: "number",
  default: 10,
  group: "battery",
  help: "Safety buffer.",
  min: 5,
  max: 50,
  options: null,
  step: 1,
  unit: "%",
  advanced: false,
  applies: "live",
};

async function mockReserveSettings(
  page: Page,
  opts?: { rejectOutOfRange?: boolean },
) {
  let value = 10;
  const posts: Record<string, unknown>[] = [];
  const mocked = await mockRoute(page, "**/api/settings", async (route) => {
    if (route.request().method() === "POST") {
      const body = JSON.parse(route.request().postData() || "{}") as Record<string, unknown>;
      posts.push(body);
      if (opts?.rejectOutOfRange) {
        await route.fulfill({
          status: 422,
          contentType: "application/json",
          body: JSON.stringify({
            errors: { "battery.min_reserve_soc": "must be >= 5.0" },
          }),
        });
        return;
      }
      if (typeof body["battery.min_reserve_soc"] === "number") {
        value = body["battery.min_reserve_soc"];
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          values: { "battery.min_reserve_soc": value, "ui.theme": "auto" },
        }),
      });
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        schema: [RESERVE_FIELD],
        values: { "battery.min_reserve_soc": value, "ui.theme": "auto" },
      }),
    });
  });
  return { posts, mocked };
}

test.describe("#366 stable number inputs", () => {
  test("empty Minimum reserve restores the draft and does not open the save bar", async ({ page }) => {
    const { mocked } = await mockReserveSettings(page);
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-storage").click();
    await page.getByTestId("group-battery").click(); // Settings opens on Overview
    const input = page.locator("#set-battery\\.min_reserve_soc");
    await expect(input).toBeVisible();
    await expect(input).toHaveValue("10");
    await input.fill("");
    await input.blur();
    await expect(input).toHaveValue("10");
    await expect(page.getByTestId("settings-savebar")).toHaveCount(0);
    const field = page.getByTestId("field-battery.min_reserve_soc");
    await expect(field.locator(".field-label")).toContainText("Minimumreserve");
    await expect(field.locator(".field-label")).not.toContainText("(%)");
    await expect(page.getByTestId("unit-battery.min_reserve_soc")).toHaveText("%");
    mocked.assertRequested();
  });

  test("mouse wheel over a focused Minimum reserve does not change the value", async ({ page }) => {
    await mockReserveSettings(page);
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-storage").click();
    await page.getByTestId("group-battery").click(); // Settings opens on Overview
    const input = page.locator("#set-battery\\.min_reserve_soc");
    await input.click();
    await expect(input).toBeFocused();
    await input.evaluate((el) => {
      el.addEventListener("wheel", () => {
        el.dataset.wheeled = "yes";
      });
    });
    await input.hover();
    await page.mouse.wheel(0, 240);
    await expect(input).toHaveValue("10");
    await expect(input).toHaveAttribute("data-wheeled", "yes");
  });

  test("unit suffix stays inside the field at 390px in light and dark", async ({ page }) => {
    await page.emulateMedia({ colorScheme: "light" });
    await mockReserveSettings(page);
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    // Phone width starts on the section list; the field is in the pane behind it.
    await page.getByTestId("topic-storage").click();
    await page.getByTestId("group-battery").click();
    const input = page.locator("#set-battery\\.min_reserve_soc");
    const unit = page.getByTestId("unit-battery.min_reserve_soc");
    const wrap = input.locator("xpath=..");
    for (const scheme of ["light", "dark"] as const) {
      await page.emulateMedia({ colorScheme: scheme });
      await expect(page.locator("html")).toHaveAttribute("data-theme", scheme);
      await expect(unit).toBeVisible();
      const unitBox = await unit.boundingBox();
      const wrapBox = await wrap.boundingBox();
      const inputBox = await input.boundingBox();
      expect(unitBox).toBeTruthy();
      expect(wrapBox).toBeTruthy();
      expect(inputBox).toBeTruthy();
      expect(unitBox!.x).toBeGreaterThan(inputBox!.x);
      expect(unitBox!.x + unitBox!.width).toBeLessThanOrEqual(wrapBox!.x + wrapBox!.width + 1);
      expect(unitBox!.x + unitBox!.width).toBeLessThanOrEqual(390);
    }
  });

  test("a valid reserve still saves from the save bar", async ({ page }) => {
    const { posts } = await mockReserveSettings(page);
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-storage").click();
    await page.getByTestId("group-battery").click(); // Settings opens on Overview
    const input = page.locator("#set-battery\\.min_reserve_soc");
    await input.fill("20");
    await input.blur();
    await expect(page.getByTestId("settings-savebar")).toBeVisible();
    await page.getByTestId("settings-save").click();
    await expect(page.getByTestId("settings-saved")).toBeVisible();
    expect(posts.some((body) => body["battery.min_reserve_soc"] === 20)).toBe(true);
    await expect(input).toHaveValue("20");
  });

  test("out of range keeps the field error and does not snap to min", async ({ page }) => {
    await mockReserveSettings(page, { rejectOutOfRange: true });
    await page.goto("/");
    await page.getByTestId("nav-manage").click();
    await page.getByTestId("topic-storage").click();
    await page.getByTestId("group-battery").click(); // Settings opens on Overview
    const input = page.locator("#set-battery\\.min_reserve_soc");
    await input.fill("1");
    await input.blur();
    await expect(input).toHaveValue("1");
    await expect(page.getByTestId("settings-savebar")).toBeVisible();
    await page.getByTestId("settings-save").click();
    await expect(page.getByTestId("err-battery.min_reserve_soc")).toHaveText("must be >= 5.0");
    await expect(input).toHaveValue("1");
    await expect(page.getByTestId("settings-saved")).toHaveCount(0);
  });
});

test("installation status distinguishes towers, retries a missing meter and asks before discarding a draft", async ({ page, request }) => {
  const settings = await (await request.get("/api/settings")).json();
  settings.installation_admin = true;
  Object.assign(settings.values, { "battery.indevolt_ip": "192.0.2.20", "battery.indevolt_ips_extra": "192.0.2.21",
    "meters.p1_ip": "192.0.2.10", "meters.car_ip": "", "meters.solar_ip": "" });
  await page.route("**/api/settings", r => r.fulfill({ json: settings }));
  let fresh = false;
  await page.route("**/api/settings/diagnostics", r => r.fulfill({ json: {
    version: "test", signals: { grid: { state: fresh ? "fresh" : "stale" } },
    towers: [{ ip: "192.0.2.20", online: true, soc_pct: 64 }, { ip: "192.0.2.21", online: false }],
  } }));
  await page.goto("/#manage/settings/battery");
  const capacity = page.getByTestId("field-battery.usable_kwh").locator("input").last();
  const saved = await capacity.inputValue();
  await capacity.fill("12.5");
  await capacity.blur();
  page.once("dialog", dialog => dialog.dismiss());
  await page.getByTestId("topic-admin").click();
  await expect(capacity).toHaveValue("12.5");
  page.once("dialog", dialog => dialog.accept());
  await page.getByTestId("topic-admin").click();
  await page.getByTestId("group-overview").click();
  const status = page.getByTestId("installation-status");
  await expect(status).toContainText("1/3");
  await expect(page.getByTestId("settings-save")).toBeHidden();
  await expect(status).toContainText("64%");
  await expect(status).toContainText("Geen signaal");
  await status.getByRole("button", { name: "Diagnose" }).click();
  await expect(status).toContainText("EMS bereikbaar · test");
  fresh = true;
  await status.getByRole("button", { name: "Opnieuw controleren" }).click();
  await expect(status).toContainText("2/3");
  await page.setViewportSize({ width: 320, height: 700 });
  await expect(status.locator("summary")).toHaveCount(3);
  expect(await status.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
  const mainTower = status.locator("details").filter({ hasText: "Hoofdtoren" });
  await mainTower.locator("summary").click();
  await mainTower.getByRole("button", { name: "Aansluiting bekijken" }).click();
  await expect(capacity).toHaveValue(saved);
  await expect(page.getByTestId("settings-discard")).toBeHidden();
});

test("one-time trip requires a fresh feasibility check and includes the plan revision", async ({ page }) => {
  const writes: unknown[] = [];
  await page.route("**/api/car/plan", r => r.fulfill({ json: {
    enabled: true, soc: { soc_pct: 40, stale: false }, can_operate: true, next_trip_supported: true,
    trip_revision: 3, plan: { deadlines: [], windows: [] },
  } }));
  await page.route("**/api/car/next-trip*", r => {
    const req = r.request();
    if (req.method() === "PUT") writes.push(req.postDataJSON());
    const ready = new URL(req.url()).searchParams.get("ready_by");
    return r.fulfill({ json: { plan: { deadlines: [{ ready_by: ready, feasible: true }] } } });
  });
  await page.goto("/#manage/settings/ev");
  const trip = page.getByTestId("settings-trip");
  const check = trip.getByRole("button", { name: "Haalbaarheid controleren" });
  await check.click();
  const save = trip.getByRole("button", { name: "Rit opslaan" });
  await expect(save).toBeVisible();
  await trip.getByRole("slider").press("ArrowRight");
  await expect(save).toHaveCount(0);
  expect(writes).toEqual([]);
  await check.click();
  await save.click();
  await expect(trip).toContainText("Rit opgeslagen");
  expect(writes).toEqual([{ ready_by: expect.any(String), min_pct: 81, revision: 3 }]);
});

test("an operate token can read the circuit but cannot edit it", async ({ page }) => {
  await page.goto("/#manage/settings/grid");
  await expect(page.getByTestId("field-ev.circuit_a").locator("input")).toBeDisabled();
  await expect(page.getByTestId("field-control.grid_fuse").locator("select")).toBeDisabled();
});

test("a conflicting circuit change is read back and requires a new review", async ({ page, request }) => {
  const settings = await (await request.get("/api/settings")).json();
  settings.installation_admin = true;
  settings.configured_limits = ["ev.circuit_a"];
  settings.values["ev.circuit_a"] = 13;
  let writes = 0;
  await page.route("**/api/settings", async route => {
    const req = route.request();
    if (req.method() === "POST") {
      const expected = JSON.parse(req.headers()["x-ems-expected-limits"]);
      expect(req.postDataJSON()).toEqual({ "ev.circuit_a": 16 });
      expect(expected["ev.circuit_a"]).toBe(writes === 0 ? 13 : 10);
      if (++writes === 1) {
        settings.values["ev.circuit_a"] = 10;
        return route.fulfill({ status: 409, json: { detail: "limits_changed" } });
      }
      settings.values["ev.circuit_a"] = 16;
    }
    await route.fulfill({ json: settings });
  });
  await page.goto("/#manage/settings/grid");
  const input = page.getByTestId("field-ev.circuit_a").locator("input");
  await input.fill("16");
  await input.blur();
  const save = page.getByTestId("settings-save");
  await save.click();
  await expect(page.locator(".settings-review")).toContainText("13");
  expect(writes).toBe(0);
  await save.click();
  await expect(page.locator(".settings-msg-err")).toContainText("andere waarden");
  await expect(input).toHaveValue("16");
  await save.click();
  await expect(page.locator(".settings-review")).toContainText("10");
  expect(writes).toBe(1);
  await save.click();
  await expect(page.getByTestId("settings-saved")).toBeVisible();
  await page.reload();
  await expect(input).toHaveValue("16");
  expect(writes).toBe(2);
});

test("a failed circuit save keeps the draft and cancelling Back preserves the previous page", async ({ page, request }) => {
  const settings = await (await request.get("/api/settings")).json();
  settings.installation_admin = true;
  settings.values["ev.circuit_a"] = 13;
  await page.route("**/api/settings", route => route.request().method() === "POST"
    ? route.fulfill({ status: 503, body: "unavailable" })
    : route.fulfill({ json: settings }));
  await page.goto("/#manage/settings/home");
  await page.getByTestId("group-grid").click();
  const input = page.getByTestId("field-ev.circuit_a").locator("input");
  await input.fill("16");
  await input.blur();
  const save = page.getByTestId("settings-save");
  await save.click();
  await save.click();
  await expect(page.locator(".settings-msg-err")).toContainText("503");
  page.once("dialog", dialog => dialog.dismiss());
  await page.goBack();
  await expect(input).toHaveValue("16");
  await expect(page).toHaveURL(/#manage\/settings\/grid$/);
  page.once("dialog", dialog => dialog.accept());
  await page.goBack();
  await expect(page).toHaveURL(/#manage\/settings\/home$/);
  await expect(page.getByTestId("group-grid")).toBeVisible();
});
