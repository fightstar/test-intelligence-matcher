import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: ".",
  projects: [
    { name: "setup", testMatch: /auth\.setup\.ts/ },
    {
      name: "chromium",
      testMatch: /tests\/.*\.spec\.ts/,
      dependencies: ["setup"],
      use: { browserName: "chromium", storageState: "state/gardener.json" },
    },
  ],
});
