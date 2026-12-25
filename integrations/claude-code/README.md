# Optional Claude Code agents

Matcher works directly with the [requirements instructions](../../agents/requirements-inventory.agent.md),
[test instructions](../../agents/test-inventory.agent.md) and [Agent Exchange workflow](../../docs/agent-instructions.md).
The engine supplies the adjudication rules in each prompt.

## Enable in one checkout

From the checkout root, check for existing definitions with the same names before copying.
These POSIX commands skip existing files. On Windows, copy the same three Markdown files manually.

```sh
mkdir -p .claude/agents
cp -n integrations/claude-code/agents/*.md .claude/agents/
```

Start a fresh Claude Code session at the checkout root and check all three names in `/agents`.
[Project subagent discovery](https://code.claude.com/docs/en/sub-agents) uses the local
`.claude/agents/` directory. Git ignores these copies. Refresh them manually after upstream changes.
Grant workspace read/write and test project read access through the desktop session or CLI
`--add-dir <workspace> --add-dir <test-project>`. Connect read-only Jira MCP for requirements.

## Delegation

All three definitions inherit the session model and effort. Choose them before delegation.

- `requirements-inventory` follows the generic requirements instructions and denies Agent, Skill,
  WebSearch, WebFetch and NotebookEdit. Keep the Jira server read-only.
- `test-inventory` follows the generic test instructions with Read, Write, Edit, Glob, Grep,
  Bash and PowerShell. Host permissions must enforce file access.
- Recommended in Claude Code for isolated prompts: use `matcher-adjudicator` with the brief in
  the generic workflow. It allows only Read and Write, requests omission of CLAUDE.md and checks
  the response contract. Control MCP instructions at the host level with `--strict-mcp-config`. Record the agent in `--agent`.
  If unavailable, follow the generic workflow's isolation fallback.

## Historical validation

Earlier Windows desktop and CLI runs included synthetic evaluations and one real-project pilot.
The restricted adjudicator was validated on synthetic data only. Its initial context measured
about one sixth of a general-purpose agent's. These results predate relocation.
Live discovery and delegation of the relocated wrappers remain unverified. See [performance](../../docs/performance.md).
See [validation history](../../docs/development-history.md).

For historical headless inventory timeouts around ten minutes, setting
`CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0` disabled the wait ceiling. Enforce an external timeout
if using this setting because a hung agent can block the host.
