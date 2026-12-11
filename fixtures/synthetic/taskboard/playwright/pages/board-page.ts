// Synthetic Page Object for a fictional team task-board application.
import type { Locator, Page } from '@playwright/test';

export class BoardPage {
  readonly results: Locator;
  readonly columns: Locator;
  readonly members: Locator;
  readonly limitMessage: Locator;
  readonly toast: Locator;
  readonly editButton: Locator;

  constructor(private readonly page: Page) {
    this.results = page.getByTestId('task-results');
    this.columns = page.getByTestId('column-title');
    this.members = page.getByTestId('member-row');
    this.limitMessage = page.getByTestId('member-limit');
    this.toast = page.getByRole('status');
    this.editButton = page.getByRole('button', { name: 'Edit' });
  }

  async open(): Promise<void> {
    await this.page.goto('/board');
  }

  async createBoard(name: string): Promise<void> {
    await this.page.goto('/boards/new');
    await this.page.getByRole('textbox', { name: 'Board name' }).fill(name);
    await this.page.getByRole('button', { name: 'Create' }).click();
  }

  async searchTag(tag: string): Promise<void> {
    await this.page.getByRole('searchbox', { name: 'Tag' }).fill(tag);
    await this.page.keyboard.press('Enter');
  }

  async applyFilter(name: string): Promise<void> {
    await this.page.getByRole('button', { name }).click();
  }

  async invite(email: string): Promise<void> {
    await this.page.getByRole('button', { name: 'Invite' }).click();
    await this.page.getByRole('textbox', { name: 'Email' }).fill(email);
    await this.page.getByRole('button', { name: 'Send invite' }).click();
  }

  task(title: string): Locator {
    return this.page.getByTestId('task-card').filter({ hasText: title });
  }

  column(name: string): Locator {
    return this.columns.filter({ hasText: name });
  }

  async openTask(title: string): Promise<void> {
    await this.task(title).click();
  }

  async deleteTask(title: string): Promise<void> {
    await this.openTask(title);
    await this.page.getByRole('button', { name: 'Delete' }).click();
    await this.page.getByRole('button', { name: 'Confirm' }).click();
  }
}
