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

**Intended use:** open a checkout of this project in an AI coding environment.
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

- **Large inventories are expensive.** Review [historical costs and batching trade-offs](docs/performance.md)
  before choosing the discovery scope.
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

| Agent | Instructions | Reads | Writes |
|---|---|---|---|
| Requirements Inventory | [Requirements instructions](agents/requirements-inventory.agent.md) | Jira through read-only MCP | `requirements-inventory.json` and `.md` |
| Test Inventory | [Test instructions](agents/test-inventory.agent.md) | Playwright sources within the read scope | `test-inventory.json` and `.md` |
| Matcher adjudicator | Engine-generated prompt | One prompt file | One JSON answer |

These instructions work directly in a host agent. The [optional Claude Code integration](integrations/claude-code/README.md)
provides locally installable wrappers with tool restrictions.

For retrieval, evidence checks and verdict rules, see the [architecture](docs/architecture.md).

## Getting started

Run from a source checkout with Python 3.12+. Try the [offline Library demo](docs/user-guide.md#quick-start-with-synthetic-data)
or follow the [private project workflow](docs/user-guide.md#real-project-execution).
Agent Exchange uses files with your coding agent. Golden replay uses approved labels offline.
See [validation history](docs/development-history.md#confirmed-validation-results) for platform and agent results.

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
- Inventory support covers Jira and Playwright (TypeScript).

## Project documentation

| Document | Content |
|---|---|
| [User guide](docs/user-guide.md) | Setup, synthetic demo, private workflow and reports |
| [Configuration](docs/configuration.md) | Profile keys, defaults and scope |
| [CLI reference](docs/cli-reference.md) | Commands, exit codes and troubleshooting |
| [Performance](docs/performance.md) | Historical measurements and scaling limits |
| [`docs/architecture.md`](docs/architecture.md) | Components, engine stages, rules, identity and resume |
| [`docs/agent-instructions.md`](docs/agent-instructions.md) | Procedure for the host AI agent |
| [`docs/design-decisions.md`](docs/design-decisions.md) | Design decisions |
| [`docs/development-history.md`](docs/development-history.md) | Development history and validation results |
| [`docs/limitations.md`](docs/limitations.md) | Known limitations |
| [`CHANGELOG.md`](CHANGELOG.md) | Release notes |

## License

This project is licensed under the [MIT License](LICENSE).
