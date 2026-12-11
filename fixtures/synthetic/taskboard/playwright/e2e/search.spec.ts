// Synthetic Playwright snippet for a fictional team task-board application. Not runnable without an app.
import { test, expect } from '../fixtures';
import { isoDay } from '../helpers/dates';

test.describe('Tag search', () => {
  test('tag search finds a tagged task', async ({ api, boardPage }) => {
    await api.createTask({ title: 'Pay invoices', tag: 'finance' });
    await boardPage.open();
    await boardPage.searchTag('finance');
    await expect(boardPage.results).toContainText('Pay invoices');
  });
});

test.describe('Overdue filter', () => {
  test('overdue filter on a fresh board', async ({ emptyBoard, api, boardPage }) => {
    await api.createTask({ title: 'Renew domain', due: isoDay(-1) });
    await api.createTask({ title: 'Plan sprint', due: isoDay(1) });
    await boardPage.open();
    await boardPage.applyFilter('Overdue');
    await expect(boardPage.results.getByTestId('task-card')).toHaveCount(1);
    await expect(boardPage.results).toContainText('Renew domain');
  });

  test('overdue filter hides a future task', async ({ api, boardPage }) => {
    await api.createTask({ title: 'Book venue', due: isoDay(3) });
    await boardPage.open();
    await boardPage.applyFilter('Overdue');
    await expect(boardPage.results).not.toContainText('Book venue');
  });
});
