"""ADR-27: the supporting/rejected boundary is stated in the instructions and never changes a verdict."""

from __future__ import annotations

import json
import unittest

from test_intelligence_matcher.adjudicators import GoldenReplayAdjudicator
from test_intelligence_matcher.aggregate import aggregate
from test_intelligence_matcher.common import sha256_file
from test_intelligence_matcher.prompt import INSTRUCTIONS, PROMPT_VERSION, build_request, render_prompt
from test_intelligence_matcher.run import _NoAdjudicator, _prepare
from test_intelligence_matcher.validation import validate_response

from .support import FIXTURE, Workspace

TEXT = " ".join(INSTRUCTIONS.split())
# The approved dataset is pinned: a prompt clarification must never be absorbed by editing the labels.
# Dataset 2 (11 eligible requirements) adds LIB-31 desc-2 by owner decision (task 31); every earlier label is
# unchanged. Dataset 1 (10 requirements) is kept byte-identical in history/ for the earlier evaluations.
APPROVED = {
    "golden-labels.json": "7edf332ac4f0c5278de6a4ae9c04d8794799299b38d522f636dd0374ad29fe34",
    "expected-verdicts.json": "be6d296d51ea925cdd8e915f4a9b80395a5fc8a08bcd85c2287721557273038c",
}
DATASET_1 = {
    "requirements-inventory.json": "a9681eea89966be639dc6d393be59fbaaf81a8103a0bf0124311e6940a0cf75f",
    "golden-labels.json": "6f4acb8dbb8c02858fe5d4584a1321b26f7559e4c6e02db757499cc03765634c",
    "expected-verdicts.json": "a97bd8075c2a8233ce1e393eb55fda835e4474301410920c2496662f1131370b",
}


class InstructionTests(unittest.TestCase):
    def test_supporting_needs_relevance_to_this_requirement(self):
        self.assertIn("supporting: the test is relevant to this specific requirement (rule 8) but cannot "
                      "establish coverage", TEXT)
        self.assertIn("performs actions or establishes prerequisites directly relevant to this requirement "
                      "without asserting an expected outcome", TEXT)
        self.assertIn("rejected: the test is not relevant to this specific requirement (rule 8)", TEXT)

    def test_other_scenarios_are_rejected_unless_independently_supported(self):
        self.assertIn("A test that repeats similar actions in a different scenario, with different relevant "
                      "preconditions or a different expected behavior, is rejected unless its own evidence "
                      "independently supports this requirement", TEXT)

    def test_shared_components_or_wording_never_justify_supporting(self):
        self.assertIn("A test that only shares UI components, terminology, page objects or implementation "
                      "methods with this requirement, without evidence specific to it, is rejected", TEXT)
        self.assertIn("Shared actions or similar wording alone never justify supporting", TEXT)

    def test_disabled_tests_use_the_same_relevance_rule(self):
        self.assertIn("Classify it supporting when it is relevant to this requirement (rule 8), otherwise "
                      "rejected, and never uncertain", TEXT)

    def test_categories_are_unchanged_and_the_prompt_is_versioned(self):
        for name in ("- full:", "- partial:", "- supporting:", "- rejected:", "- uncertain:"):
            self.assertIn(name, INSTRUCTIONS)
        self.assertEqual(PROMPT_VERSION, "adjudication-prompt/6")

    def test_rendered_prompt_contains_the_rule(self):
        ws = Workspace(self)
        selection, _, retriever, _, _ = _prepare(ws.profile, None, _NoAdjudicator())
        prompt = render_prompt(build_request(selection[0], retriever.candidates(selection[0])))
        self.assertIn("8. Relevance is specific to this requirement and its scenario.", prompt)


class SemanticsTests(unittest.TestCase):
    def setUp(self):
        ws = Workspace(self)
        selection, tests, retriever, _, _ = _prepare(ws.profile, None, _NoAdjudicator())
        self.tests_by_id = {t.stable_id: t for t in tests.items}
        self.requests = [build_request(r, retriever.candidates(r)) for r in selection]
        self.golden = GoldenReplayAdjudicator(FIXTURE / "golden-labels.json")

    def verdict(self, request, raw):
        outcome = validate_response(request, raw, self.tests_by_id)
        self.assertTrue(outcome.valid, outcome.errors)
        return aggregate(request, outcome)

    def test_supporting_and_rejected_never_change_a_verdict(self):
        for request in self.requests:
            raw = self.golden.adjudicate(request).raw_text
            swapped = json.loads(raw)
            for c in swapped["candidates"]:
                if c["classification"] in ("supporting", "rejected"):
                    c["classification"] = "rejected" if c["classification"] == "supporting" else "supporting"
            with self.subTest(requirement=request["requirementId"]):
                before, after = self.verdict(request, raw), self.verdict(request, json.dumps(swapped))
                self.assertEqual(before["verdict"], after["verdict"])
                self.assertEqual(before["reasons"], after["reasons"])

    def test_supporting_and_rejected_never_carry_outcome_evidence(self):
        request = next(r for r in self.requests if r["requirementId"] == "jira:LIB-2:req:ac-1")
        response = json.loads(self.golden.adjudicate(request).raw_text)
        full = next(c for c in response["candidates"] if c["classification"] == "full")
        for classification in ("supporting", "rejected"):
            changed = json.loads(json.dumps(response))
            item = next(c for c in changed["candidates"] if c["label"] == full["label"])
            item.update(classification=classification, gaps=[])
            with self.subTest(classification=classification):
                outcome = validate_response(request, json.dumps(changed), self.tests_by_id)
                self.assertFalse(outcome.valid)
                self.assertTrue(any("must not carry outcomeEvidence" in e for e in outcome.errors))


class ApprovedDatasetTests(unittest.TestCase):
    def test_approved_labels_and_verdicts_are_unchanged(self):
        for name, sha in APPROVED.items():
            with self.subTest(file=name):
                self.assertEqual(sha256_file(FIXTURE / name), sha)

    def test_dataset_1_is_preserved_for_earlier_evaluations(self):
        for name, sha in DATASET_1.items():
            with self.subTest(file=name):
                self.assertEqual(sha256_file(FIXTURE / "history" / "dataset-1" / name), sha)

    def test_dataset_2_only_adds_lib_31_desc_2(self):
        old = json.loads((FIXTURE / "history" / "dataset-1" / "golden-labels.json").read_text(encoding="utf-8"))
        new = json.loads((FIXTURE / "golden-labels.json").read_text(encoding="utf-8"))
        added = set(new["requirements"]) - set(old["requirements"])
        self.assertEqual(added, {"jira:LIB-31:req:desc-2"})
        for rid, entry in old["requirements"].items():
            self.assertEqual(new["requirements"][rid], entry)
        old_v = json.loads((FIXTURE / "history" / "dataset-1" / "expected-verdicts.json").read_text(encoding="utf-8"))
        new_v = json.loads((FIXTURE / "expected-verdicts.json").read_text(encoding="utf-8"))
        self.assertEqual({k: v for k, v in new_v["verdicts"].items() if k in old_v["verdicts"]}, old_v["verdicts"])
        self.assertEqual(new_v["verdicts"]["jira:LIB-31:req:desc-2"], "uncovered")
        self.assertEqual(len(new_v["verdicts"]), 11)


if __name__ == "__main__":
    unittest.main()
