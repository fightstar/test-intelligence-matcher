// Synthetic Page Object for a fictional library-lending application.
import type { Locator, Page } from '@playwright/test';

export class BookPage {
  readonly status: Locator;
  readonly limitMessage: Locator;

  constructor(private readonly page: Page) {
    this.status = page.getByTestId('book-status');
    this.limitMessage = page.getByRole('alert');
  }

  async open(title: string): Promise<void> {
    await this.page.goto(`/books?title=${encodeURIComponent(title)}`);
  }

  async borrow(): Promise<void> {
    await this.page.getByRole('button', { name: 'Borrow' }).click();
  }
}
