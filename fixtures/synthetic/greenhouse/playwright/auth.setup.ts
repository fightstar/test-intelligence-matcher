import { test as setup } from "@playwright/test";

setup("sign in as gardener", async ({ page }) => {
  await page.goto("/sign-in");
  await page.getByRole("button", { name: "Continue as gardener" }).click();
  await page.context().storageState({ path: "state/gardener.json" });
});
