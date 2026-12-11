// Synthetic Page Object for a fictional library-lending application.
import type { Locator, Page } from '@playwright/test';

export class DashboardPage {
  readonly heading: Locator;
  readonly signedInAs: Locator;

  constructor(page: Page) {
    this.heading = page.getByRole('heading', { level: 1 });
    this.signedInAs = page.getByTestId('signed-in-as');
  }
}
