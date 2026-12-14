import json
import os
import unittest
from dataclasses import replace
from unittest import mock

from test_intelligence_matcher import durability
from test_intelligence_matcher.adjudicators import AdapterError
from test_intelligence_matcher.durability import RunLock, RunLockError, atomic_write_json
from test_intelligence_matcher.run import EXIT_ATTENTION, EXIT_FAILURE, execute_run

from .support import ScriptedAdjudicator, SimulatedCrash, Workspace, read_json


class _Locked(PermissionError):
    winerror = 32


class AtomicWriteTests(unittest.TestCase):
    def test_retries_transient_lock_errors(self):
        ws = Workspace(self)
        target = ws.dir / "out.json"
        real_replace = os.replace
        failures = iter([_Locked(13, "locked"), _Locked(13, "locked")])

        def flaky(src, dst):
            error = next(failures, None)
            if error is not None:
                raise error
            real_replace(src, dst)

        with mock.patch.object(durability.os, "replace", side_effect=flaky):
            atomic_write_json(target, {"ok": True})
        self.assertEqual(read_json(target), {"ok": True})
        self.assertEqual([p.name for p in ws.dir.glob(".*.tmp")], [])

    def test_non_transient_error_is_raised(self):
        ws = Workspace(self)
        with mock.patch.object(durability.os, "replace", side_effect=PermissionError(13, "denied")):
            with self.assertRaises(PermissionError):
                atomic_write_json(ws.dir / "out.json", {})


class RunLockTests(unittest.TestCase):
    def test_second_holder_is_refused(self):
        ws = Workspace(self)
        path = ws.dir / "locks" / "r.lock"
        with RunLock(path):
            with self.assertRaises(RunLockError):
                with RunLock(path):
                    pass
        with RunLock(path):
            pass


class ResumeTests(unittest.TestCase):
    def setUp(self):
        self.ws = Workspace(self)

    def adjudicator(self, script=None, tag="default"):
        return ScriptedAdjudicator(self.ws.dir / "golden-labels.json", script, tag)

    def run_with(self, adjudicator, name="r", **kwargs):
        return execute_run(self.ws.profile, run_name=name, adjudicator=adjudicator, **kwargs)

    def checkpoint(self, name="r"):
        return read_json(self.ws.run_dir(name) / "checkpoint.json")

    def results(self, name):
        """Summary and verdict rows. The per-call audit block (attempt number, timing) is left out: a resumed
        run legitimately records a later attempt for the same verdict."""
        report = read_json(self.ws.run_dir(name) / "report.json")
        rows = [{k: v for k, v in row.items() if k != "adjudication"} for row in report["results"]]
        return report["summary"], rows

    def crash_on(self, call_number):
        def script(n, request):
            if n == call_number:
                raise SimulatedCrash()
            return None
        return script

    def test_interrupted_request_is_not_resent_without_authorization(self):
        with self.assertRaises(SimulatedCrash):
            self.run_with(self.adjudicator(self.crash_on(3)))
        entries = self.checkpoint()["entries"]
        in_flight = [rid for rid, e in entries.items() if e["state"] == "in_flight"]
        self.assertEqual(len(in_flight), 1)
        self.assertFalse((self.ws.run_dir("r") / "receipts" / "0003.json").exists())

        again = self.adjudicator()
        outcome = self.run_with(again, resume=True)
        self.assertEqual(outcome.exit_code, EXIT_FAILURE)
        self.assertIn("not resent", outcome.message)
        self.assertEqual(again.calls, [])

        retry = self.adjudicator()
        outcome = self.run_with(retry, resume=True, retry_interrupted=True)
        self.assertEqual(outcome.exit_code, EXIT_ATTENTION)  # the fixture has indeterminate verdicts
        self.assertEqual(retry.calls[0], in_flight[0])
        self.assertEqual(self.checkpoint()["entries"][in_flight[0]]["attempts"], 2)

        clean = self.run_with(self.adjudicator(), name="clean")
        self.assertEqual(clean.exit_code, EXIT_ATTENTION)
        self.assertEqual(self.results("r"), self.results("clean"))

    def test_stored_receipt_is_validated_not_resent(self):
        self.run_with(self.adjudicator())
        path = self.ws.run_dir("r") / "checkpoint.json"
        checkpoint = read_json(path)
        rid = checkpoint["order"][0]
        checkpoint["entries"][rid].update(state="in_flight", result=None)
        path.write_text(json.dumps(checkpoint), encoding="utf-8")
        (self.ws.run_dir("r") / "results" / "0001.json").unlink()

        resumed = self.adjudicator()
        outcome = self.run_with(resumed, resume=True)
        self.assertEqual(outcome.exit_code, EXIT_ATTENTION)
        self.assertEqual(resumed.calls, [])
        self.assertEqual(self.checkpoint()["entries"][rid]["state"], "done")

    def test_failure_known_not_sent_is_retried_on_resume(self):
        def script(n, request):
            if n == 2:
                raise AdapterError("connection refused before sending", request_sent=False)
            return None
        outcome = self.run_with(self.adjudicator(script))
        self.assertEqual(outcome.exit_code, EXIT_FAILURE)
        failures = list((self.ws.run_dir("r") / "failures").glob("*.json"))
        self.assertEqual(len(failures), 1)
        self.assertFalse(read_json(failures[0])["requestSent"])

        resumed = self.adjudicator()
        self.assertEqual(self.run_with(resumed, resume=True).exit_code, EXIT_ATTENTION)
        self.assertEqual(len(resumed.calls), 10)

    def test_failure_possibly_sent_needs_authorization(self):
        for sent, error in ((True, AdapterError("timeout after send", request_sent=True)),
                            (None, RuntimeError("unexpected"))):
            with self.subTest(sent=sent):
                name = f"r{sent}"

                def script(n, request, error=error):
                    if n == 1:
                        raise error
                    return None
                self.assertEqual(self.run_with(self.adjudicator(script), name=name).exit_code, EXIT_FAILURE)
                blocked = self.adjudicator()
                outcome = self.run_with(blocked, name=name, resume=True)
                self.assertEqual(outcome.exit_code, EXIT_FAILURE)
                self.assertEqual(blocked.calls, [])
                allowed = self.adjudicator()
                outcome = self.run_with(allowed, name=name, resume=True, retry_interrupted=True)
                self.assertEqual(outcome.exit_code, EXIT_ATTENTION)
                self.assertEqual(len(allowed.calls), 11)

    def test_identity_change_blocks_resume(self):
        self.run_with(self.adjudicator(), max_new=2)
        self.ws.edit("golden-labels.json", lambda d: d["approval"].update(note="changed"))
        outcome = self.run_with(self.adjudicator(), resume=True)
        self.assertEqual(outcome.exit_code, EXIT_FAILURE)
        self.assertIn("identity changed", outcome.message)
        self.assertIn("adjudicator", outcome.message)

    def test_inventory_change_blocks_resume(self):
        self.run_with(self.adjudicator(), max_new=2)
        self.ws.edit("test-inventory.json", lambda d: d["metadata"].update(note="changed"))
        outcome = self.run_with(self.adjudicator(), resume=True)
        self.assertIn("testInventorySha256", outcome.message)

    def test_existing_run_is_not_overwritten(self):
        self.run_with(self.adjudicator())
        outcome = self.run_with(self.adjudicator())
        self.assertEqual(outcome.exit_code, EXIT_FAILURE)
        self.assertIn("already exists", outcome.message)

    def test_resume_requires_existing_run(self):
        outcome = self.run_with(self.adjudicator(), name="missing", resume=True)
        self.assertEqual(outcome.exit_code, EXIT_FAILURE)

    def test_max_new_pauses_and_resume_completes(self):
        first = self.adjudicator()
        outcome = self.run_with(first, max_new=3)
        self.assertEqual(outcome.exit_code, EXIT_ATTENTION)
        self.assertIn("paused", outcome.message)
        self.assertEqual(len(first.calls), 3)
        report = read_json(self.ws.run_dir("r") / "report.json")
        self.assertFalse(report["run"]["complete"])
        self.assertEqual(report["summary"]["pending"], 8)
        second = self.adjudicator()
        self.run_with(second, resume=True)
        self.assertEqual(len(second.calls), 8)
        self.assertTrue(read_json(self.ws.run_dir("r") / "report.json")["run"]["complete"])

    def test_receipt_persisted_before_validation_and_invalid_response_is_indeterminate(self):
        def script(n, request):
            return "not json" if n == 1 else None
        self.run_with(self.adjudicator(script))
        receipt = read_json(self.ws.run_dir("r") / "receipts" / "0001.json")
        self.assertEqual(receipt["rawText"], "not json")
        result = read_json(self.ws.run_dir("r") / "results" / "0001.json")
        self.assertEqual(result["verdict"], "indeterminate")
        self.assertIn("invalid-response", result["reasons"])

    def test_incomplete_receipts_cannot_produce_a_verdict(self):
        for completion in ("truncated", "refused"):
            with self.subTest(completion=completion):
                adjudicator = self.adjudicator()
                adjudicate = adjudicator.adjudicate

                def incomplete(request):
                    return replace(adjudicate(request), completion=completion,
                                   metadata={"stopReason": completion, "requestId": "local-response",
                                             "usage": {"input_tokens": 50}})

                name = f"answer-{completion}"
                with mock.patch.object(adjudicator, "adjudicate", side_effect=incomplete):
                    self.run_with(adjudicator, name=name, max_new=1)
                report = read_json(self.ws.run_dir(name) / "report.json")
                row = report["results"][0]
                self.assertEqual(row["verdict"], "indeterminate")
                self.assertTrue(any(reason.startswith(f"response-not-complete: {completion}")
                                    for reason in row["reasons"]))
                self.assertEqual(row["adjudication"]["requestId"], "local-response")
                self.assertEqual(report["run"]["usage"]["input_tokens"], 50)

    def test_incompatible_receipt_stops_resume_without_readjudication(self):
        self.run_with(self.adjudicator(), max_new=1)
        directory = self.ws.run_dir("r")
        checkpoint = self.checkpoint()
        rid = checkpoint["order"][0]
        checkpoint["entries"][rid].update(state="in_flight", result=None)
        atomic_write_json(directory / "checkpoint.json", checkpoint)
        receipt_path = directory / "receipts" / "0001.json"
        receipt = read_json(receipt_path)
        receipt["schemaVersion"] = "receipt/1"
        atomic_write_json(receipt_path, receipt)

        resumed = self.adjudicator()
        outcome = self.run_with(resumed, resume=True)
        self.assertEqual(outcome.exit_code, EXIT_FAILURE)
        self.assertIn("incompatible run", outcome.message)
        self.assertEqual(resumed.calls, [])

    def test_profile_call_limit_caps_golden_replay(self):
        profile = self.ws.dir / "profile.toml"
        with profile.open("a", encoding="utf-8") as handle:
            handle.write("\nmax_calls_per_invocation = 2\n")
        outcome = execute_run(self.ws.profile, run_name="r", max_new=5)
        self.assertEqual(outcome.exit_code, EXIT_ATTENTION)
        self.assertIn("after 2 call(s)", outcome.message)

    def test_invalid_run_name(self):
        outcome = self.run_with(self.adjudicator(), name="../escape")
        self.assertEqual(outcome.exit_code, EXIT_FAILURE)


if __name__ == "__main__":
    unittest.main()
