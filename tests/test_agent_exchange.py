"""Agent-based adjudication through files (ADR-26): export, submit, validate, resume. Sends nothing."""

from __future__ import annotations

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from test_intelligence_matcher.adjudicators import GoldenReplayAdjudicator
from test_intelligence_matcher.agent_exchange import (AgentExchangeAdjudicator, list_pending, requests_dir,
                                                      responses_dir, submit_response)
from test_intelligence_matcher.cli import main
from test_intelligence_matcher.config import load_profile
from test_intelligence_matcher.evaluation import evaluate_run
from test_intelligence_matcher.prompt import build_request, render_prompt
from test_intelligence_matcher.run import (EXIT_ATTENTION, EXIT_FAILURE, EXIT_OK, _NoAdjudicator, _prepare,
                                           execute_run)

from .support import FIXTURE, SimulatedCrash, Workspace, read_json, write_json

EXPECTED_PATH = FIXTURE / "expected-verdicts.json"
EXPECTED = read_json(EXPECTED_PATH)["verdicts"]
GOLDEN = GoldenReplayAdjudicator(FIXTURE / "golden-labels.json")

AGENT_PROFILE = """\
[project]
name = "Agent exchange test workspace"

[tests]
non_product_projects = ["setup"]

[matcher]
requirements_inventory = "requirements-inventory.json"
test_inventory = "test-inventory.json"
output_dir = "runs"
adapter = "agent"
"""


class AgentHarness:
    def __init__(self, case: unittest.TestCase):
        self.case = case
        self.ws = Workspace(case)
        self.path = self.ws.dir / "agent.toml"
        self.path.write_text(AGENT_PROFILE, encoding="utf-8")
        self.profile = load_profile(self.path)
        selection, _, retriever, _, _ = _prepare(self.profile, None, _NoAdjudicator())
        self.requests = {r.stable_id: build_request(r, retriever.candidates(r)) for r in selection}
        self.order = [r.stable_id for r in selection]

    def run(self, name="a", **kwargs):
        return execute_run(self.profile, run_name=name, **kwargs)

    def answer_file(self, rid: str, text: str | None = None) -> Path:
        path = self.ws.dir / f"answer-{self.order.index(rid)}.json"
        path.write_text(GOLDEN.adjudicate(self.requests[rid]).raw_text if text is None else text, encoding="utf-8")
        return path

    def submit(self, rid: str, text: str | None = None, name="a", agent="test-agent/model-x"):
        return submit_response(self.profile, name, rid, self.answer_file(rid, text), agent)

    def checkpoint(self, name="a"):
        return read_json(self.ws.run_dir(name) / "checkpoint.json")

    def result(self, rid: str, name="a"):
        entry = self.checkpoint(name)["entries"][rid]
        return read_json(self.ws.run_dir(name) / "results" / entry["result"])


class RequestGenerationTests(unittest.TestCase):
    def test_run_exports_every_prompt_and_answers_nothing(self):
        h = AgentHarness(self)
        outcome = h.run()
        self.assertEqual(outcome.exit_code, EXIT_ATTENTION, outcome.message)
        self.assertIn("awaiting agent responses for 11 requirement(s)", outcome.message)
        folder = requests_dir(h.ws.run_dir("a"))
        for i, rid in enumerate(h.order, start=1):
            meta = read_json(folder / f"{i:04d}.json")
            self.assertEqual(meta["requirementId"], rid)
            prompt = (folder / meta["promptFile"]).read_text(encoding="utf-8")
            self.assertEqual(prompt, render_prompt(h.requests[rid]))
            for leaked in ("golden", "expectedVerdict", "approvedBy", *h.requests[rid]["candidateTestIds"].values()):
                self.assertNotIn(leaked, prompt)
        cp = h.checkpoint()
        self.assertEqual({e["state"] for e in cp["entries"].values()}, {"pending"})
        self.assertEqual(sum(e["attempts"] for e in cp["entries"].values()), 0)
        self.assertFalse((h.ws.run_dir("a") / "receipts").exists())

    def test_pending_lists_prompts_in_run_order(self):
        h = AgentHarness(self)
        h.run()
        outcome = list_pending(h.profile, "a")
        self.assertEqual(outcome.exit_code, EXIT_OK)
        lines = outcome.message.splitlines()
        self.assertEqual([line.split("\t")[0] for line in lines[:-1]], h.order)
        self.assertTrue(all(Path(line.split("\t")[1]).is_file() for line in lines[:-1]))
        self.assertEqual(lines[-1], "11 request(s) awaiting a response")

    def test_rerun_does_not_rewrite_exported_prompts(self):
        h = AgentHarness(self)
        h.run()
        prompt = requests_dir(h.ws.run_dir("a")) / "0001.prompt.md"
        before = prompt.stat().st_mtime_ns
        self.assertEqual(h.run(resume=True).exit_code, EXIT_ATTENTION)
        self.assertEqual(prompt.stat().st_mtime_ns, before)


class SubmissionTests(unittest.TestCase):
    def test_golden_answers_through_files_reproduce_the_approved_verdicts(self):
        h = AgentHarness(self)
        h.run()
        for rid in h.order:
            outcome = h.submit(rid)
            self.assertEqual(outcome.exit_code, EXIT_OK, outcome.message)
        outcome = h.run(resume=True)
        self.assertIn(outcome.exit_code, (EXIT_OK, EXIT_ATTENTION), outcome.message)
        self.assertIn("complete", outcome.message)
        for rid in h.order:
            result = h.result(rid)
            self.assertEqual(result["verdict"], EXPECTED[rid], rid)
            self.assertEqual(result["validationErrors"], [])
            self.assertEqual(result["adjudication"]["adapter"], "agent")
            self.assertEqual(result["adjudication"]["model"], "test-agent/model-x")
            self.assertEqual(result["adjudication"]["attempt"], 1)
        receipt = read_json(h.ws.run_dir("a") / "receipts" / "0001.json")
        self.assertTrue(receipt["metadata"]["modelSelfReported"])
        self.assertEqual(evaluate_run(h.profile, "a", EXPECTED_PATH).exit_code, EXIT_OK)
        self.assertEqual(read_json(h.ws.run_dir("a") / "evaluation.json")["accuracy"], 1.0)

    def test_agent_results_equal_golden_replay_results(self):
        h = AgentHarness(self)
        golden_outcome = execute_run(h.ws.profile, run_name="g")
        self.assertIn(golden_outcome.exit_code, (EXIT_OK, EXIT_ATTENTION), golden_outcome.message)
        h.run()
        for rid in h.order:
            h.submit(rid)
        h.run(resume=True)
        golden_cp = read_json(h.ws.run_dir("g") / "checkpoint.json")
        for rid in h.order:
            golden = read_json(h.ws.run_dir("g") / "results" / golden_cp["entries"][rid]["result"])
            agent = h.result(rid)
            for doc in (golden, agent):
                doc.pop("adjudication")
            self.assertEqual(agent, golden, rid)

    def test_second_submission_is_refused_before_and_after_validation(self):
        h = AgentHarness(self)
        h.run()
        rid = h.order[0]
        self.assertEqual(h.submit(rid).exit_code, EXIT_OK)
        again = h.submit(rid)
        self.assertEqual(again.exit_code, EXIT_FAILURE)
        self.assertIn("already submitted", again.message)
        h.run(resume=True)
        after = h.submit(rid)
        self.assertEqual(after.exit_code, EXIT_FAILURE)
        self.assertIn("already adjudicated", after.message)

    def test_text_that_is_not_a_json_object_is_refused_and_not_stored(self):
        h = AgentHarness(self)
        h.run()
        rid = h.order[0]
        golden = GOLDEN.adjudicate(h.requests[rid]).raw_text
        for text in (f"```json\n{golden}\n```", "Here is my answer: " + golden, "[]", ""):
            outcome = h.submit(rid, text)
            self.assertEqual(outcome.exit_code, EXIT_FAILURE, text[:20])
            self.assertIn("not stored", outcome.message)
        self.assertFalse((responses_dir(h.ws.run_dir("a")) / "0001.json").exists())
        self.assertEqual(h.submit(rid).exit_code, EXIT_OK)

    def test_contract_violation_is_stored_validated_and_final(self):
        h = AgentHarness(self)
        h.run()
        rid = h.order[0]
        response = json.loads(GOLDEN.adjudicate(h.requests[rid]).raw_text)
        response["candidates"] = response["candidates"][1:]
        self.assertEqual(h.submit(rid, json.dumps(response)).exit_code, EXIT_OK)
        h.run(resume=True)
        result = h.result(rid)
        self.assertEqual(result["verdict"], "indeterminate")
        self.assertIn("invalid-response", result["reasons"])
        self.assertTrue(any("candidates not classified" in e for e in result["validationErrors"]))
        self.assertEqual(h.submit(rid).exit_code, EXIT_FAILURE)

    def test_fabricated_assertion_quote_fails_deterministic_evidence_validation(self):
        h = AgentHarness(self)
        h.run()
        rid = next(r for r in h.order if EXPECTED[r] == "covered")
        response = json.loads(GOLDEN.adjudicate(h.requests[rid]).raw_text)
        full = next(c for c in response["candidates"] if c["classification"] == "full")
        full["outcomeEvidence"][0]["assertionQuote"] = "expect(everything).toBeVerified()"
        h.submit(rid, json.dumps(response))
        h.run(resume=True)
        result = h.result(rid)
        self.assertEqual(result["verdict"], "indeterminate")
        self.assertTrue(any("not verbatim" in e for e in result["validationErrors"]))

    def test_agent_cannot_assign_a_verdict(self):
        h = AgentHarness(self)
        h.run()
        rid = h.order[0]
        response = json.loads(GOLDEN.adjudicate(h.requests[rid]).raw_text)
        response["verdict"] = "covered"
        for c in response["candidates"]:
            c.update(classification="rejected", testQuote=None, outcomeEvidence=[], gaps=[])
        h.submit(rid, json.dumps(response))
        h.run(resume=True)
        self.assertEqual(h.result(rid)["verdict"], "indeterminate")


class LifecycleTests(unittest.TestCase):
    def test_missing_responses_leave_requirements_pending(self):
        h = AgentHarness(self)
        h.run()
        for rid in h.order[:3]:
            h.submit(rid)
        outcome = h.run(resume=True)
        self.assertEqual(outcome.exit_code, EXIT_ATTENTION)
        self.assertIn("awaiting agent responses for 8 requirement(s)", outcome.message)
        states = [h.checkpoint()["entries"][rid]["state"] for rid in h.order]
        self.assertEqual(states, ["done"] * 3 + ["pending"] * 8)
        listed = list_pending(h.profile, "a").message.splitlines()[:-1]
        self.assertEqual([line.split("\t")[0] for line in listed], h.order[3:])

    def test_interrupted_call_is_repeated_without_retry_flag(self):
        h = AgentHarness(self)
        h.run()
        h.submit(h.order[0])

        class Crashing(AgentExchangeAdjudicator):
            def adjudicate(self, request):
                raise SimulatedCrash()

        with self.assertRaises(SimulatedCrash):
            h.run(resume=True, adjudicator=Crashing())
        entry = h.checkpoint()["entries"][h.order[0]]
        self.assertEqual((entry["state"], entry["attempts"]), ("in_flight", 1))
        outcome = h.run(resume=True)
        self.assertEqual(outcome.exit_code, EXIT_ATTENTION, outcome.message)
        entry = h.checkpoint()["entries"][h.order[0]]
        self.assertEqual((entry["state"], entry["attempts"]), ("done", 2))
        self.assertEqual(h.result(h.order[0])["verdict"], EXPECTED[h.order[0]])

    def test_interrupted_call_without_a_response_returns_to_pending(self):
        h = AgentHarness(self)
        h.run()
        cp = h.checkpoint()
        cp["entries"][h.order[0]].update(state="in_flight", attempts=1)
        write_json(h.ws.run_dir("a") / "checkpoint.json", cp)
        self.assertEqual(h.run(resume=True).exit_code, EXIT_ATTENTION)
        entry = h.checkpoint()["entries"][h.order[0]]
        self.assertEqual((entry["state"], entry["attempts"]), ("pending", 1))

    def test_stored_receipt_is_validated_and_not_reread(self):
        h = AgentHarness(self)
        h.run()
        rid = h.order[0]
        h.submit(rid)
        h.run(resume=True, requirement_ids=None)
        cp = h.checkpoint()
        entry = cp["entries"][rid]
        (h.ws.run_dir("a") / "results" / entry["result"]).unlink()
        entry.update(state="in_flight", result=None)
        write_json(h.ws.run_dir("a") / "checkpoint.json", cp)
        (responses_dir(h.ws.run_dir("a")) / "0001.json").unlink()
        h.run(resume=True)
        self.assertEqual(h.result(rid)["verdict"], EXPECTED[rid])
        self.assertEqual(h.checkpoint()["entries"][rid]["attempts"], 1)

    def test_response_for_another_request_is_not_used(self):
        h = AgentHarness(self)
        h.run()
        h.submit(h.order[0])
        path = responses_dir(h.ws.run_dir("a")) / "0001.json"
        doc = read_json(path)
        doc["requestDigest"] = "0" * 64
        write_json(path, doc)
        outcome = h.run(resume=True)
        self.assertEqual(outcome.exit_code, EXIT_FAILURE)
        self.assertIn("digest mismatch", outcome.message)
        entry = h.checkpoint()["entries"][h.order[0]]
        self.assertEqual((entry["state"], entry["failureSent"]), ("failed", False))

    def test_submit_needs_an_existing_agent_run_and_a_known_requirement(self):
        h = AgentHarness(self)
        rid = h.order[0]
        self.assertIn("start it with `run` first", h.submit(rid).message)
        execute_run(h.ws.profile, run_name="g")
        self.assertIn("does not use the agent adapter", h.submit(rid, name="g").message)
        h.run()
        unknown = submit_response(h.profile, "a", "jira:NOPE-1:req:ac-1", h.answer_file(rid), None)
        self.assertIn("is not part of run", unknown.message)
        self.assertEqual(h.submit(rid, agent=" ").exit_code, EXIT_FAILURE)
        self.assertEqual(h.submit(rid, name="../a").exit_code, EXIT_FAILURE)

    def test_agent_adapter_is_not_live(self):
        h = AgentHarness(self)
        outcome = h.run(live=True)
        self.assertEqual(outcome.exit_code, EXIT_FAILURE)
        self.assertIn("is not a live adapter", outcome.message)
        self.assertFalse(h.ws.run_dir("a").exists())

    def test_command_line_workflow(self):
        h = AgentHarness(self)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(main(["run", "--profile", str(h.path), "--run-name", "c"]), EXIT_ATTENTION)
            self.assertEqual(main(["pending", "--profile", str(h.path), "--run-name", "c"]), EXIT_OK)
            for rid in h.order:
                code = main(["submit", "--profile", str(h.path), "--run-name", "c", "--requirement", rid,
                             "--response", str(h.answer_file(rid)), "--agent", "cli-agent"])
                self.assertEqual(code, EXIT_OK, err.getvalue())
            self.assertIn(main(["run", "--profile", str(h.path), "--run-name", "c", "--resume"]),
                          (EXIT_OK, EXIT_ATTENTION))
        self.assertIn("11 request(s) awaiting a response", out.getvalue())
        report = read_json(h.ws.run_dir("c") / "report.json")
        self.assertTrue(report["run"]["complete"])
        self.assertEqual({r["requirementId"]: r["verdict"] for r in report["results"]}, EXPECTED)


if __name__ == "__main__":
    unittest.main()
