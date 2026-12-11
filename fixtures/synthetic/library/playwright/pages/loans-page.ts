// Synthetic Page Object for a fictional library-lending application.
import type { Locator, Page } from '@playwright/test';

export class LoansPage {
  readonly activeLoans: Locator;

  constructor(private readonly page: Page) {
    this.activeLoans = page.getByTestId('active-loan');
  }

  async open(): Promise<void> {
    await this.page.goto('/loans');
  }

  dueDate(title: string): Locator {
    return this.page.getByTestId('active-loan').filter({ hasText: title }).getByTestId('due-date');
  }

  renewButton(title: string): Locator {
    return this.page.getByTestId('active-loan').filter({ hasText: title }).getByRole('button', { name: 'Renew' });
  }

  async renew(title: string): Promise<void> {
    await this.renewButton(title).click();
  }
}
