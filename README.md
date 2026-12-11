# Test Intelligence Matcher

> **Experimental (0.1.0).** Use it for read-only coverage analysis whose results a person reviews. Its
> accuracy on real projects has not been independently measured.

Test Intelligence Matcher estimates which product requirements are verified by automated Playwright
tests. It reads requirements from Jira and builds an inventory of what each test actually asserts. It
then matches the two and gives each requirement a conservative, evidence-backed verdict: `covered`,
`partial`, `uncovered` or `indeterminate`. Every `covered` or `partial` verdict quotes the assertions it
relies on.

## What it is for

QA teams often need answers to questions like these:

- Which acceptance criteria of a feature have an automated test that asserts the expected result?
- Which have only a partial check, or none?
- Which tests merely visit a page without asserting the outcome?
- Which tests are disabled or depend on unresolved helpers?

Answering this by hand means reading tickets and test code side by side. The Matcher automates the
reading and leaves the judgment visible:
- Each verdict names its candidate tests, the quoted assertions and the remaining gaps.
- A reviewer can confirm or reject a verdict without starting from scratch.

**Intended use:** open a checkout of this project in an AI coding environment (for example Claude Code).
Use your existing subscription to build the two inventories and answer the matching prompts. Then review
the Coverage Report.

## What it is not

- **Static analysis only.** Verdicts come from test source code. The Matcher **never runs application
  tests** and never contacts the application under test. A `covered` verdict does not show that the test
  runs or passes.
- **Every verdict needs human review.** Inventories and candidate classifications are model judgments.
  The engine validates their form and evidence, not their meaning.
- **Real-project accuracy is unmeasured.** Validation used small synthetic datasets and one unlabelled
  real-project pilot. No independent accuracy benchmark exists.
- **`uncovered` is bounded.** It means that no sufficient assertion evidence was found among the
  candidates within the configured analysis and retrieval scope (the BM25 top-K, default 20, of the tests
  in scope). It does not mean that no test anywhere covers the requirement.
- **Large inventories are expensive.** The Test Inventory agent reads every test and the code it calls.
  On a real suite of 89 tests this took about 17 million processed input tokens in the pilot.
- **Project data must stay private.** Inventories, prompts, answers, reports and run folders contain
  your requirements and test code. Keep them in a private workspace outside this checkout. Never publish
  or commit them.
- **The read scope is not a sandbox.** The agents are instructed which files they may read, and
  `check-test-batch` rejects out-of-scope references afterwards. What an agent can actually open is
  decided by the host environment's permissions.
  ReadScope checks the supplied path, intermediate symlink paths and the resolved target before
  reading or hashing. Sensitive patterns use case-insensitive matching. Concurrent replacement of
  a file or parent directory can race the check and open. Use host filesystem permissions to enforce
  access where paths can be changed by an untrusted process.

## How it works

```
Jira (read-only MCP) ──► Requirements Inventory agent ──► requirements-inventory.json
Playwright project ────► Test Inventory agent ─────────► test-inventory.json
                                                              │
        Matcher engine (Python, standard library only) ◄──────┘
        BM25 top-K candidates ──► one adjudication prompt per requirement
        ──► answer validation ──► verdict by deterministic rules ──► Coverage Report
```

Code does all deterministic work: discovery, validation, retrieval, aggregation and persistence. Models
provide semantic fields and candidate classifications only. **Code alone decides every verdict.**

### The three agents

| Agent | Instructions | Claude Code agent type | Reads | Writes |
|---|---|---|---|---|
| Requirements Inventory | [`agents/requirements-inventory.agent.md`](agents/requirements-inventory.agent.md) | `requirements-inventory` | Jira, through a read-only MCP server | `requirements-inventory.json` and `.md` |
| Test Inventory | [`agents/test-inventory.agent.md`](agents/test-inventory.agent.md) | `test-inventory` | Playwright test sources within the read scope | `test-inventory.json` and `.md` |
| Matcher adjudicator | The prompt file written by the engine | `matcher-adjudicator` (Read and Write tools only) | One prompt file | One JSON answer |

The instruction files are runtime-neutral. The Claude Code agent types in [`.claude/agents/`](.claude/agents/)
are thin wrappers that point to them and restrict their tools.

### Requirements Inventory

The agent reads the configured Jira features and their child issues. It extracts independently testable
product-behavior requirements. For each requirement it records:
- its **expected outcomes**: verbatim results with IDs `out-1`, `out-2`, …, each traced to a source quote;
- an outcome status: `complete`, `incomplete`, `ambiguous` or `missing`;
- manual-review flags.

A person reviews `requirements-inventory.md` before matching. The expected outcomes define what
`covered` will mean.

### Test Inventory

1. `discover-tests` turns `npx playwright test --list --reporter=json` into a discovery manifest. Each
   test gets a stable ID: `<file>::<suite path>::<title>::<project>`.
2. The agent records for every test:
   - a summary, steps, the **verbatim assertions** (including those inside the Page Object methods it
     calls) and preconditions;
   - its execution state (`enabled`, `conditional`, `skip`, `fixme`, `blocked`, `externallySkipped`)
     with the runtime conditions behind it;
   - unresolved dependencies.
3. A FULL run is planned in batches of whole spec files (`plan-test-batches`). Each batch file is checked
   (`check-test-batch`), and the checked batches are assembled in discovery order (`assemble-tests`).

### BM25 candidate retrieval

For each requirement, the engine ranks all matcher-eligible tests with Okapi BM25:
- k1 = 1.5, b = 0.75, case-folded word tokens;
- no stemming and no camelCase splitting.

The top-K tests (default 20) become candidates. Ties are broken by stable ID. Cut-off diagnostics
(`nearCutoff`) flag requirements whose rank-K score is close to the next test's. These diagnostics are
informational only: they never change a verdict.

### Semantic adjudication

The engine writes **one prompt per requirement**. It contains fixed instructions
(`adjudication-prompt/6`), a strict output schema, the requirement with its expected outcomes, and the
candidates labelled `C01…`. The adjudicator classifies each candidate:

| Classification | Meaning |
|---|---|
| `full` | Asserts every expected outcome in its complete meaning |
| `partial` | Asserts at least one outcome; gaps listed |
| `supporting` | Relevant actions or prerequisites, no asserted outcome; never coverage |
| `rejected` | Unrelated, a different scenario, or only shared components or wording |
| `uncertain` | Unresolved code evidently performs this requirement's behavior |

### Evidence validation

Every answer is validated before it counts:
- each candidate is classified exactly once;
- every `full` or `partial` claim quotes, verbatim, an assertion of that candidate for each outcome ID it
  claims;
- `full` has evidence for **every** outcome and no gaps;
- only enabled or conditional, resolved, executable tests can be positive.

An answer that breaks a rule makes the requirement `indeterminate`.

Validation proves that the evidence exists, not that the judgment is right.

### Coverage classifications (verdicts)

The first matching rule wins:

| Verdict | When |
|---|---|
| `indeterminate` | The expected outcomes are not confirmed (the adjudicator is not called), there are no candidates, the answer is invalid or incomplete, an executable candidate is `uncertain`, or the adjudicator reports coverage uncertainty |
| `covered` | At least one validated `full` candidate |
| `partial` | At least one validated `partial` candidate (the gaps are listed) |
| `uncovered` | No asserting candidate among the top-K |

Partial results from different tests are never combined into `covered`. Full rules:
[`docs/architecture.md`](docs/architecture.md).

### Checkpointing and resume

Each run is a folder with a content-addressed identity. The identity covers:
- the inventories;
- the engine sources, prompt and schema;
- the retrieval settings;
- the selection of requirements;
- the adapter.

Inside the folder:
- A checkpoint records each requirement's state.
- Every answer is stored as a receipt before it is validated.
- Writes are atomic, and an OS lock prevents concurrent writers.

`run --resume` continues an interrupted run only if its identity is unchanged. Rules:
- Stored answers are never requested again.
- A request whose outcome is unknown is resent only with `--retry-interrupted`.
- FULL Test Inventory runs resume per batch: only missing or invalid batches are redone.

## Execution environments

### Primary: your AI coding subscription (no API key)

With `adapter = "agent"` (the default in [`profiles/example.toml`](profiles/example.toml)), the
engine writes the prompts to files. **The AI coding agent you already use answers them.** You don't need
a separate LLM API key or API subscription. The host agent:
1. runs `run`;
2. lists the prompts with `pending`;
3. answers each prompt in an isolated context;
4. stores each answer with `submit`;
5. continues with `run --resume`.

The procedure is in [`docs/agent-instructions.md`](docs/agent-instructions.md).

- **Claude Code (optimized).** Start Claude Code in the root of this checkout. The project-local agent
  types `requirements-inventory`, `test-inventory` and `matcher-adjudicator` are then available. Each
  answer comes from its own `matcher-adjudicator` sub-agent, which has only Read and Write and starts with
  a small context.
- **Codex or another agent environment (generic).** Follow the same instruction files and
  `docs/agent-instructions.md`. Use the environment's own isolated contexts (sub-agents or new sessions)
  for adjudication. If it cannot isolate contexts, the agent answers itself and must tell the user that
  the answers were not isolated. Nothing in the workflow requires Claude Code features.
- **Model and effort.** The project-local agents use `model: inherit`, and their effort is inherited
  too. They run with the model and effort of the session that starts them, so choose those for the
  session. The validation baseline used `claude-opus-5-5` at effort `high`. That is the development and
  validation configuration, **not a product requirement**. Other models and efforts have not been
  evaluated.

### Optional: Anthropic API adapter

`adapter = "anthropic"` sends each prompt directly to the Anthropic Messages API, for unattended
automation. It needs an API key in an environment variable and the `--live` flag on every `run`. It is
billed per request. It was built from the documented API contract and tested only against recorded
responses: **no live request has been made.** See [`docs/live-adjudication.md`](docs/live-adjudication.md).

### Golden replay

`adapter = "golden"` replays human-approved labels instead of asking a model. It is offline, free and
deterministic. It is used by the regression tests and the synthetic demo. It does not adjudicate
anything new, so it cannot analyze a real project.

### Supported versus practically validated

| Environment | Status |
|---|---|
| Python 3.12 (3.12.10), standard library only, on Windows 11 | **Validated:** full offline suite, CLI, clean-copy runs |
| Python 3.11, 3.13+; Linux; macOS | Not validated. The code uses the standard library only, but nothing was run there |
| Claude Code desktop app and CLI on Windows, interactive and headless (`claude -p`), with the project-local agents, `claude-opus-5-5` at effort `high` | **Validated:** synthetic evaluations; one real-project pilot |
| Atlassian (Jira) MCP server, read-only, through the user's existing connection | **Validated once** (real-project pilot) |
| `npx playwright test --list` on a real project | **Validated once** (real-project pilot) |
| Codex and other agent environments | Supported by design (same instructions and files); **not validated** |
| Other models or effort levels | Not evaluated |
| Anthropic API adapter (`--live`) | Tested offline only; never called |
| Installing the package with `pip` | Not supported in 0.1.0 (see Installation) |

## Installation and prerequisites

**Obtain the project:** clone or extract it into a folder of your choice. Run everything from the root of
that checkout, the folder that contains `test_intelligence_matcher/`. There is no installation step.

| Needed for | Prerequisite |
|---|---|
| Engine, synthetic demo, tests | Python 3.12 or later. No third-party packages |
| Requirements Inventory | An agent environment with a read-only Jira MCP server (for example the Atlassian MCP server) connected to your Jira site |
| Test Inventory | Node.js and the target project's installed Playwright dependencies (`npx playwright test --list` must work in it) |
| Adjudication | An AI coding agent environment (primary), or an Anthropic API key (optional) |

Check the setup:

```
python --version
python -m test_intelligence_matcher --version
python -m unittest discover -s tests -t .
```

The offline suite runs in under a minute and makes no network calls.

> **Package installation is not supported in this release.** `pyproject.toml` declares the
> `test-intelligence-matcher` command, but a non-editable `pip install .` has not been validated. It also
> needs `setuptools` from a package index. In an installed package, the agent instructions (`agents/`)
> and schemas (`schemas/`) are not included. Without a checkout, `plan-test-batches` stops with
> "instruction file not found" unless you pass `--instructions`. Use a source checkout.

## Quick start with synthetic data

These commands use the fictional library-lending fixture and its approved golden labels. They need no
agent, no Jira and no Playwright. Output goes to `runs/` in the checkout, which is ignored by version
control.

```
python -m test_intelligence_matcher validate-requirements fixtures/synthetic/library/requirements-inventory.json
python -m test_intelligence_matcher validate-tests fixtures/synthetic/library/test-inventory.json
python -m test_intelligence_matcher retrieve --profile fixtures/synthetic/library/profile.toml --out runs/library-rankings.json
python -m test_intelligence_matcher run --profile fixtures/synthetic/library/profile.toml --run-name demo
python -m test_intelligence_matcher status --profile fixtures/synthetic/library/profile.toml --run-name demo
python -m test_intelligence_matcher evaluate --profile fixtures/synthetic/library/profile.toml --run-name demo --expected fixtures/synthetic/library/expected-verdicts.json
```

Expected results:
- `run` ends with `complete with indeterminate verdicts [requirements 11, covered 4, partial 1, uncovered 4, indeterminate 2, …]`
  and **exit code 2**. Two requirements are indeterminate on purpose (`uncertain-candidate`): their
  candidate test delegates its checks to a helper whose code cannot be inspected.
- `evaluate` reports accuracy 100.00% against the approved verdicts.
- Open `runs/demo/report.md`.

`retrieve` and `run` refuse to overwrite: use a new `--out` file or `--run-name` to repeat them. The
second synthetic dataset works the same way with `fixtures/synthetic/taskboard/profile.toml` (7
requirements).

**Agent-based demo.** To try the agent workflow on the same data with your agent, ask it:

> Follow `docs/agent-instructions.md` with profile `profiles/synthetic-library-agent.toml` and run name `agent-demo`.

The first `run` writes 11 prompts and exits with code 2 ("awaiting agent responses"). The agent answers
them, submits each answer and resumes until the run is complete. This consumes your agent subscription's
usage. Compare the result with
`evaluate --profile profiles/synthetic-library-agent.toml --run-name agent-demo --expected fixtures/synthetic/library/expected-verdicts.json`.

## Real-project execution

### 1. Prepare a private workspace

Create a folder **outside this checkout**, for example next to it. It will hold the project-specific
profile, inventories and runs. Copy [`profiles/example.toml`](profiles/example.toml) into it as
`profile.toml`. Paths in a profile are relative to the profile file.

```
<workspace>/
  profile.toml
  requirements-inventory.json / .md   (written by the Requirements Inventory agent)
  test-inventory.json / .md           (written by the Test Inventory agent)
  runtime/                            (inventory working folders: SAMPLE, FULL batches)
  runs/                               (Matcher runs: prompts, answers, reports)
```

### 2. Configure the profile

| Section | Read by | Key settings |
|---|---|---|
| `[tracker]` | Requirements Inventory agent | `site`, `cloud_id`, `project_key`, optional team filter, issue hierarchy, done statuses, `sample_roots`, `evidence_fields` (summary, description, acceptance criteria field) |
| `[tests]` | Test Inventory agent, `discover-tests` | `corpus_root` (folder with `playwright.config.ts`), `non_product_projects`, `included_paths`, `excluded_paths`, `sensitive_paths`, `external_skip_list`, `[tests.dependency_roots]` |
| `[matcher]` | Engine | Inventory paths, `output_dir`, `top_k` (20), `k1` (1.5), `b` (0.75), `adapter` (`agent`, `golden` or `anthropic`) |
| `[anthropic]` | Live adapter only | `model`, `api_key_env` (the key itself is never in the profile) |

Only Jira is supported as the tracker. Credentials, `.env` files, keys and authentication state are
never read: built-in sensitive patterns deny them in addition to `sensitive_paths`. Run
`python -m test_intelligence_matcher read-scope --profile <workspace>/profile.toml` to see the corpus,
the dependency roots and the denied patterns.

### 3. Give the agent access

Start Claude Code in the root of this checkout. Make sure it can read and write the workspace and read
the test project:
- in the CLI, start it with `--add-dir <workspace> --add-dir <test project>`;
- in the desktop app, add both folders to the session.

The Requirements Inventory additionally needs the Jira MCP server connected in that session. Other agent
environments need the equivalent access.

### 4. Generate the Requirements Inventory

Ask the agent, for example:

> Use the `requirements-inventory` agent to build the requirements inventory in SAMPLE mode.
> Workspace: `<workspace>`, profile: `<workspace>/profile.toml`.

Review the SAMPLE output in `runtime/requirements-inventory/sample/`, then run FULL mode the same way.
Then:
1. Have a person review `requirements-inventory.md`: eligibility, expected outcomes and manual-review
   flags.
2. Check the file:

   ```
   python -m test_intelligence_matcher validate-requirements <workspace>/requirements-inventory.json
   ```

### 5. Generate the Test Inventory

Ask the agent:

> Use the `test-inventory` agent to build the test inventory in FULL mode.
> Workspace: `<workspace>`, profile: `<workspace>/profile.toml`.

The agent runs `npx playwright test --list --reporter=json` (which lists tests without running them),
then `discover-tests`, then `plan-test-batches`. It analyzes the batches one after another and assembles
the result. Afterwards:

```
python -m test_intelligence_matcher validate-tests <workspace>/test-inventory.json
```

Notes:
- Start with SAMPLE mode, or narrow the scope with `included_paths`, to estimate the cost first.
- On very large suites, the instructions allow one fresh context per batch (opt-in). Fresh contexts
  bound the peak context size but process more input in total.

### 6. Run semantic matching

1. Set `adapter = "agent"` in the profile.
2. Optionally, inspect retrieval first; this sends nothing:

   ```
   python -m test_intelligence_matcher retrieve --profile <workspace>/profile.toml --out <workspace>/rankings.json
   ```

3. Ask the agent:

   > Follow `docs/agent-instructions.md` with profile `<workspace>/profile.toml` and run name `<run>`.

In Claude Code, each prompt is answered by a `matcher-adjudicator` sub-agent. Real-project prompts are
large, 65 to 85 kB each in the pilot.

### 7. Resume an interrupted run

| What was interrupted | How to continue |
|---|---|
| Matching | `python -m test_intelligence_matcher run --profile <workspace>/profile.toml --run-name <run> --resume`, then continue with `pending` / `submit` (or ask the agent to continue following `docs/agent-instructions.md`) |
| FULL Test Inventory | Ask the agent to continue the FULL run. `plan-test-batches` resumes the manifest; `test-batches` shows which batches are `complete`, `pending` or `invalid`; only those not complete are redone |
| FULL Requirements Inventory | Ask the agent to continue; it resumes from its batch files in `runtime/requirements-inventory/full-run/` |

Use `status --profile <workspace>/profile.toml --run-name <run>` to see a run's state.

Changing an inventory, the profile's matcher settings or the engine creates a new identity. Such a run
cannot be resumed: start a new run name.

### 8. Read the Coverage Report

`<workspace>/runs/<run>/report.md` (and `report.json`) contains:
- the scope statement and the inventory modes;
- the discovery scope;
- the verdict counts;
- one section per requirement, with:
  - the verdict and its reasons;
  - the expected outcomes;
  - the evidence test for each outcome, with the quoted assertion;
  - the gaps;
  - the `supporting` tests ("related, not coverage");
  - retrieval cut-off risks;
  - the rank and score of every candidate.

How to read it:

- **`covered` / `partial`:** check that the quoted assertions really verify each outcome in its full
  meaning (all items, exact values, limits). Verbatim quotes prove the evidence exists, not that it is
  sufficient.
- **`uncovered`:** nothing among the top-K asserted the outcome. If the report shows a cut-off risk, look
  at the tests just below the cut-off before concluding there is a gap.
- **`indeterminate`:** read the reason. Unconfirmed expected outcomes, an `uncertain` candidate or an
  invalid answer need a person's decision.

If you have human-approved expected verdicts, `evaluate` compares a run with them and writes
`evaluation.md`.

## Output artifacts

| Artifact | Where | Content |
|---|---|---|
| `requirements-inventory.json` / `.md` | workspace | Requirements, expected outcomes, review flags (`requirements-inventory/2`) |
| `test-inventory.json` / `.md` | workspace | Per-test summary, assertions, preconditions, execution state (`test-inventory/1`) |
| `runtime/test-inventory/` | workspace | `list.json`, `discovery.json`, `full-run/manifest.json`, batch files |
| `rankings.json` | where `--out` points | `retrieve` output: rankings, request digests, cut-off diagnostics (`retrieval/2`) |
| `runs/<run>/identity.json`, `checkpoint.json` | workspace | Run identity and per-requirement state |
| `runs/<run>/agent/requests/`, `answers/`, `responses/` | workspace | Agent adapter: prompts, answers written by the agent, stored answers |
| `runs/<run>/receipts/`, `results/` | workspace | Each received answer and its validated result |
| `runs/<run>/report.md`, `report.json` | workspace | Coverage Report (`coverage-report/5`) |
| `runs/<run>/evaluation.md`, `evaluation.json` | workspace | Only after `evaluate` |
| `runs/<run>/run.log` | workspace | Event log of the run |

All of these are project-specific and must stay private.

## Commands

All commands start with `python -m test_intelligence_matcher`.

| Command | Purpose |
|---|---|
| `validate-requirements <file>` | Check a requirements inventory |
| `validate-tests <file>` | Check a test inventory |
| `discover-tests --profile P --list-json L --out O` | Playwright list JSON to a discovery manifest, with the included and excluded scope |
| `read-scope --profile P [PATH...]` | Show the Test Inventory read scope, or classify paths: `corpus`, `dependency`, `denied` or `outside` |
| `plan-test-batches --profile P --discovery D --list-json L --run-dir R [--batch-size 15] [--instructions F]` | Create or resume a FULL test inventory run |
| `test-batches --profile P --manifest M` | Status of each batch (`complete`, `pending`, `invalid`) |
| `test-batch [--profile P] --manifest M --batch B` | The spec files and stable IDs of one batch |
| `check-test-batch --profile P --manifest M --batch B` | Check one batch file and its dependency notes |
| `check-dependency-notes --profile P NOTES...` | Check dependency notes against the current source |
| `assemble-tests --profile P --manifest M --out O` | Assemble the checked batches into one validated test inventory |
| `retrieve --profile P --out O [--requirements IDS]` | BM25 rankings and cut-off diagnostics; sends nothing; never overwrites |
| `run --profile P --run-name N [--resume] [--retry-interrupted] [--max-new K] [--requirements IDS] [--live]` | Durable, resumable matching run. `--live` is required for, and only accepted with, a live adapter |
| `pending --profile P --run-name N [--json]` | Agent adapter: prompts awaiting an answer |
| `submit --profile P --run-name N --requirement ID --response FILE [--agent LABEL]` | Agent adapter: store one JSON answer; final once stored |
| `status --profile P --run-name N` | Run state |
| `report --profile P --run-name N` | Re-render the reports |
| `evaluate --profile P --run-name N --expected E [--golden-labels G] [price options]` | Compare a run with approved expected verdicts; sends nothing |

Exit codes:

| Code | Meaning |
|---|---|
| `0` | Complete, and all verdicts determinate |
| `1` | Failure (input, profile, lock, checkpoint or adjudicator) |
| `2` | Complete with indeterminate verdicts, paused with pending work, or awaiting agent answers |

## Troubleshooting

| Symptom | Cause and action |
|---|---|
| `run` exits with 2 and "awaiting agent responses" | Expected with the agent adapter: answer the prompts listed by `pending`, `submit` them, then `run --resume` |
| `run` exits with 2 and "complete with indeterminate verdicts" | The run is complete; read each `indeterminate` reason in `report.md` |
| "run directory already exists" | Add `--resume` to continue that run, or choose a new run name |
| "cannot resume: run identity changed (…)" | An inventory, the profile's matcher settings, the selection or the engine changed since the run started; start a new run name |
| `submit` says "not stored" | The answer file is not a single JSON object; remove code fences or surrounding text without changing the content |
| A requirement is `indeterminate` with `invalid-response` | The answer broke a validation rule (for example, a quote that is not verbatim). Stored answers are final; review the reason in `results/` |
| `plan-test-batches`: "instruction file not found" | You are not running from a source checkout. Run from the checkout root, or pass `--instructions agents/test-inventory.agent.md` |
| `plan-test-batches`: "cannot resume: … changed" | The instructions, test list, profile or discovery changed since the FULL run started; start a new run folder |
| `discover-tests` reports issues | Duplicate stable IDs, reporter errors or non-portable paths in the Playwright list; fix them before planning batches |
| Many tests are `conditional` | A skip condition depends on a file outside `corpus_root`; add it under `[tests.dependency_roots]` |
| A headless Claude Code host stops a long inventory run after about 10 minutes | Set `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0` for the host and enforce your own external timeout; then resume |
| "run is locked by another process" | Another command is using the run; wait until it finishes |

## Known limitations

These are the main ones; the full list is in [`docs/limitations.md`](docs/limitations.md).

- Verdicts are static evidence and need human review. Semantic accuracy has been measured only on small
  synthetic datasets, which are not blind and share an author with the prompts.
- `uncovered` is limited to the top-K lexical candidates. Paraphrased or differently named tests can be
  missed.
- Inventory content is a model judgment and varies between runs: for example, outcome status and which
  helper assertions are recorded.
- Requirements with incomplete expected outcomes stay `indeterminate` until a person completes them.
- The adjudication sub-agent's isolation and the Test Inventory read scope rely on the host environment
  and the agent following its instructions.
- Only Jira and Playwright (TypeScript) are supported. The Anthropic API adapter has never been called
  live.

## Privacy and data handling

- Keep every project-specific file in a private workspace outside this checkout: profiles with real
  values, inventories, `runtime/` folders, `runs/` folders, prompts, answers, reports and evaluations.
- The `.gitignore` of this project excludes `runs/` and `runtime/`, but a workspace inside the checkout
  could still be committed by mistake.
- The agents never create, edit or transition Jira issues, and never modify test code.
- No credentials are stored in profiles. The optional live adapter reads its API key from an environment
  variable and redacts it from errors.

## Project documentation

| Document | Content |
|---|---|
| [`docs/architecture.md`](docs/architecture.md) | Components, engine stages, rules, identity and resume |
| [`docs/agent-instructions.md`](docs/agent-instructions.md) | Procedure for the host AI agent |
| [`docs/live-adjudication.md`](docs/live-adjudication.md) | Optional Anthropic API adapter |
| [`docs/design-decisions.md`](docs/design-decisions.md) | Design decisions |
| [`docs/limitations.md`](docs/limitations.md) | Known limitations |
| [`CHANGELOG.md`](CHANGELOG.md) | Release notes |

## License

The MIT License has been selected. The `LICENSE` file will be added when publication is approved.
Until then, this project is not released under any license.
