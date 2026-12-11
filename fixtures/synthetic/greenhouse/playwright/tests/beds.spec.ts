import { test, expect } from "../fixtures/base";
import { PlannerPage } from "../pages/planner-page";

test.describe("Beds", () => {
  test("a new bed appears in the list", { tag: ["@case:bed-add"] }, async ({ page }) => {
    const planner = new PlannerPage(page);
    await planner.open();
    await planner.addBed("Tomatoes");
    await planner.expectBed("Tomatoes");
  });

  test("an archived bed leaves the list", { tag: ["@case:bed-archive"] }, async ({ page }) => {
    const planner = new PlannerPage(page);
    await planner.open();
    await planner.addBed("Old peppers");
    await planner.archiveBed("Old peppers");
    await expect(planner.bedList.getByText("Old peppers")).toHaveCount(0);
  });

  test("an empty bed name is refused", async ({ page }) => {
    const planner = new PlannerPage(page);
    await planner.open();
    await planner.addBed("");
    await expect(page.getByText("Enter a bed name")).toBeVisible();
  });
});
