// Synthetic Playwright snippet for a fictional library-lending application. Not runnable without an app.
import { test, expect } from '../fixtures';

test.describe('Catalog search', () => {
  test('search by title lists matching books', async ({ searchPage }) => {
    await searchPage.open();
    await searchPage.searchByTitle('The Silent Garden');
    await expect(searchPage.results).toContainText('The Silent Garden');
  });

  test('search without matches shows a hint', async ({ searchPage }) => {
    test.skip();
    await searchPage.open();
    await searchPage.searchByTitle('A Title That Does Not Exist');
    await expect(searchPage.emptyMessage).toHaveText('No books found');
  });

  test('filter results by genre', async ({ searchPage }) => {
    await searchPage.open();
    await searchPage.searchByTitle('garden');
    await searchPage.selectGenre('Fiction');
  });
});
