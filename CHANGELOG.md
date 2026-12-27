# Changelog

All notable changes to this project are recorded here. Versions follow semantic versioning; while the
major version is 0, any release may change contracts.

## [0.1.0] - 2026-12-27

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
  - `golden`: offline replay of approved labels.
- **Requirements Inventory agent instructions:** Jira through a read-only MCP server; expected outcomes
  owned by the inventory (`requirements-inventory/2`).
- **Test Inventory agent instructions** (`test-inventory/1`) with deterministic helpers:
  - `discover-tests` and `read-scope`, including dependency roots and sensitive patterns;
  - resumable FULL batches (`plan-test-batches`, `test-batches`, `test-batch`, `check-test-batch`,
    `check-dependency-notes`, `assemble-tests`);
  - per-test execution conditions.
- **Optional [Claude Code wrappers](integrations/claude-code/README.md) for local activation:** `requirements-inventory`, `test-inventory` and the
  restricted `matcher-adjudicator` (Read and Write only). Model and effort are inherited from the
  session.
- **`evaluate`:** compares a run with human-approved expected verdicts after the fact.
- **Synthetic examples:**
  - fictional library and taskboard datasets with owner-approved golden labels and expected verdicts;
  - the greenhouse hardening fixture.
- **Tests:** Offline regression suite for the engine and supported workflows.
- **Documentation:** README, user guide, example Coverage Report, provider-independent agent instructions, architecture, design decisions, limitations and agent procedure.

### Validation

- The earlier release candidate passed the offline suite on Windows 11 with Python 3.12.10.
  Historical Claude Code validation covered synthetic runs and one real-project integration pilot.
- [Hosted CI at 92cdce2](https://github.com/fightstar/test-intelligence-matcher/actions/runs/52097255221)
  passed all six configurations across Ubuntu, macOS and Windows with Python 3.12 and 3.15.
  The offline suite contained 305 discovered tests.
- Offline Golden Replay matched all approved verdicts (Library 11/11, Taskboard 7/7).
  The example report reproduced byte for byte and all seven pinned fixture hashes matched.
- Agent Exchange initialized 11 pending prompts without provider credentials.
- Codex completed file-based adjudication using existing synthetic Taskboard inventories. Agreement
  was 7/7 requirement verdicts and 84/84 candidate classifications, with zero contract violations.
- See the [development history](docs/development-history.md#confirmed-validation-results).

### Known limitations

- Coverage verdicts describe static evidence and need human review.
- `uncovered` is bounded by the configured scope and the BM25 top-K.
- Run from a source checkout. Package builds and live discovery and delegation of relocated wrappers remain unverified.
- See the [known limitations](docs/limitations.md).
