"""Deterministic Playwright discovery plumbing.

Input: the JSON written by `npx playwright test --list --reporter=json`, which lists tests without
running them. Output: a discovery manifest with stable IDs, categories and static execution hints.
Semantic analysis is not done here; the Test Inventory agent does it.
"""

from __future__ import annotations

from fnmatch import fnmatch
from pathlib import Path

from .inventory import is_portable_relative_path, make_test_id

DISCOVERY_SCHEMA = "test-discovery/1"


def read_external_skip_list(path: Path | None) -> set[str]:
    """One test stable ID per line; blank lines and lines starting with '#' are ignored."""
    if path is None:
        return set()
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    return {line.strip() for line in lines if line.strip() and not line.strip().startswith("#")}


def _hint(annotations: list[dict], expected_status: str | None, externally_skipped: bool) -> str:
    types = {a.get("type") for a in annotations if isinstance(a, dict)}
    # Same precedence as the Test Inventory agent: externallySkipped, blocked, fixme, skip, enabled.
    if externally_skipped:
        return "externallySkipped"
    if "fail" in types or expected_status == "failed":
        return "blocked"
    if "fixme" in types:
        return "fixme"
    if "skip" in types or expected_status == "skipped":
        return "skip"
    return "enabled"


def discover(
    list_json: dict,
    *,
    non_product_projects: tuple[str, ...] = (),
    excluded_paths: tuple[str, ...] = (),
    external_skips: set[str] | None = None,
    source_sha256: str = "",
    included_paths: tuple[str, ...] = (),
) -> dict:
    """Discovery scope: a spec file is kept when it matches an `included_paths` pattern (all files when
    there are none) and no `excluded_paths` pattern. Dependency roots never affect discovery."""
    external_skips = external_skips or set()
    records: list[dict] = []
    excluded: list[str] = []
    issues: list[str] = []
    not_included: set[str] = set()
    pattern_excluded: set[str] = set()
    kept_files: set[str] = set()
    tally = {"notIncluded": 0, "byPattern": 0}

    for error in list_json.get("errors", []) or []:
        message = error.get("message") if isinstance(error, dict) else str(error)
        issues.append(f"reporter error: {message}")

    def walk(suite: dict, suite_path: list[str]) -> None:
        for spec in suite.get("specs", []) or []:
            file = str(spec.get("file") or suite.get("file") or "").replace("\\", "/")
            if not is_portable_relative_path(file):
                issues.append(f"spec '{spec.get('title')}' has a non-portable file path: {file}")
                continue
            for test in spec.get("tests", []) or []:
                project = test.get("projectName") or ""
                stable_id = make_test_id(file, suite_path, spec.get("title", ""), project)
                if included_paths and not any(fnmatch(file, pattern) for pattern in included_paths):
                    excluded.append(stable_id)
                    not_included.add(file)
                    tally["notIncluded"] += 1
                    continue
                if any(fnmatch(file, pattern) for pattern in excluded_paths):
                    excluded.append(stable_id)
                    pattern_excluded.add(file)
                    tally["byPattern"] += 1
                    continue
                kept_files.add(file)
                annotations = [a for a in test.get("annotations", []) or [] if isinstance(a, dict)]
                category = "nonProduct" if project in non_product_projects else "product"
                records.append({
                    "stableId": stable_id,
                    "file": file,
                    "line": spec.get("line", 0),
                    "suitePath": list(suite_path),
                    "title": spec.get("title", ""),
                    "project": project,
                    "tags": list(spec.get("tags", []) or []),
                    "category": category,
                    "matcherEligible": category == "product",
                    "executionStateHint": _hint(annotations, test.get("expectedStatus"),
                                                stable_id in external_skips),
                    "annotations": [{"type": a.get("type"), "description": a.get("description")}
                                    for a in annotations],
                })
        for child in suite.get("suites", []) or []:
            walk(child, suite_path + [child.get("title", "")])

    for root in list_json.get("suites", []) or []:
        # A root suite represents a file; its title is the file path, not a describe block.
        walk(root, [])

    seen: dict[str, int] = {}
    for record in records:
        seen[record["stableId"]] = seen.get(record["stableId"], 0) + 1
    for stable_id, count in sorted(seen.items()):
        if count > 1:
            issues.append(f"duplicate stable ID ({count} tests): {stable_id}")

    records.sort(key=lambda r: (r["file"], r["line"], r["stableId"]))
    product = sum(1 for r in records if r["category"] == "product")
    return {
        "schemaVersion": DISCOVERY_SCHEMA,
        "source": {"listJsonSha256": source_sha256},
        "counts": {
            "discovered": len(records),
            "product": product,
            "nonProduct": len(records) - product,
            "excluded": len(excluded),
        },
        "scope": {
            "includedPaths": list(included_paths),
            "excludedPaths": list(excluded_paths),
            "nonProductProjects": list(non_product_projects),
            "specFiles": len(kept_files),
            "specFilesNotIncluded": len(not_included),
            "specFilesExcludedByPattern": len(pattern_excluded),
            "testsNotIncluded": tally["notIncluded"],
            "testsExcludedByPattern": tally["byPattern"],
        },
        "tests": records,
        "excluded": sorted(excluded),
        "issues": issues,
    }
