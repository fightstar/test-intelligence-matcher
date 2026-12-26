# Test Intelligence Matcher — coverage report

- Run: `taskboard` (identity `5a1b2df63176`), adapter `golden`
- Complete: yes
- Adjudication: 7 response(s), 7 attempt(s), models n/a, tokens in 0 / out 0, reported response time 0.0 s, not complete 0
- Scope: Verdicts are based on static assertion evidence in test code, produced by adjudicating the BM25 top-K candidate tests for each requirement. They do not show that any test runs or passes. 'uncovered' means that no asserting test was found among the top-K candidates.
- Inventory modes: requirements FULL, tests FULL
- Test discovery scope: not recorded in the test inventory

| Requirements | Covered | Partial | Uncovered | Indeterminate | Pending | Failed |
|---:|---:|---:|---:|---:|---:|---:|
| 7 | 3 | 2 | 1 | 1 | 0 | 0 |

## Requirements

### jira:TB-2:req:ac-1 — Search by tag

- Verdict: **partial**
- Reasons: partial-candidate
- Expected outcomes (requirements inventory): out-1 a tag search lists the tasks that have the tag
- Evidence (partial): `e2e/search.spec.ts::Tag search::tag search finds a tagged task::chromium`
  - out-1 a tag search lists the tasks that have the tag: asserted by `expect(boardPage.results).toContainText('Pay invoices')`
  - Gap: Shows one tagged task in the results; does not show that every task with the tag is listed (the board may hold other tagged tasks).
- Remaining aspects not confirmed: Shows one tagged task in the results; does not show that every task with the tag is listed (the board may hold other tagged tasks).
- Requirement terms found in no test: given, have, tags

### jira:TB-5:req:ac-1 — Overdue filter

- Verdict: **covered**
- Reasons: full-candidate
- Expected outcomes (requirements inventory): out-1 lists the overdue tasks; out-2 hides all other tasks
- Evidence (partial): `e2e/search.spec.ts::Overdue filter::overdue filter hides a future task::chromium`
  - out-2 hides all other tasks: asserted by `expect(boardPage.results).not.toContainText('Book venue')`
  - Gap: Shows that one future task is hidden on an uncontrolled board; does not show that all other tasks are hidden.
  - Gap: Does not assert that the overdue tasks are listed.
- Evidence (full): `e2e/search.spec.ts::Overdue filter::overdue filter on a fresh board::chromium`
  - out-1 lists the overdue tasks: asserted by `expect(boardPage.results).toContainText('Renew domain')`
  - out-2 hides all other tasks: asserted by `expect(boardPage.results.getByTestId('task-card')).toHaveCount(1)`

### jira:TB-8:req:ac-1 — Member limit

- Verdict: **partial**
- Reasons: partial-candidate
- Expected outcomes (requirements inventory): out-1 inviting an eleventh member does not add them; out-2 shows the message 'Member limit reached'
- Evidence (partial): `e2e/boards.spec.ts::Board members::member limit message::chromium`
  - out-2 shows the message 'Member limit reached': asserted by `expect(boardPage.limitMessage).toHaveText('Member limit reached')`
  - Gap: Does not assert that the eleventh member is not added.
- Outcomes without assertion evidence: out-1 inviting an eleventh member does not add them
- Remaining aspects not confirmed: Does not assert that the eleventh member is not added.
- Requirement terms found in no test: at, does, inviting, most, them

### jira:TB-8:req:ac-2 — Default columns

- Verdict: **covered**
- Reasons: full-candidate
- Expected outcomes (requirements inventory): out-1 starts with exactly three columns: To do, Doing and Done
- Evidence (full): `e2e/boards.spec.ts::New board::new board shows the default columns::chromium`
  - out-1 starts with exactly three columns: To do, Doing and Done: asserted by `expect(boardPage.columns).toHaveText(['To do', 'Doing', 'Done'])`
- Evidence (partial): `e2e/boards.spec.ts::New board::new board has a Done column::chromium`
  - out-1 starts with exactly three columns: To do, Doing and Done: asserted by `expect(boardPage.column('Done')).toBeVisible()`
  - Gap: Checks one column; does not show that the board has exactly the three columns To do, Doing and Done.

### jira:TB-11:req:ac-1 — Delete a task

- Verdict: **covered**
- Reasons: full-candidate
- Expected outcomes (requirements inventory): out-1 no longer appears on the board
- Evidence (full): `e2e/tasks.spec.ts::Tasks::deleted task disappears from the board::chromium`
  - out-1 no longer appears on the board: asserted by `expect(boardPage.task('Old notes')).toHaveCount(0)`
- Related, not coverage (supporting): `e2e/tasks.spec.ts::Tasks::deleting a task shows a confirmation::chromium`

### jira:TB-14:req:ac-1 — Completion date

- Verdict: **indeterminate**
- Reasons: uncertain-candidate: C01
- Expected outcomes (requirements inventory): out-1 records today's date as its completion date
- Related, not coverage (uncertain): `e2e/tasks.spec.ts::Tasks::completing a task moves it to Done::chromium`
- Outcomes without assertion evidence: out-1 records today's date as its completion date
- Requirement terms found in no test: date, records, s, today

### jira:TB-17:req:desc-1 — Weekly digest email

- Verdict: **uncovered**
- Reasons: no-asserting-candidate-in-top-k; confirmed-gap: No candidate asserts that each board member receives a digest email every Monday.
- Expected outcomes (requirements inventory): out-1 Every Monday, each board member receives a digest email; out-2 lists the tasks completed in the previous week
- Outcomes without assertion evidence: out-1 Every Monday, each board member receives a digest email; out-2 lists the tasks completed in the previous week
- Requirement terms found in no test: completed, digest, each, email, every, monday, previous, receives, week, weekly
