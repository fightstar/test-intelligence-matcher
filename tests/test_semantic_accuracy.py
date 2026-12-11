"""ADR-28: semantic accuracy corrections (prompt /6, eligibility scope, per-test preconditions).

The scenarios use the independently authored taskboard fixture (`fixtures/synthetic/taskboard/`), not the
library fixture whose results motivated the corrections. Offline tests cannot show that a model applies the
rules correctly; they show that the rules are stated, reach every prompt, and that the engine turns the
intended classifications into the intended verdicts. Semantic behavior is measured by agent evaluations
(`docs/validation/12-semantic-accuracy-corrections.md`).
"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path

from test_intelligence_matcher.adjudicators import GoldenReplayAdjudicator
from test_intelligence_matcher.aggregate import aggregate
from test_intelligence_matcher.common import sha256_file
from test_intelligence_matcher.config import load_profile
from test_intelligence_matcher.evaluation import load_expected
from test_intelligence_matcher.prompt import INSTRUCTIONS, PROMPT_VERSION, build_request, render_prompt
from test_intelligence_matcher.run import _NoAdjudicator, _prepare, execute_run
from test_intelligence_matcher.validation import validate_response

from .support import ROOT, read_json

TASKBOARD = ROOT / "fixtures" / "synthetic" / "taskboard"
TASKBOARD_APPROVED = {
    "golden-labels.json": "a9e57d1d0141cfd76c9ca5cea7edef53121bc617862b59ab8236060d44d7241f",
    "expected-verdicts.json": "f5665a618fdc46dd4cc0212594cb2b30d98b05ce6b8b0a5aae72412c5e645594",
}
TEXT = " ".join(INSTRUCTIONS.split())
REQUIREMENTS_AGENT = " ".join((ROOT / "agents" / "requirements-inventory.agent.md").read_text(encoding="utf-8").split())
TEST_AGENT = " ".join((ROOT / "agents" / "test-inventory.agent.md").read_text(encoding="utf-8").split())

PROFILE = """\
[project]
name = "Taskboard workspace"

[tests]
non_product_projects = []

[matcher]
requirements_inventory = "requirements-inventory.json"
test_inventory = "test-inventory.json"
output_dir = "runs"
golden_labels = "golden-labels.json"
"""


class TaskboardWorkspace:
    def __init__(self, case: unittest.TestCase):
        self.dir = Path(tempfile.mkdtemp(prefix="tim-taskboard-"))
        case.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        for name in ("requirements-inventory.json", "test-inventory.json", "golden-labels.json"):
            shutil.copyfile(TASKBOARD / name, self.dir / name)
        (self.dir / "profile.toml").write_text(PROFILE, encoding="utf-8")
        self.profile = load_profile(self.dir / "profile.toml")


def _test_id(title: str) -> str:
    for t in read_json(TASKBOARD / "test-inventory.json")["tests"]:
        if t["title"] == title:
            return t["stableId"]
    raise KeyError(title)


class ScenarioBase(unittest.TestCase):
    def setUp(self):
        ws = TaskboardWorkspace(self)
        selection, tests, retriever, _, _ = _prepare(ws.profile, None, _NoAdjudicator())
        self.tests_by_id = {t.stable_id: t for t in tests.items}
        self.requests = {r.stable_id: build_request(r, retriever.candidates(r)) for r in selection}
        self.golden = GoldenReplayAdjudicator(TASKBOARD / "golden-labels.json")

    def label_of(self, request: dict, title: str) -> str:
        return next(label for label, tid in request["candidateTestIds"].items() if tid == _test_id(title))

    def answer(self, request: dict, changes: dict[str, dict], uncertainty=None) -> dict:
        """A response that rejects every candidate except the ones in `changes` (label -> fields)."""
        candidates = []
        for view in request["candidates"]:
            item = {"label": view["label"], "classification": "rejected", "testQuote": None,
                    "outcomeEvidence": [], "gaps": [], "rationale": ""}
            item.update(changes.get(view["label"], {}))
            candidates.append(item)
        return {"candidates": candidates, "coverageUncertainty": uncertainty}

    def verdict(self, request: dict, response: dict) -> dict:
        outcome = validate_response(request, json.dumps(response), self.tests_by_id)
        self.assertTrue(outcome.valid, outcome.errors)
        return aggregate(request, outcome)


class QuantifiedOutcomeInstructionTests(unittest.TestCase):
    """Rule 9: full respects the complete meaning of each expected outcome."""

    def test_prompt_version(self):
        self.assertEqual(PROMPT_VERSION, "adjudication-prompt/6")

    def test_full_and_partial_refer_to_the_complete_meaning(self):
        self.assertIn("full: the test asserts every expected outcome completely, in its full meaning (rule 9)", TEXT)
        self.assertIn("not all of them or not completely (rule 9)", TEXT)

    def test_one_example_is_not_all_matching_results(self):
        self.assertIn("universal scope (all, every, or a plural that refers to the whole set", TEXT)
        self.assertIn("One example does not prove a universal or exclusive outcome", TEXT)
        self.assertIn("asserting that one known item is listed does not show that every matching item is listed",
                      TEXT)
        self.assertIn("unless the test's controlled data and assertions settle it", TEXT)

    def test_exact_and_bounded_outcomes(self):
        self.assertIn("exact values and counts, minimum and maximum limits", TEXT)
        self.assertIn("A value inside a limit does not verify the limit", TEXT)

    def test_exclusive_absence_uniqueness_and_scope(self):
        for phrase in ("exclusivity (only)", "or that other items are excluded", "absence of a behavior or result",
                       "uniqueness", "A check in a narrower or different scope verifies only that scope"):
            self.assertIn(phrase, TEXT)

    def test_partial_names_the_missing_part(self):
        self.assertIn("establishes only part of an outcome's meaning, the candidate is partial and gaps names the "
                      "missing part", TEXT)

    def test_rendered_prompt_contains_rule_9(self):
        ws = TaskboardWorkspace(self)
        selection, _, retriever, _, _ = _prepare(ws.profile, None, _NoAdjudicator())
        prompt = render_prompt(build_request(selection[0], retriever.candidates(selection[0])))
        self.assertIn("9. Judge each expected outcome by its complete meaning", prompt)


class UnresolvedHelperInstructionTests(unittest.TestCase):
    """Rule 5: relevant hidden code keeps uncertainty; unrelated hidden code is rejected."""

    def test_never_invent_hidden_behavior_in_either_direction(self):
        self.assertIn("Never infer what code that is not shown does, in either direction: do not assume it "
                      "asserts an expected outcome, and do not assume it does not", TEXT)

    def test_relevant_unresolved_helper_is_uncertain(self):
        self.assertIn("It performs or verifies the behavior this requirement is about, in this requirement's "
                      "scenario: the test is uncertain, because the hidden code may assert an expected outcome", TEXT)
        self.assertIn("A title or summary that names another result of the same behavior does not exclude this",
                      TEXT)

    def test_unrelated_unresolved_helper_is_rejected(self):
        self.assertIn("It concerns other behavior, even if the visible part of the test performs some of this "
                      "requirement's actions as setup: the test is rejected", TEXT)
        self.assertIn("Code that is not shown is never by itself a reason for uncertain", TEXT)

    def test_confirmed_gap_requires_no_uncertain_candidate(self):
        self.assertIn("no executable candidate asserts an expected outcome and no candidate is uncertain, that is "
                      "a confirmed gap", TEXT)


class ProposedScenarioTests(ScenarioBase):
    """The taskboard scenarios replay to their owner-approved verdicts through the unchanged engine."""

    def test_golden_replay_reproduces_the_proposed_verdicts(self):
        ws = TaskboardWorkspace(self)
        execute_run(ws.profile, run_name="golden")
        report = read_json(ws.dir / "runs" / "golden" / "report.json")
        expected = read_json(TASKBOARD / "expected-verdicts.json")
        self.assertEqual({r["requirementId"]: r["verdict"] for r in report["results"]}, expected["verdicts"])
        for row in report["results"]:
            self.assertEqual(row["validationErrors"], [], row["requirementId"])

    def test_dataset_is_approved_and_pinned(self):
        # Approved by the project owner on 2026-12-09 (REVIEW.md); pinned so a later change is deliberate.
        for name, sha in TASKBOARD_APPROVED.items():
            with self.subTest(file=name):
                self.assertEqual(read_json(TASKBOARD / name)["approval"]["status"], "approved")
                self.assertEqual(sha256_file(TASKBOARD / name), sha)
        self.assertEqual(len(load_expected(TASKBOARD / "expected-verdicts.json")), 7)

    def test_review_decisions(self):
        digest = next(r for r in read_json(TASKBOARD / "requirements-inventory.json")["requirements"]
                      if r["stableId"] == "jira:TB-17:req:desc-1")
        self.assertEqual(digest["expectedOutcomes"][0]["text"], "Every Monday, each board member receives a digest email")
        self.assertIn("Every Monday", digest["expectedOutcomes"][0]["sourceQuote"])
        tag = next(r for r in read_json(TASKBOARD / "requirements-inventory.json")["requirements"]
                   if r["stableId"] == "jira:TB-2:req:ac-1")
        self.assertEqual([o["id"] for o in tag["expectedOutcomes"]], ["out-1"])
        page = (TASKBOARD / "playwright" / "pages" / "board-page.ts").read_text(encoding="utf-8")
        self.assertIn("this.columns = page.getByTestId('column-title');", page)

    def test_one_matching_example_versus_all_matching_results(self):
        request = self.requests["jira:TB-2:req:ac-1"]
        c = self.label_of(request, "tag search finds a tagged task")
        evidence = [{"outcomeId": "out-1", "assertionQuote": "expect(boardPage.results).toContainText('Pay invoices')"}]
        quote = "boardPage.searchTag('finance'): fill the searchbox 'Tag' and press Enter"
        partial = self.verdict(request, self.answer(request, {c: {
            "classification": "partial", "testQuote": quote, "outcomeEvidence": evidence,
            "gaps": ["one tagged task, not every task with the tag"]}}))
        self.assertEqual(partial["verdict"], "partial")
        # The engine cannot judge sufficiency: a full claim with a verbatim quote is accepted, so the
        # instruction (rule 9) is the only safeguard. This pins that fact so it stays documented.
        full = self.verdict(request, self.answer(request, {c: {
            "classification": "full", "testQuote": quote, "outcomeEvidence": evidence}}))
        self.assertEqual(full["verdict"], "covered")

    def test_controlled_data_can_establish_a_universal_and_exclusive_outcome(self):
        labels = read_json(TASKBOARD / "golden-labels.json")["requirements"]["jira:TB-5:req:ac-1"]["labels"]
        fresh = labels[_test_id("overdue filter on a fresh board")]
        self.assertEqual(fresh["classification"], "full")
        self.assertEqual(labels[_test_id("overdue filter hides a future task")]["classification"], "partial")
        test = next(t for t in read_json(TASKBOARD / "test-inventory.json")["tests"]
                    if t["stableId"] == _test_id("overdue filter on a fresh board"))
        self.assertTrue(any("emptyBoard" in s for s in test["steps"]))

    def test_exact_and_bounded_outcomes(self):
        labels = read_json(TASKBOARD / "golden-labels.json")["requirements"]
        limit = labels["jira:TB-8:req:ac-1"]["labels"]
        # Owner decision 2026-12-09: a different scenario below the limit is not relevant (rule 8).
        self.assertEqual(limit[_test_id("add members to a board")]["classification"], "rejected")
        self.assertEqual(limit[_test_id("member limit message")]["classification"], "partial")
        columns = labels["jira:TB-8:req:ac-2"]["labels"]
        self.assertEqual(columns[_test_id("new board shows the default columns")]["classification"], "full")
        self.assertEqual(columns[_test_id("new board has a Done column")]["classification"], "partial")

    def test_relevant_unresolved_helper_keeps_the_verdict_indeterminate(self):
        request = self.requests["jira:TB-14:req:ac-1"]
        c = self.label_of(request, "completing a task moves it to Done")
        quote = "completeAndVerify(page, 'Write report'): external helper from '@acme/taskboard-kit'; its steps are unknown"
        result = self.verdict(request, self.answer(
            request, {c: {"classification": "uncertain", "testQuote": quote}},
            uncertainty="No candidate asserts the completion date."))
        self.assertEqual(result["verdict"], "indeterminate")
        rejected = self.verdict(request, self.answer(request, {}, uncertainty="No candidate asserts the completion date."))
        self.assertEqual(rejected["verdict"], "uncovered")

    def test_uncertain_helper_needs_quoted_visible_evidence(self):
        request = self.requests["jira:TB-14:req:ac-1"]
        c = self.label_of(request, "completing a task moves it to Done")
        outcome = validate_response(request, json.dumps(self.answer(request, {c: {"classification": "uncertain"}})),
                                    self.tests_by_id)
        self.assertFalse(outcome.valid)

    def test_unrelated_unresolved_helper_does_not_block_a_confirmed_gap(self):
        request = self.requests["jira:TB-17:req:desc-1"]
        response = json.loads(self.golden.adjudicate(request).raw_text)
        export = self.label_of(request, "export the board as CSV")
        complete = self.label_of(request, "completing a task moves it to Done")
        by_label = {c["label"]: c for c in response["candidates"]}
        self.assertEqual(by_label[export]["classification"], "rejected")
        self.assertEqual(by_label[complete]["classification"], "rejected")
        self.assertEqual(self.verdict(request, response)["verdict"], "uncovered")


class EligibilityTests(ScenarioBase):
    def test_instruction_ties_eligibility_to_the_configured_scope(self):
        self.assertIn("`matcherEligible` follows the analysis scope configured in the profile", REQUIREMENTS_AGENT)
        for phrase in ("the result is not visible in the user interface", "the test corpus has no test for it",
                       "verifying it may need another testing technique",
                       "it never by itself makes a requirement ineligible"):
            self.assertIn(phrase, REQUIREMENTS_AGENT)
        self.assertNotIn("only for completed, testable product behavior", REQUIREMENTS_AGENT)

    def test_requirement_without_any_test_stays_eligible_and_is_reported(self):
        digest = next(r for r in read_json(TASKBOARD / "requirements-inventory.json")["requirements"]
                      if r["stableId"] == "jira:TB-17:req:desc-1")
        self.assertTrue(digest["matcherEligible"])
        self.assertTrue(digest["manualReview"])
        self.assertIn("jira:TB-17:req:desc-1", self.requests)
        response = json.loads(self.golden.adjudicate(self.requests["jira:TB-17:req:desc-1"]).raw_text)
        self.assertTrue(all(c["classification"] == "rejected" for c in response["candidates"]))


class PreconditionTests(unittest.TestCase):
    def test_instruction_requires_per_test_preconditions_from_used_values(self):
        self.assertIn("Preconditions are per test", TEST_AGENT)
        self.assertIn("each account, credential, record, name or identifier it refers to but does not create "
                      "itself must exist in the state the scenario needs", TEST_AGENT)
        self.assertIn("A precondition recorded for another test in the same file does not count", TEST_AGENT)
        self.assertIn("every account, record or value a test relies on without creating it appears in that test's "
                      "`preconditions`", TEST_AGENT)

    def test_reference_inventory_records_data_the_test_does_not_create(self):
        viewer = next(t for t in read_json(TASKBOARD / "test-inventory.json")["tests"]
                      if t["title"] == "viewer cannot edit a task")
        self.assertTrue(any("'Quarterly plan'" in p and "does not create" in p for p in viewer["preconditions"]))
        self.assertTrue(any("viewer" in p and ".auth/viewer.json" in p for p in viewer["preconditions"]))


class TaskboardFixtureIntegrityTests(unittest.TestCase):
    def test_inventory_lines_and_assertions_match_the_source(self):
        for t in read_json(TASKBOARD / "test-inventory.json")["tests"]:
            source = (TASKBOARD / "playwright" / t["file"]).read_text(encoding="utf-8")
            lines = source.splitlines()
            with self.subTest(test=t["title"]):
                self.assertRegex(lines[t["line"] - 1], r"\btest\('" + re.escape(t["title"]) + "'")
                for assertion in t["assertions"]:
                    self.assertIn(f"await {assertion};", source)

    def test_unresolved_helpers_come_from_an_unavailable_package(self):
        source = (TASKBOARD / "playwright" / "e2e" / "tasks.spec.ts").read_text(encoding="utf-8")
        self.assertIn("from '@acme/taskboard-kit'", source)
        self.assertFalse((TASKBOARD / "playwright" / "node_modules").exists())


if __name__ == "__main__":
    unittest.main()
