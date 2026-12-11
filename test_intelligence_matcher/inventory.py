"""Inventory contracts: loading and deterministic gates for both inventories."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .common import JsonReadError, contains_verbatim, read_json, sha256_file

REQUIREMENTS_SCHEMA = "requirements-inventory/2"
SUPERSEDED_REQUIREMENTS_SCHEMAS = {
    "requirements-inventory/1": "it has no inventory-owned expected outcomes (ADR-23); rebuild the inventory",
}
TESTS_SCHEMA = "test-inventory/1"

REQUIREMENT_STATUSES = frozenset({"completed", "pending", "failed"})
ANALYSIS_STATUSES = frozenset({"resolved", "unresolved", "pending", "notAnalyzed"})
EXECUTION_STATES = ("enabled", "conditional", "skip", "fixme", "blocked", "externallySkipped")
EXECUTABLE_STATES = frozenset({"enabled", "conditional"})
COVERAGE_STATES = frozenset({"executable", "intendedOnly"})
CATEGORIES = frozenset({"product", "nonProduct"})
# Optional per-test record of each runtime condition found in the source (test.skip(cond), a skipping
# fixture, ...): whether it was evaluated statically, and from which source. See check_execution_conditions.
CONDITION_RESOLUTIONS = frozenset({"true", "false", "unresolved"})
CONDITION_FIELDS = ("construct", "source", "resolution", "evidence")
SOURCE_LOCATOR_KINDS = frozenset({"field", "comment", "summary", "attachment", "linkedDocument"})
OUTCOME_STATUSES = ("complete", "incomplete", "ambiguous", "missing")
OUTCOME_ID_RE = re.compile(r"^out-[1-9][0-9]*$")
OUTCOME_KEYS = frozenset({"id", "text", "sourceQuote"})

REQUIREMENT_ID_RE = re.compile(r"^[a-z][a-z0-9-]*:[^:\s]+:req:[^:\s]+$")

REQUIREMENT_FIELDS = (
    "stableId", "issueKey", "featureKey", "title", "statement", "acceptanceCriteria",
    "sourceLocator", "sourceQuote", "status", "matcherEligible", "manualReview", "manualReviewReasons",
    "expectedOutcomes", "outcomeStatus", "outcomeIssues",
)
TEST_FIELDS = (
    "stableId", "file", "line", "suitePath", "title", "project", "tags", "category",
    "matcherEligible", "analysisStatus", "executionState", "executionEvidence", "coverageState",
    "summary", "steps", "assertions", "expectedOutcomes", "preconditions", "pageObjects",
    "fixtures", "helpers", "implementationTrail", "unresolvedDependencies",
)


class InventoryError(Exception):
    def __init__(self, path: Path | str, errors: list[str]):
        self.path = str(path)
        self.errors = list(errors)
        shown = "; ".join(self.errors[:10])
        more = f" (+{len(self.errors) - 10} more)" if len(self.errors) > 10 else ""
        super().__init__(f"{self.path}: {shown}{more}")


@dataclass(frozen=True)
class ExpectedOutcome:
    """One observable result a requirement demands. Owned by the requirements inventory (ADR-23)."""

    id: str
    text: str
    source_quote: str


@dataclass(frozen=True)
class Requirement:
    stable_id: str
    issue_key: str
    feature_key: str
    title: str
    statement: str
    acceptance_criteria: tuple[str, ...]
    expected_outcomes: tuple[ExpectedOutcome, ...] = ()
    outcome_status: str = "missing"
    outcome_issues: tuple[str, ...] = ()

    @property
    def outcomes_confirmed(self) -> bool:
        """Only a confirmed, non-empty outcome list can ever support a covered verdict."""
        return self.outcome_status == "complete" and bool(self.expected_outcomes)

    def text_fields(self) -> list[str]:
        return [self.title, self.statement, *self.acceptance_criteria]

    def query_text(self) -> str:
        return " ".join(self.text_fields())


@dataclass(frozen=True)
class TestCase:
    __test__ = False  # not a unittest/pytest test class

    stable_id: str
    file: str
    line: int
    suite_path: tuple[str, ...]
    title: str
    project: str
    tags: tuple[str, ...]
    category: str
    matcher_eligible: bool
    analysis_status: str
    execution_state: str
    coverage_state: str
    summary: str
    steps: tuple[str, ...]
    assertions: tuple[str, ...]
    expected_outcomes: tuple[str, ...]
    preconditions: tuple[str, ...]
    helpers: tuple[str, ...] = ()
    unresolved_dependencies: tuple[str, ...] = ()

    @property
    def positive_eligible(self) -> bool:
        """May this test support a full or partial classification?"""
        return (
            self.matcher_eligible
            and self.analysis_status == "resolved"
            and self.coverage_state == "executable"
            and self.execution_state in EXECUTABLE_STATES
        )

    def evidence_fields(self) -> list[str]:
        return [
            self.title, *self.suite_path, self.summary, *self.steps, *self.assertions,
            *self.expected_outcomes, *self.preconditions, *self.helpers, *self.unresolved_dependencies,
        ]

    def document_text(self) -> str:
        return " ".join([
            self.title, *self.suite_path, self.summary, *self.steps, *self.assertions,
            *self.expected_outcomes, *self.tags,
        ])


@dataclass(frozen=True)
class LoadedInventory:
    path: Path
    sha256: str
    metadata: dict
    items: tuple


def make_test_id(file: str, suite_path: list[str] | tuple[str, ...], title: str, project: str) -> str:
    return f"{file}::{' > '.join(suite_path)}::{title}::{project}"


def is_portable_relative_path(value: str) -> bool:
    if not value or "\\" in value or value.startswith("/") or re.match(r"^[A-Za-z]:", value):
        return False
    return ".." not in value.split("/")


class _Checker:
    def __init__(self) -> None:
        self.errors: list[str] = []

    def fail(self, message: str) -> None:
        self.errors.append(message)

    def string(self, obj: dict, key: str, where: str, *, allow_empty: bool = False) -> str:
        value = obj.get(key)
        if not isinstance(value, str) or (not allow_empty and not value.strip()):
            self.fail(f"{where}.{key} must be a {'string' if allow_empty else 'non-empty string'}")
            return ""
        return value

    def boolean(self, obj: dict, key: str, where: str) -> bool:
        value = obj.get(key)
        if not isinstance(value, bool):
            self.fail(f"{where}.{key} must be a boolean")
            return False
        return value

    def integer(self, obj: dict, key: str, where: str) -> int:
        value = obj.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            self.fail(f"{where}.{key} must be a non-negative integer")
            return -1
        return value

    def strings(self, obj: dict, key: str, where: str) -> tuple[str, ...]:
        value = obj.get(key)
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            self.fail(f"{where}.{key} must be a list of strings")
            return ()
        return tuple(value)

    def table(self, obj: Any, key: str, where: str) -> dict:
        value = obj.get(key) if isinstance(obj, dict) else None
        if not isinstance(value, dict):
            self.fail(f"{where}.{key} must be an object")
            return {}
        return value

    def array(self, obj: Any, key: str, where: str) -> list:
        value = obj.get(key) if isinstance(obj, dict) else None
        if not isinstance(value, list):
            self.fail(f"{where}.{key} must be an array")
            return []
        return value

    def required(self, obj: dict, fields: tuple[str, ...], where: str) -> None:
        for name in fields:
            if name not in obj:
                self.fail(f"{where}.{name} is required")


def _check_metadata(c: _Checker, data: dict) -> tuple[dict, dict | None]:
    """Completeness gate shared by both inventories. Returns (metadata, counts or None)."""
    if not isinstance(data.get("metadata"), dict):
        c.table(data, "metadata", "root")
        return {}, None
    meta = data["metadata"]
    if meta.get("complete") is not True:
        c.fail("metadata.complete must be true (incomplete inventories are not usable)")
    if meta.get("mode") not in ("SAMPLE", "FULL"):
        c.fail("metadata.mode must be 'SAMPLE' or 'FULL'")
    if not isinstance(meta.get("counts"), dict):
        c.table(meta, "counts", "metadata")
        return meta, None
    return meta, meta["counts"]


def _check_outcomes(c: _Checker, r: dict, where: str, requirement_text: list[str], source_quote: str,
                    manual_review: bool) -> tuple[tuple[ExpectedOutcome, ...], str, tuple[str, ...]]:
    """Expected outcomes are part of the requirement: identified, traceable, and explicitly qualified."""
    status = r.get("outcomeStatus")
    if status not in OUTCOME_STATUSES:
        c.fail(f"{where}.outcomeStatus must be one of {list(OUTCOME_STATUSES)}")
    issues = c.strings(r, "outcomeIssues", where)
    raw = r.get("expectedOutcomes")
    if not isinstance(raw, list):
        c.fail(f"{where}.expectedOutcomes must be an array")
        raw = []
    outcomes: list[ExpectedOutcome] = []
    ids: set[str] = set()
    texts: set[str] = set()
    for j, item in enumerate(raw):
        at = f"{where}.expectedOutcomes[{j}]"
        if not isinstance(item, dict) or set(item) != OUTCOME_KEYS:
            c.fail(f"{at} must be an object with keys {sorted(OUTCOME_KEYS)}")
            continue
        oid, text, quote = item["id"], item["text"], item["sourceQuote"]
        ok = True
        if not isinstance(oid, str) or not OUTCOME_ID_RE.match(oid):
            c.fail(f"{at}.id must match 'out-<n>'")
            ok = False
        elif oid in ids:
            c.fail(f"{at}.id '{oid}' is duplicated")
            ok = False
        if not isinstance(text, str) or not text.strip():
            c.fail(f"{at}.text must be a non-empty string")
            ok = False
        elif not contains_verbatim(requirement_text, text):
            c.fail(f"{at}.text is not verbatim from the requirement statement or acceptance criteria")
            ok = False
        elif " ".join(text.split()) in texts:
            c.fail(f"{at}.text is duplicated")
            ok = False
        if not isinstance(quote, str) or not quote.strip():
            c.fail(f"{at}.sourceQuote must be a non-empty string")
            ok = False
        elif source_quote and not contains_verbatim([source_quote], quote):
            c.fail(f"{at}.sourceQuote is not verbatim from the requirement's sourceQuote")
            ok = False
        if ok:
            ids.add(oid)
            texts.add(" ".join(text.split()))
            outcomes.append(ExpectedOutcome(oid, text, quote))
    if status == "complete":
        if not raw:
            c.fail(f"{where}: outcomeStatus 'complete' requires at least one expected outcome")
        if issues:
            c.fail(f"{where}: outcomeStatus 'complete' must not list outcomeIssues")
    elif status in OUTCOME_STATUSES:
        if not issues:
            c.fail(f"{where}: outcomeStatus '{status}' requires outcomeIssues that explain it")
        if status == "missing" and raw:
            c.fail(f"{where}: outcomeStatus 'missing' must not list expected outcomes")
        if not manual_review:
            c.fail(f"{where}: outcomeStatus '{status}' requires manualReview")
    return tuple(outcomes), str(status), issues


def check_requirements(data: Any) -> tuple[list[str], tuple[Requirement, ...], dict]:
    """Validate a requirements inventory. Returns (errors, matcher-eligible requirements, metadata)."""
    c = _Checker()
    if not isinstance(data, dict):
        return ["root must be an object"], (), {}
    version = data.get("schemaVersion")
    if version in SUPERSEDED_REQUIREMENTS_SCHEMAS:
        c.fail(f"schemaVersion '{version}' is no longer supported: {SUPERSEDED_REQUIREMENTS_SCHEMAS[version]}")
    elif version != REQUIREMENTS_SCHEMA:
        c.fail(f"schemaVersion must be '{REQUIREMENTS_SCHEMA}'")
    meta, counts = _check_metadata(c, data)
    features = c.array(data, "features", "root")
    issues = c.array(data, "issues", "root")
    records = c.array(data, "requirements", "root")
    diagnostics = c.table(data, "diagnostics", "root")

    feature_keys: set[str] = set()
    for i, feature in enumerate(features):
        where = f"features[{i}]"
        if not isinstance(feature, dict):
            c.fail(f"{where} must be an object")
            continue
        key = c.string(feature, "featureKey", where)
        c.string(feature, "summary", where)
        if key in feature_keys:
            c.fail(f"{where}.featureKey '{key}' is duplicated")
        feature_keys.add(key)

    issue_keys: set[str] = set()
    for i, issue in enumerate(issues):
        where = f"issues[{i}]"
        if not isinstance(issue, dict):
            c.fail(f"{where} must be an object")
            continue
        key = c.string(issue, "issueKey", where)
        c.string(issue, "issueType", where)
        c.string(issue, "summary", where)
        fk = c.string(issue, "featureKey", where)
        if fk and fk not in feature_keys:
            c.fail(f"{where}.featureKey '{fk}' is not a known feature")
        if key in issue_keys:
            c.fail(f"{where}.issueKey '{key}' is duplicated")
        issue_keys.add(key)

    seen: set[str] = set()
    eligible: list[Requirement] = []
    for i, r in enumerate(records):
        where = f"requirements[{i}]"
        if not isinstance(r, dict):
            c.fail(f"{where} must be an object")
            continue
        c.required(r, REQUIREMENT_FIELDS, where)
        sid = c.string(r, "stableId", where)
        id_ok = bool(sid and REQUIREMENT_ID_RE.match(sid))
        if sid and not id_ok:
            c.fail(f"{where}.stableId '{sid}' does not match '<system>:<issueKey>:req:<form>'")
        if sid in seen:
            c.fail(f"{where}.stableId '{sid}' is duplicated")
        seen.add(sid)
        issue_key = c.string(r, "issueKey", where)
        if issue_key and issue_key not in issue_keys:
            c.fail(f"{where}.issueKey '{issue_key}' is not a known issue")
        if id_ok and issue_key and sid.split(":")[1] != issue_key:
            c.fail(f"{where}.stableId does not embed issueKey '{issue_key}'")
        feature_key = c.string(r, "featureKey", where)
        if feature_key and feature_key not in feature_keys:
            c.fail(f"{where}.featureKey '{feature_key}' is not a known feature")
        title = c.string(r, "title", where)
        statement = c.string(r, "statement", where)
        criteria = c.strings(r, "acceptanceCriteria", where)
        locator = r.get("sourceLocator")
        if not isinstance(locator, dict) or locator.get("kind") not in SOURCE_LOCATOR_KINDS:
            c.fail(f"{where}.sourceLocator.kind must be one of {sorted(SOURCE_LOCATOR_KINDS)}")
        source_quote = c.string(r, "sourceQuote", where)
        status = r.get("status")
        if status not in REQUIREMENT_STATUSES:
            c.fail(f"{where}.status must be one of {sorted(REQUIREMENT_STATUSES)}")
        is_eligible = c.boolean(r, "matcherEligible", where)
        manual = c.boolean(r, "manualReview", where)
        reasons = c.strings(r, "manualReviewReasons", where)
        if manual != bool(reasons):
            c.fail(f"{where}: manualReview must be true exactly when manualReviewReasons is non-empty")
        if is_eligible and status != "completed":
            c.fail(f"{where}: matcherEligible requires status 'completed'")
        outcomes, outcome_status, outcome_issues = _check_outcomes(
            c, r, where, [statement, *criteria], source_quote, manual)
        if is_eligible:
            eligible.append(Requirement(sid, issue_key, feature_key, title, statement, criteria,
                                        outcomes, outcome_status, outcome_issues))

    if diagnostics:
        failures = c.array(diagnostics, "validationFailures", "diagnostics")
        c.array(diagnostics, "rejectedCandidates", "diagnostics")
        if failures:
            c.fail(f"diagnostics.validationFailures is not empty ({len(failures)} entries)")

    if counts is not None:
        n_features = c.integer(counts, "features", "metadata.counts")
        n_issues = c.integer(counts, "issues", "metadata.counts")
        n_req = c.integer(counts, "requirements", "metadata.counts")
        n_elig = c.integer(counts, "matcherEligibleRequirements", "metadata.counts")
        for label, declared, actual in (
            ("features", n_features, len(features)),
            ("issues", n_issues, len(issues)),
            ("requirements", n_req, len(records)),
            ("matcherEligibleRequirements", n_elig, len(eligible)),
        ):
            if declared >= 0 and declared != actual:
                c.fail(f"metadata.counts.{label} declares {declared} but the inventory has {actual}")
    return c.errors, tuple(eligible), meta


def is_portable_source_reference(reference: str) -> bool:
    """`<corpus path>`, `@<root>` or `@<root>/<path>` (see scope.py); never absolute, never `..`."""
    if not isinstance(reference, str) or not reference:
        return False
    if reference.startswith("@"):
        name, _, relative = reference[1:].partition("/")
        return bool(re.match(r"^[A-Za-z][A-Za-z0-9_-]*$", name)) and (
            not relative or is_portable_relative_path(relative))
    return is_portable_relative_path(reference)


def check_execution_conditions(c: "_Checker", t: dict, where: str) -> None:
    """Rules for the optional `executionConditions` list.

    A condition that was evaluated statically (`true` or `false`) names the source it was evaluated from and
    the evidence. `enabled` needs every condition resolved `false`; `conditional` needs at least one
    `unresolved` condition; a condition resolved `true` means the test never runs, so the state cannot be
    executable. This keeps a test from becoming unconditionally `enabled` without evidence.
    """
    if "executionConditions" not in t:
        return
    items = t["executionConditions"]
    if not isinstance(items, list):
        c.fail(f"{where}.executionConditions must be a list")
        return
    resolutions = []
    for j, item in enumerate(items):
        at = f"{where}.executionConditions[{j}]"
        if not isinstance(item, dict):
            c.fail(f"{at} must be an object")
            continue
        missing = [k for k in CONDITION_FIELDS if k not in item]
        if missing:
            c.fail(f"{at} is missing {missing}")
            continue
        if not all(isinstance(item[k], str) for k in CONDITION_FIELDS):
            c.fail(f"{at}: {', '.join(CONDITION_FIELDS)} must be strings")
            continue
        resolution = item["resolution"]
        if resolution not in CONDITION_RESOLUTIONS:
            c.fail(f"{at}.resolution must be one of {sorted(CONDITION_RESOLUTIONS)}")
            continue
        resolutions.append(resolution)
        if not item["construct"].strip():
            c.fail(f"{at}.construct must name the condition as written in the source")
        if not item["evidence"].strip():
            c.fail(f"{at}.evidence must explain the resolution")
        if item["source"] and not is_portable_source_reference(item["source"]):
            c.fail(f"{at}.source must be a corpus path or @root reference, not '{item['source']}'")
        if resolution != "unresolved" and not item["source"]:
            c.fail(f"{at}: a condition resolved '{resolution}' must name the source it was evaluated from")
    state = t.get("executionState")
    if state == "enabled" and any(r != "false" for r in resolutions):
        c.fail(f"{where}: executionState 'enabled' requires every execution condition resolved 'false'")
    if state == "conditional" and "unresolved" not in resolutions:
        c.fail(f"{where}: executionState 'conditional' requires at least one 'unresolved' execution condition")
    if "true" in resolutions and state in EXECUTABLE_STATES:
        c.fail(f"{where}: a condition resolved 'true' means the test never runs; executionState cannot be "
               f"'{state}'")


def check_tests(data: Any) -> tuple[list[str], tuple[TestCase, ...], dict]:
    """Validate a test inventory. Returns (errors, matcher-eligible tests, metadata)."""
    c = _Checker()
    if not isinstance(data, dict):
        return ["root must be an object"], (), {}
    if data.get("schemaVersion") != TESTS_SCHEMA:
        c.fail(f"schemaVersion must be '{TESTS_SCHEMA}'")
    meta, counts = _check_metadata(c, data)
    if "discoveryScope" in meta and not isinstance(meta["discoveryScope"], dict):
        c.fail("metadata.discoveryScope must be an object")
    records = c.array(data, "tests", "root")

    seen: set[str] = set()
    eligible: list[TestCase] = []
    status_counts = {"resolved": 0, "unresolved": 0, "pending": 0}
    for i, t in enumerate(records):
        where = f"tests[{i}]"
        if not isinstance(t, dict):
            c.fail(f"{where} must be an object")
            continue
        c.required(t, TEST_FIELDS, where)
        sid = c.string(t, "stableId", where)
        file = c.string(t, "file", where)
        if file and not is_portable_relative_path(file):
            c.fail(f"{where}.file must be a relative POSIX path inside the corpus")
        line = c.integer(t, "line", where)
        suite = c.strings(t, "suitePath", where)
        title = c.string(t, "title", where)
        project = c.string(t, "project", where)
        if sid and file and title and project and sid != make_test_id(file, suite, title, project):
            c.fail(f"{where}.stableId must equal '<file>::<suitePath joined by \" > \">::<title>::<project>'")
        if sid in seen:
            c.fail(f"{where}.stableId '{sid}' is duplicated")
        seen.add(sid)
        tags = c.strings(t, "tags", where)
        category = t.get("category")
        if category not in CATEGORIES:
            c.fail(f"{where}.category must be one of {sorted(CATEGORIES)}")
        is_eligible = c.boolean(t, "matcherEligible", where)
        if category in CATEGORIES and is_eligible != (category == "product"):
            c.fail(f"{where}: matcherEligible must be true exactly for product tests")
        analysis = t.get("analysisStatus")
        if analysis not in ANALYSIS_STATUSES:
            c.fail(f"{where}.analysisStatus must be one of {sorted(ANALYSIS_STATUSES)}")
        elif is_eligible and analysis == "notAnalyzed":
            c.fail(f"{where}: matcher-eligible tests must be analyzed")
        execution = t.get("executionState")
        if execution not in EXECUTION_STATES:
            c.fail(f"{where}.executionState must be one of {list(EXECUTION_STATES)}")
        c.string(t, "executionEvidence", where, allow_empty=True)
        check_execution_conditions(c, t, where)
        coverage = t.get("coverageState")
        if coverage not in COVERAGE_STATES:
            c.fail(f"{where}.coverageState must be one of {sorted(COVERAGE_STATES)}")
        elif execution in EXECUTION_STATES:
            expected = "executable" if execution in EXECUTABLE_STATES else "intendedOnly"
            if coverage != expected:
                c.fail(f"{where}: executionState '{execution}' requires coverageState '{expected}'")
        summary = c.string(t, "summary", where, allow_empty=True)
        steps = c.strings(t, "steps", where)
        assertions = c.strings(t, "assertions", where)
        outcomes = c.strings(t, "expectedOutcomes", where)
        preconditions = c.strings(t, "preconditions", where)
        c.strings(t, "pageObjects", where)
        c.strings(t, "fixtures", where)
        helpers = c.strings(t, "helpers", where)
        unresolved = c.strings(t, "unresolvedDependencies", where)
        if is_eligible and analysis == "unresolved" and not unresolved:
            c.fail(f"{where}: unresolved tests must name their unresolvedDependencies")
        trail = t.get("implementationTrail")
        if not isinstance(trail, list) or not all(
            isinstance(x, dict) and isinstance(x.get("file"), str) and isinstance(x.get("symbol"), str)
            and isinstance(x.get("role"), str) for x in trail
        ):
            c.fail(f"{where}.implementationTrail must be a list of {{file, symbol, role}} objects")
        if is_eligible and analysis == "resolved" and not summary.strip():
            c.fail(f"{where}: resolved tests need a summary")
        if is_eligible and analysis in status_counts:
            status_counts[analysis] += 1
        if is_eligible:
            eligible.append(TestCase(
                sid, file, line, suite, title, project, tags, str(category), is_eligible,
                str(analysis), str(execution), str(coverage), summary, steps, assertions, outcomes,
                preconditions, helpers, unresolved,
            ))

    if counts is not None:
        declared = {k: c.integer(counts, k, "metadata.counts") for k in (
            "discovered", "eligible", "completed", "resolved", "unresolved", "pending")}
        actual = {
            "discovered": len(records),
            "eligible": len(eligible),
            "resolved": status_counts["resolved"],
            "unresolved": status_counts["unresolved"],
            "pending": status_counts["pending"],
        }
        actual["completed"] = actual["resolved"] + actual["unresolved"]
        for key, value in actual.items():
            if declared[key] >= 0 and declared[key] != value:
                c.fail(f"metadata.counts.{key} declares {declared[key]} but the inventory has {value}")
        if declared["completed"] != declared["resolved"] + declared["unresolved"]:
            c.fail("metadata.counts: completed must equal resolved + unresolved")
        if declared["eligible"] != declared["completed"] + declared["pending"]:
            c.fail("metadata.counts: eligible must equal completed + pending")
        if declared["pending"] != 0:
            c.fail("metadata.counts.pending must be 0 in a complete inventory")
    return c.errors, tuple(eligible), meta


def _load(path: Path, checker) -> LoadedInventory:
    path = Path(path)
    try:
        data = read_json(path)
    except JsonReadError as exc:
        raise InventoryError(path, [str(exc)]) from exc
    errors, items, meta = checker(data)
    if errors:
        raise InventoryError(path, errors)
    return LoadedInventory(path=path, sha256=sha256_file(path), metadata=meta, items=items)


def load_requirements(path: Path) -> LoadedInventory:
    return _load(path, check_requirements)


def load_tests(path: Path) -> LoadedInventory:
    return _load(path, check_tests)
