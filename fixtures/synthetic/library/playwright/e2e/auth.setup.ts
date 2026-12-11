// Synthetic Playwright setup snippet. Runs in the non-product "setup" project.
import { test as setup } from '@playwright/test';

setup('authenticate as member', async ({ page }) => {
  await page.goto('/sign-in');
  await page.getByLabel('Email').fill('member@example.invalid');
  await page.getByLabel('Password').fill('correct-horse');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await page.context().storageState({ path: '.auth/member.json' });
});
