"""Reports 14 and 15: the restricted adjudication agent for Claude Code is a host configuration only."""

from __future__ import annotations

import unittest

from test_intelligence_matcher.prompt import INSTRUCTIONS

from .support import ROOT

AGENT = ROOT / "integrations" / "claude-code" / "agents" / "matcher-adjudicator.md"
HOST_INSTRUCTIONS = ROOT / "docs" / "agent-instructions.md"


def frontmatter(text: str) -> tuple[dict[str, str], str]:
    head, _, body = text.partition("\n---\n")
    assert head.startswith("---\n"), "missing frontmatter"
    fields = {}
    for line in head[4:].splitlines():
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip()
    return fields, body


class RestrictedAgentDefinitionTests(unittest.TestCase):
    def setUp(self):
        self.fields, self.body = frontmatter(AGENT.read_text(encoding="utf-8"))

    def test_only_read_and_write_tools(self):
        self.assertEqual([t.strip() for t in self.fields["tools"].split(",")], ["Read", "Write"])
        self.assertNotIn("mcpServers", self.fields)
        self.assertNotIn("skills", self.fields)

    def test_inherits_the_host_model_and_effort(self):
        self.assertEqual(self.fields["model"], "inherit")
        self.assertNotIn("effort", self.fields)

    def test_omits_claude_md_instructions(self):
        self.assertEqual(self.fields["omitClaudeMd"], "true")

    def test_carries_no_adjudication_rules(self):
        # The rules live only in the engine's prompt; the agent must not restate or change them.
        for term in ("supporting", "uncertain", "rejected", "coverageUncertainty", "outcomeEvidence"):
            self.assertNotIn(term, self.body)
        self.assertNotIn(self.body.strip()[:40], INSTRUCTIONS)

    def test_checks_the_response_contract_before_writing(self):
        for phrase in ("every field the schema requires is present",
                       "every candidate in the input is classified exactly once",
                       "every quote is copied exactly from the text supplied in the input",
                       "Never invent or alter evidence to fill a field"):
            self.assertIn(phrase, self.body)

    def test_generic_workflow_supports_isolation_without_wrappers(self):
        text = HOST_INSTRUCTIONS.read_text(encoding="utf-8")
        self.assertNotIn("Claude Code", text)
        self.assertNotIn("matcher-adjudicator", text)
        self.assertNotIn("integrations/", text)
        self.assertIn("general-purpose sub-agent or your environment's equivalent", " ".join(text.split()))
        self.assertIn("Use one sub-agent per prompt in every case.", text)

    def test_optional_integration_recommends_restricted_agent(self):
        text = (AGENT.parent.parent / "README.md").read_text(encoding="utf-8")
        self.assertIn("Recommended in Claude Code", text)
        self.assertIn("matcher-adjudicator", text)


if __name__ == "__main__":
    unittest.main()
