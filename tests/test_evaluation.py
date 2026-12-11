"""Evaluation of a finished run against approved expected verdicts (provider-neutral, sends nothing)."""

from __future__ import annotations

import json
import unittest
from unittest import mock

from test_intelligence_matcher.common import sha256_file
from test_intelligence_matcher.evaluation import EvaluationError, build_evaluation, evaluate_run, load_expected
from test_intelligence_matcher.run import EXIT_FAILURE, EXIT_OK, execute_run

from .support import FIXTURE, Workspace, read_json, write_json

EXPECTED_PATH = FIXTURE / "expected-verdicts.json"
EXPECTED = read_json(EXPECTED_PATH)["verdicts"]


def fake_report(actual: dict, *, usage=None, extra_rows=()) -> dict:
    rows = []
    for rid, verdict in actual.items():
        if verdict in ("pending", "failed"):
            rows.append({"requirementId": rid, "verdict": None, "state": verdict})
        else:
            reasons = ["invalid-response", "candidates[0] bad"] if verdict == "invalid" else [f"{verdict}-reason"]
            rows.append({"requirementId": rid, "verdict": "indeterminate" if verdict == "invalid" else verdict,
                         "reasons": reasons, "validationErrors": ["candidates[0] bad"] if verdict == "invalid" else [],
                         "candidates": []})
    rows.extend(extra_rows)
    return {"run": {"name": "r", "identityDigest": "0" * 64, "adapter": "anthropic", "configuredModel": "m",
                    "complete": False, "adjudicatorAttempts": 9,
                    "usage": usage or {"responses": 2, "input_tokens": 3_000_000, "output_tokens": 500_000,
                                       "cache_creation_input_tokens": 0, "cache_read_input_tokens": 10,
                                       "durationMs": 9000, "rateLimitRetries": 1, "notComplete": 1,
                                       "models": ["m-snapshot"]}},
            "results": rows}


class MetricTests(unittest.TestCase):
    def setUp(self):
        self.expected = {"a": "covered", "b": "covered", "c": "uncovered", "d": "partial", "e": "uncovered",
                         "f": "indeterminate", "g": "covered", "h": "partial"}
        self.actual = {"a": "covered", "b": "uncovered", "c": "covered", "d": "covered", "e": "partial",
                       "f": "indeterminate", "g": "invalid", "h": "pending"}
        self.ev = build_evaluation(fake_report(self.actual), self.expected)

    def ids(self, key):
        return [i["requirementId"] for i in self.ev[key]]

    def test_accuracy_and_confusion_matrix(self):
        self.assertEqual(self.ev["accuracy"], round(2 / 8, 4))
        self.assertEqual(self.ev["requirements"]["decided"], 7)
        self.assertEqual(self.ev["accuracyOfDecided"], round(2 / 7, 4))
        m = self.ev["confusionMatrix"]["matrix"]
        self.assertEqual(m["covered"], {"covered": 1, "partial": 0, "uncovered": 1, "indeterminate": 1,
                                        "pending": 0, "failed": 0, "notRun": 0})
        self.assertEqual(m["partial"]["covered"], 1)
        self.assertEqual(m["partial"]["pending"], 1)
        self.assertEqual(sum(sum(r.values()) for r in m.values()), 8)

    def test_discrepancy_lists(self):
        self.assertEqual(self.ids("falseCovered"), ["c", "d"])
        self.assertEqual(self.ids("falseUncovered"), ["b"])
        self.assertEqual(self.ids("partialDiscrepancies"), ["d", "e"])
        self.assertEqual(self.ids("indeterminate"), ["f", "g"])
        self.assertEqual([i["expectedIndeterminate"] for i in self.ev["indeterminate"]], [True, False])
        self.assertEqual(self.ids("notDecided"), ["h"])
        self.assertEqual(self.ev["evidenceValidationFailures"], [{"requirementId": "g",
                                                                  "errors": ["candidates[0] bad"]}])

    def test_missing_and_unexpected_requirements(self):
        ev = build_evaluation(fake_report({"a": "covered", "z": "covered"}), {"a": "covered", "b": "partial"})
        self.assertEqual(ev["confusionMatrix"]["matrix"]["partial"]["notRun"], 1)
        self.assertEqual(ev["requirements"]["notExpected"], ["z"])

    def test_usage_duration_and_cost(self):
        self.assertIsNone(self.ev["cost"])
        u = self.ev["usage"]
        self.assertEqual((u["input_tokens"], u["output_tokens"], u["totalTokens"]), (3_000_000, 500_000, 3_500_010))
        self.assertEqual((u["responses"], u["attempts"], u["responsesNotComplete"]), (2, 9, 1))
        self.assertEqual(self.ev["duration"]["providerMsPerResponse"], 4500)
        ev = build_evaluation(fake_report(self.actual), self.expected, prices={"input": 2.0, "output": 10.0})
        self.assertEqual(ev["cost"]["estimatedUsd"], 11.0)
        self.assertEqual(ev["cost"]["unpricedTokens"], ["cache_read_input_tokens"])
        ev = build_evaluation(fake_report(self.actual), self.expected,
                              prices={"input": 2.0, "output": 10.0, "cacheRead": 1.0})
        self.assertEqual(ev["cost"]["estimatedUsd"], 11.00001)

    def test_candidate_agreement_is_post_hoc(self):
        golden = {"requirements": {"a": {"labels": {"t1": {"classification": "full"},
                                                    "t2": {"classification": "supporting"}}}}}
        row = {"requirementId": "a", "verdict": "covered", "reasons": [], "candidates": [
            {"testId": "t1", "classification": "partial"}, {"testId": "t2", "classification": "supporting"},
            {"testId": "t3", "classification": "rejected"}, {"testId": "t4", "classification": None}]}
        report = fake_report({})
        report["results"] = [row]
        ev = build_evaluation(report, {"a": "covered"}, golden=golden)
        agreement = ev["candidateAgreement"]
        self.assertEqual(agreement["classified"], 3)
        self.assertEqual(agreement["agreement"], round(2 / 3, 4))
        self.assertEqual(agreement["matrix"]["full"]["partial"], 1)
        self.assertEqual(agreement["positiveDisagreements"],
                         [{"requirementId": "a", "testId": "t1", "golden": "full", "actual": "partial"}])


class ExpectedFileTests(unittest.TestCase):
    def test_expected_verdicts_must_be_approved_and_well_formed(self):
        ws = Workspace(self)
        cases = {
            "unapproved": lambda d: d["approval"].update(status="draft"),
            "schema": lambda d: d.update(schemaVersion="expected-verdicts/0"),
            "verdict": lambda d: d["verdicts"].update({"x": "mostly"}),
        }
        for name, change in cases.items():
            data = read_json(EXPECTED_PATH)
            change(data)
            path = ws.dir / f"{name}.json"
            write_json(path, data)
            with self.subTest(case=name), self.assertRaises(EvaluationError):
                load_expected(path)
        self.assertEqual(load_expected(EXPECTED_PATH), EXPECTED)


class WorkflowTests(unittest.TestCase):
    def test_golden_replay_run_evaluates_to_full_agreement(self):
        ws = Workspace(self)
        execute_run(ws.profile, run_name="g")
        before = {p: sha256_file(p) for p in (EXPECTED_PATH, ws.dir / "golden-labels.json")}
        outcome = evaluate_run(ws.profile, "g", EXPECTED_PATH, golden_path=ws.dir / "golden-labels.json",
                               prices={"input": 1.0, "output": 1.0})
        self.assertEqual(outcome.exit_code, EXIT_OK, outcome.message)
        ev = read_json(ws.run_dir("g") / "evaluation.json")
        self.assertEqual(ev["accuracy"], 1.0)
        self.assertEqual(ev["falseCovered"] + ev["falseUncovered"] + ev["partialDiscrepancies"], [])
        self.assertEqual(ev["candidateAgreement"]["agreement"], 1.0)
        self.assertEqual(ev["cost"]["estimatedUsd"], 0.0)
        self.assertEqual(ev["inputs"]["expectedVerdictsSha256"], sha256_file(EXPECTED_PATH))
        self.assertIn("Confusion matrix", (ws.run_dir("g") / "evaluation.md").read_text(encoding="utf-8"))
        self.assertEqual(before, {p: sha256_file(p) for p in before})

    def test_evaluation_sends_nothing_and_needs_no_credentials(self):
        ws = Workspace(self)
        execute_run(ws.profile, run_name="g")
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("network")), \
                mock.patch.dict("os.environ", {}, clear=True):
            outcome = evaluate_run(ws.profile, "g", EXPECTED_PATH)
        self.assertEqual(outcome.exit_code, EXIT_OK)

    def test_unknown_run_and_negative_prices_fail(self):
        ws = Workspace(self)
        self.assertEqual(evaluate_run(ws.profile, "missing", EXPECTED_PATH).exit_code, EXIT_FAILURE)
        execute_run(ws.profile, run_name="g")
        self.assertEqual(evaluate_run(ws.profile, "g", EXPECTED_PATH, prices={"input": -1}).exit_code,
                         EXIT_FAILURE)
        self.assertEqual(evaluate_run(ws.profile, "../g", EXPECTED_PATH).exit_code, EXIT_FAILURE)

    def test_evaluation_json_is_serializable_and_reports_static_scope(self):
        ws = Workspace(self)
        execute_run(ws.profile, run_name="g")
        evaluate_run(ws.profile, "g", EXPECTED_PATH)
        text = (ws.run_dir("g") / "evaluation.md").read_text(encoding="utf-8")
        self.assertIn("Static evidence only", text)
        json.dumps(read_json(ws.run_dir("g") / "evaluation.json"))


if __name__ == "__main__":
    unittest.main()
