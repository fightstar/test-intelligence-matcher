"""Deterministic verdicts. The model never decides a verdict."""

from __future__ import annotations

from .prompt import CONFIRMED_GAP_PREFIX
from .validation import ValidationOutcome

VERDICTS = ("covered", "partial", "uncovered", "indeterminate")


def _entry(item: dict, test_id: str, view: dict) -> dict:
    return {
        "label": item["label"],
        "testId": test_id,
        "executionState": view["executionState"],
        "classification": item["classification"],
        "testQuote": item.get("testQuote"),
        "outcomeEvidence": [dict(e) for e in item.get("outcomeEvidence", [])],
        "gaps": list(item.get("gaps", [])),
        "rationale": item.get("rationale", ""),
    }


def aggregate(request: dict, outcome: ValidationOutcome | None) -> dict:
    """Return {verdict, reasons, outcomeStatus, expectedOutcomes, unassertedOutcomes, evidence, related,
    remainingGaps}. Expected outcomes always come from the request (the requirements inventory).

    First matching rule wins.
    """
    outcomes = [dict(o) for o in request["requirement"]["expectedOutcomes"]]
    result = {"verdict": "indeterminate", "reasons": [], "outcomeStatus": request["outcomeStatus"],
              "expectedOutcomes": outcomes, "unassertedOutcomes": [dict(o) for o in outcomes],
              "evidence": [], "related": [], "remainingGaps": []}
    # ADR-23: without a confirmed, inventory-owned outcome list no verdict can be determined.
    if request["outcomeStatus"] != "complete" or not outcomes:
        issues = "; ".join(request.get("outcomeIssues", [])) or "no expected outcomes"
        result["reasons"] = [f"expected-outcomes-not-confirmed: {request['outcomeStatus']}: {issues}"]
        return result
    if not request["candidates"]:
        result["reasons"] = ["no-candidates: there are no matcher-eligible tests to adjudicate"]
        return result
    if outcome is None or not outcome.valid:
        errors = outcome.errors if outcome else ["no response"]
        result["reasons"] = ["invalid-response"] + errors
        return result

    response = outcome.response
    ids = request["candidateTestIds"]
    views = {view["label"]: view for view in request["candidates"]}
    coverage_state = {label: view["coverageState"] for label, view in views.items()}
    items = response["candidates"]
    for item in items:
        if item["classification"] in ("full", "partial"):
            result["evidence"].append(_entry(item, ids[item["label"]], views[item["label"]]))
        elif item["classification"] in ("supporting", "uncertain"):
            result["related"].append(_entry(item, ids[item["label"]], views[item["label"]]))
    asserted = {e["outcomeId"] for entry in result["evidence"] for e in entry["outcomeEvidence"]}
    result["unassertedOutcomes"] = [o for o in outcomes if o["id"] not in asserted]

    # A disabled test can never establish coverage, so uncertainty about it cannot change the verdict.
    uncertain = [i["label"] for i in items if i["classification"] == "uncertain"]
    blocking = [label for label in uncertain if coverage_state[label] == "executable"]
    ignored = [label for label in uncertain if coverage_state[label] != "executable"]
    if blocking:
        result["reasons"] = [f"uncertain-candidate: {', '.join(blocking)}"]
        return result
    unc = response.get("coverageUncertainty")
    if unc and not unc.strip().startswith(CONFIRMED_GAP_PREFIX):
        result["reasons"] = [f"coverage-uncertainty: {unc}"]
        return result

    classes = {i["classification"] for i in items}
    if "full" in classes:
        result["verdict"] = "covered"
        result["reasons"] = ["full-candidate"]
    elif "partial" in classes:
        result["verdict"] = "partial"
        result["reasons"] = ["partial-candidate"]
        gaps: list[str] = []
        for entry in result["evidence"]:
            for gap in entry["gaps"]:
                if gap not in gaps:
                    gaps.append(gap)
        result["remainingGaps"] = gaps
    else:
        result["verdict"] = "uncovered"
        result["reasons"] = ["no-asserting-candidate-in-top-k"]
    if ignored:
        result["reasons"].append(f"uncertain-disabled-candidate-ignored: {', '.join(ignored)}")
    if unc:
        result["reasons"].append(f"confirmed-gap: {unc}")
    return result
