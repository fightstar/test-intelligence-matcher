import copy
import unittest

from test_intelligence_matcher.inventory import check_requirements, check_tests, make_test_id

from .support import FIXTURE, read_json

REQS = read_json(FIXTURE / "requirements-inventory.json")
TESTS = read_json(FIXTURE / "test-inventory.json")


def req_errors(change) -> list[str]:
    data = copy.deepcopy(REQS)
    change(data)
    return check_requirements(data)[0]


def test_errors(change) -> list[str]:
    data = copy.deepcopy(TESTS)
    change(data)
    return check_tests(data)[0]


class RequirementInventoryGates(unittest.TestCase):
    def test_fixture_is_valid(self):
        errors, items, _ = check_requirements(REQS)
        self.assertEqual(errors, [])
        self.assertEqual(len(items), 11)

    def assertRejected(self, change, fragment):
        errors = req_errors(change)
        self.assertTrue(any(fragment in e for e in errors), errors)

    def test_schema_version(self):
        self.assertRejected(lambda d: d.update(schemaVersion="other/1"), "schemaVersion")

    def test_incomplete_inventory(self):
        self.assertRejected(lambda d: d["metadata"].update(complete=False), "metadata.complete")

    def test_duplicate_stable_id(self):
        self.assertRejected(lambda d: d["requirements"].append(copy.deepcopy(d["requirements"][0])), "duplicated")

    def test_declared_counts_must_match(self):
        self.assertRejected(lambda d: d["metadata"]["counts"].update(matcherEligibleRequirements=7),
                            "matcherEligibleRequirements declares 7")

    def test_manual_review_consistency(self):
        self.assertRejected(lambda d: d["requirements"][0].update(manualReview=True), "manualReview")

    def test_eligible_requires_completed(self):
        self.assertRejected(lambda d: d["requirements"][0].update(status="pending"), "requires status 'completed'")

    def test_boolean_eligibility(self):
        self.assertRejected(lambda d: d["requirements"][0].update(matcherEligible="yes"), "must be a boolean")

    def test_stable_id_grammar(self):
        self.assertRejected(lambda d: d["requirements"][0].update(stableId="LIB-2-1"), "does not match")

    def test_validation_failures_block_use(self):
        self.assertRejected(lambda d: d["diagnostics"]["validationFailures"].append("x"), "validationFailures")

    def test_unknown_issue(self):
        self.assertRejected(lambda d: d["requirements"][0].update(issueKey="LIB-999"), "not a known issue")


class TestInventoryGates(unittest.TestCase):
    def test_fixture_is_valid(self):
        errors, items, _ = check_tests(TESTS)
        self.assertEqual(errors, [])
        self.assertEqual(len(items), 10)

    def assertRejected(self, change, fragment):
        errors = test_errors(change)
        self.assertTrue(any(fragment in e for e in errors), errors)

    def test_stable_id_must_match_parts(self):
        self.assertRejected(lambda d: d["tests"][1].update(title="renamed"), "stableId must equal")

    def test_duplicate_stable_id(self):
        self.assertRejected(lambda d: d["tests"].append(copy.deepcopy(d["tests"][1])), "duplicated")

    def test_coverage_state_follows_execution_state(self):
        self.assertRejected(lambda d: d["tests"][4].update(coverageState="executable"), "requires coverageState")

    def test_eligibility_follows_category(self):
        self.assertRejected(lambda d: d["tests"][0].update(matcherEligible=True), "exactly for product tests")

    def test_pending_tests_block_use(self):
        def change(d):
            d["tests"][1]["analysisStatus"] = "pending"
        self.assertRejected(change, "declares")

    def test_count_invariants(self):
        self.assertRejected(lambda d: d["metadata"]["counts"].update(completed=11), "completed must equal")

    def test_non_portable_path(self):
        def change(d):
            t = d["tests"][1]
            t["file"] = "C:/work/e2e/login.spec.ts"
            t["stableId"] = make_test_id(t["file"], t["suitePath"], t["title"], t["project"])
        self.assertRejected(change, "relative POSIX path")

    def test_resolved_test_needs_summary(self):
        self.assertRejected(lambda d: d["tests"][1].update(summary=""), "need a summary")

    def test_unknown_execution_state(self):
        self.assertRejected(lambda d: d["tests"][1].update(executionState="flaky"), "executionState must be one of")


if __name__ == "__main__":
    unittest.main()
