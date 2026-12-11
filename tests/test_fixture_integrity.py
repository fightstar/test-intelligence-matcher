"""Regression tests for defects found in the human review of the synthetic golden dataset."""

import re
import unittest
from collections import Counter

from test_intelligence_matcher.prompt import INSTRUCTIONS

from .support import FIXTURE, read_json

PLAYWRIGHT = FIXTURE / "playwright"
REQS = read_json(FIXTURE / "requirements-inventory.json")["requirements"]
TESTS = read_json(FIXTURE / "test-inventory.json")["tests"]
GOLDEN = read_json(FIXTURE / "golden-labels.json")
EXPECTED = read_json(FIXTURE / "expected-verdicts.json")


def test_record(title: str) -> dict:
    return next(t for t in TESTS if t["title"] == title)


class RequirementSplitTests(unittest.TestCase):
    """Separate acceptance criteria that can pass or fail independently are separate requirements."""

    def test_each_acceptance_criterion_is_its_own_requirement(self):
        for req in REQS:
            with self.subTest(requirement=req["stableId"]):
                self.assertLessEqual(len(req["acceptanceCriteria"]), 1)
                if req["acceptanceCriteria"]:
                    self.assertEqual(req["acceptanceCriteria"], [req["sourceQuote"]])

    def test_source_locations_are_not_shared(self):
        keys = Counter((r["issueKey"], r["sourceLocator"]["field"], r["sourceLocator"]["index"]) for r in REQS)
        self.assertEqual([k for k, n in keys.items() if n > 1], [])

    def test_previously_bundled_requirements_are_split(self):
        ids = {r["stableId"] for r in REQS}
        for split in (("jira:LIB-2:req:ac-2", "jira:LIB-2:req:ac-3"), ("jira:LIB-22:req:ac-1", "jira:LIB-22:req:ac-2")):
            self.assertTrue(set(split) <= ids, split)

    def test_original_title_search_requirement_is_preserved(self):
        req = next(r for r in REQS if r["stableId"] == "jira:LIB-11:req:ac-1")
        self.assertEqual(req["statement"], "Searching the catalog by title lists every book whose title matches.")


class AuthenticationPreconditionTests(unittest.TestCase):
    """The sign-in tests must not inherit the authenticated project storage state."""

    def test_login_spec_starts_signed_out(self):
        source = (PLAYWRIGHT / "e2e" / "login.spec.ts").read_text(encoding="utf-8")
        self.assertRegex(source, r"test\.use\(\{\s*storageState:\s*\{\s*cookies:\s*\[\],\s*origins:\s*\[\]\s*\}\s*\}\)")

    def test_valid_sign_in_asserts_signed_out_start_and_signed_in_member(self):
        record = test_record("member signs in with valid credentials")
        source = (PLAYWRIGHT / "e2e" / "login.spec.ts").read_text(encoding="utf-8")
        for assertion in ("expect(page).toHaveURL('/sign-in')",
                          "expect(dashboardPage.signedInAs).toHaveText('member@example.invalid')"):
            self.assertIn(assertion, record["assertions"])
            self.assertIn(assertion, source)
        self.assertLess(source.index("toHaveURL('/sign-in')"), source.index("loginPage.signIn("))

    def test_inventory_records_session_preconditions(self):
        for record in TESTS:
            if record["category"] != "product":
                continue
            with self.subTest(test=record["title"]):
                text = " ".join(record["preconditions"])
                if record["file"] == "e2e/login.spec.ts":
                    self.assertIn("without a signed-in session", text)
                else:
                    self.assertIn("storage state", text)

    def test_inventory_lines_match_source(self):
        for record in TESTS:
            lines = (PLAYWRIGHT / record["file"]).read_text(encoding="utf-8").splitlines()
            with self.subTest(test=record["title"]):
                self.assertIn(f"'{record['title']}'", lines[record["line"] - 1])


class DateHelperTests(unittest.TestCase):
    def test_due_date_uses_local_calendar_date(self):
        source = (PLAYWRIGHT / "helpers" / "dates.ts").read_text(encoding="utf-8")
        code = "\n".join(line for line in source.splitlines() if not line.lstrip().startswith("//"))
        self.assertNotRegex(code, r"toISOString|toJSON|getUTC")
        for getter in ("getFullYear()", "getMonth()", "getDate()"):
            self.assertIn(getter, code)


class AdjudicationInstructionTests(unittest.TestCase):
    """The rules the engine relies on must stay in the instructions. Line wrapping does not matter."""

    TEXT = " ".join(INSTRUCTIONS.split())

    def test_disabled_tests_never_establish_coverage(self):
        self.assertIn("never establishes coverage, whatever it asserts", self.TEXT)
        self.assertIn("and never uncertain", self.TEXT)
        self.assertIn("A disabled test is not a reason for coverageUncertainty", self.TEXT)
        self.assertIn("even if a disabled candidate asserts it", self.TEXT)

    def test_unresolved_code_rules(self):
        self.assertIn("Never infer what code that is not shown does", self.TEXT)
        self.assertIn("the test is rejected. Code that is not shown is never by itself a reason for uncertain",
                      self.TEXT)

    def test_rationale_is_not_evidence(self):
        self.assertIn("titles and rationale text never justify", self.TEXT)
        self.assertIn("full needs an entry for every expected outcome", self.TEXT)

    def test_confirmed_gap_never_accompanies_full(self):
        self.assertIn("Never write it when a candidate is full", self.TEXT)


class GoldenDatasetTests(unittest.TestCase):
    def test_labels_cover_every_eligible_requirement(self):
        eligible = {r["stableId"] for r in REQS if r["matcherEligible"]}
        self.assertEqual(set(GOLDEN["requirements"]), eligible)
        self.assertEqual(set(EXPECTED["verdicts"]), eligible)

    def test_summary_matches_verdicts(self):
        counts = Counter(EXPECTED["verdicts"].values())
        summary = EXPECTED["summary"]
        self.assertEqual(summary["requirements"], len(EXPECTED["verdicts"]))
        for verdict in ("covered", "partial", "uncovered", "indeterminate"):
            self.assertEqual(summary[verdict], counts[verdict], verdict)

    def test_disabled_tests_are_never_labelled_uncertain_or_positive(self):
        disabled = {t["stableId"] for t in TESTS if t["coverageState"] != "executable"}
        for rid, entry in GOLDEN["requirements"].items():
            for tid, label in entry["labels"].items():
                if tid in disabled:
                    with self.subTest(requirement=rid, test=tid):
                        self.assertIn(label["classification"], ("supporting", "rejected"))

    def test_uncertain_labels_quote_visible_evidence(self):
        for rid, entry in GOLDEN["requirements"].items():
            for tid, label in entry["labels"].items():
                if label["classification"] == "uncertain":
                    record = next(t for t in TESTS if t["stableId"] == tid)
                    visible = [record["title"], *record["steps"], *record["assertions"]]
                    self.assertTrue(any(label["testQuote"] in v for v in visible), (rid, tid))

    def test_every_labelled_test_is_a_retrieval_candidate(self):
        """The replay adapter silently ignores a label for a test outside the candidate list.

        That would hide a retrieval regression behind an unchanged expected verdict.
        """
        from test_intelligence_matcher.config import load_profile
        from test_intelligence_matcher.inventory import load_requirements, load_tests
        from test_intelligence_matcher.retrieval import Retriever

        m = load_profile(FIXTURE / "profile.toml").matcher
        retriever = Retriever(load_tests(m.test_inventory).items, k1=m.k1, b=m.b, top_k=m.top_k)
        for requirement in load_requirements(m.requirements_inventory).items:
            candidates = {c.test.stable_id for c in retriever.candidates(requirement)}
            labelled = set(GOLDEN["requirements"][requirement.stable_id]["labels"])
            with self.subTest(requirement=requirement.stable_id):
                self.assertLessEqual(labelled, candidates)

    def test_label_evidence_references_inventory_outcomes(self):
        """ADR-23: labels reference the requirement's outcome IDs; full labels reference every one."""
        outcomes = {r["stableId"]: [o["id"] for o in r["expectedOutcomes"]] for r in REQS}
        for rid, entry in GOLDEN["requirements"].items():
            self.assertNotIn("expectedOutcomes", entry)
            for tid, label in entry["labels"].items():
                used = [e["outcomeId"] for e in label["outcomeEvidence"]]
                with self.subTest(requirement=rid, test=tid):
                    self.assertLessEqual(set(used), set(outcomes[rid]))
                    self.assertEqual(len(used), len(set(used)))
                    if label["classification"] == "full":
                        self.assertEqual(sorted(used), sorted(outcomes[rid]))

    def test_inventory_outcomes_are_confirmed_and_traceable(self):
        for req in REQS:
            with self.subTest(requirement=req["stableId"]):
                self.assertEqual(req["outcomeStatus"], "complete")
                self.assertEqual([o["id"] for o in req["expectedOutcomes"]],
                                 [f"out-{i}" for i in range(1, len(req["expectedOutcomes"]) + 1)])
                for outcome in req["expectedOutcomes"]:
                    self.assertIn(outcome["sourceQuote"], req["sourceQuote"])

    def test_sign_in_outcome_is_stated_by_the_source(self):
        """An action ("valid credentials are submitted") is not evidence of its result (signed in)."""
        req = next(r for r in REQS if r["stableId"] == "jira:LIB-2:req:ac-1")
        quotes = {o["id"]: o["sourceQuote"] for o in req["expectedOutcomes"]}
        self.assertEqual(quotes, {"out-1": "the member is signed in", "out-2": "the dashboard is shown"})
        self.assertEqual(req["acceptanceCriteria"], [req["sourceQuote"]])

    def test_labels_and_verdicts_are_human_approved(self):
        for document in (GOLDEN, EXPECTED):
            approval = document["approval"]
            self.assertEqual(approval["status"], "approved")
            self.assertEqual(approval["approvedBy"], "project owner")
            self.assertEqual(approval["date"], "2026-12-08")


if __name__ == "__main__":
    unittest.main()
