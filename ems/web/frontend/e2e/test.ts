import { test as base } from "@playwright/test";

export { expect } from "@playwright/test";

/**
 * Specs mock the dashboard's endpoints one by one. The app normally refreshes them all with one
 * request, which would bypass those mocks after ten seconds. So here that request does not exist
 * and the app keeps asking each endpoint, as it does with an older server.
 * dashboard-refresh.spec.ts tests the single request itself.
 */
export const test = base.extend<{ separateRequests: void }>({
  separateRequests: [async ({ context }, use) => {
    await context.route("**/api/dashboard/refresh?*", (route) => route.fulfill({ status: 404, json: {} }));
    await use();
  }, { auto: true }],
});
