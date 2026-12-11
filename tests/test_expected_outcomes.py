"""ADR-23: expected outcomes are owned by the requirements inventory (review finding R-04).

docs/validation/07-inventory-owned-expected-outcomes.md
"""

import copy
import json
import unittest

from test_intelligence_matcher.adjudicators import AdapterError, GoldenReplayAdjudicator
from test_intelligence_matcher.aggregate import aggregate
from test_intelligence_matcher.inventory import check_requirements, load_requirements
from test_intelligence_matcher.prompt import RESPONSE_SCHEMA, render_prompt
from test_intelligence_matcher.run import EXIT_ATTENTION, EXIT_FAILURE, execute_run, regenerate_report
from test_intelligence_matcher.validation import validate_response

from .support import FIXTURE, ScriptedAdjudicator, Workspace, read_json, write_json
from .test_validation_and_aggregation import BORROW, TESTS_BY_ID, check, golden_response, item, request_for

REQUIREMENTS = read_json(FIXTURE / "requirements-inventory.json")


def requirement_errors(change, requirement_id=BORROW):
    data = copy.deepcopy(REQUIREMENTS)
    record = next(r for r in data["requirements"] if r["stableId"] == requirement_id)
    change(record)
    return check_requirements(data)[0]


def borrow(rq, rs):
    return item(rq, rs, "borrow an available book")


class AdjudicationCannotChangeOutcomesTests(unittest.TestCase):
    def assertRejected(self, change, fragment, requirement_id=BORROW):
        request, outcome = check(requirement_id, change)
        self.assertFalse(outcome.valid)
        self.assertTrue(any(fragment in e for e in outcome.errors), outcome.errors)
        self.assertEqual(aggregate(request, outcome)["verdict"], "indeterminate")

    def test_outcomes_shown_to_the_model_come_from_the_inventory(self):
        request = request_for(BORROW)
        self.assertEqual(request["requirement"]["expectedOutcomes"],
                         [{"id": "out-1", "text": "marks it 'On loan'"},
                          {"id": "out-2", "text": "sets a due date 14 days later"}])
        prompt = render_prompt(request)
        self.assertIn('"id": "out-2"', prompt)
        self.assertNotIn("outcomeStatus", prompt)
        self.assertNotIn("expectedOutcomes", RESPONSE_SCHEMA["properties"])
        for view in request["candidates"]:
            self.assertNotIn("expectedOutcomes", view)  # the test-level summaries are named differently

    def test_full_omitting_one_expected_outcome_is_rejected(self):
        """The R-04 scenario: evidence for out-1 only can no longer make the requirement covered."""
        def change(rq, rs):
            borrow(rq, rs)["outcomeEvidence"] = borrow(rq, rs)["outcomeEvidence"][:1]
        self.assertRejected(change, "full requires assertion evidence for every expected outcome (missing: ['out-2'])")

    def test_full_with_subset_and_rationale_claim_is_rejected(self):
        def change(rq, rs):
            c = borrow(rq, rs)
            c["outcomeEvidence"] = c["outcomeEvidence"][1:]
            c["rationale"] = "The status is obviously checked as well."
        self.assertRejected(change, "missing: ['out-1']")

    def test_response_adding_an_outcome_list_is_rejected(self):
        def change(rq, rs):
            rs["expectedOutcomes"] = [{"id": "out-1", "text": "marks it 'On loan'"}]
        self.assertRejected(change, "must not define expectedOutcomes")

    def test_invented_outcome_identifier_is_rejected(self):
        def change(rq, rs):
            borrow(rq, rs)["outcomeEvidence"].append(
                {"outcomeId": "out-3", "assertionQuote": "expect(bookPage.status).toHaveText('On loan')"})
        self.assertRejected(change, "'out-3' is not an expected outcome")

    def test_unknown_outcome_identifiers_are_rejected(self):
        for bad in ("out-0", "o1", "OUT-1", "marks it 'On loan'", "", 1, None, ["out-1"]):
            with self.subTest(outcome_id=bad):
                def change(rq, rs, bad=bad):
                    borrow(rq, rs)["outcomeEvidence"][0]["outcomeId"] = bad
                self.assertRejected(change, "is not an expected outcome")

    def test_outcome_text_in_place_of_identifier_is_rejected(self):
        def change(rq, rs):
            evidence = borrow(rq, rs)["outcomeEvidence"][0]
            evidence["outcome"] = evidence.pop("outcomeId")
        self.assertRejected(change, "must be an object with keys ['assertionQuote', 'outcomeId']")

    def test_duplicate_outcome_identifier_is_rejected(self):
        def change(rq, rs):
            c = borrow(rq, rs)
            c["outcomeEvidence"][1]["outcomeId"] = "out-1"
        self.assertRejected(change, "'out-1' is referenced more than once")

    def test_valid_full_coverage(self):
        request, outcome = check(BORROW)
        self.assertTrue(outcome.valid, outcome.errors)
        result = aggregate(request, outcome)
        self.assertEqual(result["verdict"], "covered")
        self.assertEqual(result["unassertedOutcomes"], [])

    def test_valid_partial_coverage(self):
        def change(rq, rs):
            c = borrow(rq, rs)
            c.update(classification="partial", outcomeEvidence=c["outcomeEvidence"][:1],
                     gaps=["The due date is not asserted."])
        request, outcome = check(BORROW, change)
        self.assertTrue(outcome.valid, outcome.errors)
        result = aggregate(request, outcome)
        self.assertEqual(result["verdict"], "partial")
        self.assertEqual(result["unassertedOutcomes"], [{"id": "out-2", "text": "sets a due date 14 days later"}])


class InventoryOutcomeContractTests(unittest.TestCase):
    def assertError(self, change, fragment, requirement_id=BORROW):
        errors = requirement_errors(change, requirement_id)
        self.assertTrue(any(fragment in e for e in errors), errors)

    def test_fixture_outcomes_are_valid_and_loaded(self):
        self.assertEqual(check_requirements(REQUIREMENTS)[0], [])
        req = next(r for r in load_requirements(FIXTURE / "requirements-inventory.json").items
                   if r.stable_id == BORROW)
        self.assertEqual([(o.id, o.source_quote) for o in req.expected_outcomes],
                         [("out-1", "the book shows 'On loan'"), ("out-2", "the due date is 14 days later")])
        self.assertTrue(req.outcomes_confirmed)

    def test_missing_fields_are_rejected(self):
        for name in ("expectedOutcomes", "outcomeStatus", "outcomeIssues"):
            with self.subTest(field=name):
                self.assertError(lambda r, name=name: r.pop(name), f".{name}")

    def test_complete_status_requires_outcomes(self):
        self.assertError(lambda r: r.update(expectedOutcomes=[]), "requires at least one expected outcome")

    def test_duplicate_outcome_ids_are_rejected(self):
        self.assertError(lambda r: r["expectedOutcomes"][1].update(id="out-1"), "'out-1' is duplicated")

    def test_invalid_outcome_definitions_are_rejected(self):
        cases = {
            "id must match": lambda r: r["expectedOutcomes"][0].update(id="1"),
            "text must be a non-empty string": lambda r: r["expectedOutcomes"][0].update(text="  "),
            "text is not verbatim from the requirement": lambda r: r["expectedOutcomes"][0].update(
                text="shows the loan in the history"),
            "sourceQuote is not verbatim": lambda r: r["expectedOutcomes"][0].update(sourceQuote="marked as lent"),
            "sourceQuote must be a non-empty string": lambda r: r["expectedOutcomes"][0].update(sourceQuote=""),
            "must be an object with keys": lambda r: r["expectedOutcomes"][0].update(note="x"),
            "text is duplicated": lambda r: r["expectedOutcomes"][1].update(text="marks it 'On loan'"),
            "expectedOutcomes must be an array": lambda r: r.update(expectedOutcomes="marks it 'On loan'"),
        }
        for fragment, change in cases.items():
            with self.subTest(case=fragment):
                self.assertError(change, fragment)

    def test_unconfirmed_status_must_be_explained_and_reviewed(self):
        self.assertError(lambda r: r.update(outcomeStatus="incomplete"), "requires outcomeIssues")
        self.assertError(lambda r: r.update(outcomeStatus="ambiguous", outcomeIssues=["Two readings."]),
                         "requires manualReview")
        self.assertError(lambda r: r.update(outcomeStatus="missing", outcomeIssues=["No result stated."],
                                            manualReview=True, manualReviewReasons=["No result stated."]),
                         "'missing' must not list expected outcomes")
        self.assertError(lambda r: r.update(outcomeIssues=["x"]), "'complete' must not list outcomeIssues")
        self.assertError(lambda r: r.update(outcomeStatus="unknown"), "outcomeStatus must be one of")

    def test_superseded_inventory_format_fails_explicitly(self):
        data = copy.deepcopy(REQUIREMENTS)
        data["schemaVersion"] = "requirements-inventory/1"
        errors = check_requirements(data)[0]
        self.assertTrue(any("'requirements-inventory/1' is no longer supported" in e for e in errors), errors)


def mark_unconfirmed(status, outcomes=None):
    def change(data):
        record = next(r for r in data["requirements"] if r["stableId"] == BORROW)
        record.update(outcomeStatus=status, outcomeIssues=[f"Outcomes are {status} in the source."],
                      manualReview=True, manualReviewReasons=["Expected outcomes need a decision."])
        if outcomes is not None:
            record["expectedOutcomes"] = outcomes
    return change


class UnconfirmedOutcomesNeverCoveredTests(unittest.TestCase):
    """A requirement whose outcomes are missing or unresolved is never covered and is never sent."""

    def test_unconfirmed_outcomes_are_indeterminate_without_a_call(self):
        for status, outcomes in (("incomplete", None), ("ambiguous", None), ("missing", [])):
            with self.subTest(status=status):
                ws = Workspace(self)
                ws.edit("requirements-inventory.json", mark_unconfirmed(status, outcomes))
                adjudicator = ScriptedAdjudicator(ws.dir / "golden-labels.json")
                outcome = execute_run(ws.profile, run_name="r", adjudicator=adjudicator)
                self.assertEqual(outcome.exit_code, EXIT_ATTENTION, outcome.message)
                self.assertNotIn(BORROW, adjudicator.calls)
                self.assertEqual(len(adjudicator.calls), 10)
                row = next(r for r in read_json(ws.run_dir("r") / "report.json")["results"]
                           if r["requirementId"] == BORROW)
                self.assertEqual(row["verdict"], "indeterminate")
                self.assertTrue(row["reasons"][0].startswith(f"expected-outcomes-not-confirmed: {status}"))
                self.assertEqual(row["outcomeStatus"], status)
                markdown = (ws.run_dir("r") / "report.md").read_text(encoding="utf-8")
                self.assertIn(f"Expected outcomes not confirmed in the requirements inventory: {status}", markdown)

    def test_full_response_for_unconfirmed_outcomes_is_never_accepted(self):
        request = request_for(BORROW)
        raw = json.dumps(golden_response(request))
        for status in ("incomplete", "ambiguous", "missing"):
            with self.subTest(status=status):
                unconfirmed = dict(request, outcomeStatus=status, outcomeIssues=["x"])
                outcome = validate_response(unconfirmed, raw, TESTS_BY_ID)
                self.assertFalse(outcome.valid)
                self.assertEqual(aggregate(unconfirmed, outcome)["verdict"], "indeterminate")
        no_outcomes = copy.deepcopy(request)
        no_outcomes["requirement"]["expectedOutcomes"] = []
        self.assertFalse(validate_response(no_outcomes, raw, TESTS_BY_ID).valid)
        self.assertEqual(aggregate(no_outcomes, None)["verdict"], "indeterminate")


class ContractCompatibilityTests(unittest.TestCase):
    def test_superseded_inventory_stops_a_run_before_any_call(self):
        ws = Workspace(self)
        ws.edit("requirements-inventory.json", lambda d: d.update(schemaVersion="requirements-inventory/1"))
        adjudicator = ScriptedAdjudicator(ws.dir / "golden-labels.json")
        outcome = execute_run(ws.profile, run_name="r", adjudicator=adjudicator)
        self.assertEqual(outcome.exit_code, EXIT_FAILURE)
        self.assertIn("no longer supported", outcome.message)
        self.assertEqual(adjudicator.calls, [])
        self.assertFalse(ws.run_dir("r").exists())

    def test_superseded_golden_labels_fail_without_sending(self):
        ws = Workspace(self)
        ws.edit("golden-labels.json", lambda d: d.update(schemaVersion="golden-labels/2"))
        with self.assertRaises(AdapterError) as ctx:
            GoldenReplayAdjudicator(ws.dir / "golden-labels.json")
        self.assertFalse(ctx.exception.request_sent)

    def test_run_from_an_older_contract_cannot_be_resumed(self):
        ws = Workspace(self)
        golden = ws.dir / "golden-labels.json"
        execute_run(ws.profile, run_name="r", adjudicator=ScriptedAdjudicator(golden), max_new=2)
        path = ws.run_dir("r") / "identity.json"
        stored = read_json(path)
        stored["identity"]["contracts"]["requirementsInventory"] = "requirements-inventory/1"
        stored["identity"]["promptVersion"] = "adjudication-prompt/3"
        stored["identityDigest"] = "0" * 64
        write_json(path, stored)
        adjudicator = ScriptedAdjudicator(golden)
        outcome = execute_run(ws.profile, run_name="r", adjudicator=adjudicator, resume=True)
        self.assertEqual(outcome.exit_code, EXIT_FAILURE)
        self.assertIn("identity changed", outcome.message)
        self.assertIn("contracts", outcome.message)
        self.assertIn("promptVersion", outcome.message)
        self.assertEqual(adjudicator.calls, [])

    def test_changed_outcome_list_blocks_resume(self):
        ws = Workspace(self)
        golden = ws.dir / "golden-labels.json"
        execute_run(ws.profile, run_name="r", adjudicator=ScriptedAdjudicator(golden), max_new=2)
        ws.edit("requirements-inventory.json", mark_unconfirmed("incomplete"))
        outcome = execute_run(ws.profile, run_name="r", adjudicator=ScriptedAdjudicator(golden), resume=True)
        self.assertEqual(outcome.exit_code, EXIT_FAILURE)
        self.assertIn("requirementsInventorySha256", outcome.message)

    def test_old_results_and_checkpoints_are_refused_explicitly(self):
        ws = Workspace(self)
        execute_run(ws.profile, run_name="r", adjudicator=ScriptedAdjudicator(ws.dir / "golden-labels.json"))
        result_path = ws.run_dir("r") / "results" / "0001.json"
        result = read_json(result_path)
        write_json(result_path, dict(result, schemaVersion="result/2"))
        outcome = regenerate_report(ws.profile, "r")
        self.assertEqual(outcome.exit_code, EXIT_FAILURE)
        self.assertIn("incompatible run", outcome.message)
        self.assertIn("result/2", outcome.message)

        write_json(result_path, result)
        checkpoint_path = ws.run_dir("r") / "checkpoint.json"
        write_json(checkpoint_path, dict(read_json(checkpoint_path), schemaVersion="checkpoint/0"))
        outcome = regenerate_report(ws.profile, "r")
        self.assertEqual(outcome.exit_code, EXIT_FAILURE)
        self.assertIn("checkpoint/0", outcome.message)


if __name__ == "__main__":
    unittest.main()
