import { test, expect } from "../fixtures/base";
import { PlannerPage } from "../pages/planner-page";

test.describe("Watering", () => {
  test("watering is disabled without a bed", { tag: ["@case:water-empty"] }, async ({ page }) => {
    const planner = new PlannerPage(page);
    await planner.open();
    await planner.expectWateringDisabled();
  });

  test("the rain sensor pauses watering", async ({ page }) => {
    test.skip(process.env.GREENHOUSE_SENSORS !== "on", "Needs the sensor simulator");
    const planner = new PlannerPage(page);
    await planner.open();
    await expect(page.getByText("Paused: rain detected")).toBeVisible();
  });
});
