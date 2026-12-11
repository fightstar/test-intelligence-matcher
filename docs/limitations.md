# Known limitations

Test Intelligence Matcher 0.1.0 is experimental. Read these limitations before relying on a Coverage
Report.

## Scope of the verdicts

- **Static evidence only.**
  - Verdicts come from test source and adjudication. They do not show that a test runs or passes.
  - Environment-dependent skips, data dependencies and flakiness are invisible.
- **Top-K bound negatives.**
  - `uncovered` means that no asserting test was found among the BM25 top-K candidates.
  - Lexical retrieval can miss tests that are paraphrased or named differently.
  - Zero-score candidates fill the list when nothing matches.
  - Results record each candidate's rank and score, so weak retrieval is visible. Code never changes a
    verdict because of it.
- **Lexical retrieval only.**
  - There is no stemming, no splitting of identifiers and no indexing of preconditions.
  - Offline comparisons of these variants did not justify changing the default. Word-form
    normalization disturbed previously classified evidence on a real corpus, identifier splitting was
    neutral, and precondition indexing was promising but unproven without approved relevance labels.
- **Cut-off diagnostics are informational.**
  - `nearCutoff` counts tests just below rank K, within 95% of the rank-K score.
  - On a real 89-test corpus it flagged 11 of 16 requirements, because BM25 scores below the top few are
    close together.
  - It shows where a person should look. It is not evidence of missed coverage and changes no verdict.
- **SAMPLE inventories.** The engine accepts complete SAMPLE inventories. Reports state the inventory
  modes and warn that `uncovered` and `partial` may then miss tests or requirements.

## Accuracy and judgment

- **Real-project semantic accuracy has not been measured.** One real-project trial ran the full workflow
  on one feature area (16 requirements, 89 tests). It had no approved labels, so it measured integration
  and cost, not accuracy.
- **The synthetic evaluations are small and not blind.**
  - The agent-based runs used small fictional datasets (10 or 11 requirements).
  - Agreement with the approved verdicts ranged from 8/10 to 11/11, depending on the configuration.
  - Sub-agents were not technically sandboxed.
  - The same model family drafted the fixtures, labels, instructions and answers.
  - Each configuration was run once, so run-to-run variation is unmeasured.
  - These are not independent accuracy benchmarks.
- **The synthetic gold standard has one reviewer.**
  - The golden labels and expected verdicts of the library and taskboard datasets were reviewed and
    approved by a single person.
  - They cover small fictional domains and are not gold for any real project.
  - The taskboard dataset shares an author with the prompt rules, so agreement with it is not independent
    evidence.
- **Borderline evidence judgments can produce a false `covered`.**
  - In earlier synthetic runs, the adjudicator accepted one listed title as `full` evidence for "lists the
    matching books" (approved as `partial`).
  - Validation checks that evidence is quoted verbatim, not that it is sufficient.
- **Verbatim quotes prove presence, not correctness.**
  - A quote shows that the evidence exists, not that the adjudicator's reasoning about it is right.
  - Example in the library fixture: the valid sign-in test asserts `toHaveURL('/sign-in')` as a
    precondition. Quoting it as evidence that a member stays on the sign-in page after a wrong password
    would pass the verbatim check.
- **Outcome completeness is instruction-only.**
  - Prompt rule 9 tells the adjudicator to judge universal, exclusive, exact, bounded and absent outcomes
    by their complete meaning.
  - The engine cannot check this. A `full` claim with verbatim evidence for every outcome is accepted even
    if one example stands in for "all".
- **The `supporting`/`rejected` boundary is a judgment.**
  - Prompt rule 8 states it (ADR-27). It never changes a verdict.
  - Some approved synthetic labels predate the rule and conflict with it, so candidate-level agreement
    stays below 100% even when every verdict is right.
- **The relevance of unresolved tests and opaque helpers is a judgment.**
  - Prompt rule 5 asks whether hidden code evidently performs the requirement's behavior.
  - Too broad a reading makes every opaque helper `uncertain`, which gives more `indeterminate` results.
  - Too narrow a reading turns uncertainty into a false confirmed gap.
  - Code only requires a verbatim quote of the visible evidence.

## Inventories

- **Expected outcomes are only as complete as the requirements inventory.**
  - The adjudicator cannot omit, add or reword outcomes (ADR-23): `full` needs assertion evidence for
    every outcome ID.
  - Whether the inventory lists every result the source demands is a model judgment. A person reviewing
    `requirements-inventory.md` must check it.
  - Code checks only that each outcome is verbatim and traceable to its source quote. A `sourceQuote`
    proves that the passage exists, not that the outcome is correctly derived from it.
  - For example, the action "when valid credentials are submitted" would pass as a source for "is signed
    in", although an action is not evidence of its result.
- **Eligibility is a model judgment.** Eligibility follows the configured analysis scope, not the testing
  technique or the absence of tests (ADR-28). Generated inventories can still differ on borderline cases.
- **Inventory content varies between runs.**
  - The same instructions can mark an outcome `complete` in one run and `incomplete` in the next.
  - Which expectations inside transitively called Page Object methods get recorded is also a model
    judgment. When two real-project batches (29 tests) were run twice, 3 assertions in 2 tests were
    recorded in one run and not in the other.
  - Identical expectation texts from different helpers may be listed once.
- **Partly incomplete requirements stay `indeterminate`.** A requirement whose expected outcomes are not
  all confirmed is not adjudicated until a person completes them.
- **Execution conditions are resolved by the model and checked only for consistency.**
  - The validator enforces the state rules: no `enabled` with an unresolved condition, and no executable
    state with a condition that is `true`.
  - It also checks that each condition's source is inside the read scope and exists.
  - It cannot check that the model evaluated the condition correctly.
  - Runtime conditional skips are visible only in source, so the Test Inventory agent must resolve them.
- **Inventory completeness against discovery is the agent's check.** The engine compares declared counts
  with records, not with the discovery manifest.
- **Dependency notes are verified, not their meaning.**
  - `check-dependency-notes` proves that a note's file hash, line range, symbol name and quoted assertions
    still match the source.
  - It cannot prove that the summary is right or that the range covers the whole body. `complete` is the
    writer's claim.
- **Large suites are expensive.**
  - The Test Inventory reads every test and the code it calls.
  - On a real 89-test feature area, the context of a single-context run grew to about 400k tokens, and the
    inventory used most of the run's processed input.
  - One fresh context per batch bounds the peak context, but it re-reads shared code and processes about
    30% more input.
- **Real integrations were exercised once.** Jira MCP access, real Playwright discovery and multi-batch
  assembly were each used in one real-project trial only.

## Agent execution

- **Agent answers are trusted to come from the prompt alone.**
  - The agent adapter cannot see how an answer was produced.
  - Isolation (a fresh sub-agent that reads only its prompt file) depends on the host environment and on
    the agent following `docs/agent-instructions.md`. The engine cannot enforce it.
  - An agent with file access could read golden labels or expected verdicts.
  - The agent label is self-reported. The environment reports no provider token usage, so `usage` totals
    are zero for agent runs.
- **The read scope is enforced by the instructions and checked afterwards, not sandboxed.**
  - `read-scope` classifies paths, and `check-test-batch` rejects source references outside the scope or
    in sensitive files.
  - The engine cannot see what an agent actually opened. Host permissions decide that, for example
    `--add-dir`.
  - The built-in sensitive patterns are deliberately broad. They also deny templates such as
    `.env.example` and any file whose name contains `secret` or `credential`.
- **The restricted adjudication agent is validated on synthetic data only.**
  - `.claude/agents/matcher-adjudicator.md` is the recommended mode in Claude Code. It works only in
    sessions started in the project root.
  - It inherits the host's model and effort, so the host must run the intended model.
  - It cannot remove the MCP server instructions; only the host can (`--strict-mcp-config`).
  - Validation still rejects contract failures, such as an empty `testQuote`.
- **Isolation costs tokens.**
  - Each adjudication sub-agent starts with about 36k tokens of environment context (tool definitions and
    listings) on the desktop host.
  - The dispatching session adds about 46k processed input per request.
  - The environment's `subagentTokens` figure is the final context size, not the sum over calls.
  - Answering several requests in one context would save tokens but would make isolation instruction-only.
- **Validated environments are narrow.**
  - Agent execution was validated only with Claude Code (desktop app and CLI, interactive and headless)
    on Windows, with `claude-opus-5-5` at effort `high`.
  - Codex and other agent environments follow the same files but have not been run.
  - Other models and effort levels have not been evaluated.
- **A headless Claude Code host stops waiting for background work after about 10 minutes.** Set
  `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0` for long inventory runs. A hung sub-agent then blocks the host,
  so enforce an external timeout.

## Live API adapter

- **Never exercised against the real API.**
  - The Anthropic adapter (ADR-24) was built from the provider's documented contract and tested only
    against recorded responses. No billable request has been made.
  - The first live request may still reveal a contract mismatch. For example, a rejected response schema
    would be an HTTP 400, recorded as not sent.
- **Semantic accuracy of a live model is unknown.** Only an evaluation against human-approved labels
  (`evaluate`) measures it, and only for the labelled dataset.
- **One provider, non-streaming, no SDK.**
  - It uses standard-library HTTP only. Long answers rely on `timeout_seconds`.
  - There is no streaming, prompt caching or batch processing.
  - Retries happen only for 429 and 529 rejections.
- **Conservative failure mapping.** Timeouts, resets and 5xx responses are treated as possibly processed,
  so they need `--retry-interrupted` even when the provider did not bill them.
- **Usage covers received answers only.**
  - Requests that failed with an unknown outcome are counted as attempts, but any usage they had is not
    visible.
  - Cost figures are estimates from prices given on the command line.
- **Redaction covers the configured key.** The adapter removes the API key's value from its errors. It
  cannot recognize other secrets, such as proxy credentials in the environment.

## Platform and tooling

- **Python.** Verified only with Python 3.12.10 on Windows 11. Python 3.13 or later, Linux and macOS are
  untested.
- **Source checkout only.**
  - A non-editable `pip install .` has not been validated.
  - An installed package would not include `agents/`, `schemas/`, `profiles/` or the fixtures. In such a
    package, `plan-test-batches` without `--instructions` stops with "instruction file not found".
- **Durable state is a file journal.**
  - One writer per run (OS lock); no concurrent writers.
  - Files are flushed and synced before an atomic rename, but the directory entry is not synced. A power
    loss right after a rename may lose that rename on some file systems.
- **Tooling.** There is no lockfile, linter or pytest configuration; the tests use `unittest`.
