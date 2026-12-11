"""Regression tests for defects found in the source code review (docs/validation/06-source-code-review.md)."""

import json
import unittest
from unittest import mock

from test_intelligence_matcher import run as run_module
from test_intelligence_matcher.aggregate import aggregate
from test_intelligence_matcher.discovery import discover
from test_intelligence_matcher.durability import RunLock
from test_intelligence_matcher.inventory import check_requirements, check_tests
from test_intelligence_matcher.prompt import PROMPT_VERSION
from test_intelligence_matcher.report import render_markdown
from test_intelligence_matcher.run import (EXIT_ATTENTION, EXIT_FAILURE, EXIT_OK, execute_run,
                                           regenerate_report, run_status)

from .support import FIXTURE, ROOT, ScriptedAdjudicator, Workspace, read_json
from .test_validation_and_aggregation import (BORROW, RENEW_EXTENDS, REQ_BY_ID, RETRIEVER, SIGN_IN, UNRESOLVED_TEST,
                                              check, golden_response, item, request_for)

LIMIT = "jira:LIB-21:req:ac-2"


def errors_after(path, change, checker):
    data = read_json(FIXTURE / path)
    change(data)
    return checker(data)[0]


class InventoryGateTests(unittest.TestCase):
    """R-01: an empty metadata object skipped the completeness gate (ADR-12)."""

    def test_empty_metadata_does_not_bypass_the_completeness_gate(self):
        for path, checker in (("test-inventory.json", check_tests),
                              ("requirements-inventory.json", check_requirements)):
            with self.subTest(inventory=path):
                errors = errors_after(path, lambda d: d.update(metadata={}), checker)
                self.assertTrue(any("metadata.complete" in e for e in errors), errors)
                self.assertTrue(any("metadata.mode" in e for e in errors), errors)
                self.assertTrue(any("metadata.counts" in e for e in errors), errors)

    def test_pending_test_with_empty_metadata_is_rejected(self):
        def change(data):
            data["metadata"] = {}
            next(t for t in data["tests"] if t["matcherEligible"])["analysisStatus"] = "pending"
        self.assertTrue(errors_after("test-inventory.json", change, check_tests))

    def test_empty_counts_are_rejected(self):
        errors = errors_after("test-inventory.json", lambda d: d["metadata"].update(counts={}), check_tests)
        self.assertTrue(any("metadata.counts.pending" in e for e in errors), errors)
        errors = errors_after("requirements-inventory.json", lambda d: d["metadata"].update(counts={}),
                              check_requirements)
        self.assertTrue(any("metadata.counts.requirements" in e for e in errors), errors)

    def test_unresolved_test_must_name_its_unresolved_dependencies(self):
        """R-09: analysisStatus unresolved without the code that could not be read."""
        def change(data):
            next(t for t in data["tests"] if t["title"] == UNRESOLVED_TEST)["unresolvedDependencies"] = []
        errors = errors_after("test-inventory.json", change, check_tests)
        self.assertTrue(any("unresolvedDependencies" in e for e in errors), errors)


class MalformedResponseTests(unittest.TestCase):
    """R-02: a non-string candidate label crashed validation, and a stored receipt re-crashed every resume."""

    def test_non_string_labels_are_validation_errors(self):
        for bad in (["C01"], {"label": "C01"}, 1, None, True):
            with self.subTest(label=bad):
                request, outcome = check(SIGN_IN, lambda rq, rs, bad=bad: rs["candidates"][0].update(label=bad))
                self.assertFalse(outcome.valid)
                self.assertEqual(aggregate(request, outcome)["verdict"], "indeterminate")

    def test_run_with_malformed_response_completes(self):
        ws = Workspace(self)

        def script(n, request):
            if n != 1:
                return None
            response = json.loads(golden_like(request))
            response["candidates"][0]["label"] = ["C01"]
            return json.dumps(response)

        golden = ws.dir / "golden-labels.json"
        outcome = execute_run(ws.profile, run_name="r", adjudicator=ScriptedAdjudicator(golden, script))
        self.assertEqual(outcome.exit_code, EXIT_ATTENTION, outcome.message)
        first = read_json(ws.run_dir("r") / "results" / "0001.json")
        self.assertEqual(first["verdict"], "indeterminate")
        self.assertIn("invalid-response", first["reasons"])


def golden_like(request):
    return json.dumps(golden_response(request))


class ContradictionTests(unittest.TestCase):
    """R-03: a confirmed gap next to a full candidate gave covered."""

    def test_full_with_confirmed_gap_is_indeterminate(self):
        def change(rq, rs):
            rs["coverageUncertainty"] = "No candidate asserts the due date."
        request, outcome = check(BORROW, change)
        self.assertFalse(outcome.valid)
        self.assertTrue(any("contradicts the full classification" in e for e in outcome.errors), outcome.errors)
        self.assertEqual(aggregate(request, outcome)["verdict"], "indeterminate")


class CandidateViewTests(unittest.TestCase):
    """R-05: the prompt told the model to judge helpers and unresolved dependencies it was never shown."""

    def test_view_shows_helpers_and_unresolved_dependencies(self):
        request = request_for(RENEW_EXTENDS)
        view = next(c for c in request["candidates"] if c["title"] == UNRESOLVED_TEST)
        self.assertEqual(view["helpers"], ["renewAndVerify"])
        self.assertTrue(view["unresolvedDependencies"])
        self.assertEqual(request["promptVersion"], PROMPT_VERSION)
        self.assertEqual(PROMPT_VERSION, "adjudication-prompt/6")

    def test_uncertain_may_quote_an_unresolved_dependency(self):
        def change(rq, rs):
            item(rq, rs, UNRESOLVED_TEST)["testQuote"] = "renewAndVerify from package '@acme/library-test-kit'"
        request, outcome = check(RENEW_EXTENDS, change)
        self.assertTrue(outcome.valid, outcome.errors)


class _ClassCleanup:
    """Lets a Workspace created in setUpClass register its cleanup on the class."""

    def __init__(self, cls):
        self.addCleanup = cls.addClassCleanup


class EvidenceTraceabilityTests(unittest.TestCase):
    """R-06, R-07: conditional evidence and retrieval scores were not visible in results and reports."""

    @classmethod
    def setUpClass(cls):
        cls.ws = Workspace(_ClassCleanup(cls))
        golden = cls.ws.dir / "golden-labels.json"
        execute_run(cls.ws.profile, run_name="r", adjudicator=ScriptedAdjudicator(golden))
        cls.report = read_json(cls.ws.run_dir("r") / "report.json")
        cls.rows = {row["requirementId"]: row for row in cls.report["results"]}

    def test_evidence_records_execution_state(self):
        self.assertEqual([e["executionState"] for e in self.rows[LIMIT]["evidence"]], ["conditional"])
        self.assertEqual([e["executionState"] for e in self.rows[SIGN_IN]["evidence"]], ["enabled"])
        markdown = (self.ws.run_dir("r") / "report.md").read_text(encoding="utf-8")
        self.assertIn("- Evidence (full, conditional): `e2e/loans.spec.ts", markdown)

    def test_result_candidates_carry_rank_and_score(self):
        ranked = RETRIEVER.candidates(REQ_BY_ID[SIGN_IN])
        stored = self.rows[SIGN_IN]["candidates"]
        self.assertEqual([(c["rank"], c["score"]) for c in stored], [(c.rank, c.score) for c in ranked])

    def test_report_states_inventory_modes(self):
        self.assertEqual(self.report["scope"]["inventoryModes"], {"requirements": "FULL", "tests": "FULL"})
        self.assertEqual(self.report["scope"]["notes"], [])


class SampleInventoryTests(unittest.TestCase):
    """R-07: a run over a SAMPLE inventory was indistinguishable from a FULL one."""

    def test_sample_inventory_is_flagged_in_the_report(self):
        ws = Workspace(self)
        ws.edit("test-inventory.json", lambda d: d["metadata"].update(mode="SAMPLE"))
        execute_run(ws.profile, run_name="r", adjudicator=ScriptedAdjudicator(ws.dir / "golden-labels.json"))
        report = read_json(ws.run_dir("r") / "report.json")
        self.assertEqual(report["scope"]["inventoryModes"]["tests"], "SAMPLE")
        self.assertTrue(report["scope"]["notes"])
        self.assertIn("**Warning:** A SAMPLE inventory", render_markdown(report))


class DiscoveryPrecedenceTests(unittest.TestCase):
    """R-08: discovery ranked fixme above an expected failure; the agent ranks blocked first."""

    def hint(self, annotations, expected_status="passed"):
        listing = {"suites": [{"title": "a.spec.ts", "file": "a.spec.ts", "specs": [{
            "title": "t", "file": "a.spec.ts", "line": 1,
            "tests": [{"projectName": "p", "expectedStatus": expected_status,
                       "annotations": [{"type": a} for a in annotations]}]}]}]}
        return discover(listing)["tests"][0]["executionStateHint"]

    def test_precedence_matches_the_test_inventory_agent(self):
        self.assertEqual(self.hint(["fixme", "fail"]), "blocked")
        self.assertEqual(self.hint(["skip", "fail"]), "blocked")
        self.assertEqual(self.hint(["skip", "fixme"]), "fixme")
        self.assertEqual(self.hint(["fixme"], expected_status="failed"), "blocked")
        agent = (ROOT / "agents" / "test-inventory.agent.md").read_text(encoding="utf-8")
        self.assertIn("`externallySkipped`, `blocked`, `fixme`, `skip`, `conditional`, `enabled`", agent)


class RunDirectoryTests(unittest.TestCase):
    """R-10, R-11: interrupted initialization, unlocked report rendering, unchecked run names."""

    def test_interrupted_initialization_leaves_no_run_directory(self):
        ws = Workspace(self)
        golden = ws.dir / "golden-labels.json"
        real = run_module.atomic_write_json

        def failing(path, value):
            if path.name == "checkpoint.json":
                raise OSError("disk full")
            real(path, value)

        with mock.patch.object(run_module, "atomic_write_json", side_effect=failing):
            with self.assertRaises(OSError):
                execute_run(ws.profile, run_name="r", adjudicator=ScriptedAdjudicator(golden))
        self.assertFalse(ws.run_dir("r").exists())
        adjudicator = ScriptedAdjudicator(golden)
        outcome = execute_run(ws.profile, run_name="r", adjudicator=adjudicator)
        self.assertEqual(outcome.exit_code, EXIT_ATTENTION, outcome.message)
        self.assertEqual(len(adjudicator.calls), 11)
        self.assertEqual([p.name for p in (ws.dir / "runs").iterdir() if p.name.endswith(".staging")], [])

    def test_report_regeneration_respects_the_run_lock(self):
        ws = Workspace(self)
        execute_run(ws.profile, run_name="r", adjudicator=ScriptedAdjudicator(ws.dir / "golden-labels.json"))
        with RunLock(ws.dir / "runs" / ".locks" / "r.lock"):
            self.assertEqual(regenerate_report(ws.profile, "r").exit_code, EXIT_FAILURE)
        self.assertEqual(regenerate_report(ws.profile, "r").exit_code, EXIT_OK)

    def test_status_and_report_reject_unsafe_run_names(self):
        ws = Workspace(self)
        for name in ("..", "../r", "a/b", ".hidden"):
            with self.subTest(name=name):
                self.assertEqual(run_status(ws.profile, name).exit_code, EXIT_FAILURE)
                self.assertEqual(regenerate_report(ws.profile, name).exit_code, EXIT_FAILURE)


class AgentInstructionTests(unittest.TestCase):
    def test_requirements_example_follows_the_split_rule(self):
        """R-12: the worked example bundled two independent criteria, contradicting the split rule."""
        text = " ".join((ROOT / "agents" / "requirements-inventory.agent.md").read_text(encoding="utf-8").split())
        self.assertNotIn("become one requirement with both criteria", text)
        self.assertIn("become two requirements", text)

    def test_conditions_are_evaluated_for_the_record_project(self):
        """R-13: a condition that always skips the record's project must not count as conditional."""
        text = " ".join((ROOT / "agents" / "test-inventory.agent.md").read_text(encoding="utf-8").split())
        self.assertIn("certainly true for the record's project", text)


if __name__ == "__main__":
    unittest.main()
