# Configuration

Copy the [example profile](../profiles/example.toml) into your private workspace.
The loader resolves relative paths against the TOML file's directory. Absolute paths retain
their own root. CLI file arguments are relative to the working directory.
Set `[project]` and `[matcher]` even for profile-based discovery. Use nonempty strings for paths.

## Project and tracker

`[project].name` is a required string. The [Requirements Inventory agent](../agents/requirements-inventory.agent.md)
interprets `[tracker]` directly. Python profile loading does not validate Jira connectivity or fields.
The supported workflow uses `system = "jira"` and read-only MCP. Replace example values.

- Set `site`, `cloud_id` and `project_key` for the target. For team filtering supply
  `team_field` and `team_value` using IDs.
- Set `feature_issue_type` and ordered `hierarchy` from feature to lowest issue type.
  List completed statuses in `feature_done_statuses` and `item_done_statuses`.
- Supply feature keys in `sample_roots` for SAMPLE. FULL traverses the configured project scope.
- Each `[[tracker.evidence_fields]]` pairs a logical `name` with a Jira `field`.
  Preserve reading order and configure the acceptance criteria field where available.
  The agent also reads comments. Review inferred outcomes before matching.

## Test discovery and read access

The optional `[tests]` table controls Playwright discovery. Lists below are arrays of strings,
empty by default. See the [Test Inventory instructions](../agents/test-inventory.agent.md).

| Key | Behavior |
|---|---|
| `corpus_root` | Playwright project directory, default `.`. Check this after copying the profile. |
| `included_paths`, `excluded_paths` | Spec globs. Empty inclusion admits all specs. Exclusions remove matches even when included. |
| `non_product_projects` | Playwright project names classified as non-product, e.g. setup. |
| `external_skip_list` | File of skipped stable IDs, one per line. Empty or omitted disables it. |
| `sensitive_paths` | Extra deny globs added to the [built-in patterns](../test_intelligence_matcher/config.py) for secrets, auth state, dependencies and generated output. |
| `control_tests`, `parity_tests` | Agent-only stable IDs for SAMPLE controls and SAMPLE/FULL consistency checks. |

Under `[tests.dependency_roots]` map a name to a read-only file or directory, for example
`shared = "../shared"`. Start with an ASCII letter, then use letters, digits, underscores or
hyphens. Reference a dependency as `@shared` or `@shared/helpers.ts`. These roots allow analysis
without expanding discovery. Check paths with [read-scope](cli-reference.md) and enforce permissions
in the host. Discovery filters alone do not restrict file access.

## Matcher

| Key in `[matcher]` | Accepted value and default |
|---|---|
| `requirements_inventory`, `test_inventory` | Required paths to validated JSON inventories. The example uses requirements-inventory.json and test-inventory.json. |
| `output_dir` | Run parent directory, default `runs`. |
| `adapter` | Explicitly choose `agent` for file exchange as in the example. Omission selects `golden` for offline replay. |
| `golden_labels` | Required label file path for golden replay. Omit for agent execution. |
| `top_k` | Integer 1–99, default 20. BM25 retains up to this many candidates per requirement, including zero scores. |
| `k1` | Nonnegative number, default 1.5, controls term frequency saturation. |
| `b` | Number from 0 to 1 inclusive, default 0.75, controls document length normalization. |
| `max_calls_per_invocation` | Optional integer 1–100000. No profile cap by default. Resume paused work with the same run identity. |

Compare the [agent example](../profiles/synthetic-library-agent.toml) and [replay profile](../fixtures/synthetic/library/profile.toml).
SAMPLE and FULL are inventory instructions. Select them in the [workflow](user-guide.md).
Model and effort belong to the host. Changing retrieval settings can change evidence available
for a verdict. Start a new run when changing the candidate scope.
