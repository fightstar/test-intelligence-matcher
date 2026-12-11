import ast
import json
import sys
import unittest

from test_intelligence_matcher import PRODUCT_NAME
from test_intelligence_matcher.inventory import REQUIREMENT_FIELDS, TEST_FIELDS
from test_intelligence_matcher.prompt import RESPONSE_SCHEMA

from .support import ROOT

SCHEMAS = ROOT / "schemas"
PACKAGE = ROOT / "test_intelligence_matcher"


def schema(name: str) -> dict:
    return json.loads((SCHEMAS / name).read_text(encoding="utf-8"))


class ContractTests(unittest.TestCase):
    def test_schema_files_are_valid_json(self):
        for path in SCHEMAS.glob("*.json"):
            with self.subTest(path=path.name):
                self.assertIsInstance(json.loads(path.read_text(encoding="utf-8")), dict)

    def test_requirement_fields_match_schema(self):
        required = schema("requirements-inventory.schema.json")["properties"]["requirements"]["items"]["required"]
        self.assertEqual(tuple(required), REQUIREMENT_FIELDS)

    def test_test_fields_match_schema(self):
        required = schema("test-inventory.schema.json")["properties"]["tests"]["items"]["required"]
        self.assertEqual(tuple(required), TEST_FIELDS)

    def test_response_schema_file_matches_code(self):
        doc = schema("adjudication-response.schema.json")
        for key in ("$schema", "title", "description"):
            doc.pop(key)
        self.assertEqual(doc, RESPONSE_SCHEMA)


class AgentContractTests(unittest.TestCase):
    """The agent instructions must only reference commands and schemas that exist."""

    def test_agents_reference_existing_commands_and_schemas(self):
        import re

        from test_intelligence_matcher.cli import build_parser

        sub = next(a for a in build_parser()._actions if a.dest == "command")
        commands = set(sub.choices)
        for path in (ROOT / "agents").glob("*.agent.md"):
            text = path.read_text(encoding="utf-8")
            with self.subTest(agent=path.name):
                used = set(re.findall(r"python -m test_intelligence_matcher ([a-z-]+)", text))
                self.assertTrue(used, "agent must validate its output with the CLI")
                self.assertTrue(used <= commands, used - commands)
                for schema_path in re.findall(r"schemas/[a-z-]+\.schema\.json", text):
                    self.assertTrue((ROOT / schema_path).exists(), schema_path)

    def test_host_agent_instructions_cover_the_agent_workflow(self):
        import re

        from test_intelligence_matcher.cli import build_parser

        sub = next(a for a in build_parser()._actions if a.dest == "command")
        text = (ROOT / "docs" / "agent-instructions.md").read_text(encoding="utf-8")
        used = set(re.findall(r"python -m test_intelligence_matcher ([a-z-]+)", text))
        self.assertEqual(used - set(sub.choices), set())
        self.assertTrue({"run", "pending", "submit", "report", "status"} <= used, used)
        for flag in re.findall(r"(?<![-|])(--[a-z][a-z-]*)", text):
            self.assertIn(flag, {"--profile", "--run-name", "--resume", "--requirement", "--response", "--agent",
                                 "--retry-interrupted", "--json"}, flag)
        self.assertIn("Do not ask the user for confirmation", text)
        self.assertIn("golden", text)  # the agent is told not to read labels

    def test_example_profile_loads(self):
        from test_intelligence_matcher.config import load_profile

        profile = load_profile(ROOT / "profiles" / "example.toml")
        self.assertEqual(profile.matcher.top_k, 20)
        self.assertEqual(profile.tests.non_product_projects, ("setup",))
        self.assertEqual(profile.matcher.adapter, "agent")  # agent-based execution is the primary scenario
        self.assertFalse(profile.matcher.live)

    def test_agent_evaluation_profile_has_no_label_access(self):
        from test_intelligence_matcher.config import load_profile

        profile = load_profile(ROOT / "profiles" / "synthetic-library-agent.toml")
        self.assertEqual(profile.matcher.adapter, "agent")
        self.assertIsNone(profile.matcher.golden_labels)


class IndependenceTests(unittest.TestCase):
    def test_engine_imports_only_the_standard_library(self):
        for path in PACKAGE.glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    names = [node.module or ""]
                for name in names:
                    with self.subTest(file=path.name, module=name):
                        self.assertIn(name.split(".")[0], sys.stdlib_module_names)

    def test_product_name_has_no_version_suffix(self):
        self.assertEqual(PRODUCT_NAME, "Test Intelligence Matcher")


if __name__ == "__main__":
    unittest.main()
