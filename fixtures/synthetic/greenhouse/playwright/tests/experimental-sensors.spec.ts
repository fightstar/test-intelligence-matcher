import { test, expect } from "../fixtures/base";

test("the humidity chart renders", async ({ page }) => {
  await page.goto("/sensors");
  await expect(page.getByRole("img", { name: "Humidity" })).toBeVisible();
});
