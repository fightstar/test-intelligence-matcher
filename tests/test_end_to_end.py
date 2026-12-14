import contextlib
import io
import unittest

from test_intelligence_matcher.cli import main
from test_intelligence_matcher.run import EXIT_ATTENTION, EXIT_FAILURE, EXIT_OK, execute_run

from .support import FIXTURE, Workspace, read_json

EXPECTED = read_json(FIXTURE / "expected-verdicts.json")


def cli(*args) -> tuple[int, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(args))
    return code, out.getvalue() + err.getvalue()


class GoldenRunTests(unittest.TestCase):
    def test_verdicts_match_expected(self):
        ws = Workspace(self)
        outcome = execute_run(ws.profile, run_name="golden")
        self.assertEqual(outcome.exit_code, EXPECTED["exitCode"])
        report = read_json(ws.run_dir("golden") / "report.json")
        self.assertEqual({r["requirementId"]: r["verdict"] for r in report["results"]}, EXPECTED["verdicts"])
        self.assertEqual(report["summary"], EXPECTED["summary"])
        self.assertTrue(report["scope"]["staticEvidenceOnly"])
        for row in report["results"]:
            self.assertEqual(row["validationErrors"], [], row["requirementId"])

    def test_reports_are_reproducible(self):
        ws = Workspace(self)
        execute_run(ws.profile, run_name="a")
        execute_run(ws.profile, run_name="b")
        a = read_json(ws.run_dir("a") / "report.json")
        b = read_json(ws.run_dir("b") / "report.json")
        a["run"]["name"] = b["run"]["name"] = "x"
        self.assertEqual(a, b)

    def test_report_contains_no_absolute_paths(self):
        ws = Workspace(self)
        execute_run(ws.profile, run_name="p")
        for name in ("report.json", "report.md"):
            text = (ws.run_dir("p") / name).read_text(encoding="utf-8")
            self.assertNotIn(str(ws.dir), text)
            self.assertNotIn(ws.dir.as_posix(), text)

    def test_requirement_selection(self):
        ws = Workspace(self)
        outcome = execute_run(ws.profile, run_name="one", requirement_ids=["jira:LIB-2:req:ac-1"])
        self.assertEqual(outcome.exit_code, EXIT_OK)
        unknown = execute_run(ws.profile, run_name="unknown", requirement_ids=["jira:LIB-99:req:ac-1"])
        self.assertEqual(unknown.exit_code, EXIT_FAILURE)

        def exclude(d):
            next(r for r in d["requirements"] if r["stableId"] == "jira:LIB-31:req:desc-2")["matcherEligible"] = False
            d["metadata"]["counts"]["matcherEligibleRequirements"] = 10
        ws.edit("requirements-inventory.json", exclude)
        bad = execute_run(ws.profile, run_name="bad", requirement_ids=["jira:LIB-31:req:desc-2"])
        self.assertEqual(bad.exit_code, EXIT_FAILURE)

    def test_golden_labels_reference_known_ids(self):
        labels = read_json(FIXTURE / "golden-labels.json")["requirements"]
        test_ids = {t["stableId"] for t in read_json(FIXTURE / "test-inventory.json")["tests"]}
        self.assertEqual(set(labels), set(EXPECTED["verdicts"]))
        for entry in labels.values():
            self.assertTrue(set(entry["labels"]) <= test_ids)

    def test_invalid_inventory_stops_before_any_call(self):
        ws = Workspace(self)
        ws.edit("test-inventory.json", lambda d: d["metadata"].update(complete=False))
        outcome = execute_run(ws.profile, run_name="x")
        self.assertEqual(outcome.exit_code, EXIT_FAILURE)
        self.assertFalse(ws.run_dir("x").exists())


class CliTests(unittest.TestCase):
    def test_validate_commands(self):
        self.assertEqual(cli("validate-requirements", str(FIXTURE / "requirements-inventory.json"))[0], EXIT_OK)
        self.assertEqual(cli("validate-tests", str(FIXTURE / "test-inventory.json"))[0], EXIT_OK)
        self.assertEqual(cli("validate-tests", str(FIXTURE / "requirements-inventory.json"))[0], EXIT_FAILURE)

    def test_run_status_report_cycle(self):
        ws = Workspace(self)
        profile = str(ws.dir / "profile.toml")
        code, text = cli("run", "--profile", profile, "--run-name", "c", "--max-new", "2")
        self.assertEqual(code, EXIT_ATTENTION)
        code, text = cli("status", "--profile", profile, "--run-name", "c")
        self.assertEqual(code, EXIT_OK)
        self.assertIn("done 2", text)
        self.assertIn("pending 9", text)
        code, _ = cli("run", "--profile", profile, "--run-name", "c", "--resume")
        self.assertEqual(code, EXIT_ATTENTION)
        code, text = cli("report", "--profile", profile, "--run-name", "c")
        self.assertEqual(code, EXIT_OK)
        self.assertIn("complete: True", text)

    def test_retrieve_dry_run_never_overwrites(self):
        ws = Workspace(self)
        profile = str(ws.dir / "profile.toml")
        out = ws.dir / "rankings.json"
        self.assertEqual(cli("retrieve", "--profile", profile, "--out", str(out))[0], EXIT_OK)
        data = read_json(out)
        self.assertEqual(len(data["requirements"]), 11)
        self.assertEqual(len(data["requirements"][0]["candidates"]), 10)
        self.assertEqual(cli("retrieve", "--profile", profile, "--out", str(out))[0], EXIT_FAILURE)
        self.assertFalse((ws.dir / "runs").exists())

    def test_bad_profile(self):
        ws = Workspace(self)
        (ws.dir / "profile.toml").write_text("[matcher]\nadapter = 'unsupported'\n", encoding="utf-8")
        code, text = cli("status", "--profile", str(ws.dir / "profile.toml"), "--run-name", "x")
        self.assertEqual(code, EXIT_FAILURE)
        self.assertIn("profile error", text)


if __name__ == "__main__":
    unittest.main()
