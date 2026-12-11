// Synthetic fixtures for a fictional library-lending application.
import { test as base, expect } from '@playwright/test';
import { LoginPage } from './pages/login-page';
import { DashboardPage } from './pages/dashboard-page';
import { SearchPage } from './pages/search-page';
import { BookPage } from './pages/book-page';
import { LoansPage } from './pages/loans-page';

type Fixtures = {
  loginPage: LoginPage;
  dashboardPage: DashboardPage;
  searchPage: SearchPage;
  bookPage: BookPage;
  loansPage: LoansPage;
  memberAtLimit: void;
};

export const test = base.extend<Fixtures>({
  loginPage: async ({ page }, use) => use(new LoginPage(page)),
  dashboardPage: async ({ page }, use) => use(new DashboardPage(page)),
  searchPage: async ({ page }, use) => use(new SearchPage(page)),
  bookPage: async ({ page }, use) => use(new BookPage(page)),
  loansPage: async ({ page }, use) => use(new LoansPage(page)),
  memberAtLimit: async ({ request }, use) => {
    await request.post('/test-api/members/current/loans', { data: { count: 5 } });
    await use();
  },
});

export { expect };
