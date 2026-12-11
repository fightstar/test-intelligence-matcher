// Synthetic Playwright snippet for a fictional library-lending application. Not runnable without an app.
import { test, expect } from '../fixtures';

test.describe('Sign in', () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test('member signs in with valid credentials', { tag: '@smoke' }, async ({ page, loginPage, dashboardPage }) => {
    await loginPage.open();
    await expect(page).toHaveURL('/sign-in');
    await loginPage.signIn('member@example.invalid', 'correct-horse');
    await expect(page).toHaveURL('/dashboard');
    await expect(dashboardPage.heading).toHaveText('Your loans');
    await expect(dashboardPage.signedInAs).toHaveText('member@example.invalid');
  });

  test('wrong password shows an error', async ({ loginPage }) => {
    await loginPage.open();
    await loginPage.signIn('member@example.invalid', 'wrong-password');
    await expect(loginPage.errorMessage).toHaveText('Invalid email or password');
  });
});
