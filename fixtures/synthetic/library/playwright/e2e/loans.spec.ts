// Synthetic Playwright snippet for a fictional library-lending application. Not runnable without an app.
import { test, expect } from '../fixtures';
import { dueDateIn } from '../helpers/dates';
import { renewAndVerify } from '@acme/library-test-kit';
const bookTitle = 'The Silent Garden';
test.describe('Loans', () => {
  test('borrow an available book', async ({ bookPage, loansPage }) => {
    await bookPage.open(bookTitle);
    await bookPage.borrow();
    await expect(bookPage.status).toHaveText('On loan');
    await loansPage.open();
    await expect(loansPage.dueDate(bookTitle)).toHaveText(dueDateIn(14));
  });

  test('borrowing is refused at the loan limit', async ({ memberAtLimit, bookPage, loansPage, browserName }) => {
    test.skip(browserName === 'webkit', 'Loan-limit banner is not rendered in WebKit yet');
    await bookPage.open(bookTitle);
    await bookPage.borrow();
    await expect(bookPage.limitMessage).toHaveText('Loan limit reached');
    await loansPage.open();
    await expect(loansPage.activeLoans).toHaveCount(5);
  });

  test('renew a loan once', async ({ bookPage, loansPage }) => {
    test.fixme();
    await bookPage.open(bookTitle);
    await bookPage.borrow();
    await loansPage.open();
    await loansPage.renew(bookTitle);
    await expect(loansPage.dueDate(bookTitle)).toHaveText(dueDateIn(21));
  });

  test('renew button is visible for active loans', async ({ bookPage, loansPage }) => {
    await bookPage.open(bookTitle);
    await bookPage.borrow();
    await loansPage.open();
    await expect(loansPage.renewButton(bookTitle)).toBeVisible();
  });
  test('renewal extends the due date', async ({ page, bookPage }) => {
    await bookPage.open(bookTitle);
    await bookPage.borrow();
    await renewAndVerify(page, bookTitle);
  });
});
