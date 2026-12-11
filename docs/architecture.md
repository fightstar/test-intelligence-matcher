# Test Intelligence Matcher — Architecture

Test Intelligence Matcher estimates which requirements are verified by automated Playwright tests.
It produces conservative, evidence-backed verdicts. It never runs tests: every verdict is **static
assertion evidence**, not proof that a test passes.

## Components

Three components exchange data only through versioned JSON files. Each can run on its own.

```
Issue tracker (Jira via MCP, read-only) ──► Requirements Inventory agent ──► requirements-inventory.json (+ .md)
Playwright project (list reporter JSON) ──► Test Inventory agent ─────────► test-inventory.json (+ .md)
                                                                               │
                               Matcher engine (Python, stdlib only) ◄──────────┘
                               load + gates → BM25 TOP-K → one adjudication per requirement
                               → deterministic validation → deterministic aggregation
                               → run directory (identity, checkpoint, receipts, results, failures,
                                 report.json, report.md, run.log)
Adjudicator seam: host AI agent through files (primary, ADR-26) | golden-label replay (offline)
                  | Anthropic Messages API adapter (optional, live, run --live only)
evaluate: finished run + approved expected verdicts → evaluation.json / evaluation.md (sends nothing)
```

| Component | Runs as | Input | Output | Standalone usage |
|---|---|---|---|---|
| Requirements Inventory | LLM agent following `agents/requirements-inventory.agent.md` | Profile `[tracker]`, Jira via MCP | `requirements-inventory.json` / `.md` | Run the agent; check with `validate-requirements` |
| Test Inventory | LLM agent following `agents/test-inventory.agent.md` (FULL: one fresh context per batch where the host supports sub-agents) | Profile `[tests]`, Playwright list JSON, test sources inside the read scope | `test-inventory.json` / `.md` | `discover-tests`, `plan-test-batches`, run the agent per batch, `check-test-batch`, `assemble-tests`, `validate-tests` |
| Matcher engine | `python -m test_intelligence_matcher` | Profile `[matcher]` (and `[anthropic]` for live runs), both inventories, adjudicator | Run directory, reports, evaluation | `retrieve`, `run`, `pending`, `submit`, `status`, `report`, `evaluate` |

Separation rule: code does only deterministic work (discovery plumbing, validation, retrieval,
aggregation, persistence). Semantic fields come only from the model. Verdicts come only from code.

## Matcher engine

| Stage | Module | Behavior |
|---|---|---|
| Profile | `config.py` | TOML profile; paths resolve relative to the profile file |
| Load and gates | `inventory.py` | Schema identifiers, required fields, unique stable IDs, boolean eligibility, consistency rules (an unresolved test names its unresolved dependencies), declared counts equal actual counts, inventory marked complete (also checked when `metadata` is empty) |
| Retrieval | `bm25.py`, `retrieval.py` | Okapi BM25 (k1 = 1.5, b = 0.75) over all matcher-eligible tests; tokens `[^\W_]+`, case-folded, no camelCase splitting, no stemming; distinct query terms; ties broken by stable ID; strict TOP-K (default 20), zero-score candidates included. Cut-off diagnostics (read-only): score at rank K, next score, tests below K within 95% of the rank-K score (`nearCutoff`), query terms found in no test |
| Request | `prompt.py` | One request per requirement; candidates labelled `C01…` with title, suite path, project, states, summary, steps, assertions, test-level outcome summaries (`testOutcomeSummaries`), preconditions, helpers and unresolved dependencies; the requirement's inventory-owned expected outcomes with their IDs; fixed instructions (`adjudication-prompt/6`) and strict output schema; request digest |
| Adjudication | `adjudicators.py`, `agent_exchange.py`, `anthropic_adapter.py` | `Adjudicator` protocol; `AdjudicatorResponse` carries the raw text, the actual model, a completion status (`complete`, `truncated`, `refused`, `incomplete`, `malformed`) and provider-neutral metadata (request ID, stop reason, usage, call time). `AgentExchangeAdjudicator` (primary, ADR-26) writes each prompt to the run directory for a host AI agent and returns the answer stored with `submit`; while no answer exists it raises `ResponsePending` and the requirement stays `pending`. `GoldenReplayAdjudicator` replays human-approved labels. `AnthropicAdjudicator` (loaded only for a live run) sends the prompt to the Messages API with structured output; all provider details stay in its module (ADR-24) |
| Validation | `validation.py` | Strict schema; every candidate classified exactly once; evidence references only the requirement's outcome IDs, each at most once per candidate; verbatim quotes; per-outcome assertion evidence; positive gate; gap rules; a confirmed gap may not accompany a `full` candidate; malformed values are errors, never exceptions |
| Aggregation | `aggregate.py` | Verdicts computed by code (see below) |
| Durability | `durability.py`, `run.py` | Atomic writes with retries on transient Windows lock errors, OS run lock (also taken by `report` and `evaluate`), run directory created by renaming a staged directory that already holds identity and checkpoint, in-flight marker before each call, receipt (with completion and metadata) persisted before validation, no automatic resend of ambiguous requests, resume only with identical identity, per-invocation call limit |
| Reports | `report.py` | `report.json` and `report.md` (`coverage-report/5`); scope and static-evidence statement; inventory modes, with a warning naming each SAMPLE inventory; the test discovery scope (included and excluded spec files and tests) with a warning when tests were left out; retrieval cut-off risks per requirement; execution state of each evidence test; rank and BM25 score of every candidate; per-requirement adjudication metadata; usage totals, models and attempts |
| Evaluation | `evaluation.py` | Compares a run with approved expected verdicts after the fact (ADR-25); reads the labels only then |
| Discovery plumbing | `discovery.py` | Playwright list-reporter JSON → discovery manifest with stable IDs, categories, static execution hints, duplicates, and the discovery scope (`included_paths`, `excluded_paths`, counts of spec files and tests left out) |
| Read scope | `scope.py`, `config.py` | Test Inventory read scope: `corpus_root` plus named read-only dependency roots (`[tests.dependency_roots]`, referenced as `@name`); built-in and configured sensitive patterns are never readable; portable source references; dependency roots never add tests |
| Test Inventory batches | `batches.py` | Deterministic plan (whole spec files in discovery order, default 15 tests), manifest with instruction, list, profile and discovery hashes; batch status derived from the batch files; per-batch check (planned stable IDs in order, discovery fields unchanged, record contract, execution conditions, readable sources, dependency notes); deterministic assembly in manifest order |

### Candidate classifications

`full`, `partial`, `supporting`, `rejected`, `uncertain`. `supporting` is never coverage, and the
aggregation treats `supporting` and `rejected` alike.

- `supporting` means relevant to this specific requirement: the test performs actions or establishes
  prerequisites directly relevant to it, without asserting an expected outcome (prompt rule 8, ADR-27).
- `rejected` covers unrelated tests, tests that repeat similar actions in a different scenario (different
  relevant preconditions or expected behavior) unless their own evidence independently supports the
  requirement, and tests that only share UI components, terminology, page objects or implementation
  methods. Shared actions or similar wording alone never justify `supporting`.
- A disabled test (`coverageState = intendedOnly`) never establishes coverage, whatever it asserts. It is
  `supporting` when it is relevant to the requirement, otherwise `rejected`, and never `uncertain`.
- An unresolved test is `uncertain` when the visible evidence (title, steps, helpers and their arguments,
  unresolved dependencies) shows that the code that cannot be inspected performs or verifies the behavior
  the requirement is about, in its scenario. A title that names another result of that behavior does not
  exclude this. The test is `rejected` when the hidden code concerns other behavior, even if visible setup
  repeats some of the requirement's actions. Hidden behavior is never inferred in either direction, and
  code that is not shown is never by itself a reason for `uncertain`. An `uncertain` classification must
  quote the visible evidence (`testQuote`). A confirmed gap requires that no candidate is `uncertain`
  (prompt rules 5 and 7, ADR-28).
- `full` requires each expected outcome to be established in its complete meaning: universal scope,
  exclusivity, exact values and counts, limits, absence, uniqueness, preconditions and scope. One example
  proves a universal or exclusive outcome only when the test's controlled data and assertions settle it;
  a value inside a limit does not verify the limit (prompt rule 9, ADR-28). Validation cannot check this
  sufficiency; it checks only that the evidence is quoted verbatim.

### Evidence contract

Expected outcomes belong to the requirements inventory (ADR-23). Each requirement lists them as
`{id, text, sourceQuote}` with IDs `out-1`, `out-2`, …; `text` is verbatim from the statement or acceptance
criteria and `sourceQuote` verbatim from the requirement's source quote. `outcomeStatus` is `complete`,
`incomplete`, `ambiguous` or `missing`; anything but `complete` needs `outcomeIssues` and manual review.

The request shows the outcomes with their IDs. The response cannot define, add, remove or reword them: it
has no outcome list, and a `full` or `partial` candidate carries `outcomeEvidence`, one
`{outcomeId, assertionQuote}` entry per outcome it asserts. Code checks that:

- every `outcomeId` is one of the requirement's IDs and appears at most once per candidate;
- every `assertionQuote` is verbatim from the candidate's assertions;

- `full` has assertion evidence for **every** expected outcome and no gaps. An outcome supported only by
  rationale text is not accepted.
- `partial` has evidence for at least one outcome and at least one gap.
- No other classification carries evidence.
- A confirmed gap (`No candidate asserts …`) contradicts a `full` candidate; such a response is invalid.

Results report `outcomeStatus`, `expectedOutcomes` (`{id, text}`), the evidence per outcome ID and
`unassertedOutcomes` (outcomes without assertion evidence from any positive candidate). Code cannot check
that the inventory's outcome list is semantically complete, or that an assertion semantically verifies
its outcome: the first stays with the Requirements Inventory agent and the person who reviews the
inventory, the second with the adjudicator and with an evaluation against human-approved labels.

### Positive gate

`full` or `partial` is valid only for a candidate that is matcher-eligible, `analysisStatus = resolved`,
`coverageState = executable` and `executionState ∈ {enabled, conditional}`, and only with the evidence
above. `partial` must list gaps; `full` must list none.

### Verdicts (first matching rule wins)

1. Expected outcomes not confirmed (`outcomeStatus` other than `complete`, or no outcomes) → `indeterminate`
   (`expected-outcomes-not-confirmed`). The adjudicator is not called.
2. No eligible test candidates → `indeterminate` (`no-candidates`).
3. Response invalid → `indeterminate` (`invalid-response`). This includes an answer that was not complete
   (`response-not-complete`: truncated, refused, otherwise incomplete or malformed), even if it parses.
4. Any executable candidate `uncertain` → `indeterminate` (`uncertain-candidate`). `uncertain` on a disabled
   candidate cannot change the verdict and is reported as `uncertain-disabled-candidate-ignored`.
5. `coverageUncertainty` set and not a confirmed gap (`No candidate asserts …`) → `indeterminate`.
6. Any validated `full` → `covered`.
7. Any validated `partial` → `partial` (gaps reported as remaining, unconfirmed aspects).
8. Otherwise → `uncovered`, scoped to the TOP-K candidates only.

Partial results from different tests are never combined into `covered`.

### Run identity and resume

The identity digest covers: inventory file hashes and modes, contract identifiers (inventories, checkpoint,
result), engine source hashes, prompt version, output schema,
selection (ordered requirement IDs), retrieval parameters and adapter identity (including the golden
label file hash, or the live adapter's model, endpoint, API version, output limit, effort and provider
schema digest; never credentials). Operational options (`--max-new`, `--retry-interrupted`, `--live`,
`max_calls_per_invocation`, timeouts, rate-limit retries) are not part of identity.

- A new run refuses to reuse an existing run directory. Every command that addresses a run checks its name.
- `--resume` requires an identical identity. A checkpoint or result in an older format is refused
  explicitly by `run --resume` and `report`; such a run is never resumed or re-rendered.
- Per requirement: `pending → in_flight → done`, or `failed`.
- An `in_flight` entry with a stored receipt is validated from the receipt, never resent.
- An `in_flight` entry without a receipt, or a failure whose request may have been sent, is
  **ambiguous**. It is resent only with `--retry-interrupted`, and the attempt counter records
  every potentially billed attempt.
- A failure known not to have been sent is retried on resume.
- The agent adapter only reads files (`resend_safe`): an interrupted call is repeated on `--resume`
  without `--retry-interrupted`. A requirement awaiting an answer stays `pending` and is not an attempt.
  `submit` stores an answer under the run lock and refuses a second one. An answer stored for another
  request digest is a failure that was not sent.
- A live adapter maps provider failures to these states: rejections before processing (4xx, 429/529
  after bounded retries, refused connections) are not sent; timeouts, resets, 5xx and unreadable answers
  are ambiguous. Redirects are never followed, so the key cannot be forwarded.

### Exit codes

`0` complete, all verdicts determinate · `1` input, profile, lock, checkpoint or adjudicator failure ·
`2` complete with indeterminate verdicts, or run incomplete (pending work or awaiting agent answers).

## Agent-based execution (primary scenario)

```
run ──► agent/requests/NNNN.prompt.md + NNNN.json      (exit 2: awaiting agent responses)
host agent: pending → answer each prompt (isolated sub-agent where possible) → agent/answers/NNNN.json
submit ──► agent/responses/NNNN.json                    (JSON object only; final once stored)
run --resume ──► receipt → validation → aggregation → result → report
```

The prompt file is exactly the text the API adapter sends (`render_prompt`: instructions, output schema,
requirement, candidates without test IDs). The host agent never sees test IDs, labels, expected
verdicts or other results through the exchange, and never assigns a verdict. Procedure for the agent:
`docs/agent-instructions.md`.

## Profile

One TOML file per target project (`profiles/example.toml`): `[project]`, `[tracker]` (read by the
Requirements Inventory agent), `[tests]` (read by the Test Inventory agent and `discover-tests`) and
`[matcher]` (read by the engine). A live adapter reads its own table (`[anthropic]`); the API key is
never in the profile but in the environment variable it names (`docs/live-adjudication.md`).

## Decisions

See `docs/design-decisions.md`.
