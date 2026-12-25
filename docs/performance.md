# Performance and scalability

Inventory generation requires reading issue evidence, test bodies and referenced helpers.
BM25 limits the later adjudication prompt. It does not reduce the work of describing every
discovered test in FULL mode. Large inventories remain expensive.

## Historical measurements

| Workload | Observation | Interpretation |
|---|---|---|
| One real feature area, 89 tests and 16 requirements | Test Inventory generation processed about 17 million input tokens. A single-context run grew to about 400k tokens. | Repeated calls processed overlapping context. Inventory generation dominated input. The pilot had no approved semantic labels. |
| Fresh context per batch in the historical comparison | About 30% more processed input as shared sources were read again | [Batch notes](../agents/test-inventory.agent.md) report 211k–248k peak tokens per batch versus up to 416k in one context. Fresh batches took longer. |
| Synthetic inventory comparison across both inventory agents | Processed input fell from 2.11 million to 0.92 million tokens | Instructions and host configuration changed together. The contribution of each change is unknown. |
| Historical desktop adjudication | About 36k environment tokens at startup per sub-agent and about 46k processed input per request in the dispatching session | Different measurements from different sessions. Tool definitions and listings add overhead before reading evidence. |
| Restricted Claude Code adjudicator on synthetic data | Initial context about one sixth of a general-purpose agent's | Read and Write sufficed for that evaluation. This ratio describes startup context only. |
| Codex Taskboard exchange with existing inventories | 108 seconds for orchestration and submission across seven prompts | Model identifier and usage unavailable. This timing excludes inventory generation. |

These observations come from earlier configurations. See the [validation record](development-history.md#confirmed-validation-results),
[limitations](limitations.md) and [optional integration history](../integrations/claude-code/README.md).
The pilot's 65–85 kB prompts measure file size. The historical headless wait ceiling was a timeout,
not an inventory duration measurement.

## Reading the counters

Processed input sums tokens across calls, including context processed repeatedly. Peak context
describes the largest working context at one time. The historical host's `subagentTokens`
reported final context size, which need not equal either metric. Output tokens count generated
responses separately. The pilot input figure supplies no output total, invoice or subscription usage.

Agent Exchange receives no provider usage counters. Zero usage in the report means missing telemetry
for this adapter. Evaluation prices can value recorded usage only. Billing, caching and subscription
limits depend on the host. These observations cannot predict charges or runtime for another suite,
host or model.

## Planning a run

Start with SAMPLE or narrow [discovery scope](configuration.md). Check that the selected tests
exercise representative helpers. FULL planning groups tests by spec and splits oversized specs.
Resume with the same inputs to reuse complete batches. Check dependency notes against file hashes
before relying on earlier helper analysis. Reuse reduces repeated reading only where evidence remains valid.

A single session can retain shared analysis but may exhaust context. Fresh batches repeat setup.
Matching uses a separate prompt per requirement to limit cross-contamination. Sharing contexts
could reduce setup work at the cost of weaker isolation. Measuring that trade-off and testing
broader reuse against reviewed evidence remain future work.
