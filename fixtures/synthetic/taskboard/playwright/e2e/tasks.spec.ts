// Synthetic Playwright snippet for a fictional team task-board application. Not runnable without an app.
import { test, expect } from '../fixtures';
import { completeAndVerify, exportAndCheckCsv } from '@acme/taskboard-kit';

test.describe('Tasks', () => {
  test('deleted task disappears from the board', async ({ api, boardPage }) => {
    await api.createTask({ title: 'Old notes' });
    await boardPage.open();
    await boardPage.deleteTask('Old notes');
    await expect(boardPage.task('Old notes')).toHaveCount(0);
  });

  test('deleting a task shows a confirmation', async ({ api, boardPage }) => {
    await api.createTask({ title: 'Draft agenda' });
    await boardPage.open();
    await boardPage.deleteTask('Draft agenda');
    await expect(boardPage.toast).toHaveText('Task deleted');
  });

  test('completing a task moves it to Done', async ({ page, api, boardPage }) => {
    await api.createTask({ title: 'Write report' });
    await boardPage.open();
    await completeAndVerify(page, 'Write report');
  });

  test('export the board as CSV', async ({ page, boardPage }) => {
    await boardPage.open();
    await exportAndCheckCsv(page);
  });
});

test.describe('Viewer', () => {
  test.use({ storageState: '.auth/viewer.json' });

  test('viewer cannot edit a task', async ({ boardPage }) => {
    await boardPage.open();
    await boardPage.openTask('Quarterly plan');
    await expect(boardPage.editButton).toHaveCount(0);
  });
});
