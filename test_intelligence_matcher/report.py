"""Coverage reports (JSON and Markdown). Reports carry no timestamps so they are reproducible."""

from __future__ import annotations

from . import PRODUCT_NAME
from .aggregate import VERDICTS

REPORT_SCHEMA = "coverage-report/5"
USAGE_KEYS = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")

SAMPLE_WARNINGS = {
    "requirements": "A SAMPLE inventory was used for the requirements: it covers only the sampled features, "
                    "so requirements outside them are not reported.",
    "tests": "A SAMPLE inventory was used for the tests: it covers only part of the test suite, so "
             "'uncovered' and 'partial' verdicts may miss tests that a FULL inventory contains.",
}


def discovery_note(scope: dict | None) -> str | None:
    """A warning when the test inventory covers only part of the discovered suite."""
    if not isinstance(scope, dict):
        return None
    left_out = (scope.get("testsNotIncluded") or 0) + (scope.get("testsExcludedByPattern") or 0)
    if not left_out:
        return None
    return (f"The test inventory covers the configured discovery scope only: {left_out} discovered test(s) "
            f"were outside it ({scope.get('specFilesNotIncluded', 0)} spec file(s) not included, "
            f"{scope.get('specFilesExcludedByPattern', 0)} excluded by pattern). 'uncovered' and 'partial' "
            "verdicts say nothing about those tests.")


def describe_discovery(scope: dict | None) -> str:
    if not isinstance(scope, dict):
        return "not recorded in the test inventory"
    included = ", ".join(scope.get("includedPaths") or []) or "all spec files"
    return (f"{scope.get('specFiles', '?')} spec file(s) analysed; included patterns: {included}; "
            f"{len(scope.get('excludedPaths') or [])} exclusion pattern(s); tests left out: "
            f"{scope.get('testsNotIncluded', 0)} not included, {scope.get('testsExcludedByPattern', 0)} "
            "excluded by pattern")

SCOPE_STATEMENT = (
    "Verdicts are based on static assertion evidence in test code, produced by adjudicating the BM25 "
    "top-K candidate tests for each requirement. They do not show that any test runs or passes. "
    "'uncovered' means that no asserting test was found among the top-K candidates."
)


def usage_totals(results: list[dict]) -> dict:
    """Usage summed over the adjudications that returned a response. Durations are provider call times."""
    totals = {"responses": 0, **{k: 0 for k in USAGE_KEYS}, "durationMs": 0, "rateLimitRetries": 0,
              "notComplete": 0, "models": []}
    for result in results:
        adjudication = result.get("adjudication")
        if not adjudication:
            continue
        totals["responses"] += 1
        usage = adjudication.get("usage") or {}
        for key in USAGE_KEYS:
            totals[key] += usage.get(key) or 0
        totals["durationMs"] += adjudication.get("durationMs") or 0
        totals["rateLimitRetries"] += adjudication.get("rateLimitRetries") or 0
        if adjudication.get("completion") != "complete":
            totals["notComplete"] += 1
        model = adjudication.get("model")
        if model and model not in totals["models"]:
            totals["models"].append(model)
    totals["models"].sort()
    return totals


def build_report(run_name: str, identity_doc: dict, checkpoint: dict, results: dict[str, dict]) -> dict:
    identity = identity_doc["identity"]
    rows = []
    summary = {"requirements": len(checkpoint["order"]), **{v: 0 for v in VERDICTS}, "pending": 0, "failed": 0}
    for requirement_id in checkpoint["order"]:
        entry = checkpoint["entries"][requirement_id]
        result = results.get(requirement_id)
        if entry["state"] == "done" and result is not None:
            summary[result["verdict"]] += 1
            rows.append({k: v for k, v in result.items() if k not in ("schemaVersion",)})
        else:
            key = "failed" if entry["state"] == "failed" else "pending"
            summary[key] += 1
            rows.append({"requirementId": requirement_id, "verdict": None, "state": entry["state"]})
    complete = summary["pending"] == 0 and summary["failed"] == 0
    modes = identity.get("inventoryModes", {})
    scope_notes = [SAMPLE_WARNINGS[kind] for kind in ("requirements", "tests") if modes.get(kind) == "SAMPLE"]
    discovery = identity.get("testDiscoveryScope")
    if note := discovery_note(discovery):
        scope_notes.append(note)
    cutoff_risks = [r["requirementId"] for r in rows
                    if ((r.get("retrieval") or {}).get("nearCutoff") or 0) > 0]
    return {
        "schemaVersion": REPORT_SCHEMA,
        "product": PRODUCT_NAME,
        "run": {
            "name": run_name,
            "identityDigest": identity_doc["identityDigest"],
            "adapter": identity["adjudicator"].get("adapter"),
            "configuredModel": identity["adjudicator"].get("model"),
            "complete": complete,
            "adjudicatorAttempts": sum(e["attempts"] for e in checkpoint["entries"].values()),
            "usage": usage_totals([results[r] for r in checkpoint["order"] if r in results]),
        },
        "scope": {
            "retrieval": "bm25",
            "topK": identity["retrieval"]["topK"],
            "staticEvidenceOnly": True,
            "inventoryModes": modes,
            "testDiscovery": discovery,
            "retrievalCutoffRisks": cutoff_risks,
            "statement": SCOPE_STATEMENT,
            "notes": scope_notes,
        },
        "summary": summary,
        "results": rows,
    }


def _quote(text: str | None) -> str:
    return "" if not text else "`" + text.replace("`", "'") + "`"


def render_markdown(report: dict) -> str:
    s = report["summary"]
    run = report["run"]
    lines = [
        f"# {PRODUCT_NAME} — coverage report",
        "",
        f"- Run: `{run['name']}` (identity `{run['identityDigest'][:12]}`), adapter `{run['adapter']}`",
        f"- Complete: {'yes' if run['complete'] else 'no'}",
        *[f"- Adjudication: {u['responses']} response(s), {run['adjudicatorAttempts']} attempt(s), models "
          f"{', '.join(u['models']) or 'n/a'}, tokens in {u['input_tokens']} / out {u['output_tokens']}, "
          f"provider time {u['durationMs'] / 1000:.1f} s, not complete {u['notComplete']}"
          for u in [run["usage"]]],
        f"- Scope: {report['scope']['statement']}",
        *[f"- Inventory modes: requirements {m.get('requirements')}, tests {m.get('tests')}"
          for m in [report["scope"].get("inventoryModes") or {}] if m],
        f"- Test discovery scope: {describe_discovery(report['scope'].get('testDiscovery'))}",
        *[f"- **Warning:** {note}" for note in report["scope"].get("notes", [])],
        *[f"- Retrieval cut-off: {len(risks)} requirement(s) have tests just below rank "
          f"{report['scope']['topK']} that were not adjudicated (see each requirement)"
          for risks in [report["scope"].get("retrievalCutoffRisks") or []] if risks],
        "",
        "| Requirements | Covered | Partial | Uncovered | Indeterminate | Pending | Failed |",
        "|---:|---:|---:|---:|---:|---:|---:|",
        f"| {s['requirements']} | {s['covered']} | {s['partial']} | {s['uncovered']} | "
        f"{s['indeterminate']} | {s['pending']} | {s['failed']} |",
        "",
        "## Requirements",
        "",
    ]
    for row in report["results"]:
        if row.get("verdict") is None:
            lines += [f"### {row['requirementId']}", "", f"- State: {row['state']}", ""]
            continue
        lines += [f"### {row['requirementId']} — {row['title']}", "", f"- Verdict: **{row['verdict']}**",
                  f"- Reasons: {'; '.join(row['reasons'])}"]
        texts = {o["id"]: o["text"] for o in row.get("expectedOutcomes", [])}
        if row.get("outcomeStatus") != "complete":
            lines.append(f"- Expected outcomes not confirmed in the requirements inventory: {row.get('outcomeStatus')}")
        if texts:
            lines.append("- Expected outcomes (requirements inventory): "
                         + "; ".join(f"{oid} {text}" for oid, text in texts.items()))
        for ev in row["evidence"]:
            state = ev.get("executionState")
            shown = ev["classification"] if state in (None, "enabled") else f"{ev['classification']}, {state}"
            lines.append(f"- Evidence ({shown}): `{ev['testId']}`")
            for item in ev["outcomeEvidence"]:
                oid = item["outcomeId"]
                lines.append(f"  - {oid} {texts.get(oid, '')}: asserted by {_quote(item['assertionQuote'])}")
            for gap in ev["gaps"]:
                lines.append(f"  - Gap: {gap}")
        for rel in row["related"]:
            lines.append(f"- Related, not coverage ({rel['classification']}): `{rel['testId']}`")
        if row.get("unassertedOutcomes"):
            lines.append("- Outcomes without assertion evidence: "
                         + "; ".join(f"{o['id']} {o['text']}" for o in row["unassertedOutcomes"]))
        if row["remainingGaps"]:
            lines.append(f"- Remaining aspects not confirmed: {'; '.join(row['remainingGaps'])}")
        cut = row.get("retrieval") or {}
        if cut.get("nearCutoff"):
            lines.append(f"- Retrieval cut-off: {cut['nearCutoff']} test(s) below rank {cut['topK']} scored at "
                         f"least {round(cut['nearCutoffRatio'] * 100)}% of the rank-{cut['topK']} score "
                         f"({cut['scoreAtCutoff']:.2f}) and were not adjudicated")
        if cut.get("unmatchedQueryTerms") and row["verdict"] != "covered":
            lines.append("- Requirement terms found in no test: " + ", ".join(cut["unmatchedQueryTerms"]))
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
