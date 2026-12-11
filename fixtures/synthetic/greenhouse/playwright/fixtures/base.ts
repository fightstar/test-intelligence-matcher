import { test as base } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

// Fictional fixture for the Test Intelligence Matcher. Tests whose @case tag is listed in the release
// skip list are skipped in every run. The list lives outside the Playwright folder.
const releaseSkips: { skipped: string[] } = JSON.parse(
  fs.readFileSync(path.resolve(__dirname, "../../shared/release-skips.json"), "utf8"),
);

export function skippedCases(tags: string[]): string[] {
  return tags
    .map((tag) => /^@case:([a-z0-9-]+)$/.exec(tag)?.[1])
    .filter((id): id is string => !!id && releaseSkips.skipped.includes(id));
}

export const test = base.extend<{ _releaseSkip: void }>({
  _releaseSkip: [
    async ({}, use, testInfo) => {
      const ids = skippedCases(testInfo.tags);
      testInfo.skip(ids.length > 0, `Skipped for this release: ${ids.join(", ")}`);
      await use();
    },
    { auto: true },
  ],
});

export { expect } from "@playwright/test";
