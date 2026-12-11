import copy
import unittest

from test_intelligence_matcher.discovery import discover

from .support import FIXTURE, read_json

LIST_JSON = read_json(FIXTURE / "playwright-list.json")
INVENTORY = read_json(FIXTURE / "test-inventory.json")


def run(data=None, **kwargs):
    return discover(data or LIST_JSON, non_product_projects=("setup",), **kwargs)


class DiscoveryTests(unittest.TestCase):
    def test_counts_and_categories(self):
        manifest = run()
        self.assertEqual(manifest["counts"], {"discovered": 11, "product": 10, "nonProduct": 1, "excluded": 0})
        self.assertEqual(manifest["issues"], [])

    def test_stable_ids_and_lines_match_inventory(self):
        manifest = run()
        found = {t["stableId"]: t["line"] for t in manifest["tests"]}
        expected = {t["stableId"]: t["line"] for t in INVENTORY["tests"]}
        self.assertEqual(found, expected)

    def test_static_execution_hints(self):
        hints = {t["title"]: t["executionStateHint"] for t in run()["tests"]}
        self.assertEqual(hints["search without matches shows a hint"], "skip")
        self.assertEqual(hints["renew a loan once"], "fixme")
        # Conditional skips happen at runtime; the agent resolves them from source.
        self.assertEqual(hints["borrowing is refused at the loan limit"], "enabled")

    def test_expected_failure_is_blocked(self):
        data = copy.deepcopy(LIST_JSON)
        data["suites"][1]["suites"][0]["specs"][0]["tests"][0]["expectedStatus"] = "failed"
        hints = {t["title"]: t["executionStateHint"] for t in run(data)["tests"]}
        self.assertEqual(hints["member signs in with valid credentials"], "blocked")

    def test_duplicates_reported(self):
        data = copy.deepcopy(LIST_JSON)
        specs = data["suites"][1]["suites"][0]["specs"]
        specs.append(copy.deepcopy(specs[0]))
        self.assertTrue(any("duplicate stable ID" in i for i in run(data)["issues"]))

    def test_excluded_paths(self):
        manifest = run(excluded_paths=("e2e/search*",))
        self.assertEqual(manifest["counts"]["excluded"], 3)
        self.assertEqual(manifest["counts"]["discovered"], 8)

    def test_external_skip_list(self):
        target = "e2e/login.spec.ts::Sign in::wrong password shows an error::chromium"
        hints = {t["stableId"]: t["executionStateHint"] for t in run(external_skips={target})["tests"]}
        self.assertEqual(hints[target], "externallySkipped")

    def test_reporter_errors_and_absolute_paths_reported(self):
        data = copy.deepcopy(LIST_JSON)
        data["errors"] = [{"message": "SyntaxError in e2e/broken.spec.ts"}]
        data["suites"][0]["specs"][0]["file"] = "C:/abs/e2e/auth.setup.ts"
        issues = run(data)["issues"]
        self.assertTrue(any("reporter error" in i for i in issues))
        self.assertTrue(any("non-portable" in i for i in issues))


if __name__ == "__main__":
    unittest.main()
