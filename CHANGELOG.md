# Changelog

All notable changes to this project are recorded here. Versions follow semantic versioning; while the
major version is 0, any release may change contracts.

## [0.1.0] - unreleased (draft)

First experimental release, for read-only static coverage analysis whose results a person reviews.
Real-project semantic accuracy has not been independently measured.

### Added

- **Matcher engine** (`python -m test_intelligence_matcher`, Python 3.12+, standard library only):
  - inventory contract gates;
  - Okapi BM25 candidate retrieval (top-K, default 20) with read-only cut-off diagnostics;
  - one adjudication prompt per requirement (`adjudication-prompt/6`) with a strict output schema;
  - deterministic validation of verbatim evidence per expected outcome;
  - deterministic verdicts (`covered`, `partial`, `uncovered`, `indeterminate`);
  - Coverage Reports in Markdown and JSON (`coverage-report/5`).
- **Durable runs:**
  - content-addressed run identity;
  - checkpoint, receipts and results written atomically;
  - OS run lock;
  - `--resume` with no automatic resend of requests whose outcome is unknown.
- **Adjudication adapters:**
  - `agent` (primary): the user's AI coding agent answers prompts through files (`pending`, `submit`),
    with no API key;
  - `golden`: offline replay of approved labels;
  - `anthropic` (optional): the Anthropic Messages API behind `run --live`. It is tested offline only.
- **Requirements Inventory agent instructions:** Jira through a read-only MCP server; expected outcomes
  owned by the inventory (`requirements-inventory/2`).
- **Test Inventory agent instructions** (`test-inventory/1`) with deterministic helpers:
  - `discover-tests` and `read-scope`, including dependency roots and sensitive patterns;
  - resumable FULL batches (`plan-test-batches`, `test-batches`, `test-batch`, `check-test-batch`,
    `check-dependency-notes`, `assemble-tests`);
  - per-test execution conditions.
- **Claude Code project-local agent types:** `requirements-inventory`, `test-inventory` and the
  restricted `matcher-adjudicator` (Read and Write only). Model and effort are inherited from the
  session.
- **`evaluate`:** compares a run with human-approved expected verdicts after the fact.
- **Synthetic examples:**
  - fictional library and taskboard datasets with owner-approved golden labels and expected verdicts;
  - the greenhouse hardening fixture.
- **Tests:** 329 offline regression tests.
- **Documentation:** README, architecture, design decisions, limitations, agent procedure and live
  adapter guide.

### Known limitations

- Static evidence only: no test is executed. Every verdict needs human review.
- `uncovered` is bounded by the configured scope and the BM25 top-K.
- Validated only with Python 3.12 on Windows, and with Claude Code and `claude-opus-5-5` at effort
  `high`.
- Codex and other agent environments are supported by design but not validated.
- Installing with `pip` is not supported: run from a source checkout.
- See `docs/limitations.md`.
