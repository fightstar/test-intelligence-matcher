"""Report 16: inventory agent efficiency rules and the project-local Claude Code inventory agent types."""

from __future__ import annotations

import unittest

from .support import ROOT
from .test_restricted_agent import frontmatter

REQUIREMENTS = ROOT / "agents" / "requirements-inventory.agent.md"
TESTS = ROOT / "agents" / "test-inventory.agent.md"
CLAUDE_REQUIREMENTS = ROOT / "integrations" / "claude-code" / "agents" / "requirements-inventory.md"
CLAUDE_TESTS = ROOT / "integrations" / "claude-code" / "agents" / "test-inventory.md"


def flat(path):
    return " ".join(path.read_text(encoding="utf-8").split())


class EfficiencyRuleTests(unittest.TestCase):
    def test_both_instructions_write_each_record_once(self):
        for path in (REQUIREMENTS, TESTS):
            text = flat(path)
            with self.subTest(agent=path.name):
                self.assertIn("## Efficient execution", text)
                self.assertIn("They never reduce", text)
                self.assertIn("Write each record once.", text)
                self.assertIn("copying the validated run-folder file with a file-copy command. Never type it again.", text)
                self.assertIn("targeted edits", text)
                self.assertIn("Update the manifest in the same step", text)
                self.assertIn("read only the run manifest, never an earlier inventory", text)
                self.assertIn("(a file copy, not a rewrite)", text)

    def test_source_inspection_is_not_reduced(self):
        self.assertIn("every issue, configured field and comment that the workflow names is still read", flat(REQUIREMENTS))
        self.assertIn("Do not skip a configured field because an earlier one looked sufficient", flat(REQUIREMENTS))
        tests = flat(TESTS)
        self.assertIn("every test body, hook, fixture, Page Object and helper that a test uses is still read", tests)
        self.assertIn("Shared Page Objects, fixtures and helpers are analyzed once", tests)
        self.assertIn("Do not write semantic fields with scripts", tests)

    def test_modes_and_source_support_are_kept(self):
        requirements = flat(REQUIREMENTS)
        for phrase in ("**SAMPLE**", "**FULL**", "A Jira MCP server with read access", "Do not modify Jira in any way"):
            self.assertIn(phrase, requirements)
        tests = flat(TESTS)
        for phrase in ("**SAMPLE**", "**FULL**", "unresolvedDependencies", "Preconditions are per test"):
            self.assertIn(phrase, tests)


class ClaudeCodeInventoryAgentTests(unittest.TestCase):
    def test_requirements_agent_keeps_mcp_and_discovery_tools(self):
        fields, body = frontmatter(CLAUDE_REQUIREMENTS.read_text(encoding="utf-8"))
        self.assertNotIn("tools", fields)  # inherits every session tool, including the Jira MCP server's
        removed = [t.strip() for t in fields["disallowedTools"].split(",")]
        self.assertEqual(removed, ["Agent", "Skill", "WebSearch", "WebFetch", "NotebookEdit"])
        self.assertFalse(any(t.startswith("mcp__") for t in removed))
        self.assertIn("agents/requirements-inventory.agent.md", body)

    def test_test_agent_keeps_every_tool_its_workflow_uses(self):
        fields, body = frontmatter(CLAUDE_TESTS.read_text(encoding="utf-8"))
        tools = [t.strip() for t in fields["tools"].split(",")]
        self.assertEqual(tools, ["Read", "Write", "Edit", "Glob", "Grep", "Bash", "PowerShell"])
        self.assertIn("agents/test-inventory.agent.md", body)

    def test_inventory_agents_inherit_model_and_keep_user_instructions(self):
        for path in (CLAUDE_REQUIREMENTS, CLAUDE_TESTS):
            fields, body = frontmatter(path.read_text(encoding="utf-8"))
            with self.subTest(agent=path.name):
                self.assertEqual(fields["model"], "inherit")
                self.assertNotIn("effort", fields)
                self.assertNotIn("omitClaudeMd", fields)
                self.assertIn("That file is the only source of your rules.", " ".join(body.split()))


if __name__ == "__main__":
    unittest.main()
