import { expect, test, type Page } from "@playwright/test";

// Settings → Access & security → Remote access (#501). Runs in the "app" project (an e2e admin,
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
  await page.getByTestId("group-access").click();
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
    let devices: unknown[] = [];
    let removed = "";
    await page.route("**/api/remote**", async (route) => {
      const req = route.request();
      const path = new URL(req.url()).pathname;
      if (path === "/api/remote/pairing" && req.method() === "POST") {
        const expires = new Date(Date.now() + 10 * 60_000).toISOString();
        await route.fulfill({ json: { code: "ABCDEFGHJKMNPQRSTUVWXYZ234", expires_at: expires,
          remote_url: status.url, pins: status.pins } });
        devices = [{ id: "d_abc", name: "iPhone", username: "e2e-admin",
          created_at: new Date().toISOString(), last_used_at: null,
          expires_at: "2027-03-10T18:00:00+00:00", expired: false }];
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
    await page.getByRole("button", { name: "iPhone verwijderen" }).click();
    await expect(page.getByTestId("remote-phone-d_abc")).toHaveCount(0);
    expect(removed).toBe("d_abc");
  });
});

test("every user pairs their own phone from their Profile", async ({ page, request, baseURL }) => {
  test.setTimeout(40_000);
  await signInAsAdmin(page, request);
  let devices: unknown[] = [];
  const calls: string[] = [];
  await page.route("**/api/remote/**", async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    calls.push(`${req.method()} ${path}`);
    if (path === "/api/remote/phones" && req.method() === "GET") {
      await route.fulfill({ json: { available: true, devices } });
    } else if (path === "/api/remote/pairing" && req.method() === "POST") {
      devices = [{ id: "d_own", name: "iPhone", username: "e2e-admin",
        created_at: new Date().toISOString(), last_used_at: null,
        expires_at: "2027-03-10T18:00:00+00:00", expired: false }];
      await route.fulfill({ json: { code: "ABCDEFGHJKMNPQRSTUVWXYZ234",
        expires_at: new Date(Date.now() + 10 * 60_000).toISOString(),
        remote_url: "https://abcdefghjkmn.home.example.test", pins: { primary: "p", backup: "b" } } });
    } else if (path === "/api/remote/phones/d_own" && req.method() === "DELETE") {
      devices = [];
      await route.fulfill({ status: 204, body: "" });
    } else {
      await route.fulfill({ status: 404, json: { detail: "unexpected" } });
    }
  });

  await page.goto(`${baseURL!.replace("127.0.0.1", LAN_HOST)}/`);
  await page.getByTestId("nav-manage").click();
  await page.getByTestId("manage-tab-profile").click();
  await expect(page.getByTestId("remote-phones")).toBeVisible();
  await expect(page.getByText("Je telefoon, ook onderweg")).toBeVisible();
  await expect(page.locator("#ios-pairing-title")).toHaveCount(0); // the LAN-only QR gives way
  await page.getByTestId("remote-pair-start").click();
  await expect(page.getByTestId("remote-phone-d_own")).toBeVisible({ timeout: 10_000 });
  await page.getByRole("button", { name: "iPhone verwijderen" }).click();
  await expect(page.getByTestId("remote-phone-d_own")).toHaveCount(0);
  expect(calls).not.toContain("GET /api/remote/devices"); // never the admin list
});
