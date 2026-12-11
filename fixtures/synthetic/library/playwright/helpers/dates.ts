// Synthetic helper: the due date shown by the fictional application, as a local calendar date (YYYY-MM-DD).
// Formats the local date parts; toISOString() would use UTC and can shift the date by one day.
export function dueDateIn(days: number): string {
  const date = new Date();
  date.setDate(date.getDate() + days);
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${date.getFullYear()}-${month}-${day}`;
}
