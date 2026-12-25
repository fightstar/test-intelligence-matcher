# CLI reference

All commands start with `python -m test_intelligence_matcher`.

| Command | Purpose |
|---|---|
| `validate-requirements <file>` | Check a requirements inventory |
| `validate-tests <file>` | Check a test inventory |
| `discover-tests --profile P --list-json L --out O` | Playwright list JSON to a discovery manifest, with the included and excluded scope |
| `read-scope --profile P [PATH...]` | Show the Test Inventory read scope, or classify paths: `corpus`, `dependency`, `denied` or `outside` |
| `plan-test-batches --profile P --discovery D --list-json L --run-dir R [--batch-size SIZE] [--instructions F]` | Create or resume a FULL test inventory run |
| `test-batches --profile P --manifest M` | Status of each batch (`complete`, `pending`, `invalid`) |
| `test-batch [--profile P] --manifest M --batch B` | The spec files and stable IDs of one batch |
| `check-test-batch --profile P --manifest M --batch B` | Check one batch file and its dependency notes |
| `check-dependency-notes --profile P NOTES...` | Check dependency notes against the current source |
| `assemble-tests --profile P --manifest M --out O` | Assemble the checked batches into one validated test inventory |
| `retrieve --profile P --out O [--requirements IDS]` | BM25 rankings and cut-off diagnostics; sends nothing; never overwrites |
| `run --profile P --run-name N [--resume] [--retry-interrupted] [--max-new K] [--requirements IDS]` | Durable, resumable matching run |
| `pending --profile P --run-name N [--json]` | Agent adapter: prompts awaiting an answer |
| `submit --profile P --run-name N --requirement ID --response FILE [--agent LABEL]` | Agent adapter: store one JSON answer; final once stored |
| `status --profile P --run-name N` | Run state |
| `report --profile P --run-name N` | Re-render the reports |
| `evaluate --profile P --run-name N --expected E [--golden-labels G] [PRICE...]` | Compare a run with approved expected verdicts; sends nothing |

Run from the checkout root. Use `--version`, `--help` or `COMMAND --help`.
P is a profile, N a run name, IDS comma-separated requirement stable IDs, K a positive call
limit and LABEL a self-reported agent identifier. Repeat the selection on resume.
The smaller of K and the profile cap applies. SIZE must be a positive integer. Batch planning defaults to 15 tests, grouping by spec and splitting oversized files.
Supplying a profile to `test-batch` includes discovery details. With explicit paths, `read-scope`
reads allowed files for hashes and line counts and returns 1 for denied or outside paths.

PRICE options each take a numeric USD amount per million tokens:
`--input-price-per-mtok`, `--output-price-per-mtok`, `--cache-write-price-per-mtok`,
`--cache-read-price-per-mtok`. See [measurement limits](performance.md).

## Exit codes

Argument parsing errors also return 2. Check stderr before interpreting this as a run state.


| Code | Meaning |
|---|---|
| `0` | Success. For run, complete with determinate verdicts |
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
| "run is locked by another process" | Another command is using the run; wait until it finishes |

See the [host workflow](agent-instructions.md) and [configuration](configuration.md).
