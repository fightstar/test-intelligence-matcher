# Test Intelligence Matcher

**AI-assisted requirements-to-test coverage analysis with deterministic evidence validation.**

Project-agnostic · Model-agnostic · Agent-agnostic

[![CI on main](https://github.com/fightstar/test-intelligence-matcher/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/fightstar/test-intelligence-matcher/actions/workflows/ci.yml?query=branch%3Amain)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB)](#quick-start)
[![MIT License](https://img.shields.io/badge/License-MIT-2E7D32)](LICENSE)
[![Windows / macOS / Linux](https://img.shields.io/badge/OS-Windows%20%2F%20macOS%20%2F%20Linux-555555)](#supported-environments)

---

## Having automated tests does not mean your requirements are covered.

A large automated test suite can still leave critical product requirements unverified. Test names, ticket references and code coverage metrics alone cannot tell you whether a test actually asserts the expected product behavior.

**Test Intelligence Matcher** connects product requirements with automated test evidence to help QA teams identify coverage gaps, partial coverage and missing assertions.

It combines AI-powered semantic analysis with a deterministic Python engine, producing traceable coverage reports that engineers can inspect and review.

## Key features

- **Requirements-to-test traceability** — connect product requirements and expected outcomes with relevant automated tests.
- **Assertion-level evidence** — analyze actual assertions, including those inside Page Objects and shared helpers.
- **Semantic matching** — evaluate behavior and meaning rather than relying solely on test names or keyword similarity.
- **Deterministic evidence validation** — validate model responses, evidence references and coverage classification rules.
- **Coverage gap detection** — distinguish covered, partially covered, uncovered and indeterminate requirements.
- **Agent and model independence** — use a compatible AI coding environment without depending on a specific LLM provider.
- **Resumable workflows** — preserve progress and continue interrupted analysis without repeating completed work.
- **Read-only analysis** — inspect requirements and test sources without modifying them or executing application tests.

## How it works

The workflow consists of two inventories, candidate retrieval, semantic adjudication and deterministic validation.

```mermaid
flowchart TD
    R[Product requirements] --> RI["AI · Requirements Inventory"]
    T[Automated tests] --> TI["AI · Test Inventory"]
    RI --> B["Python · BM25 candidate retrieval"]
    TI --> B
    B -->|Agent Exchange| A["AI · Semantic adjudication"]
    A -->|AI responses| V["Python · Evidence validation and verdict rules"]
    V -->|Validated results| C["Python · Coverage Report"]
```

| Stage | Responsibility |
|---|---|
| Requirements Inventory | Extract independently testable requirements and expected outcomes |
| Test Inventory | Discover tests and analyze assertions, dependencies and execution conditions |
| Candidate Retrieval | Rank relevant test candidates using BM25 |
| Semantic Adjudication | Evaluate candidate tests against expected product behavior |
| Evidence Validation | Validate responses and apply deterministic verdict rules |
| Coverage Report | Present requirement-level verdicts, supporting evidence and gaps |

The separation between AI reasoning and deterministic processing is a core design principle.

AI interprets requirements and test behavior. The Python engine controls retrieval, validates submitted evidence, applies verdict rules and generates the final report.

See the [architecture documentation](docs/architecture.md) for implementation details.

## Coverage reports

Each requirement receives one of four verdicts:

| Verdict | Meaning |
|---|---|
| Covered | At least one eligible test provides validated assertion evidence for every expected outcome |
| Partial | A test provides evidence for some expected outcomes, but gaps remain |
| Uncovered | No sufficient assertion evidence was found among the retrieved candidates |
| Indeterminate | Available information is insufficient to establish a reliable verdict |

Reports include requirement references, candidate tests, verbatim assertion evidence, identified gaps and reasons for each verdict.

### Example: Taskboard

**[View the complete Taskboard Coverage Report](examples/coverage-report.md)**

The included synthetic Taskboard dataset demonstrates all four coverage classifications.

| Covered | Partial | Uncovered | Indeterminate |
|---:|---:|---:|---:|
| 3 | 2 | 1 | 1 |

These are the approved verdicts for seven fictional product requirements, reproducible through the offline Golden Replay workflow.

## Quick start

Requirements: Python 3.12 or later and Git.

If your Python 3.12+ interpreter is named `python3`, use it in place of `python`.

Clone the repository:

```bash
git clone https://github.com/fightstar/test-intelligence-matcher.git
cd test-intelligence-matcher
```

Run the included Library demonstration:

```bash
python -m test_intelligence_matcher run --profile fixtures/synthetic/library/profile.toml --run-name demo
```

Open the generated report:

`runs/demo/report.md`

The demonstration uses synthetic requirements, test inventories and approved labels. It requires no Jira connection, AI agent, API key or third-party Python packages.

An exit code of 2 is expected because the demonstration intentionally includes indeterminate requirements.

See the [complete quick-start guide](docs/user-guide.md#quick-start-with-synthetic-data) for validation, retrieval and evaluation commands.

## Use your own AI agent

Test Intelligence Matcher uses a provider-independent, file-based Agent Exchange workflow.

The engine generates structured adjudication prompts. Your AI agent reads each prompt, produces a structured response and submits it for validation.

There is no direct dependency on an LLM API or a specific model.

To try Agent Exchange with the included synthetic dataset, open the repository in a compatible AI coding environment and provide this instruction:

> Follow `docs/agent-instructions.md` with profile `profiles/synthetic-library-agent.toml` and run name `agent-demo`.

The agent handles prompt processing, response submission and workflow continuation.

See the [agent instructions](docs/agent-instructions.md).

## Supported environments

| Component | Current support |
|---|---|
| Operating systems | Windows, macOS and Linux |
| Python | 3.12+ |
| Requirements inventory | Jira through read-only MCP access |
| Test inventory | Playwright / TypeScript |
| AI environment | Compatible file-based coding agents |
| Optional integration | Claude Code |
| Execution modes | Agent Exchange and offline Golden Replay |

Agent Exchange has been exercised in Claude Code and Codex. The matching engine is independent of either environment.

See the [validation history](docs/development-history.md) for the scope of these evaluations.

## Analyze your own project

1. Prepare a private analysis workspace.
2. Configure a project profile using `profiles/example.toml`.
3. Generate and review the Requirements Inventory.
4. Generate and validate the Test Inventory.
5. Run Agent Exchange.
6. Review the Coverage Report.

Follow the [user guide](docs/user-guide.md) for the complete workflow.

## Project status

Test Intelligence Matcher is an experimental open-source project.

The deterministic engine is covered by an automated regression suite running on Windows, macOS and Linux.

Coverage verdicts represent static assertion evidence, not successful test execution. Semantic judgments require human review, and accuracy on real-world projects has not yet been independently established.

Results are bounded by the configured analysis and retrieval scope. Large inventories can require substantial AI context and processing resources.

Keep project-specific data and generated artifacts in a private workspace.

For further details, see [known limitations](docs/limitations.md) and [performance considerations](docs/performance.md).

## Documentation

| Document | Description |
|---|---|
| [User guide](docs/user-guide.md) | Setup, demonstrations and real-project workflows |
| [Configuration](docs/configuration.md) | Profiles, parameters and analysis scope |
| [CLI reference](docs/cli-reference.md) | Commands and troubleshooting |
| [Architecture](docs/architecture.md) | Engine design and validation rules |
| [Agent instructions](docs/agent-instructions.md) | Universal Agent Exchange workflow |
| [Optional Claude Code integration](integrations/claude-code/README.md) | Host-specific configuration |
| [Performance](docs/performance.md) | Measurements and scalability considerations |
| [Development history](docs/development-history.md) | Engineering decisions and validation results |
| [Design decisions](docs/design-decisions.md) | Architectural rationale |
| [Known limitations](docs/limitations.md) | Analysis boundaries and constraints |
| [Changelog](CHANGELOG.md) | Project changes |

## License

Released under the [MIT License](LICENSE).

Copyright © 2026 Vladyslav Shevchenko.
