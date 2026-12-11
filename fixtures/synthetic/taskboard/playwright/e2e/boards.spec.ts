// Synthetic Playwright snippet for a fictional team task-board application. Not runnable without an app.
import { test, expect } from '../fixtures';

test.describe('Board members', () => {
  test('add members to a board', async ({ emptyBoard, boardPage }) => {
    await boardPage.open();
    await boardPage.invite('ana@example.invalid');
    await boardPage.invite('ben@example.invalid');
    await boardPage.invite('cy@example.invalid');
    await expect(boardPage.members).toHaveCount(4);
  });

  test('member limit message', async ({ fullBoard, boardPage }) => {
    await boardPage.open();
    await boardPage.invite('eleven@example.invalid');
    await expect(boardPage.limitMessage).toHaveText('Member limit reached');
  });
});

test.describe('New board', () => {
  test('new board shows the default columns', async ({ boardPage }) => {
    await boardPage.createBoard('Launch');
    await expect(boardPage.columns).toHaveText(['To do', 'Doing', 'Done']);
  });

  test('new board has a Done column', async ({ boardPage }) => {
    await boardPage.createBoard('Retro');
    await expect(boardPage.column('Done')).toBeVisible();
  });
});
