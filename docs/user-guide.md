# User guide

Replace angle-bracket placeholders before running commands. Quote paths containing spaces.

## Installation and prerequisites

**Obtain the project:** clone or extract it into a folder of your choice. Run everything from the root of
that checkout, the folder that contains `test_intelligence_matcher/`. There is no installation step.

| Needed for | Prerequisite |
|---|---|
| Engine, synthetic demo, tests | Python 3.12 or later. No third-party packages |
| Requirements Inventory | An agent environment with a read-only Jira MCP server (for example the Atlassian MCP server) connected to your Jira site |
| Test Inventory | Node.js and the target project's installed Playwright dependencies (`npx playwright test --list` must work in it) |
| Adjudication | An AI agent environment for file-based adjudication |

Check the setup:

```
python --version
python -m test_intelligence_matcher --version
python -m test_intelligence_matcher --help
```

For offline regression checks use `python -m unittest discover -s tests -t .`. Duration depends on the host.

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

## Execution environments

### Primary: your AI coding subscription (no API key)

With `adapter = "agent"` (the explicit selection in [`profiles/example.toml`](../profiles/example.toml)), the
engine writes the prompts to files. **The AI coding agent you already use answers them.** You don't need
a separate LLM API key or API subscription. The host agent:
1. runs `run`;
2. lists the prompts with `pending`;
3. answers each prompt in an isolated context;
4. stores each answer with `submit`;
5. continues with `run --resume`.

The procedure is in [`docs/agent-instructions.md`](agent-instructions.md).

Use a fresh sub-agent or session for each prompt where supported. Otherwise answer directly and
disclose the lack of isolation. Choose the model and effort in your host environment.

### Golden replay

`adapter = "golden"` replays human-approved labels instead of asking a model. It is offline, free and
deterministic. It is used by the regression tests and the synthetic demo. It does not adjudicate
anything new, so it cannot analyze a real project.

## Real-project execution

### 1. Prepare a private workspace

Create a folder **outside this checkout**, for example next to it. It will hold the project-specific
profile, inventories and runs. Copy [`profiles/example.toml`](../profiles/example.toml) into it as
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

Follow the [configuration reference](configuration.md). Set the Jira project, Playwright corpus and
inventory locations. Inspect the permitted roots and denied patterns before granting access.

```
python -m test_intelligence_matcher read-scope --profile <workspace>/profile.toml
```

### 3. Give the agent access

Start your agent in the checkout root with read/write access to the workspace and read access
to the test project. Requirements Inventory also needs a connected read-only Jira MCP server.

### 4. Generate the Requirements Inventory

The agent reads the configured Jira features and their child issues. It extracts independently testable
product-behavior requirements. For each requirement it records:
- its **expected outcomes**: verbatim results with IDs `out-1`, `out-2`, …, each traced to a source quote;
- an outcome status: `complete`, `incomplete`, `ambiguous` or `missing`;
- manual-review flags.

A person reviews `requirements-inventory.md` before matching. The expected outcomes define what
`covered` will mean.

Ask the agent, for example:

> Follow `agents/requirements-inventory.agent.md` to build the requirements inventory in SAMPLE mode.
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

1. `discover-tests` turns `npx playwright test --list --reporter=json` into a discovery manifest. Each
   test gets a stable ID: `<file>::<suite path>::<title>::<project>`.
2. The agent records for every test:
   - a summary, steps, the **verbatim assertions** (including those inside the Page Object methods it
     calls) and preconditions;
   - its execution state (`enabled`, `conditional`, `skip`, `fixme`, `blocked`, `externallySkipped`)
     with the runtime conditions behind it;
   - unresolved dependencies.
3. A FULL run is planned in batches of spec files, splitting oversized files (`plan-test-batches`). Each batch file is checked
   (`check-test-batch`), and the checked batches are assembled in discovery order (`assemble-tests`).

Ask the agent:

> Follow `agents/test-inventory.agent.md` to build the test inventory in FULL mode.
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

Read each prompt completely. Real-project prompts are
large, 65 to 85 kB each in the historical pilot. See [performance](performance.md).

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

## Privacy and data handling

- Keep every project-specific file in a private workspace outside this checkout: profiles with real
  values, inventories, `runtime/` folders, `runs/` folders, prompts, answers, reports and evaluations.
- The `.gitignore` of this project excludes `runs/` and `runtime/`, but a workspace inside the checkout
  could still be committed by mistake.
- Enforce read-only Jira and source access through host permissions. Keep credentials outside profiles.
- Matcher adjudication uses local files. The host agent manages its own model access and credentials.

See the [CLI reference](cli-reference.md) for troubleshooting and the [optional Claude Code guide](../integrations/claude-code/README.md)
for host-specific setup. Review [performance](performance.md) before FULL generation.
