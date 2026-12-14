import { expect, test } from "@playwright/test";

test("energy home separates live, recorded and forecast values", async ({ page }) => {
  const sample = {
    solar_w: 4600,
    battery_w: -1800,
    grid_w: -2000,
    load_w: 800,
    soc_pct: 66,
    eur_per_kwh: 0.12,
  };
  await page.route("**/api/energy-story?window=next", async (route) => {
    const response = await route.fetch();
    const data = await response.json();
    const slot = (offset: number) => ({
      ...sample,
      start: new Date(Date.now() + offset * 900000).toISOString(),
      action: "solar_charge",
    });
    await route.fulfill({ response, json: { ...data, recent: [slot(-1)], slots: [slot(0), slot(1)] } });
  });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/");
  const scene = page.getByTestId("energy-home");
  const slider = scene.getByRole("slider");
  await expect(slider).toBeVisible();
  await slider.press("End");
  await expect(scene).toContainText("Verwacht");
  await expect(page.getByTestId("flow-grid")).toContainText("Naar net");
  await expect(page.getByTestId("flow-battery")).toContainText("Laden");
  await expect(page.getByTestId("flow-car")).toContainText("—");
  await page.getByTestId("flow-solar").click();
  await expect(scene.getByRole("status")).toContainText("zonnepanelen");
  await slider.press("Home");
  await expect(scene).toContainText("Gemeten");
  await scene.getByText("Terug naar nu").click();
  await expect(scene.getByText("Terug naar nu")).toHaveCount(0);
  await scene.getByText("Speel dag").click();
  await expect(scene.getByText("Pauze")).toBeVisible();
  await expect(scene.getByText("Speel dag")).toBeVisible();
  await expect(scene.locator(".flow-pulse").first()).toHaveCSS("animation-name", "none");
  for (const width of [320, 390, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    expect(
      await scene.locator(".flow-pin").evaluateAll((nodes) =>
        nodes.every((a, i) => {
          const x = a.getBoundingClientRect();
          return (
            x.left >= 0 &&
            x.right <= window.innerWidth &&
            nodes.slice(i + 1).every((b) => {
              const y = b.getBoundingClientRect();
              return x.right <= y.left || y.right <= x.left || x.bottom <= y.top || y.bottom <= x.top;
            })
          );
        }),
      ),
    ).toBe(true);
  }
});
