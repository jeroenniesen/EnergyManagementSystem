import { expect, test } from "@playwright/test";
import { openInsightsDetail } from "./insights-nav";

test("one-off departure requires a preview, supports cancel and reloads the plan", async ({page})=>{
  const goal = {ready_by:"2026-12-15T07:30:00+01:00",min_pct:80,required_kwh:3,planned_kwh:3,
    pending_kwh:0,shortfall_kwh:0,already_met:false,feasible:true,expected_pct:80,cost_eur:0.71,solar_overlap_pct:50};
  let saved = false;
  await page.route("**/api/car/plan",r=>r.fulfill({json:{
    enabled:true,time_zone:"Europe/Amsterdam",can_edit_departure:true,
    departures:[{day:"2026-12-15",tomorrow:true,regular:"07:30",override:saved?"08:45":null,revision:saved?1:0,target:80}],
    soc:{soc_pct:74,anchor_pct:74,age_hours:1,sessions_since_anchor:0,added_kwh:0,stale:false},
    plan:{deadlines:[goal],slots:[],windows:[],advice:"Plan",total_planned_kwh:3,total_est_cost_eur:0.71},
  }}));
  await page.route("**/api/car/departure",r=>{
    const body = r.request().postDataJSON();
    expect(body).toMatchObject({day:"2026-12-15",ready_by:"08:45",revision:0});
    if (body.confirm) {
      expect(body.confirm).toBe("reviewed");
      saved = true;
      return r.fulfill({json:{saved:true}});
    }
    return r.fulfill({json:{preview:"reviewed",goal:{...goal,ready_by:"2026-12-15T08:45:00+01:00"}}});
  });
  await page.goto("/#car");
  const panel = page.getByTestId("trip-overview");
  for (const action of ["Annuleren","Bevestigen"]) {
    await panel.getByText("Vertrektijd wijzigen").click();
    await panel.getByLabel("Vertrektijd").fill("08:45");
    await panel.getByText("Bekijk voorstel").click();
    await expect(panel).toContainText("07:30 → 08:45");
    expect(saved).toBe(false);
    await panel.getByText(action).click();
  }
  await expect(panel).toContainText("Eenmalig aangepast");
  expect(saved).toBe(true);
});

test("activity separates proposals, technical reasons and executed actions",async({page})=>{
  await page.route("**/api/audit**",r=>r.fulfill({json:{
    time_zone:"Europe/Amsterdam",
    upcoming:[{start:"2030-01-01T04:30:00Z",end:"2030-01-01T06:00:00Z",action:"car"}],
    entries:[{id:1,category:"battery_decision",summary:"Batterij laden",explanation:"Lage prijs",
      state:"applied",ts:"2026-12-14T01:00:00Z",detail:{outcome:"applied"}}],
  }}));
  await page.goto("/#manage/audit");
  await expect(page.getByTestId("upcoming")).toContainText("Auto laden");
  await expect(page.getByTestId("audit-list")).toContainText("Uitgevoerd");
  await page.getByTestId("activity-planned").click();
  await expect(page.getByTestId("audit-list")).toHaveCount(0);
  await expect(page.getByTestId("upcoming")).toContainText("Auto laden");
  await page.getByTestId("activity-battery").click();
  await expect(page.getByTestId("upcoming")).toHaveCount(0);
  await expect(page.getByTestId("audit-list")).toContainText("Uitgevoerd");
  await page.getByTestId("activity-all").click();
  await page.getByText("Technische details").click();
  await expect(page.getByTestId("audit-list").locator("pre")).toContainText("applied");
  await page.getByLabel("Zoek in activiteit").fill("geen match");
  await expect(page.getByTestId("audit-empty")).toBeVisible();
  await page.getByLabel("Zoek in activiteit").fill("lage prijs");
  await expect(page.getByTestId("audit-list")).toContainText("Batterij laden");
});

test("an unavailable schedule does not imply there is nothing planned", async ({ page }) => {
  let available = false;
  await page.route("**/api/audit**", route => route.fulfill({
    json: { entries: [], upcoming: available ? [] : null },
  }));
  await page.goto("/#manage/audit");
  await page.getByTestId("activity-planned").click();
  await expect(page.getByTestId("audit-empty")).toContainText("niet beschikbaar");
  available = true;
  await page.getByRole("button", { name: "Vernieuwen" }).click();
  await expect(page.getByTestId("audit-empty")).toContainText("Geen geplande activiteiten");
});

test("daily savings explorer preserves gaps and negative results",async({page})=>{
  const monthlyRequests: string[] = [];
  await page.route("**/api/finance**",r=>{
    const params = new URL(r.request().url()).searchParams;
    if (params.get("period") === "month") monthlyRequests.push(params.get("date")!);
    return r.fulfill({json:{
    period:"month",partial:true,days:[-1,null,3,4].map((saved_eur,i)=>({
      day:"2026-12-0"+(i+1),saved_eur,has_data:saved_eur!=null,price_coverage:1,sample_coverage:1,
    })),totals:{saved_eur:6,days_with_data:3,days_with_prices:3},
    outlook:{days_used:3,days_total:31,projection_eur:62},
    }});
  });
  await page.goto("/#insights");
  await page.getByTestId("period-month").click();
  const panel=page.getByTestId("savings-explorer");
  await expect(panel).toBeVisible();
  await openInsightsDetail(page);
  await expect(panel).toHaveCount(1);
  await expect(page.getByTestId("fin-saved")).toBeVisible();
  expect(monthlyRequests).toHaveLength(2); // current and comparison month
  expect(new Set(monthlyRequests).size).toBe(2);
  await expect(panel).toContainText("Maandindicatie");
  const slider=panel.getByRole("slider");
  await slider.press("Home");
  await expect(slider).toHaveAttribute("aria-valuetext",/-.*1,00/);
  await slider.press("ArrowRight");
  await expect(slider).toHaveAttribute("aria-valuetext",/—/);
});
