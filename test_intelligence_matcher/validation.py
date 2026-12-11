"""Deterministic validation of an adjudication response. Validation never upgrades a result.

Expected outcomes are owned by the requirements inventory (ADR-23). The response refers to them by
identifier only; it cannot add, remove, replace or redefine them.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from .common import contains_verbatim
from .inventory import TestCase
from .prompt import CLASSIFICATIONS, CONFIRMED_GAP_PREFIX, POSITIVE_CLASSIFICATIONS

_TOP_KEYS = {"candidates", "coverageUncertainty"}
_CANDIDATE_KEYS = {"label", "classification", "testQuote", "outcomeEvidence", "gaps", "rationale"}
_EVIDENCE_KEYS = {"outcomeId", "assertionQuote"}


@dataclass
class ValidationOutcome:
    valid: bool
    errors: list[str] = field(default_factory=list)
    response: dict | None = None


def _optional_str(value: object) -> bool:
    return value is None or isinstance(value, str)


def expected_outcome_ids(request: dict) -> list[str]:
    return [o["id"] for o in request["requirement"]["expectedOutcomes"]]


def _check_evidence(where: str, evidence: object, outcome_ids: list[str], test: TestCase,
                    errors: list[str]) -> set[str]:
    """Return the expected outcome IDs this candidate backs with a verbatim assertion."""
    if not isinstance(evidence, list):
        errors.append(f"{where}.outcomeEvidence must be an array")
        return set()
    backed: set[str] = set()
    referenced: list[str] = []
    for j, entry in enumerate(evidence):
        at = f"{where}.outcomeEvidence[{j}]"
        if not isinstance(entry, dict) or set(entry) != _EVIDENCE_KEYS:
            errors.append(f"{at} must be an object with keys {sorted(_EVIDENCE_KEYS)}")
            continue
        outcome_id, quote = entry["outcomeId"], entry["assertionQuote"]
        if not isinstance(outcome_id, str) or outcome_id not in outcome_ids:
            errors.append(f"{at}.outcomeId {outcome_id!r} is not an expected outcome of this requirement")
            continue
        if outcome_id in referenced:
            errors.append(f"{at}.outcomeId '{outcome_id}' is referenced more than once")
            continue
        referenced.append(outcome_id)
        if not isinstance(quote, str) or not quote.strip() or not contains_verbatim(list(test.assertions), quote):
            errors.append(f"{at}.assertionQuote is not verbatim from the candidate's assertions")
            continue
        backed.add(outcome_id)
    return backed


def validate_response(request: dict, raw_text: str, tests_by_id: dict[str, TestCase]) -> ValidationOutcome:
    errors: list[str] = []
    outcome_ids = expected_outcome_ids(request)
    if not outcome_ids or request.get("outcomeStatus") != "complete":
        # Defense in depth: such a request is never sent, and its response can never be accepted.
        return ValidationOutcome(False, ["the requirement has no confirmed expected outcomes"])
    try:
        response = json.loads(raw_text)
    except (json.JSONDecodeError, TypeError) as exc:
        return ValidationOutcome(False, [f"response is not valid JSON: {exc}"])
    if not isinstance(response, dict):
        return ValidationOutcome(False, ["response must be a JSON object"])

    keys = set(response)
    if keys != _TOP_KEYS:
        missing, extra = sorted(_TOP_KEYS - keys), sorted(keys - _TOP_KEYS)
        errors.append(f"response keys mismatch (missing {missing}, unexpected {extra})")
        if "expectedOutcomes" in keys:
            errors.append("the response must not define expectedOutcomes: they belong to the requirements inventory")

    unc = response.get("coverageUncertainty")
    if not _optional_str(unc):
        errors.append("coverageUncertainty must be a string or null")

    expected = {view["label"] for view in request["candidates"]}
    seen: list[str] = []
    candidates = response.get("candidates")
    if not isinstance(candidates, list):
        errors.append("candidates must be an array")
        candidates = []
    for i, item in enumerate(candidates):
        where = f"candidates[{i}]"
        if not isinstance(item, dict):
            errors.append(f"{where} must be an object")
            continue
        if set(item) != _CANDIDATE_KEYS:
            errors.append(f"{where} keys mismatch")
        label = item.get("label")
        if not isinstance(label, str) or label not in expected:
            errors.append(f"{where}.label '{label}' is not a candidate in the request")
            continue
        seen.append(label)
        where = f"{where} ({label})"
        classification = item.get("classification")
        if classification not in CLASSIFICATIONS:
            errors.append(f"{where}.classification '{classification}' is not allowed")
            continue
        test = tests_by_id[request["candidateTestIds"][label]]
        test_quote, gaps = item.get("testQuote"), item.get("gaps")
        if not _optional_str(test_quote):
            errors.append(f"{where}.testQuote must be a string or null")
            continue
        if not isinstance(gaps, list) or not all(isinstance(g, str) for g in gaps):
            errors.append(f"{where}.gaps must be a list of strings")
            continue
        if not isinstance(item.get("rationale"), str):
            errors.append(f"{where}.rationale must be a string")
        if test_quote is not None and not contains_verbatim(test.evidence_fields(), test_quote):
            errors.append(f"{where}.testQuote is not verbatim from the candidate")
        evidence = item.get("outcomeEvidence")
        backed = _check_evidence(where, evidence, outcome_ids, test, errors)

        if classification in POSITIVE_CLASSIFICATIONS:
            if not test.positive_eligible:
                errors.append(
                    f"{where}: '{classification}' requires a resolved, executable test in state "
                    f"enabled or conditional (found {test.analysis_status}/{test.coverage_state}/"
                    f"{test.execution_state})"
                )
            if not evidence:
                errors.append(f"{where}: '{classification}' requires outcomeEvidence with a verbatim assertion")
            if not test_quote:
                errors.append(f"{where}: '{classification}' requires a testQuote")
        elif isinstance(evidence, list) and evidence:
            errors.append(f"{where}: '{classification}' must not carry outcomeEvidence")
        if classification == "full":
            unbacked = [o for o in outcome_ids if o not in backed]
            if unbacked:
                errors.append(f"{where}: full requires assertion evidence for every expected outcome "
                              f"(missing: {unbacked})")
            if gaps:
                errors.append(f"{where}: full must not list gaps")
        if classification == "partial" and not gaps:
            errors.append(f"{where}: partial must list at least one gap")
        if classification == "uncertain" and not test_quote:
            errors.append(f"{where}: uncertain requires a testQuote with the visible evidence that relates "
                          f"the test to the requirement")

    has_full = any(isinstance(i, dict) and i.get("classification") == "full" for i in candidates)
    if has_full and isinstance(unc, str) and unc.strip().startswith(CONFIRMED_GAP_PREFIX):
        errors.append("coverageUncertainty reports a confirmed gap, which contradicts the full classification "
                      "of every expected outcome")

    duplicates = sorted({label for label in seen if seen.count(label) > 1})
    missing = sorted(expected - set(seen))
    if duplicates:
        errors.append(f"candidates classified more than once: {duplicates}")
    if missing:
        errors.append(f"candidates not classified: {missing}")
    if errors:
        return ValidationOutcome(False, errors, response)
    return ValidationOutcome(True, [], response)
