import type { Page } from "@playwright/test";
import { expect, test } from "./test";

// Settings → Remote access (#501; its own menu item since it moved out of Access & security). Runs in the "app" project (an e2e admin,
// see auth.setup.ts). The first two tests use the REAL backend: an admin password session sees
// the enrolment form, and the project's access token gets the "sign in with your password" hint
// (the /api/remote routes are session-only). The enrolment flow itself mocks /api/remote — there
// is no relay in e2e.

async function signInAsAdmin(page: Page, request: import("@playwright/test").APIRequestContext) {
  const login = await request.post("/api/auth/login", {
    data: { username: "e2e-admin", password: "e2e-password-1234" },
  });
  expect(login.ok()).toBeTruthy();
  const { token } = await login.json();
  await page.context().setExtraHTTPHeaders({});
  await page.addInitScript((t) => localStorage.setItem("ems.token", t), token);
}

// The pairing QR carries the page's own address for the phone, so the UI refuses to pair from
// localhost. The pairing test opens the app via a LAN-style hostname, resolved to the e2e server.
const LAN_HOST = "ems-mini.test";
test.use({ launchOptions: { args: [`--host-resolver-rules=MAP ${LAN_HOST} 127.0.0.1`] } });

async function openAccess(page: Page, base = "") {
  await page.goto(`${base}/`);
  await page.getByTestId("nav-manage").click();
  await page.getByTestId("topic-admin").click();
  await page.getByTestId("group-remote").click();
}

test("an admin session sees the enrolment form (real backend)", async ({ page, request }) => {
  await signInAsAdmin(page, request);
  await openAccess(page);
  const card = page.getByTestId("remote-access");
  await expect(card).toBeVisible();
  await expect(page.getByTestId("remote-code")).toBeVisible();
  await expect(page.getByTestId("remote-enroll")).toBeDisabled();
});

test("an access token gets a hint instead of the controls (real backend)", async ({ page }) => {
  await openAccess(page);
  // Only mounted for admins; the app project's token belongs to the e2e admin.
  await expect(page.getByTestId("remote-session-hint")).toBeVisible();
  await expect(page.getByTestId("remote-code")).toHaveCount(0);
});

test("entering the code connects and switches remote access on", async ({ page, request }) => {
  test.setTimeout(40_000); // waits for one real 5 s status poll
  await signInAsAdmin(page, request);
  const enrolled = {
    enrolled: true,
    relay: "relay.example.test",
    mini_id: "abcdefghjkmn",
    url: "https://abcdefghjkmn.home.example.test",
    enrolled_at: "2026-12-10T18:00:00+00:00",
    pins: { primary: "pin1", backup: "pin2" },
    pin_ok: null,
  };
  let state: Record<string, unknown> = { enrolled: false, enabled: false, relay: "relay.example.test" };
  const calls: string[] = [];
  let enrolBody: unknown = null;
  await page.route("**/api/remote**", async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    calls.push(`${req.method()} ${path}`);
    if (req.method() === "POST" && path === "/api/remote/enroll") {
      enrolBody = req.postDataJSON();
      state = { ...enrolled, enabled: false, tunnel: { state: "off", detail: null }, certificate: null };
    } else if (req.method() === "POST" && path === "/api/remote/enabled") {
      state = { ...enrolled, enabled: true, tunnel: { state: "connecting", detail: null }, certificate: null };
    } else if (req.method() === "GET" && state.enabled) {
      state = {
        ...enrolled,
        enabled: true,
        tunnel: { state: "connected", detail: null },
        certificate: { not_after: "2027-03-10T18:00:00+00:00", issuer: "CN=R11", spki_sha256: "pin1" },
        pin_ok: true,
      };
    }
    await route.fulfill({ json: state });
  });

  await openAccess(page);
  await page.getByTestId("remote-code").fill("abcd-efgh-jkmn-pqrs-tuvw-xyz2-34");
  await page.getByTestId("remote-enroll").click();

  await expect(page.getByTestId("remote-url")).toHaveText("https://abcdefghjkmn.home.example.test");
  await expect(page.getByTestId("remote-enabled")).toBeChecked();
  expect(enrolBody).toEqual({ code: "ABCDEFGHJKMNPQRSTUVWXYZ234" });
  expect(calls).toContain("POST /api/remote/enabled");
  // The status is polled until the tunnel and certificate are there.
  await expect(page.getByTestId("remote-state")).toHaveClass(/badge-live/, { timeout: 15_000 });
  await expect(page.getByTestId("remote-cert")).toContainText("2027");
});

test("a failed refresh keeps the card and recovers", async ({ page, request }) => {
  test.setTimeout(45_000); // a 5 s poll that fails, then the 10 s retry
  await signInAsAdmin(page, request);
  const ok = {
    enrolled: true,
    enabled: true,
    relay: "relay.example.test",
    mini_id: "abcdefghjkmn",
    url: "https://abcdefghjkmn.home.example.test",
    enrolled_at: "2026-12-10T18:00:00+00:00",
    tunnel: { state: "connecting", detail: null },
    certificate: null,
    pins: { primary: "pin1", backup: "pin2" },
    pin_ok: null,
  };
  let gets = 0;
  await page.route("**/api/remote", async (route) => {
    gets += 1;
    if (gets === 2) return route.fulfill({ status: 503, json: { detail: "down" } });
    await route.fulfill({ json: gets >= 3 ? { ...ok, tunnel: { state: "connected", detail: null } } : ok });
  });
  await openAccess(page);
  await expect(page.getByTestId("remote-url")).toBeVisible();
  // Second fetch fails: the card stays, with a note.
  await expect(page.getByTestId("remote-error")).toBeVisible({ timeout: 15_000 });
  await expect(page.getByTestId("remote-url")).toBeVisible();
  // Polling goes on and the note clears.
  await expect(page.getByTestId("remote-state")).toHaveClass(/badge-live/, { timeout: 20_000 });
  await expect(page.getByTestId("remote-error")).toHaveCount(0);
});

test.describe("pairing a phone", () => {
  test("shows a QR and lists the phone once it has paired", async ({ page, request, baseURL }) => {
    test.setTimeout(40_000); // waits for one 3 s refresh while the code is shown
    await signInAsAdmin(page, request);
    const status = {
      enrolled: true,
      enabled: true,
      relay: "relay.example.test",
      mini_id: "abcdefghjkmn",
      url: "https://abcdefghjkmn.home.example.test",
      enrolled_at: "2026-12-10T18:00:00+00:00",
      tunnel: { state: "connected", detail: null },
      certificate: { not_after: "2027-03-10T18:00:00+00:00", issuer: "CN=R11", spki_sha256: "pin1" },
      pins: { primary: "pin1", backup: "pin2" },
      pin_ok: true,
    };
    let devices: Array<{id: string, management: boolean, [key: string]: unknown}> = [];
    const approvals: unknown[] = [];
    let removed = "";
    await page.route("**/api/remote**", async (route) => {
      const req = route.request();
      const path = new URL(req.url()).pathname;
      if (path === "/api/remote/pairing" && req.method() === "POST") {
        const expires = new Date(Date.now() + 10 * 60_000).toISOString();
        await route.fulfill({ json: { code: "ABCDEFGHJKMNPQRSTUVWXYZ234", expires_at: expires,
          remote_url: status.url, pins: status.pins } });
        devices = [{ id: "d_abc", management: false, control: true, name: "iPhone", username: "e2e-admin",
          created_at: new Date().toISOString(), last_used_at: null,
          expires_at: "2027-03-10T18:00:00+00:00", expired: false }];
      } else if (path === "/api/remote/devices/d_abc/management" && req.method() === "POST") {
        const grant = req.postDataJSON();
        approvals.push(grant);
        devices[0].management = grant.enabled;
        await route.fulfill({ json: { device_id: "d_abc", management: grant.enabled } });
      } else if (path === "/api/remote/devices") {
        await route.fulfill({ json: { devices } });
      } else if (path.startsWith("/api/remote/devices/") && req.method() === "DELETE") {
        removed = path.split("/").pop() ?? "";
        devices = [];
        await route.fulfill({ status: 204, body: "" });
      } else {
        await route.fulfill({ json: status });
      }
    });

    await openAccess(page, baseURL!.replace("127.0.0.1", LAN_HOST));
    await expect(page.getByTestId("remote-phones")).toBeVisible();
    await page.getByTestId("remote-pair-start").click();
    await expect(page.getByTestId("remote-pair-qr")).toBeVisible();
    await expect(page.getByTestId("remote-phone-d_abc")).toBeVisible({ timeout: 10_000 });
    await expect(page.getByTestId("remote-pair-qr")).toHaveCount(0); // the code is spent
    await expect(page.getByText("iPhone is gekoppeld.")).toBeVisible();
    const manage = page.getByTestId("phone-management-d_abc");
    const battery = page.getByTestId("remote-phone-control-d_abc");
    await expect(battery).toBeChecked();
    await manage.click();
    const confirm = page.getByRole("group", { name: /Volledig beheer toestaan op iPhone/ });
    await expect(confirm).toContainText("e2e-admin");
    await confirm.getByRole("button", { name: "Annuleren" }).click();
    await expect(manage).not.toBeChecked();
    expect(approvals).toEqual([]);
    await manage.click();
    await confirm.getByRole("button", { name: "Beheer toestaan" }).click();
    await expect(manage).toBeChecked();
    await expect(battery).toHaveCount(0);
    await manage.click();
    await expect(battery).toBeChecked();
    expect(approvals).toEqual([{ enabled: true, confirm: "d_abc" }, { enabled: false }]);
    await page.getByRole("button", { name: "iPhone verwijderen" }).click();
    await expect(page.getByTestId("remote-phone-d_abc")).toHaveCount(0);
    expect(removed).toBe("d_abc");
  });
});

test("Profile points to Settings → Remote access", async ({ page, request }) => {
  await signInAsAdmin(page, request);
  await page.route("**/api/remote**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/api/remote/phones") return route.fulfill({ json: { available: false, devices: [] } });
    return route.fulfill({ json: { enrolled: false, enabled: false, relay: "relay.example.test" } });
  });
  await page.goto("/");
  await page.getByTestId("nav-manage").click();
  await page.getByTestId("topic-personal").click();
  await page.getByTestId("manage-tab-profile").click();
  await expect(page.locator("#ios-pairing-title")).toHaveCount(0); // no QR in Profile any more
  await page.getByTestId("profile-remote-link").click();
  await expect(page).toHaveURL(/#manage\/settings\/remote$/);
  await expect(page.getByTestId("topic-admin")).toHaveAttribute("aria-current", "page");
  await expect(page.getByTestId("lan-pairing")).toBeVisible(); // not paired through the relay yet
  await expect(page.getByTestId("remote-relay-link")).toHaveAttribute("href", "https://relay.example.test/");
});

test("search finds Remote access by its Dutch name", async ({ page }) => {
  await page.goto("/");
  await page.getByTestId("nav-manage").click();
  await page.getByTestId("settings-search").fill("telefoon");
  await expect(page.getByTestId("group-remote")).toBeVisible();
});
