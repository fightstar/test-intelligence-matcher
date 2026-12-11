# Live adjudication (Anthropic Messages API, optional)

This mode is optional. The primary scenario is agent-based execution (ADR-26,
`docs/agent-instructions.md`), which needs no API key. Use this adapter only when a run must call the
API directly, for example in unattended automation.

The live adapter sends one adjudication request per requirement to the Anthropic Messages API (ADR-24).
It uses the same prompt (`adjudication-prompt/6`), response schema, validation and aggregation as golden
replay. Code still decides every verdict, and the model's answer is only accepted after deterministic
validation.

Live requests are billed by the provider. Nothing in this project sends one unless a profile selects
`adapter = "anthropic"` **and** the command includes `--live`.

## 1. Authentication

The adapter reads an API key from an environment variable and sends it only in the `x-api-key` header.

- Create a key in the Claude Console (`https://platform.claude.com/settings/keys`) for the organization
  and workspace that should be billed.
- Set it in the shell that runs the command, never in a project file. In PowerShell:
  `$env:ANTHROPIC_API_KEY = "<key>"`. Remove it with `Remove-Item Env:ANTHROPIC_API_KEY`.
- To use another variable name, set `[anthropic] api_key_env`.
- The key never appears in the profile, identity, checkpoint, receipts, results, reports, logs or
  failure records. Error texts replace it with `[REDACTED]`.
- The browser sign-in of the Anthropic CLI (`ant auth login`) is not used. This standard-library client
  needs an API key.

A missing variable stops the run before a run directory is created. Rejected credentials (HTTP 401 or
403) stop it with the request recorded as not processed.

## 2. Profile

```toml
[matcher]
adapter = "anthropic"
max_calls_per_invocation = 25      # required for a live adapter

[anthropic]
model = "<model ID>"                # required; there is no built-in default
api_key_env = "ANTHROPIC_API_KEY"   # name of the variable, not the key
# base_url = "https://api.anthropic.com"
# api_version = "2026-10-21"
# max_tokens = 16000
# effort = "medium"
# timeout_seconds = 600
# rate_limit_retries = 2
# max_retry_wait_seconds = 60
```

| Setting | Default | Meaning | Part of run identity |
|---|---|---|---|
| `model` | none (required) | Model ID or alias sent as `model`. Choose a model with structured-output support. The model that actually served each request is recorded | yes |
| `api_key_env` | `ANTHROPIC_API_KEY` | Environment variable that holds the key | no |
| `base_url` | `https://api.anthropic.com` | API root. Must be `https://`; plain `http://` only for localhost | yes |
| `api_version` | `2026-10-21` | `anthropic-version` header | yes |
| `max_tokens` | 16000 | Output limit per request. An answer cut off at the limit is `indeterminate` | yes |
| `effort` | not sent | Optional `output_config.effort`. Model support varies | yes |
| `timeout_seconds` | 600 | Socket timeout per request | no |
| `rate_limit_retries` | 2 | Retries of HTTP 429 and 529 rejections | no |
| `max_retry_wait_seconds` | 60 | Cap on the wait before such a retry (honors `retry-after`) | no |
| `matcher.max_calls_per_invocation` | none (required) | Requests one `run` invocation may send | no |

Unknown keys in `[anthropic]` are rejected, so a key pasted into the profile (`api_key = ...`) fails
validation instead of being used.

Changing an identity setting creates a new run identity: an existing run cannot be resumed with it.

## 3. Request limits and usage accounting

- `max_calls_per_invocation` caps the requests of one invocation. `--max-new K` lowers it further for a
  single invocation. When the cap is reached the run pauses (exit 2) and continues with `--resume`.
- Requirements without candidates, or whose expected outcomes are not confirmed, are never sent.
- A 429 or 529 rejection is retried at most `rate_limit_retries` times inside one call. A 429 with error
  code `enforced_spend_limit_reached` is not retried.
- Each receipt records the provider request ID, the message ID, the actual model, the stop reason, the
  token usage (`input_tokens`, `output_tokens`, `cache_creation_input_tokens`, `cache_read_input_tokens`),
  the call duration and the number of rate-limit retries.
- `report.json` (`run.usage`) and `report.md` show the totals, the models used and the number of
  adjudicator attempts. Attempts include requests that failed or were resent.

## 4. Running

```
python -m test_intelligence_matcher retrieve --profile profile.toml --out rankings.json
python -m test_intelligence_matcher run --profile profile.toml --run-name live-1 --live --max-new 3
python -m test_intelligence_matcher status --profile profile.toml --run-name live-1
python -m test_intelligence_matcher run --profile profile.toml --run-name live-1 --live --resume
```

Start with a small `--max-new` and read `report.md` before continuing. `retrieve`, `status`, `report`
and `evaluate` never send anything and need no key.

## 5. Failures, resume and explicit retry

Each request is marked `in_flight` in the checkpoint before it is sent, and each answer is saved as a
receipt before it is validated.

| Situation | Recorded as | On `run --resume` |
|---|---|---|
| Configuration error, missing key, connection refused, DNS failure | no run state, or failure "not sent" | retried |
| HTTP 400, 401, 402, 403, 404, 413 and other 4xx | failure "not sent" | retried (fix the cause first) |
| HTTP 429 or 529 after the bounded retries | failure "not sent" | retried |
| Timeout, connection reset, HTTP 5xx, unreadable response | failure "outcome unknown" | stops; needs `--retry-interrupted` |
| Process killed during a call (in flight, no receipt) | in flight | stops; needs `--retry-interrupted` |
| Answer received (receipt stored) | receipt | validated from the receipt, never resent |
| Answer truncated (`max_tokens`), refused (`refusal`), otherwise incomplete, or not a Messages API body | receipt with that completion | `indeterminate` (`response-not-complete`); never resent |
| Answer is invalid JSON or breaks the contract | receipt | `indeterminate` (`invalid-response`); never resent |

`--retry-interrupted` authorizes resending requests whose outcome is unknown. They may be billed twice.
The attempt counter in the checkpoint records every request that may have been billed.

## 6. Evaluating a live run

After a run completes (or pauses), compare it with the human-approved expected verdicts:

```
python -m test_intelligence_matcher evaluate --profile profile.toml --run-name live-1 --expected expected-verdicts.json --golden-labels golden-labels.json --input-price-per-mtok <USD> --output-price-per-mtok <USD>
```

`evaluate` writes `evaluation.json` and `evaluation.md` in the run directory. It reports:
- accuracy (over all expected verdicts and over the decided ones);
- the confusion matrix (expected × actual, including pending, failed and not run);
- false `covered`, false `uncovered`, partial discrepancies, indeterminate verdicts;
- evidence validation failures;
- token usage, provider call time and run-log span;
- an estimated cost, when prices are given (prices are never built in; the provider's billing is
  authoritative);
- optionally, post-hoc agreement of each candidate classification with the golden labels.

The expected verdicts must be approved (`approval.status = "approved"`). The labels are read only by
`evaluate`, after the run. The live adapter has no access to them, and the run identity of a live run
does not include them.

Agreement with the labels measures this dataset only. It does not show that any test passes, and the
labels stay the reference only as long as a person keeps them approved.

## 7. First evaluation on the synthetic fixture

The synthetic fixture can be used for a first, low-cost evaluation (10 requirements, at most 10 requests).

1. Copy `fixtures/synthetic/library/profile.toml` to a working folder outside the project. Point its paths
   at the fixture files, set `adapter = "anthropic"`, `max_calls_per_invocation = 10` and an
   `[anthropic]` table with the chosen model.
2. Set the API key in the shell.
3. `run --live --max-new 1`, check `report.md` and the receipt, then `run --live --resume`.
4. `evaluate --expected fixtures/synthetic/library/expected-verdicts.json --golden-labels fixtures/synthetic/library/golden-labels.json`.

Never change approved labels or expected verdicts to match the model. A disagreement is a finding: it is
either a model error or a labelling question for the owner.
