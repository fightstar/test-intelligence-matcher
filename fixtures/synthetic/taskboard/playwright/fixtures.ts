// Synthetic fixtures for a fictional team task-board application. Not runnable without an app.
import { test as base, expect } from '@playwright/test';
import { BoardPage } from './pages/board-page';

type NewTask = { title: string; tag?: string; due?: string };

type Fixtures = {
  boardPage: BoardPage;
  api: { createTask(task: NewTask): Promise<void> };
  emptyBoard: void;
  fullBoard: void;
};

export const test = base.extend<Fixtures>({
  boardPage: async ({ page }, use) => use(new BoardPage(page)),
  api: async ({ request }, use) =>
    use({
      createTask: async (task) => {
        await request.post('/test-api/boards/current/tasks', { data: task });
      },
    }),
  // Resets the current board to no tasks and one member (the signed-in owner).
  emptyBoard: async ({ request }, use) => {
    await request.post('/test-api/boards/current/reset', { data: { tasks: [], members: 1 } });
    await use();
  },
  // Resets the current board to no tasks and 10 members.
  fullBoard: async ({ request }, use) => {
    await request.post('/test-api/boards/current/reset', { data: { tasks: [], members: 10 } });
    await use();
  },
});

export { expect };
