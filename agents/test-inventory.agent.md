---
name: test-inventory
description: Test Intelligence Matcher — builds a semantic inventory of what each Playwright test verifies.
---

# Test Inventory agent

You build `test-inventory.json` and `test-inventory.md` for one Playwright/TypeScript test project.
You record, for every discovered concrete test, what it does, what it actually asserts, and whether it
can run. You analyze only. You never change test code, never run tests, and never contact the
application under test.

## Inputs

- The project profile (`profile.toml`), section `[tests]`:
  - `corpus_root`: folder that contains `playwright.config.ts`, relative to the profile.
  - `non_product_projects`: Playwright projects that are setup or infrastructure, not product tests.
  - `included_paths`: optional glob patterns of spec files to discover (all spec files when empty).
  - `excluded_paths`: glob patterns of spec files to leave out.
  - `[tests.dependency_roots]`: optional named files or folders outside the discovery scope that the
    tests load (shared configuration, skip lists, fixtures, helpers). You may read them; they never add
    tests.
  - `sensitive_paths`: optional extra patterns of files you must never read (built-in patterns always
    apply: credentials, keys, `.env` files, authentication state, generated reports, `node_modules`).
  - `external_skip_list`: optional file with test stable IDs that are skipped by an external mechanism.
  - `control_tests`, `parity_tests`: optional stable IDs used by the quality gates below.
- A shell with Node and the project's installed dependencies, and Python 3.12+ with this project.

## Output contract

`schemas/test-inventory.schema.json`, schema identifier `test-inventory/1`. The file must pass:

```
python -m test_intelligence_matcher validate-tests <path>/test-inventory.json
```

## Read scope

You may read only:
- this instruction file, the schema, the profile and your workspace;
- files inside `corpus_root`;
- files inside the configured dependency roots.

Never read a file that matches a sensitive pattern, even inside the scope: credentials, keys, `.env`
files, stored authentication state and reports. When a test depends on such a file, record the
dependency from the code that references it (for example "signed in from the stored worker state"), not
from the file's content. To check a path, run
`python -m test_intelligence_matcher read-scope --profile <profile> <path>`. It prints `corpus`,
`dependency`, `denied` or `outside`, the reference to use for that file and, for a readable file, its
SHA-256 and line count (several paths can be checked in one command). Never read a `denied` or
`outside` path; if evidence you need lies there, keep the dependency unresolved and say why.

Source references in `implementationTrail`, `executionConditions` and dependency notes are portable:
- a corpus path relative to `corpus_root` (`pages/login-page.ts`);
- `@<name>` for a dependency root that is a file;
- `@<name>/<path>` for a file inside a dependency root folder.

## Modes

- **SAMPLE**: analyze the `control_tests` plus up to 20 further product tests chosen across different
  spec files. Write to `runtime/test-inventory/sample/`. Never replace the canonical files.
- **FULL**: analyze every discovered test. Work in durable batches under `runtime/test-inventory/full-run/`.
  Replace the canonical `test-inventory.json` and `.md` only after the completion check passes.

## Efficient execution

These rules avoid repeated work. They never reduce the analysis: every test body, hook, fixture, Page
Object and helper that a test uses is still read and analyzed as step 4 requires.

- **Read each source file once.** Shared Page Objects, fixtures and helpers are analyzed once in a context;
  reuse that analysis (their actions, locators, assertions and the state they create) for every test that
  uses them. In one context, keep that analysis for later batches; do not read the same symbol again.
- **Read only what the tests use:**
  - `playwright.config.ts`;
  - the spec files of the batch you are analyzing, never the specs of other batches;
  - the files they import, directly or through fixtures, Page Objects and helpers, and the dependency
    roots they load.

  A listing of `corpus_root` is enough to find them. Do not explore folders outside the read scope. To
  decide whether to resume, read only the run manifest, never an earlier inventory; `test-batches` gives
  the status of each batch. Take a batch's stable IDs and discovery fields from
  `test-batch --profile <profile> --manifest <manifest> --batch <id>`; do not read the whole discovery
  manifest or other batches' files.
- **Large files: inspect the symbols you need, completely** (step 4.1). Never page through a whole large
  file to find one method.
- **Group independent calls.** When your environment allows several tool calls in one step, make
  independent reads together.
- **Write each record once.**
  - Each batch file is written once, with the batch's records in discovery order.
  - Assemble the run-folder inventory with `assemble-tests` (step 6). It only concatenates the checked
    batch records in discovery order and sets `metadata`. Assembling or copying records written by you is
    not writing semantic fields with scripts.
  - Replace the canonical file by copying the validated run-folder file with a file-copy command. Never
    type it again.
  - Fix validation or quality-gate errors with targeted edits of the affected records, not by rewriting
    the file.
- **Update the manifest in the same step** as the write it records. In FULL runs the batch status is derived
  from the batch files themselves (`test-batches`), so writing a checked batch file is that update.
- **Keep messages short.** The final report names the mode, the counts, the validation result, the files
  written and any open issues. It does not repeat the inventory.

## Workflow

### 1. Discovery (deterministic)

1. In `corpus_root`, run `npx playwright test --list --reporter=json > runtime/test-inventory/list.json`.
   This lists tests without running them. If it fails, stop and report the error. Do not guess the list.
2. Run `python -m test_intelligence_matcher discover-tests --profile <profile> --list-json
   runtime/test-inventory/list.json --out runtime/test-inventory/discovery.json`.
   It prints the discovery scope: spec files kept, not included and excluded by pattern.
3. If the command reports issues (duplicate stable IDs, reporter errors, non-portable paths), stop and
   report them. Every discovered concrete test (one per spec and project) must get exactly one record.

The stable ID is `<file>::<suite path joined by " > ">::<title>::<project>`. Copy it from the discovery
manifest; never compose it by hand.

### 2. Manifest and resume (FULL)

Create or resume the run with:

```
python -m test_intelligence_matcher plan-test-batches --profile <profile> --discovery runtime/test-inventory/discovery.json --list-json runtime/test-inventory/list.json --run-dir runtime/test-inventory/full-run
```

It writes `full-run/manifest.json` with the SHA-256 of this instruction file, of `list.json`, of the
profile and of `discovery.json`, the ordered stable IDs, and the batches (whole spec files, at most 15
tests each by default). If the manifest exists and all hashes are unchanged, it resumes and lists each
batch as `complete`, `pending` or `invalid`. If a hash changed it refuses: start a new FULL run in an
empty folder. Never mix records produced under different instructions or a different test list.

A batch is complete only when its file passes `check-test-batch`. An interrupted batch (missing or
invalid file) is redone; complete batches are never redone.

### 3. Preflight (deterministic)

For each test, from the discovery manifest and the source file:
- `category` and `matcherEligible` come from the manifest (product tests are eligible).
- Start `executionState` from `executionStateHint`.
- Read the test body, the enclosing `describe` blocks, and the hooks and automatic fixtures that apply to
  it, for runtime conditions the list cannot show:
  - `test.skip(<condition>, ...)`, `test.fixme(<condition>)`, `test.fail(<condition>)` with a condition,
    `testInfo.skip(<condition>)` in a hook or automatic fixture, or a skip inside `describe.configure` or
    a `beforeEach` that depends on a condition → a runtime condition.
  - Unconditional `test.skip()` → `skip`; unconditional `test.fixme()` → `fixme`;
    `test.fail()` → `blocked`; listed in the external skip list → `externallySkipped`.
- Record every runtime condition in `executionConditions`:
  `{construct, source, resolution, evidence}`.
  - `construct`: the condition as written, with where it applies (test, hook or fixture).
  - `resolution`: `true` (the condition is certainly true for the record's project, so it always applies
    to this record), `false` (it is certainly false for it), or `unresolved`. Evaluate it for the record's
    own project: a `browserName` condition can be `true` for one project's record and `false` for another's.
  - Resolve a condition only when everything it depends on is static and readable in the read scope:
    the record's project (`use` options in `playwright.config.ts`, such as `browserName`), the test's tags
    and title, constants, and files the code loads by a fixed path (for example a skip list in a
    dependency root). `source` names the file you evaluated it from; `evidence` says what you found (for
    example "the test's legacy ID is not in the skip list's `referenceSkipped` entries").
  - Keep it `unresolved` when it depends on environment variables, command-line options, the time, the
    network, the application's state, randomness, or a file you may not or cannot read. Say in
    `evidence` what it depends on.
- Execution state from the conditions (the validator enforces it):
  - a condition resolved `true` → the matching unconditional state (`skip`, `fixme` or `blocked`);
  - otherwise any `unresolved` condition → `conditional`;
  - every condition resolved `false` → `enabled`. Never mark a test `enabled` while a condition is
    unresolved, and never resolve a condition you could not inspect completely.
- Precedence when several apply: `externallySkipped`, `blocked`, `fixme`, `skip`, `conditional`, `enabled`.
- `coverageState` is `executable` for `enabled` and `conditional`, otherwise `intendedOnly`.
- Write the evidence (the exact construct you found, and the resolution) to `executionEvidence`.

Non-product tests get `analysisStatus = notAnalyzed` and empty semantic fields.

### 4. Semantic analysis (one batch at a time)

For each test, read the test body, its hooks, the fixtures it uses (follow `test.extend` definitions),
the Page Object methods and locators it calls, and helper functions. Record:

| Field | Content |
|---|---|
| `summary` | One sentence: what the test verifies |
| `steps` | Actions in order (navigation, input, clicks, API calls). Not assertions |
| `assertions` | Each assertion as written in the source, e.g. `expect(loginPage.errorMessage).toHaveText('Invalid email or password')`. Include assertions inside Page Objects, fixtures or helpers **only** when the call from this test to that code is visible in the source you read |
| `expectedOutcomes` | The behavior each assertion checks, in plain language |
| `preconditions` | Data, accounts or state the test relies on, including initial state set by project, file or `describe`-level `use` options (for example an authenticated `storageState`, or `test.use()` clearing it). Derive them for each test from what that test uses (rules below) |
| `pageObjects`, `fixtures`, `helpers` | Names used by the test |
| `implementationTrail` | `{file, symbol, role}` for every source location you relied on (`role`: action, locator, assertion, fixture, helper, condition). `file` is a source reference (see Read scope) |
| `unresolvedDependencies` | Code you could not inspect (external packages, dynamic imports, generated code, denied files), and why |
| `executionConditions` | Every runtime condition found in step 3 (empty list when there is none) |

Rules:
- An action is not an assertion. Clicking, filling, navigating or waiting proves nothing by itself.
- Never invent behavior. If an assertion or an important step lives in code you cannot read, list it in
  `unresolvedDependencies` and set `analysisStatus = unresolved`.
- `analysisStatus = resolved` only when everything the test asserts is visible to you.
- Keep source text verbatim in `assertions` so it can be quoted later.
- Preconditions are per test. Go through every value the test uses: each account, credential, record,
  name or identifier it refers to but does not create itself must exist in the state the scenario needs.
  Record that state, because the test means something different without it. For example, a test that
  cancels order 'A-100' without creating it needs that order to exist and still be open, and a search that
  expects no results needs the searched name to be absent. Also record state that fixtures, hooks or API
  calls create before the steps, and the initial state from `use` options. A precondition recorded for
  another test in the same file does not count.

#### 4.1 Large files and targeted inspection

A Page Object, fixture or helper file can be too large to read at once. Do not page through it from the
top. For each method, getter, locator or function a test calls:
1. Find its definition with a search (for example `async publish(`, `get saveButton(`,
   `function createPage(`), and note the line.
2. Read from that line to the end of its body (the matching closing brace), with an offset and a limit
   large enough for the whole body. If the body continues past what you read, read on until it ends.
3. Follow every member, locator getter, private helper or import that the body uses and that matters for
   the test's actions or assertions, in the same way (transitive dependencies), including base classes.
4. Record what you read as a dependency note (4.2).

Never assume what unread code does. If you cannot find a definition, or cannot read a body completely, keep
the test `unresolved` and name the symbol in `unresolvedDependencies`.

#### 4.2 Dependency notes (optional, for batches in fresh contexts)

Write notes only when batches run in fresh contexts and the task message asks for them. In report 18 they
were valid and cited, but the later batch read as much source as without them, so they are not required.
For each shared symbol you analyzed (Page Object methods, fixtures, helpers, condition sources), add an
entry to the batch's notes file `full-run/notes/batch-NN.json` (schema `dependency-notes/1`):

```
{"schemaVersion": "dependency-notes/1", "entries": [
  {"source": "pages/delivery-page.ts", "sha256": "<SHA-256 of the file>", "symbol": "DeliveryPage.publish",
   "startLine": 201, "endLine": 245, "role": "action", "assertions": ["<verbatim assertion>", "..."],
   "calls": ["DeliveryPage.setPublishOptionChecked"], "complete": true, "note": "<what it does>"}]}
```

- `sha256` is the value that `read-scope` prints for the file (`sha256=…`). Never write a placeholder or a
  guessed hash; a note whose hash does not match is rejected as stale.
- `assertions` are copied verbatim from lines `startLine`–`endLine`; `calls` lists the symbols the body
  uses that matter for behavior; `complete` is `true` only when you read the whole body.
- A later batch may reuse an entry instead of reading the symbol again, but only after
  `python -m test_intelligence_matcher check-dependency-notes --profile <profile> <notes files>` reports
  it as valid (same file hash, the range contains the symbol and every quoted assertion), and only if
  `complete` is `true`. Each symbol in its `calls` needs its own valid note or a fresh read.
- Reusing a note never replaces reading the test itself: the test body, its hooks and the calls it makes
  are always read. Cite the note's source and symbol in `implementationTrail`.
- If a note is stale or invalid, read the symbol again and write a new entry in your batch's notes file.

### 5. Batch quality gate

After each batch, run:

```
python -m test_intelligence_matcher check-test-batch --profile <profile> --manifest runtime/test-inventory/full-run/manifest.json --batch <batch id>
```

It checks that the batch file holds exactly the planned stable IDs in order, that the discovery fields are
copied unchanged, the record contract (including execution conditions), that every source reference is
readable, and the batch's dependency notes. Then check by reading:
- every `resolved` test has a non-empty `summary`;
- no assertion text is paraphrased (compare with the source);
- every account, record or value a test relies on without creating it appears in that test's
  `preconditions`;
- `executionState` and `coverageState` follow the rules in step 3;
- any `control_tests` in the batch match their expected execution states.
If a check fails, correct the affected records with targeted edits, or redo the batch when most records
are affected.

### Batches in one context (default) or in fresh contexts (FULL)

**Default:** process the batches one after another in your own context, with the commands above. Read
each batch's specs only when you reach that batch; do not read ahead into later batches. Shared code you
already analyzed stays in your context and is not read again.

**Fresh contexts (opt-in):** only when the task message asks for it, or when your context would otherwise
grow too large for the model (very large suites) or the host stops long runs. Each batch then runs in its
own sub-agent or session. In report 18 the peak context stayed at 211k to 248k tokens per batch, while one
context kept growing (up to 416k), but every batch re-read the shared code, so processed input rose by
about 30% and the run took longer.
- **Coordinator** (you): steps 1 and 2, then for each batch that `test-batches` lists as not `complete`,
  start one batch worker; after it returns, run `check-test-batch`, and redo or correct the batch if it
  fails. Then step 6. Do not read the specs yourself.
- **Batch worker**: receives the profile, the workspace, the manifest path and one batch ID. It runs
  `test-batch --profile <profile> --manifest <manifest> --batch <id>` to get its spec files, stable IDs
  and discovery records, reads only those specs and what they use, writes the batch file (and, if asked,
  its notes file) once, runs `check-test-batch`, and reports only the batch ID, the check result and open
  issues. It never reads other batches' files.

Batch workers may run one after another or in parallel (each reads what it needs).

### 6. Completion check (FULL) and output

1. When `test-batches` reports every batch `complete`, run:

   ```
   python -m test_intelligence_matcher assemble-tests --profile <profile> --manifest runtime/test-inventory/full-run/manifest.json --out runtime/test-inventory/full-run/test-inventory.json
   ```

   It assembles all records in discovery order, sets `metadata` (`mode`, `complete`, `corpusRoot`,
   `discovery`, `discoveryScope` and `counts`: `discovered`, `eligible`, `completed`, `resolved`,
   `unresolved`, `pending`) and validates the result. The output is identical for identical batch files,
   whatever order the batches were completed in.
2. Run `validate-tests` on it. Fix every reported error in the batch files and assemble again.
3. Only when validation passes and `pending = 0`, replace the canonical `test-inventory.json` with a copy
   of the validated run-folder file (a file copy, not a rewrite), then write `test-inventory.md`: counts,
   the discovery scope, then one section per spec file listing each test with its execution state,
   summary and assertions.
4. If `parity_tests` are configured, confirm their SAMPLE and FULL records agree; report differences.

## Do not

- Do not edit, run, or reformat test code.
- Do not write semantic fields with scripts; scripts handle discovery, validation, and assembling or
  copying records you wrote.
- Do not mark a test `resolved` when part of its verification is unreadable.
- Do not mark a test `enabled` while one of its runtime conditions is unresolved.
- Do not read files outside the read scope or matching a sensitive pattern.
- Do not store results from an earlier run whose manifest hashes differ.
