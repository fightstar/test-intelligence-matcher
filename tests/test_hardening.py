"""Report 18: real-project hardening (read scope, execution conditions, batches, large files, diagnostics).

Scenarios use the fictional greenhouse fixture (fixtures/synthetic/greenhouse), written for this report.
"""

from __future__ import annotations

import errno
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from test_intelligence_matcher import batches
from test_intelligence_matcher.cli import main
from test_intelligence_matcher.common import sha256_file
from test_intelligence_matcher.config import ProfileError, load_profile
from test_intelligence_matcher.discovery import discover
from test_intelligence_matcher.inventory import check_tests, load_requirements
from test_intelligence_matcher.inventory import load_tests as load_test_inventory
from test_intelligence_matcher.report import render_markdown
from test_intelligence_matcher.retrieval import Retriever
from test_intelligence_matcher.run import execute_run
from test_intelligence_matcher.scope import ReadScope

from .support import FIXTURE as LIBRARY, ROOT, ScriptedAdjudicator, Workspace, read_json, write_json

GREENHOUSE = ROOT / "fixtures" / "synthetic" / "greenhouse"
ORACLE = read_json(GREENHOUSE / "expected-execution.json")
BEDS_ADD = "tests/beds.spec.ts::Beds::a new bed appears in the list::chromium"
BEDS_ARCHIVE = "tests/beds.spec.ts::Beds::an archived bed leaves the list::chromium"
RAIN = "tests/watering.spec.ts::Watering::the rain sensor pauses watering::chromium"


class Greenhouse:
    """A temporary copy of the greenhouse fixture with discovery done."""

    def __init__(self, case: unittest.TestCase, batch_size: int = 3):
        self.dir = Path(tempfile.mkdtemp(prefix="tim-gh-"))
        case.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        shutil.copytree(GREENHOUSE, self.dir, dirs_exist_ok=True)
        self.runtime = self.dir / "runtime" / "test-inventory"
        self.runtime.mkdir(parents=True)
        shutil.copyfile(self.dir / "playwright-list.json", self.runtime / "list.json")
        self.discovery_path = self.runtime / "discovery.json"
        manifest = discover(read_json(self.runtime / "list.json"), non_product_projects=self.profile.tests.non_product_projects,
                            excluded_paths=self.profile.tests.excluded_paths,
                            included_paths=self.profile.tests.included_paths,
                            source_sha256=sha256_file(self.runtime / "list.json"))
        write_json(self.discovery_path, manifest)
        self.discovery = manifest
        self.run_dir = self.runtime / "full-run"
        self.batch_size = batch_size

    @property
    def profile(self):
        return load_profile(self.dir / "profile.toml")

    def plan(self, instructions: Path | None = None):
        return batches.create_or_resume(self.profile, self.run_dir, self.discovery_path,
                                        self.runtime / "list.json", instructions, self.batch_size)

    @property
    def manifest_path(self) -> Path:
        return self.run_dir / "manifest.json"

    def record(self, discovered: dict) -> dict:
        """A record as a worker would write it, with the oracle's execution state and conditions."""
        expected = ORACLE["tests"][discovered["stableId"]]
        product = discovered["category"] == "product"
        state = expected["executionState"]
        return {
            **{k: discovered[k] for k in batches.DISCOVERY_FIELDS},
            "analysisStatus": "resolved" if product else "notAnalyzed",
            "executionState": state,
            "executionEvidence": "; ".join(c["evidence"] for c in expected["conditions"]),
            "coverageState": "executable" if state in ("enabled", "conditional") else "intendedOnly",
            "summary": f"Verifies that {discovered['title']}." if product else "",
            "steps": ["open the planner"] if product else [],
            "assertions": ['expect(this.bedList.getByText(name)).toBeVisible()'] if product else [],
            "expectedOutcomes": ["the bed is listed"] if product else [],
            "preconditions": ["signed in as gardener from the stored setup state"] if product else [],
            "pageObjects": ["PlannerPage"] if product else [],
            "fixtures": ["_releaseSkip"] if product else [],
            "helpers": [],
            "implementationTrail": ([{"file": "pages/planner-page.ts", "symbol": "PlannerPage.expectBed",
                                      "role": "assertion"},
                                     {"file": "fixtures/base.ts", "symbol": "_releaseSkip", "role": "condition"}]
                                    if product else []),
            "unresolvedDependencies": [],
            "executionConditions": json.loads(json.dumps(expected["conditions"])),
        }

    def write_batch(self, batch_id: str, change=None) -> Path:
        manifest = batches.load_manifest(self.manifest_path)
        batch = batches.find_batch(manifest, batch_id)
        by_id = {t["stableId"]: t for t in self.discovery["tests"]}
        records = [self.record(by_id[sid]) for sid in batch["stableIds"]]
        if change:
            change(records)
        path = self.run_dir / batch["file"]
        path.write_text(json.dumps(records, indent=1), encoding="utf-8")
        return path

    def write_all(self):
        for batch in batches.load_manifest(self.manifest_path)["batches"]:
            self.write_batch(batch["id"])


class ProfileAndDiscoveryScopeTests(unittest.TestCase):
    def test_dependency_roots_and_sensitive_patterns_are_parsed(self):
        profile = load_profile(GREENHOUSE / "profile.toml")
        self.assertEqual([r.name for r in profile.tests.dependency_roots], ["release_skips"])
        self.assertEqual(profile.tests.dependency_roots[0].path, (GREENHOUSE / "shared" / "release-skips.json").resolve())
        self.assertIn("state/**", profile.tests.sensitive_paths)
        self.assertIn("**/.env", profile.tests.sensitive_paths)
        self.assertEqual(profile.tests.included_paths, ("tests/*", "auth.setup.ts"))

    def test_invalid_dependency_root_names_are_refused(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        (tmp / "p.toml").write_text('[project]\nname="x"\n[tests.dependency_roots]\n"../up" = "x"\n'
                                    '[matcher]\nrequirements_inventory="r"\ntest_inventory="t"\nadapter="agent"\n',
                                    encoding="utf-8")
        with self.assertRaises(ProfileError):
            load_profile(tmp / "p.toml")

    def test_dependency_roots_never_change_discovery(self):
        data = read_json(GREENHOUSE / "playwright-list.json")
        profile = load_profile(GREENHOUSE / "profile.toml")
        args = dict(non_product_projects=("setup",), excluded_paths=profile.tests.excluded_paths,
                    included_paths=profile.tests.included_paths)
        with_roots = discover(data, **args)
        self.assertEqual(sorted(t["stableId"] for t in with_roots["tests"]), sorted(ORACLE["tests"]))
        self.assertEqual(with_roots["excluded"], ORACLE["excluded"])
        # Discovery has no dependency-root input at all: the analysis scope cannot add tests.
        self.assertNotIn("dependency", json.dumps(with_roots["scope"]).lower())

    def test_included_and_excluded_scope_is_reported(self):
        data = read_json(GREENHOUSE / "playwright-list.json")
        only_beds = discover(data, non_product_projects=("setup",), included_paths=("tests/beds*",),
                             excluded_paths=())
        self.assertEqual(only_beds["counts"]["discovered"], 3)
        self.assertEqual(only_beds["scope"]["testsNotIncluded"], 4)
        self.assertEqual(only_beds["scope"]["specFilesNotIncluded"], 3)
        full = discover(data, non_product_projects=("setup",), included_paths=("tests/*", "auth.setup.ts"),
                        excluded_paths=("tests/experimental-*",))
        self.assertEqual(full["scope"]["testsExcludedByPattern"], 1)
        self.assertEqual(full["scope"]["specFiles"], 3)
        self.assertEqual(full["counts"]["excluded"], 1)

    def test_discover_cli_prints_the_scope(self):
        gh = Greenhouse(self)
        out = gh.dir / "d.json"
        self.assertEqual(main(["discover-tests", "--profile", str(gh.dir / "profile.toml"), "--list-json",
                               str(gh.runtime / "list.json"), "--out", str(out)]), 0)
        self.assertEqual(read_json(out)["scope"]["testsExcludedByPattern"], 1)


class ReadScopeTests(unittest.TestCase):
    def setUp(self):
        self.gh = Greenhouse(self)
        self.scope = ReadScope(self.gh.profile)
        state = self.gh.dir / "playwright" / "state"
        state.mkdir()
        (state / "gardener.json").write_text("{}", encoding="utf-8")
        (self.gh.dir / "playwright" / ".env").write_text("PLACEHOLDER=1\n", encoding="utf-8")

    def test_classification(self):
        pw = self.gh.dir / "playwright"
        cases = {
            pw / "pages" / "planner-page.ts": ("corpus", "pages/planner-page.ts"),
            self.gh.dir / "shared" / "release-skips.json": ("dependency", "@release_skips"),
            pw / "state" / "gardener.json": ("denied", None),
            pw / ".env": ("denied", None),
            pw / "node_modules" / "x" / "index.js": ("denied", None),
            self.gh.dir / "profile.toml": ("outside", None),
            self.gh.dir / "shared" / "other.json": ("outside", None),
        }
        for path, (kind, reference) in cases.items():
            with self.subTest(path=path.name):
                decision = self.scope.classify(path)
                self.assertEqual((decision.kind, decision.reference), (kind, reference))

    def test_references_resolve_only_inside_the_scope(self):
        self.assertTrue(self.scope.resolve("@release_skips").is_file())
        self.assertTrue(self.scope.resolve("fixtures/base.ts").is_file())
        for bad in ("../shared/release-skips.json", "@unknown/x", "C:/abs/file.ts", "state/gardener.json", ".env", ""):
            with self.subTest(reference=bad), self.assertRaises(ValueError):
                self.scope.resolve(bad)

    def test_read_scope_prints_the_hash_a_note_needs(self):
        """Report 18 validation: workers could not compute SHA-256 with their allowed commands."""
        import contextlib
        import io
        page = self.gh.dir / "playwright" / "pages" / "planner-page.ts"
        state = self.gh.dir / "playwright" / "state" / "gardener.json"
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            main(["read-scope", "--profile", str(self.gh.dir / "profile.toml"), str(page), str(state)])
        allowed, denied = out.getvalue().splitlines()
        lines = len(page.read_text(encoding="utf-8").splitlines())
        self.assertTrue(allowed.endswith(f"\tsha256={sha256_file(page)}\tlines={lines}"))
        self.assertNotIn("sha256=", denied)  # never hash (or read) a denied file

    def test_read_scope_cli_exit_codes(self):
        profile = str(self.gh.dir / "profile.toml")
        self.assertEqual(main(["read-scope", "--profile", profile,
                               str(self.gh.dir / "shared" / "release-skips.json")]), 0)
        self.assertEqual(main(["read-scope", "--profile", profile,
                               str(self.gh.dir / "playwright" / "state" / "gardener.json")]), 1)

    def symlink(self, link, target, *, directory=False):
        try:
            link.symlink_to(target, target_is_directory=directory)
        except (NotImplementedError, OSError) as exc:
            if isinstance(exc, NotImplementedError) or exc.errno in (
                errno.EACCES, errno.EPERM, errno.ENOSYS, errno.ENOTSUP
            ) or getattr(exc, "winerror", None) == 1314:
                self.skipTest(f"filesystem does not permit symlinks: {exc}")
            raise
        return link

    def add_dependency_roots(self, **roots):
        path = self.gh.dir / "profile.toml"
        profile = path.read_text(encoding="utf-8")
        declarations = "".join(f'{name} = "{value}"\n' for name, value in roots.items())
        path.write_text(profile.replace("[tests.dependency_roots]\n",
                                        "[tests.dependency_roots]\n" + declarations), encoding="utf-8")
        self.scope = ReadScope(self.gh.profile)
        return path

    def test_windows_link_anchor_matches_profile_drive(self):
        from pathlib import PureWindowsPath

        from test_intelligence_matcher.scope import _link_anchor

        for anchor in ("C:\\", "d:\\"):
            target = PureWindowsPath("\\\\?\\" + anchor, ".auth", "file")
            self.assertEqual(_link_anchor(target), anchor)
        for anchor in ("\\\\?\\Volume{example}\\", "\\\\?\\UNC\\server\\share\\"):
            self.assertEqual(_link_anchor(PureWindowsPath(anchor)), anchor)

    def test_parent_directory_alias_preserves_corpus_and_dependency(self):
        import contextlib
        import io

        from unittest.mock import patch

        temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        alias = self.symlink(temp / "alias", self.gh.dir.resolve(), directory=True)
        for relative, kind, reference in (
            ("playwright/pages/planner-page.ts", "corpus", "pages/planner-page.ts"),
            ("shared/release-skips.json", "dependency", "@release_skips"),
        ):
            with self.subTest(relative=relative):
                path = alias / relative
                decision = self.scope.classify(path)
                self.assertEqual((decision.kind, decision.reference), (kind, reference))
                self.assertEqual(decision.path, (self.gh.dir / relative).resolve())
                out = io.StringIO()
                with (contextlib.redirect_stdout(out),
                      patch("test_intelligence_matcher.cli.sha256_file", wraps=sha256_file) as hash_file):
                    self.assertEqual(main(["read-scope", "--profile", str(alias / "profile.toml"), str(path)]), 0)
                hash_file.assert_called_once_with(decision.path)
                self.assertIn(f"\tsha256={sha256_file(decision.path)}\tlines=", out.getvalue())

    def test_symlink_escape_and_parent_traversal_are_outside(self):
        corpus = self.scope.corpus
        outside = self.gh.dir.resolve() / "outside"
        (outside / "child").mkdir(parents=True)
        (outside / "base.ts").write_text("outside", encoding="utf-8")
        alias = self.symlink(corpus / "jump", outside / "child", directory=True)
        file_alias = self.symlink(corpus / "copy.ts", outside / "base.ts")
        (corpus / "base.ts").write_text("inside", encoding="utf-8")
        for path in (file_alias, alias / ".." / "base.ts"):
            with self.subTest(path=path):
                decision = self.scope.classify(path)
                self.assertEqual(decision.kind, "outside")
                self.assertIsNone(decision.path)

    def test_sensitive_symlinks_are_denied_before_any_file_read(self):
        import contextlib
        import io
        from unittest.mock import patch

        corpus = self.scope.corpus
        safe = corpus / "pages" / "planner-page.ts"
        aliases = (self.symlink(corpus / "public.txt", corpus / ".env"),
                   self.symlink(corpus / ".env.alias", safe))
        profile = self.gh.dir / "profile.toml"
        for alias in aliases:
            with self.subTest(alias=alias.name):
                self.assertEqual(self.scope.classify(alias).kind, "denied")
                with self.assertRaisesRegex(ValueError, "sensitive"):
                    self.scope.resolve(alias.name)

        notes = self.gh.dir / "notes.json"
        write_json(notes, {"schemaVersion": batches.NOTES_SCHEMA, "entries": [
            dict.fromkeys(batches.NOTE_FIELDS) | {"source": alias.name} for alias in aliases
        ]})
        out = io.StringIO()
        with (contextlib.redirect_stdout(out), patch.object(Path, "read_text", side_effect=AssertionError),
              patch("test_intelligence_matcher.cli.sha256_file", side_effect=AssertionError),
              patch("test_intelligence_matcher.batches.sha256_file", side_effect=AssertionError)):
            self.assertEqual(main(["read-scope", "--profile", str(profile), *map(str, aliases)]), 1)
            errors = batches.check_notes(self.scope, notes)
        self.assertEqual(len(errors), 2)
        self.assertTrue(all("sensitive" in error for error in errors))
        self.assertNotIn("sha256=", out.getvalue())
        self.assertNotIn("lines=", out.getvalue())

    def test_dependency_references_cannot_leave_their_selected_root(self):
        self.add_dependency_roots(pages="playwright/pages", helpers="playwright/fixtures")
        pages = self.scope.roots["pages"]
        target = self.scope.roots["helpers"] / "base.ts"
        alias = self.symlink(pages / "jump.ts", target)
        self.assertEqual(self.scope.classify(alias).reference, "@helpers/base.ts")
        with self.assertRaisesRegex(ValueError, "selected read root"):
            self.scope.resolve("@pages/jump.ts")
        safe_alias = self.symlink(pages / "alias.ts", pages / "planner-page.ts")
        self.assertEqual(self.scope.resolve("@pages/alias.ts"), safe_alias.resolve())

    def test_overlapping_roots_and_bare_sensitive_file_are_denied(self):
        self.add_dependency_roots(state="playwright/state", env="playwright/.env")
        self.assertEqual(self.scope.classify(self.scope.corpus / "state" / "gardener.json").kind, "denied")
        self.assertEqual(self.scope.classify(self.scope.corpus / ".env").kind, "denied")
        for reference in ("@state/gardener.json", "@env"):
            with self.subTest(reference=reference), self.assertRaisesRegex(ValueError, "sensitive"):
                self.scope.resolve(reference)

    def test_directory_root_names_are_excluded_from_sensitive_patterns(self):
        profile = self.gh.dir / "profile.toml"
        corpus = self.scope.corpus.rename(self.gh.dir.resolve() / "secret-project")
        config = profile.read_text(encoding="utf-8").replace(
            'corpus_root = "playwright"', 'corpus_root = "secret-project"')
        profile.write_text(config, encoding="utf-8")
        dependency = self.gh.dir.resolve() / "credential-samples"
        dependency.mkdir()
        (dependency / "sample.json").write_text("{}", encoding="utf-8")
        self.add_dependency_roots(samples="credential-samples")

        for path, kind, reference in (
            (corpus / "pages" / "planner-page.ts", "corpus", "pages/planner-page.ts"),
            (dependency / "sample.json", "dependency", "@samples/sample.json"),
            (corpus / ".env", "denied", None),
        ):
            with self.subTest(path=path):
                decision = self.scope.classify(path)
                self.assertEqual((decision.kind, decision.reference), (kind, reference))

    def test_chained_symlinks_cannot_hide_a_restricted_intermediate_path(self):
        import contextlib
        import io

        corpus = self.scope.corpus
        # These targets are allowed directly. The routes through sensitive names are denied.
        self.symlink(corpus / ".env.link", Path("pages") / "planner-page.ts")
        file_alias = self.symlink(corpus / "public.txt", Path(".env.link"))
        self.symlink(corpus / ".auth", Path("pages"), directory=True)
        folder_alias = self.symlink(corpus / "public", Path(".auth"), directory=True)
        paths = (file_alias, folder_alias / "planner-page.ts")
        self.assertEqual(self.scope.classify(corpus / "pages" / "planner-page.ts").kind, "corpus")
        for path in paths:
            with self.subTest(path=path):
                self.assertEqual(self.scope.classify(path).kind, "denied")
                with self.assertRaisesRegex(ValueError, "sensitive"):
                    self.scope.resolve(path.relative_to(corpus).as_posix())
        self.add_dependency_roots(published="playwright/public.txt")
        with self.assertRaisesRegex(ValueError, "sensitive"):
            self.scope.resolve("@published")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["read-scope", "--profile", str(self.gh.dir / "profile.toml"),
                                   *map(str, paths)]), 1)
        self.assertNotIn("sha256=", out.getvalue())
        self.assertNotIn("lines=", out.getvalue())

    def test_case_alias_of_sensitive_file_is_denied(self):
        alias = self.scope.corpus / ".ENV"
        if not alias.is_file() or not alias.samefile(self.scope.corpus / ".env"):
            self.skipTest("filesystem uses case-sensitive lookup")
        self.assertEqual(self.scope.classify(alias).kind, "denied")
        with self.assertRaisesRegex(ValueError, "sensitive"):
            self.scope.resolve(".ENV")

    def test_file_dependency_does_not_authorize_siblings_or_descendants(self):
        file = self.scope.resolve("@release_skips")
        sibling = file.with_name("another.json")
        sibling.write_text("{}", encoding="utf-8")
        self.assertEqual(self.scope.classify(sibling).kind, "outside")
        for reference in ("@release_skips/child", "@release_skips/../another.json", r"@release_skips/..\another.json"):
            with self.subTest(reference=reference), self.assertRaises(ValueError):
                self.scope.resolve(reference)

    def test_unresolvable_symlinks_fail_closed(self):
        corpus = self.scope.corpus
        dangling = self.symlink(corpus / "dangling", corpus / "missing")
        loop = self.symlink(corpus / "loop", corpus / "loop")
        for link in (dangling, loop):
            with self.subTest(link=link.name):
                self.assertEqual(self.scope.classify(link).kind, "outside")
                with self.assertRaisesRegex(ValueError, "could not resolve"):
                    self.scope.resolve(link.name)


class ExecutionConditionContractTests(unittest.TestCase):
    """Resolved versus unresolved conditions; never enabled without evidence."""

    def inventory(self, change):
        gh = Greenhouse(self)
        records = [gh.record(t) for t in gh.discovery["tests"]]
        for record in records:
            if record["stableId"] == change[0]:
                change[1](record)
        eligible = [r for r in records if r["matcherEligible"]]
        counts = {"discovered": len(records), "eligible": len(eligible), "completed": len(eligible),
                  "resolved": len(eligible), "unresolved": 0, "pending": 0}
        errors, _, _ = check_tests({"schemaVersion": "test-inventory/1",
                                    "metadata": {"mode": "FULL", "complete": True, "counts": counts},
                                    "tests": records})
        return errors

    def test_oracle_records_are_valid(self):
        self.assertEqual(self.inventory(("none", None)), [])

    def test_enabled_with_an_unresolved_condition_is_refused(self):
        def change(r):
            r["executionState"] = "enabled"
        self.assertTrue(any("requires every execution condition resolved 'false'" in e
                            for e in self.inventory((RAIN, change))))

    def test_conditional_needs_an_unresolved_condition(self):
        def change(r):
            r["executionState"], r["coverageState"] = "conditional", "executable"
        self.assertTrue(any("requires at least one 'unresolved'" in e for e in self.inventory((BEDS_ADD, change))))

    def test_a_true_condition_cannot_be_executable(self):
        def change(r):
            r["executionState"], r["coverageState"] = "conditional", "executable"
            r["executionConditions"].append({"construct": "x", "source": "", "resolution": "unresolved",
                                             "evidence": "y"})
        self.assertTrue(any("never runs" in e for e in self.inventory((BEDS_ARCHIVE, change))))

    def test_a_resolved_condition_names_its_source(self):
        def change(r):
            r["executionConditions"][0]["source"] = ""
        self.assertTrue(any("must name the source" in e for e in self.inventory((BEDS_ADD, change))))

    def test_absolute_sources_are_refused(self):
        def change(r):
            r["executionConditions"][0]["source"] = "C:/work/shared/release-skips.json"
        self.assertTrue(any("@root reference" in e for e in self.inventory((BEDS_ADD, change))))

    def test_inventories_without_conditions_stay_valid(self):
        errors, items, _ = check_tests(read_json(LIBRARY / "test-inventory.json"))
        self.assertEqual(errors, [])
        self.assertTrue(items)


class BatchPlanningTests(unittest.TestCase):
    def test_batches_keep_whole_files_and_split_large_ones(self):
        tests = [{"file": f, "stableId": f"{f}::{i}"} for f, n in (("a", 1), ("b", 3), ("c", 2)) for i in range(n)]
        plan = batches.plan_batches(tests, 3)
        self.assertEqual([b["specs"] for b in plan], [["a"], ["b"], ["c"]])
        plan = batches.plan_batches(tests, 2)
        self.assertEqual([len(b["stableIds"]) for b in plan], [1, 2, 1, 2])
        self.assertEqual(sum((b["stableIds"] for b in plan), []), [t["stableId"] for t in tests])
        self.assertEqual([b["id"] for b in plan], ["batch-01", "batch-02", "batch-03", "batch-04"])

    def test_resume_requires_unchanged_hashes(self):
        gh = Greenhouse(self)
        first, resumed = gh.plan()
        self.assertFalse(resumed)
        again, resumed = gh.plan()
        self.assertTrue(resumed)
        self.assertEqual(first, again)
        other = gh.dir / "other-instructions.md"
        other.write_text("changed", encoding="utf-8")
        with self.assertRaisesRegex(batches.BatchError, "instructionsSha256"):
            gh.plan(other)

    def test_missing_instruction_file_is_reported_without_writing(self):
        # Outside a source checkout the default agents/ file is absent: a clear error, no manifest.
        gh = Greenhouse(self)
        with self.assertRaisesRegex(batches.BatchError, "instruction file not found.*--instructions"):
            gh.plan(gh.dir / "absent.agent.md")
        self.assertFalse(gh.manifest_path.exists())


class BatchExecutionTests(unittest.TestCase):
    def setUp(self):
        self.gh = Greenhouse(self)
        self.manifest, _ = self.gh.plan()
        self.ids = [b["id"] for b in self.manifest["batches"]]

    def status(self):
        return dict(batches.batch_status(self.gh.profile, self.gh.manifest_path))

    def test_interrupted_batch_is_detected_and_only_it_is_redone(self):
        self.gh.write_batch(self.ids[0])
        broken = self.gh.run_dir / self.manifest["batches"][1]["file"]
        broken.write_text('[{"stableId": "tests/beds', encoding="utf-8")  # write cut off mid-way
        self.assertEqual(self.status(), {self.ids[0]: "complete", self.ids[1]: "invalid", self.ids[2]: "pending"})
        with self.assertRaisesRegex(batches.BatchError, "cannot assemble"):
            batches.assemble(self.gh.profile, self.gh.manifest_path, self.gh.run_dir / "test-inventory.json")
        first = (self.gh.run_dir / self.manifest["batches"][0]["file"]).read_bytes()
        _, resumed = self.gh.plan()
        self.assertTrue(resumed)
        self.gh.write_batch(self.ids[1])
        self.gh.write_batch(self.ids[2])
        self.assertEqual(set(self.status().values()), {"complete"})
        self.assertEqual((self.gh.run_dir / self.manifest["batches"][0]["file"]).read_bytes(), first)

    def test_assembly_is_deterministic_and_valid(self):
        for batch_id in reversed(self.ids):
            self.gh.write_batch(batch_id)
        out_a = self.gh.run_dir / "a.json"
        inventory = batches.assemble(self.gh.profile, self.gh.manifest_path, out_a)
        for batch_id in self.ids:
            self.gh.write_batch(batch_id)
        out_b = self.gh.run_dir / "b.json"
        batches.assemble(self.gh.profile, self.gh.manifest_path, out_b)
        self.assertEqual(out_a.read_bytes(), out_b.read_bytes())
        self.assertEqual([t["stableId"] for t in inventory["tests"]], self.manifest["stableIds"])
        self.assertEqual(inventory["metadata"]["discoveryScope"]["testsExcludedByPattern"], 1)
        self.assertEqual(inventory["metadata"]["corpusRoot"], "playwright")
        self.assertEqual(main(["validate-tests", str(out_a)]), 0)
        states = {t["stableId"]: t["executionState"] for t in inventory["tests"]}
        self.assertEqual(states, {sid: v["executionState"] for sid, v in ORACLE["tests"].items()})

    def test_batch_check_catches_plan_and_discovery_deviations(self):
        cases = {
            "missing": (lambda rs: rs.pop(), "stable IDs differ"),
            "order": (lambda rs: rs.reverse(), "not in discovery order"),
            "edited line": (lambda rs: rs[0].update(line=99), "copied unchanged from discovery"),
            "pending": (lambda rs: rs[0].update(analysisStatus="pending"), "cannot contain pending"),
            "outside source": (lambda rs: rs[0]["implementationTrail"].append(
                {"file": "../shared/release-skips.json", "symbol": "x", "role": "condition"}), "non-portable"),
            "denied source": (lambda rs: rs[0]["implementationTrail"].append(
                {"file": "state/gardener.json", "symbol": "x", "role": "fixture"}), "not readable"),
            "missing file": (lambda rs: rs[0]["implementationTrail"].append(
                {"file": "pages/missing-page.ts", "symbol": "x", "role": "action"}), "does not exist"),
        }
        target = self.manifest["batches"][1]["id"]  # the beds spec: three product tests
        for name, (change, message) in cases.items():
            with self.subTest(case=name):
                self.gh.write_batch(target, change)
                errors = batches.check_batch(self.gh.profile, self.gh.manifest_path, target)
                self.assertTrue(any(message in e for e in errors), errors)
        self.gh.write_batch(target)
        self.assertEqual(batches.check_batch(self.gh.profile, self.gh.manifest_path, target), [])

    def test_cli_round_trip(self):
        profile, manifest = str(self.gh.dir / "profile.toml"), str(self.gh.manifest_path)
        for batch_id in self.ids:
            self.gh.write_batch(batch_id)
            self.assertEqual(main(["check-test-batch", "--profile", profile, "--manifest", manifest,
                                   "--batch", batch_id]), 0)
        self.assertEqual(main(["test-batch", "--manifest", manifest, "--batch", self.ids[0]]), 0)
        out = str(self.gh.run_dir / "test-inventory.json")
        self.assertEqual(main(["assemble-tests", "--profile", profile, "--manifest", manifest, "--out", out]), 0)

    def test_worker_brief_carries_the_discovery_records(self):
        """Report 18: workers read the whole discovery manifest only to copy a few fields."""
        brief = json.loads(batches.batch_brief(self.manifest, self.ids[1], self.gh.profile))
        by_id = {t["stableId"]: t for t in self.gh.discovery["tests"]}
        self.assertEqual([r["stableId"] for r in brief["discoveryRecords"]], brief["stableIds"])
        for record in brief["discoveryRecords"]:
            for field in batches.DISCOVERY_FIELDS + ("executionStateHint",):
                self.assertEqual(record[field], by_id[record["stableId"]][field])
        self.assertNotIn("discoveryRecords", json.loads(batches.batch_brief(self.manifest, self.ids[1])))


class DependencyNoteTests(unittest.TestCase):
    """Shared evidence: reusable only while it still matches the current source, line for line."""

    def setUp(self):
        self.gh = Greenhouse(self)
        self.scope = ReadScope(self.gh.profile)
        self.page = self.gh.dir / "playwright" / "pages" / "planner-page.ts"

    def note(self, **change):
        lines = self.page.read_text(encoding="utf-8").splitlines()
        start = next(i for i, line in enumerate(lines, 1) if "async expectBed(" in line)
        entry = {"source": "pages/planner-page.ts", "sha256": sha256_file(self.page),
                 "symbol": "PlannerPage.expectBed", "startLine": start, "endLine": start + 2, "role": "assertion",
                 "assertions": ["await expect(this.bedList.getByText(name)).toBeVisible();"],
                 "calls": ["PlannerPage.bedList"], "complete": True, "note": "asserts the bed is listed"}
        entry.update(change)
        path = self.gh.dir / "notes.json"
        path.write_text(json.dumps({"schemaVersion": "dependency-notes/1", "entries": [entry]}), encoding="utf-8")
        return batches.check_notes(self.scope, path)

    def test_valid_note(self):
        self.assertEqual(self.note(), [])

    def test_stale_note_after_a_source_change(self):
        sha = sha256_file(self.page)
        self.page.write_text(self.page.read_text(encoding="utf-8") + "\n// changed\n", encoding="utf-8")
        self.assertTrue(any("stale" in e for e in self.note(sha256=sha)))

    def test_assertion_outside_the_range(self):
        errors = self.note(assertions=['await expect(this.page.getByRole("button", { name: "Water now" })).toBeDisabled();'])
        self.assertTrue(any("not found verbatim" in e for e in errors))

    def test_wrong_range_and_symbol(self):
        self.assertTrue(any("outside the file" in e for e in self.note(startLine=1, endLine=10_000)))
        self.assertTrue(any("does not appear" in e for e in self.note(startLine=1, endLine=2,
                                                                      assertions=[])))

    def test_notes_outside_the_scope_are_refused(self):
        self.assertTrue(any("not readable" in e or "non-portable" in e
                            for e in self.note(source="../profile.toml")))

    def test_large_page_object_method_near_the_end(self):
        """A file larger than one read (> 256 kB): a note on a method near the end is checked by its range."""
        big = self.gh.dir / "playwright" / "pages" / "large-page.ts"
        filler = "".join(f"  async helper{i}(): Promise<void> {{\n    await this.page.getByTestId('h{i}').click();\n  }}\n\n"
                         for i in range(3500))
        target = ("  async expectHarvestReady(crop: string): Promise<void> {\n"
                  "    await this.page.getByRole('row', { name: crop }).click();\n"
                  "    await expect(this.page.getByText('Ready to harvest')).toBeVisible();\n  }\n")
        big.write_text("import { expect, type Page } from '@playwright/test';\n\nexport class LargePage {\n"
                       "  constructor(private readonly page: Page) {}\n\n" + filler + target + "}\n", encoding="utf-8")
        self.assertGreater(big.stat().st_size, 256 * 1024)
        lines = big.read_text(encoding="utf-8").splitlines()
        start = next(i for i, line in enumerate(lines, 1) if "async expectHarvestReady(" in line)
        base = {"source": "pages/large-page.ts", "sha256": sha256_file(big), "symbol": "LargePage.expectHarvestReady",
                "startLine": start, "endLine": start + 3, "role": "assertion",
                "assertions": ["await expect(this.page.getByText('Ready to harvest')).toBeVisible();"],
                "calls": [], "complete": True, "note": ""}
        path = self.gh.dir / "large-notes.json"

        def check(**change):
            path.write_text(json.dumps({"schemaVersion": "dependency-notes/1", "entries": [{**base, **change}]}),
                            encoding="utf-8")
            return batches.check_notes(self.scope, path)

        self.assertEqual(check(), [])
        # A range that stops before the assertion (a body read only partly) is refused.
        self.assertTrue(any("not found verbatim" in e for e in check(endLine=start + 1)))


class RetrievalDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.requirements = load_requirements(LIBRARY / "requirements-inventory.json").items
        self.tests = load_test_inventory(LIBRARY / "test-inventory.json").items

    def test_candidates_are_unchanged(self):
        retriever = Retriever(self.tests, k1=1.5, b=0.75, top_k=3)
        for requirement in self.requirements:
            ranked = retriever.index.top_k(requirement.query_text(), 3)
            self.assertEqual([(c.test.stable_id, c.score) for c in retriever.candidates(requirement)],
                             [(tid, round(s, 6)) for tid, s in ranked])

    def test_near_cutoff_counts_tests_just_below_rank_k(self):
        retriever = Retriever(self.tests, k1=1.5, b=0.75, top_k=3)
        for requirement in self.requirements:
            scores = sorted(retriever.index.scores(requirement.query_text()), reverse=True)
            diag = retriever.cutoff_diagnostics(requirement)
            expected = sum(1 for s in scores[3:] if s > 0 and s >= 0.95 * scores[2])
            self.assertEqual(diag["nearCutoff"], expected)
            self.assertEqual(diag["scoreAtCutoff"], round(scores[2], 6))
            self.assertEqual(diag["eligibleTests"], len(scores))

    def test_unmatched_query_terms(self):
        retriever = Retriever(self.tests, k1=1.5, b=0.75, top_k=3)
        diag = retriever.cutoff_diagnostics(self.requirements[0])
        for term in diag["unmatchedQueryTerms"]:
            self.assertNotIn(term, retriever.index.doc_freq)

    def test_report_shows_cutoff_risks_and_discovery_scope(self):
        ws = Workspace(self)
        text = (ws.dir / "profile.toml").read_text(encoding="utf-8").replace('output_dir = "runs"',
                                                                             'output_dir = "runs"\ntop_k = 1')
        (ws.dir / "profile.toml").write_text(text, encoding="utf-8")
        ws.edit("test-inventory.json", lambda d: d["metadata"].update(discoveryScope={
            "includedPaths": ["e2e/*"], "excludedPaths": ["e2e/legacy-*"], "specFiles": 4,
            "specFilesNotIncluded": 0, "specFilesExcludedByPattern": 2, "testsNotIncluded": 0,
            "testsExcludedByPattern": 5}))
        execute_run(ws.profile, run_name="r", adjudicator=ScriptedAdjudicator(ws.dir / "golden-labels.json"))
        report = read_json(ws.run_dir("r") / "report.json")
        self.assertEqual(report["schemaVersion"], "coverage-report/5")
        self.assertEqual(report["scope"]["testDiscovery"]["testsExcludedByPattern"], 5)
        self.assertTrue(any("outside it" in note for note in report["scope"]["notes"]))
        with_risk = [r for r in report["results"] if r["retrieval"]["nearCutoff"]]
        self.assertEqual(sorted(report["scope"]["retrievalCutoffRisks"]),
                         sorted(r["requirementId"] for r in with_risk))
        markdown = render_markdown(report)
        self.assertIn("Test discovery scope: 4 spec file(s)", markdown)
        if with_risk:
            self.assertIn("Retrieval cut-off:", markdown)

    def test_retrieve_output_has_cutoff_diagnostics(self):
        ws = Workspace(self)
        out = ws.dir / "rank.json"
        self.assertEqual(main(["retrieve", "--profile", str(ws.dir / "profile.toml"), "--out", str(out)]), 0)
        data = read_json(out)
        self.assertEqual(data["schemaVersion"], "retrieval/2")
        self.assertIn("nearCutoff", data["requirements"][0]["cutoff"])


class OperationalTests(unittest.TestCase):
    def test_pending_json(self):
        ws = Workspace(self)
        text = (ws.dir / "profile.toml").read_text(encoding="utf-8").replace(
            'golden_labels = "golden-labels.json"', 'adapter = "agent"')
        (ws.dir / "profile.toml").write_text(text, encoding="utf-8")
        execute_run(ws.profile, run_name="a")
        from test_intelligence_matcher.agent_exchange import list_pending
        rows = json.loads(list_pending(ws.profile, "a", as_json=True).message)
        self.assertTrue(rows)
        self.assertEqual(set(rows[0]), {"requirementId", "prompt"})
        self.assertTrue(rows[0]["prompt"].endswith(".prompt.md"))

    def test_adjudicator_reads_the_whole_prompt(self):
        text = " ".join((ROOT / "integrations" / "claude-code" / "agents" / "matcher-adjudicator.md").read_text(encoding="utf-8").split())
        self.assertIn("Read the whole file", text)
        self.assertIn("Never answer from part of the prompt.", text)
        brief = " ".join((ROOT / "docs" / "agent-instructions.md").read_text(encoding="utf-8").split())
        self.assertIn("all of it: if one read returns only part of the file, continue reading", brief)

    def test_test_inventory_instructions_cover_the_hardening_rules(self):
        text = " ".join((ROOT / "agents" / "test-inventory.agent.md").read_text(encoding="utf-8").split())
        for phrase in ("## Read scope", "Never read a file that matches a sensitive pattern",
                       "executionConditions", "Never mark a test `enabled` while a condition is unresolved",
                       "#### 4.1 Large files and targeted inspection", "Never assume what unread code does",
                       "#### 4.2 Dependency notes", "check-dependency-notes", "### Batches in one context (default) or in fresh contexts",
                       "plan-test-batches", "check-test-batch", "assemble-tests",
                       "process the batches one after another in your own context", "Fresh contexts (opt-in)", "do not read the whole discovery manifest or other batches' files",
                       "never the specs of other batches"):
            self.assertIn(phrase, text)


if __name__ == "__main__":
    unittest.main()
