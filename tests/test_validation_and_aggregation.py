import copy
import json
import unittest

from test_intelligence_matcher.adjudicators import AdapterError, GoldenReplayAdjudicator, check_golden
from test_intelligence_matcher.aggregate import aggregate
from test_intelligence_matcher.inventory import check_requirements, check_tests
from test_intelligence_matcher.prompt import build_request
from test_intelligence_matcher.retrieval import Retriever
from test_intelligence_matcher.validation import validate_response

from .support import FIXTURE, read_json, write_json

_, REQUIREMENTS, _ = check_requirements(read_json(FIXTURE / "requirements-inventory.json"))
_, TESTS, _ = check_tests(read_json(FIXTURE / "test-inventory.json"))
TESTS_BY_ID = {t.stable_id: t for t in TESTS}
REQ_BY_ID = {r.stable_id: r for r in REQUIREMENTS}
RETRIEVER = Retriever(TESTS, k1=1.5, b=0.75, top_k=20)
GOLDEN = GoldenReplayAdjudicator(FIXTURE / "golden-labels.json")

SIGN_IN = "jira:LIB-2:req:ac-1"
WRONG_PASSWORD = "jira:LIB-2:req:ac-2"
STAY_ON_SIGN_IN = "jira:LIB-2:req:ac-3"
TITLE_SEARCH = "jira:LIB-11:req:ac-1"
EMPTY_SEARCH = "jira:LIB-11:req:ac-2"
BORROW = "jira:LIB-21:req:ac-1"
RENEW_EXTENDS = "jira:LIB-22:req:ac-1"
RENEW_ONCE = "jira:LIB-22:req:ac-2"
REMINDER = "jira:LIB-31:req:desc-1"

UNRESOLVED_TEST = "renewal extends the due date"


def request_for(requirement_id: str) -> dict:
    return build_request(REQ_BY_ID[requirement_id], RETRIEVER.candidates(REQ_BY_ID[requirement_id]))


def golden_response(request: dict) -> dict:
    return json.loads(GOLDEN.adjudicate(request).raw_text)


def label_of(request: dict, test_fragment: str) -> str:
    return next(label for label, tid in request["candidateTestIds"].items() if test_fragment in tid)


def check(requirement_id: str, change=None):
    request = request_for(requirement_id)
    response = golden_response(request)
    if change:
        change(request, response)
    outcome = validate_response(request, json.dumps(response), TESTS_BY_ID)
    return request, outcome


def item(request, response, test_fragment):
    label = label_of(request, test_fragment)
    return next(c for c in response["candidates"] if c["label"] == label)


class ValidationTests(unittest.TestCase):
    def assertInvalid(self, change, fragment, requirement_id=SIGN_IN):
        request, outcome = check(requirement_id, change)
        self.assertFalse(outcome.valid)
        self.assertTrue(any(fragment in e for e in outcome.errors), outcome.errors)
        self.assertEqual(aggregate(request, outcome)["verdict"], "indeterminate")

    def test_golden_responses_are_valid_for_every_requirement(self):
        for requirement_id in REQ_BY_ID:
            _, outcome = check(requirement_id)
            self.assertTrue(outcome.valid, (requirement_id, outcome.errors))

    def test_missing_candidate_detected(self):
        self.assertInvalid(lambda rq, rs: rs["candidates"].pop(), "not classified")

    def test_duplicate_candidate_detected(self):
        self.assertInvalid(lambda rq, rs: rs["candidates"].append(copy.deepcopy(rs["candidates"][0])),
                           "more than once")

    def test_unknown_candidate_detected(self):
        def change(rq, rs):
            rs["candidates"][-1]["label"] = "C99"
        self.assertInvalid(change, "not a candidate")

    def test_unclassified_candidate_detected(self):
        def change(rq, rs):
            rs["candidates"][0]["classification"] = "maybe"
        self.assertInvalid(change, "is not allowed")

    def test_extra_key_rejected(self):
        self.assertInvalid(lambda rq, rs: rs.update(confidence=0.9), "keys mismatch")

    def test_invalid_json(self):
        request = request_for(SIGN_IN)
        outcome = validate_response(request, "{not json", TESTS_BY_ID)
        self.assertFalse(outcome.valid)

    def test_response_cannot_define_expected_outcomes(self):
        self.assertInvalid(lambda rq, rs: rs.update(expectedOutcomes=["sees the dashboard"]),
                           "must not define expectedOutcomes")

    def test_assertion_quote_must_be_verbatim(self):
        def change(rq, rs):
            item(rq, rs, "valid credentials")["outcomeEvidence"][1]["assertionQuote"] = "expect(page).toHaveURL('/home')"
        self.assertInvalid(change, "assertionQuote is not verbatim")

    def test_action_quoted_as_assertion_rejected(self):
        def change(rq, rs):
            item(rq, rs, "valid credentials")["outcomeEvidence"][0]["assertionQuote"] = "Click the Sign in button"
        self.assertInvalid(change, "assertionQuote is not verbatim from the candidate's assertions")

    def test_evidence_must_name_a_listed_outcome(self):
        def change(rq, rs):
            item(rq, rs, "valid credentials")["outcomeEvidence"][0]["outcomeId"] = "out-9"
        self.assertInvalid(change, "'out-9' is not an expected outcome of this requirement")

    def test_positive_requires_outcome_evidence(self):
        def change(rq, rs):
            item(rq, rs, "valid credentials")["outcomeEvidence"] = []
        self.assertInvalid(change, "requires outcomeEvidence")

    # Review finding: a full label on a multi-outcome requirement was backed by one quote for one outcome.
    def test_full_requires_assertion_evidence_for_every_outcome(self):
        def change(rq, rs):
            c = item(rq, rs, "borrow an available book")
            c["outcomeEvidence"] = [e for e in c["outcomeEvidence"] if e["outcomeId"] == "out-1"]
        self.assertInvalid(change, "full requires assertion evidence for every expected outcome", BORROW)

    def test_rationale_cannot_substitute_for_assertion_evidence(self):
        def change(rq, rs):
            c = item(rq, rs, "borrow an available book")
            c["outcomeEvidence"] = c["outcomeEvidence"][:1]
            c["rationale"] = "Also asserts that the due date is 14 days later."
        self.assertInvalid(change, "missing: ['out-2']", BORROW)

    def test_non_positive_must_not_carry_evidence(self):
        def change(rq, rs):
            item(rq, rs, "valid credentials").update(classification="supporting")
        self.assertInvalid(change, "'supporting' must not carry outcomeEvidence")

    def test_positive_on_skipped_test_rejected(self):
        def change(rq, rs):
            c = item(rq, rs, "without matches")
            c.update(classification="full", outcomeEvidence=[{
                "outcomeId": "out-1",
                "assertionQuote": "expect(searchPage.emptyMessage).toHaveText('No books found')"}])
        self.assertInvalid(change, "requires a resolved, executable test", EMPTY_SEARCH)

    def test_positive_on_unresolved_test_rejected(self):
        def change(rq, rs):
            c = item(rq, rs, UNRESOLVED_TEST)
            c.update(classification="partial", gaps=["x"], outcomeEvidence=[{
                "outcomeId": "out-1", "assertionQuote": "renewAndVerify"}])
        self.assertInvalid(change, "requires a resolved, executable test", RENEW_EXTENDS)

    def test_partial_needs_gaps(self):
        def change(rq, rs):
            item(rq, rs, "search by title")["gaps"] = []
        self.assertInvalid(change, "at least one gap", TITLE_SEARCH)

    def test_full_must_not_list_gaps(self):
        def change(rq, rs):
            item(rq, rs, "valid credentials")["gaps"] = ["something"]
        self.assertInvalid(change, "must not list gaps")

    def test_uncertain_requires_visible_evidence_quote(self):
        def change(rq, rs):
            item(rq, rs, UNRESOLVED_TEST)["testQuote"] = None
        self.assertInvalid(change, "uncertain requires a testQuote", RENEW_EXTENDS)

    def test_uncertain_quote_cannot_describe_unseen_code(self):
        def change(rq, rs):
            item(rq, rs, UNRESOLVED_TEST)["testQuote"] = "renewAndVerify checks the new due date"
        self.assertInvalid(change, "testQuote is not verbatim", RENEW_EXTENDS)


class AggregationTests(unittest.TestCase):
    def verdict(self, requirement_id, change=None):
        request, outcome = check(requirement_id, change)
        self.assertTrue(outcome.valid, outcome.errors)
        return aggregate(request, outcome)

    def test_full_is_covered_with_evidence_per_outcome(self):
        result = self.verdict(SIGN_IN)
        self.assertEqual(result["verdict"], "covered")
        self.assertEqual(result["expectedOutcomes"], [{"id": "out-1", "text": "is signed in"},
                                                      {"id": "out-2", "text": "sees the dashboard"}])
        self.assertEqual(result["unassertedOutcomes"], [])
        backed = [e["outcomeId"] for e in result["evidence"][0]["outcomeEvidence"]]
        self.assertEqual(backed, ["out-1", "out-2"])

    # Review finding: LIB-2 ac-2 bundled two independently testable behaviors.
    def test_split_requirements_get_independent_verdicts(self):
        self.assertEqual(self.verdict(WRONG_PASSWORD)["verdict"], "covered")
        result = self.verdict(STAY_ON_SIGN_IN)
        self.assertEqual(result["verdict"], "uncovered")
        self.assertEqual(result["unassertedOutcomes"], [{"id": "out-1", "text": "the member stays on the sign-in page"}])
        self.assertEqual({r["classification"] for r in result["related"]}, {"supporting"})

    # Review finding: "every book whose title matches" is not asserted by a single-title check.
    def test_quantified_outcome_checked_for_one_example_is_partial(self):
        result = self.verdict(TITLE_SEARCH)
        self.assertEqual(result["verdict"], "partial")
        self.assertEqual(len(result["remainingGaps"]), 1)
        self.assertIn("every book whose title matches", result["remainingGaps"][0])

    def test_partial_lists_outcomes_without_assertion_evidence(self):
        def change(rq, rs):
            c = item(rq, rs, "borrow an available book")
            c.update(classification="partial", outcomeEvidence=c["outcomeEvidence"][:1],
                     gaps=["The due date is not asserted."])
        result = self.verdict(BORROW, change)
        self.assertEqual(result["verdict"], "partial")
        self.assertEqual(result["unassertedOutcomes"], [{"id": "out-2", "text": "sets a due date 14 days later"}])

    def test_disabled_test_asserting_behavior_is_supporting_and_uncovered(self):
        result = self.verdict(EMPTY_SEARCH)
        self.assertEqual(result["verdict"], "uncovered")
        self.assertEqual([r["classification"] for r in result["related"]], ["supporting"])
        self.assertEqual(result["evidence"], [])

    def test_uncertain_on_disabled_test_does_not_make_confirmed_gap_indeterminate(self):
        def change(rq, rs):
            item(rq, rs, "without matches")["classification"] = "uncertain"
        result = self.verdict(EMPTY_SEARCH, change)
        self.assertEqual(result["verdict"], "uncovered")
        self.assertTrue(any(r.startswith("uncertain-disabled-candidate-ignored") for r in result["reasons"]))

    def test_disabled_uncertainty_does_not_hide_executable_uncertainty(self):
        def change(rq, rs):
            item(rq, rs, "renew a loan once")["classification"] = "uncertain"
        result = self.verdict(RENEW_EXTENDS, change)
        self.assertEqual(result["verdict"], "indeterminate")
        unresolved_label = label_of(request_for(RENEW_EXTENDS), UNRESOLVED_TEST)
        self.assertEqual(result["reasons"], [f"uncertain-candidate: {unresolved_label}"])

    def test_requirement_relevant_unresolved_test_is_indeterminate(self):
        for requirement_id in (RENEW_EXTENDS, RENEW_ONCE):
            with self.subTest(requirement=requirement_id):
                result = self.verdict(requirement_id)
                self.assertEqual(result["verdict"], "indeterminate")
                self.assertTrue(result["reasons"][0].startswith("uncertain-candidate"))

    def test_unrelated_unresolved_test_does_not_make_requirements_indeterminate(self):
        for requirement_id in REQ_BY_ID:
            if requirement_id in (RENEW_EXTENDS, RENEW_ONCE):
                continue
            with self.subTest(requirement=requirement_id):
                request, outcome = check(requirement_id)
                self.assertEqual(item(request, outcome.response, UNRESOLVED_TEST)["classification"], "rejected")
                self.assertNotEqual(aggregate(request, outcome)["verdict"], "indeterminate")

    def test_uncertain_candidate_is_indeterminate_even_with_full(self):
        def change(rq, rs):
            item(rq, rs, "wrong password").update(classification="uncertain",
                                                   testQuote="Fill in a registered email and a wrong password")
        self.assertEqual(self.verdict(SIGN_IN, change)["verdict"], "indeterminate")

    def test_unconfirmed_coverage_uncertainty_is_indeterminate(self):
        self.assertEqual(self.verdict(SIGN_IN, lambda rq, rs: rs.update(coverageUncertainty="Unclear."))["verdict"],
                         "indeterminate")

    def test_confirmed_gap_does_not_block(self):
        gap = "No candidate asserts that every matching book is listed."
        result = self.verdict(TITLE_SEARCH, lambda rq, rs: rs.update(coverageUncertainty=gap))
        self.assertEqual(result["verdict"], "partial")
        self.assertIn(f"confirmed-gap: {gap}", result["reasons"])

    def test_partials_never_combine_into_covered(self):
        def change(rq, rs):
            item(rq, rs, "valid credentials").update(classification="partial",
                                                      gaps=["Signed-in state is not asserted."])
        self.assertEqual(self.verdict(SIGN_IN, change)["verdict"], "partial")

    def test_requirement_without_asserting_candidate_is_uncovered(self):
        self.assertEqual(self.verdict(REMINDER)["verdict"], "uncovered")

    def test_no_candidates_is_indeterminate(self):
        request = build_request(REQ_BY_ID[SIGN_IN], [])
        self.assertEqual(aggregate(request, None)["verdict"], "indeterminate")

    def test_invalid_outcome_is_indeterminate(self):
        request, _ = check(SIGN_IN)
        self.assertEqual(aggregate(request, None)["verdict"], "indeterminate")


class GoldenLabelFileTests(unittest.TestCase):
    def test_previous_single_quote_format_is_rejected(self):
        data = read_json(FIXTURE / "golden-labels.json")
        self.assertEqual(check_golden(data), [])
        old = copy.deepcopy(data)
        for version in ("golden-labels/1", "golden-labels/2"):
            old["schemaVersion"] = version
            self.assertTrue(check_golden(old))
        data["requirements"][SIGN_IN]["expectedOutcomes"] = ["is signed in"]
        self.assertTrue(any("expectedOutcomes is not allowed" in e for e in check_golden(data)))

    def test_label_evidence_shape_is_checked(self):
        data = read_json(FIXTURE / "golden-labels.json")
        label = next(iter(data["requirements"][SIGN_IN]["labels"].values()))
        label["outcomeEvidence"] = [{"assertionQuote": "expect(page).toHaveURL('/dashboard')"}]
        self.assertTrue(any("outcomeEvidence" in e for e in check_golden(data)))

    def test_invalid_golden_file_fails_without_sending(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "golden.json"
            write_json(path, {"schemaVersion": "golden-labels/1", "requirements": {}})
            with self.assertRaises(AdapterError) as ctx:
                GoldenReplayAdjudicator(path)
            self.assertFalse(ctx.exception.request_sent)


if __name__ == "__main__":
    unittest.main()
