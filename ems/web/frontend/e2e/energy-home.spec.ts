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
  const slider = page.getByTestId("my-day").getByRole("slider");
  await expect(slider).toBeVisible();
  const top = () => scene.locator(".flow-scene").evaluate(el => el.getBoundingClientRect().top + scrollY);
  const position = await top();
  await slider.press("End");
  await expect(scene).toContainText("Verwacht");
  expect(await top()).toBeCloseTo(position, 0);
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

test("the selected tab moves only on navigation and respects reduced motion", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await page.addInitScript(() => {
    const animate = Element.prototype.animate;
    Element.prototype.animate = function (...args) {
      if (this.matches(".nav-selection")) {
        const { dataset } = document.documentElement;
        dataset.slides = String(Number(dataset.slides ?? 0) + 1);
      }
      return animate.apply(this, args);
    };
  });
  await page.goto("/");
  await expect(page.getByTestId("energy-home")).toBeVisible();
  expect(await page.locator("html").getAttribute("data-slides")).toBeNull();
  await page.getByTestId("nav-day").click();
  await page.getByTestId("nav-car").click();
  await expect(page.locator("html")).toHaveAttribute("data-slides", "2");
  await expect(page.getByTestId("nav-car")).toHaveAttribute("aria-current", "page");
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.getByTestId("nav-dashboard").click();
  await expect(page.getByTestId("energy-home")).toBeVisible();
  await expect(page.locator("html")).toHaveAttribute("data-slides", "2");
  await expect(page.locator(".energy-pair")).toHaveCSS("animation-name", "none");
  await expect(page.getByTestId("flow-home")).toHaveCSS("transition-duration", "0s");
});
