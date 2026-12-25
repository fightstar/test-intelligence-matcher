# Development history and validation

Test Intelligence Matcher began with a QA question: which product requirements have automated tests that
actually assert the expected behavior? Reading Jira issues and Playwright code side by side is slow,
especially when assertions live in shared helpers or Page Objects. The project set out to produce a
read-only, reviewable coverage report that links each positive verdict to specific assertions and makes
missing evidence and uncertainty visible.

## Architectural evolution

The 0.1.0 release candidate brought together two inventories, lexical candidate retrieval and
evidence-backed adjudication. The Requirements Inventory extracts expected outcomes from Jira. The Test
Inventory follows Playwright test code and its dependencies to record verbatim assertions, execution
conditions and unresolved code. Each inventory has a versioned contract and can be reviewed before matching.

The Python standard-library engine handles discovery from Playwright's listing, inventory validation,
BM25 ranking, response validation, verdicts and reporting. The agents interpret requirement meaning, test
behavior and the relevance of each candidate. The engine retrieves a bounded list of candidates per
requirement, with a default of 20, and prepares one adjudication prompt for each requirement with
confirmed outcomes. Run identities, checkpoints, receipts, atomic writes and a run lock support
reproducible inputs and safe resume. See the [architecture](architecture.md).

### Evidence and verdicts

An earlier review found that one assertion supported only part of a multi-outcome requirement while the
rest of the full-coverage claim depended on rationale. Expected outcomes moved into the reviewable
Requirements Inventory. Each outcome now has a stable ID and a source quote. The adjudicator cites those
IDs and supplies verbatim assertions for its claims. The engine checks that each candidate is classified
once, quoted assertions belong to the candidate, and each claimed outcome has evidence. A positive
classification requires an eligible, resolved and executable test. A full classification requires
evidence for every outcome in a single test.

- **Indeterminate** takes precedence when outcomes are unconfirmed, candidates are absent, the response
  is invalid or incomplete, or relevant coverage remains uncertain.
- **Covered** requires a validated full candidate.
- **Partial** requires a validated partial candidate and reports the gaps. Partial evidence from
  different tests stays partial.
- **Uncovered** records that the retrieved candidates provided no sufficient assertion evidence.

The contract establishes that the cited evidence exists and satisfies the structural rules. Its
meaning and sufficiency still depend on semantic judgment and human review.

## Synthetic datasets and confirmed corrections

| Dataset | Purpose |
| --- | --- |
| [Library lending](../fixtures/synthetic/library/profile.toml) | Exercises sign-in, search, loans, reminders and opaque helpers. The current fixture has 11 expected verdicts and 10 tests. The earlier 10-verdict baseline is preserved in the fixture history. |
| [Taskboard](../fixtures/synthetic/taskboard/profile.toml) | Covers universal, exclusive, bounded and exact-count outcomes, absence checks and relevant unresolved code. Seven requirements and 12 tests yield 84 candidate classifications. |
| [Greenhouse planner](../fixtures/synthetic/greenhouse/README.md) | Exercises discovery scope, test batching, shared and large Page Objects, sensitive paths, and execution conditions resolved from files or left unresolved when environment-dependent. Its oracle describes execution states and conditions. |

An earlier full Library pipeline run agreed with 8 of 10 expected verdicts. It produced one false
`covered` and one false `uncovered`, even though all submitted answers passed evidence validation.
Follow-up evaluations isolated defects in the instructions and checked the corrections.

| Observed issue | Correction and follow-up |
| --- | --- |
| One matching title was treated as proof that search listed all matching titles. | Adjudication now checks the full meaning of quantifiers, exact values, bounds, exclusions and absence. The search case returned `partial` in all three follow-up runs. |
| A test delegated the relevant renewal behavior to an unavailable helper, but the adjudicator treated the requirement as a confirmed gap. | The prompt requires visible evidence that unresolved code is relevant before classifying it as uncertain. The case returned `indeterminate` via an uncertain candidate in both targeted follow-ups. A later full-pipeline run reached the same verdict through an unconfirmed outcome. |
| The Test Inventory omitted a registered-member precondition. | The instructions now derive preconditions per test. The next evaluated inventory recorded the missing precondition. |
| The Library reference excluded an in-scope branding requirement based on the type of check it would need. | Eligibility now follows the configured analysis scope. After review, the revised Library baseline included the requirement with an expected `uncovered` verdict. |

## Agent Exchange and efficiency

The initial release candidate included a direct Anthropic API adapter alongside file-based Agent
Exchange and Golden Replay. The provider-specific adapter was removed in `307cd6c`. The current engine
supports `agent` and `golden`. With Agent Exchange, the host handles model access and writes an answer to
each prompt. The CLI exposes pending requests, stores each submission once and resumes the run through
the shared validation and reporting path. Claude Code can use [optional wrappers](../integrations/claude-code/README.md) around generic instructions. Codex uses the same file contract. See the [agent workflow](agent-instructions.md).

See [performance](performance.md) for measurement boundaries. Development reduced overhead by giving each adjudicator one prompt and restricting the Claude Code
adjudicator to Read and Write. Inventory instructions reuse source analysis, write records once, and use
deterministic assembly and copying. In one historical synthetic inventory comparison, processed input
fell from 2.11 million to 0.92 million tokens across the two inventory agents. Host configuration and
instructions changed together, so the comparison measures their combined effect for that workload.
For larger inventories, whole-spec batches support resume, and optional dependency notes let batches
reuse source evidence bound to a file hash.

## Portability and CI

The initial release candidate was imported in `c4cf81e`. A macOS run exposed inconsistent handling of
temporary-directory path aliases when comparing a candidate with its configured root. The fix in
`9b33f19` applies consistent path resolution and checks the supplied path, intermediate links and the
resolved target. It also checks sensitive aliases, overlapping roots and file-only dependency
boundaries before reads and hashes. ReadScope is an application-level check. Effective access depends on
host filesystem permissions, and a concurrent change between the check and open remains possible.

The [GitHub Actions workflow](../.github/workflows/ci.yml) added in `a59697e` configures the offline suite
on Windows, macOS and Ubuntu with Python 3.12 and 3.15. It runs on pushes to `main`, pull requests
targeting `main`, and manual dispatch. All six jobs passed on [main at 51f3b33](https://github.com/fightstar/test-intelligence-matcher/actions/runs/51695508376)
with 305 tests discovered per job and one expected case-sensitive alias skip in each Ubuntu job.

## Confirmed validation results

The current baseline is the experimental 0.1.0 source checkout at `51f3b33`. Historical release-candidate
and Claude Code results describe earlier configurations.

| Check | Scope and result |
| --- | --- |
| Historical offline regression | The clean 0.1.0 release candidate passed 329 tests on Windows 11 with Python 3.12.10, before the provider-specific integration was removed. |
| Earlier local offline regression | The earlier checkout passed 303 tests on macOS with Python 3.12.16 and 303 with Python 3.15.2. These checks cover engine behavior, contracts, durability, fixture integrity and offline workflows. |
| Earlier Golden Replay | The engine reproduced all approved verdicts for Library (11/11) and Taskboard (7/7) by replaying the supplied labels. Replay exercises the deterministic pipeline. |
| Historical Claude Code integration | Claude Code exercised the file exchange with synthetic fixtures and ran a real-project pilot covering read-only Jira access, Playwright discovery, inventory generation and matching. The pilot had no approved labels for measuring semantic agreement. |
| Historical Claude Code semantic evaluation | The restricted Library adjudicator agreed with 11/11 approved verdicts and 105/110 candidate labels. All five candidate differences were `supporting` versus `rejected`, with no verdict changes. |
| Historical Codex integration | Using existing synthetic Taskboard inventories for Agent Exchange only, Codex answered seven prompts in separate contexts. The original answers were submitted, the run resumed, and the engine produced a completed report with zero contract violations. |
| Historical Codex semantic evaluation | Taskboard agreement was 7/7 at the requirement level and 84/84 at the candidate level, with zero false `covered` and false `uncovered` verdicts. Orchestration and submission took 108 seconds in total. The exact model identifier and token consumption were unavailable. |

In the Codex evaluation, each context received one requirement prompt. The approved labels were held
back until the original responses were submitted and the verdicts finalized. This is independent
adjudication for a fixed dataset. The examples and labels were developed during the project, each
configuration had limited repetitions, and 75 of the 84 Taskboard candidate labels were `rejected`.
Agreement is specific to these runs and fixtures. Real-project semantic accuracy remains unmeasured.

## Limits and future work

Coverage verdicts describe static assertion evidence. Whether a test executes successfully requires
running the target suite. BM25 can miss paraphrases or rank relevant tests below the cut-off, so
`uncovered` is bounded by the selected corpus and candidates. Inventory completeness, ambiguous
expected outcomes and opaque helpers also affect the report. Large inventories can still require
substantial context and review. See the [known limitations](limitations.md).

Future evaluation could add independently authored, multiply reviewed datasets and repeat runs across
hosts and configurations. Labelled retrieval evaluations could measure which relevant tests fall below
the cut-off before changing ranking. Further work could measure how batching and shared dependency
analysis affect inventory cost and evidence completeness. Live discovery and delegation of the relocated Claude Code wrappers remain unverified.
