// Synthetic Page Object for a fictional library-lending application.
import type { Locator, Page } from '@playwright/test';

export class SearchPage {
  readonly results: Locator;
  readonly emptyMessage: Locator;

  constructor(private readonly page: Page) {
    this.results = page.getByTestId('search-results');
    this.emptyMessage = page.getByTestId('search-empty');
  }

  async open(): Promise<void> {
    await this.page.goto('/catalog');
  }

  async searchByTitle(title: string): Promise<void> {
    await this.page.getByRole('searchbox', { name: 'Title' }).fill(title);
    await this.page.keyboard.press('Enter');
  }

  async selectGenre(genre: string): Promise<void> {
    await this.page.getByRole('combobox', { name: 'Genre' }).selectOption(genre);
  }
}
