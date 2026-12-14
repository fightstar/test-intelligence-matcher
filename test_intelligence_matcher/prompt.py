"""Adjudication request: fixed instructions, candidate evidence and the strict output schema."""

from __future__ import annotations

import json

from .common import digest
from .inventory import Requirement
from .retrieval import Candidate

PROMPT_VERSION = "adjudication-prompt/6"

CLASSIFICATIONS = ("full", "partial", "supporting", "rejected", "uncertain")
POSITIVE_CLASSIFICATIONS = frozenset({"full", "partial"})
CONFIRMED_GAP_PREFIX = "No candidate asserts"

INSTRUCTIONS = """You decide whether automated tests verify one software requirement.
You receive one requirement and a fixed list of candidate tests labelled C01, C02, and so on.
The requirement lists its expected outcomes, each with an identifier (out-1, out-2, and so on). The list is
fixed and complete for this decision: never add, remove, replace, merge, split or reword an outcome.
Classify every candidate exactly once:
- full: the test asserts every expected outcome completely, in its full meaning (rule 9).
- partial: the test asserts at least one expected outcome, but not all of them or not completely (rule 9).
  List each missing or incomplete aspect in gaps.
- supporting: the test is relevant to this specific requirement (rule 8) but cannot establish coverage.
  It performs actions or establishes prerequisites directly relevant to this requirement without
  asserting an expected outcome, or it asserts one but is disabled.
- rejected: the test is not relevant to this specific requirement (rule 8).
- uncertain: the test's visible evidence concerns the requirement and the test could establish coverage,
  but the evidence shown is not sufficient to decide.

Rules:
1. Only an assertion verifies behavior. Actions, navigation, setup, titles and rationale text never justify
   full or partial.
2. For full or partial, give outcomeEvidence: one entry per expected outcome the test asserts, with the
   outcome's identifier in outcomeId and the asserting text copied verbatim from the candidate's
   assertions. Use each identifier at most once per candidate. full needs an entry for every expected
   outcome. Copy supporting text verbatim from the candidate into testQuote. Every other classification
   has an empty outcomeEvidence.
3. A candidate can be full or partial only if its coverageState is executable, its executionState is
   enabled or conditional, and its analysisStatus is resolved.
4. A disabled test (coverageState intendedOnly: skip, fixme, blocked or externallySkipped) never establishes
   coverage, whatever it asserts. Classify it supporting when it is relevant to this requirement
   (rule 8), otherwise rejected, and never uncertain. A disabled test is not a reason for coverageUncertainty.
5. Use only the evidence shown. Never infer what code that is not shown does, in either direction: do not
   assume it asserts an expected outcome, and do not assume it does not. Judge an unresolved test from
   what is shown (title, steps, helpers, their arguments, unresolved dependencies) and ask what the code
   that cannot be inspected evidently does:
   - It performs or verifies the behavior this requirement is about, in this requirement's scenario: the
     test is uncertain, because the hidden code may assert an expected outcome. A title or summary that
     names another result of the same behavior does not exclude this; hidden checks are not limited to
     what the title says.
   - It concerns other behavior, even if the visible part of the test performs some of this requirement's
     actions as setup: the test is rejected. Code that is not shown is never by itself a reason for
     uncertain.
   For uncertain, copy the visible evidence that relates the hidden code to the requirement into testQuote.
6. full has an empty gaps list; partial has at least one gap.
7. Set coverageUncertainty to null, or to one short sentence. When no executable candidate asserts an
   expected outcome and no candidate is uncertain, that is a confirmed gap: write "No candidate asserts <behavior>.", even if a disabled
   candidate asserts it. Never write it when a candidate is full. Any other text means the coverage
   cannot be decided.
8. Relevance is specific to this requirement and its scenario. A test that repeats similar actions in a
   different scenario, with different relevant preconditions or a different expected behavior, is
   rejected unless its own evidence independently supports this requirement. A test that only shares UI
   components, terminology, page objects or implementation methods with this requirement, without
   evidence specific to it, is rejected. Shared actions or similar wording alone never justify
   supporting.
9. Judge each expected outcome by its complete meaning, read together with the requirement's statement
   and acceptance criteria: universal scope (all, every, or a plural that refers to the whole set, such as
   "the matching items"), exclusivity (only), exact values and counts, minimum and maximum limits, absence
   of a behavior or result, uniqueness, and the preconditions and scope it applies to. An assertion
   verifies an outcome completely only if, together with the data the test visibly controls and its
   preconditions, it establishes that whole meaning. One example does not prove a universal or exclusive
   outcome: asserting that one known item is listed does not show that every matching item is listed or
   that other items are excluded, unless the test's controlled data and assertions settle it (for example,
   the test creates a known set of items and asserts the exact result). A value inside a limit does not
   verify the limit. A check in a narrower or different scope verifies only that scope. When an assertion
   establishes only part of an outcome's meaning, the candidate is partial and gaps names the missing part.
Return only a JSON object that matches the output schema."""

_NULLABLE_STRING = {"type": ["string", "null"]}
_TEXT = {"type": "string", "minLength": 1}

OUTCOME_ID_PATTERN = "^out-[1-9][0-9]*$"

RESPONSE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["candidates", "coverageUncertainty"],
    "properties": {
        "coverageUncertainty": _NULLABLE_STRING,
        "candidates": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["label", "classification", "testQuote", "outcomeEvidence", "gaps", "rationale"],
                "properties": {
                    "label": {"type": "string", "pattern": "^C[0-9]{2}$"},
                    "classification": {"enum": list(CLASSIFICATIONS)},
                    "testQuote": _NULLABLE_STRING,
                    "outcomeEvidence": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["outcomeId", "assertionQuote"],
                            "properties": {"outcomeId": {"type": "string", "pattern": OUTCOME_ID_PATTERN},
                                           "assertionQuote": _TEXT},
                        },
                    },
                    "gaps": {"type": "array", "items": {"type": "string"}},
                    "rationale": {"type": "string"},
                },
            },
        },
    },
}


def candidate_view(candidate: Candidate) -> dict:
    t = candidate.test
    return {
        "label": candidate.label,
        "title": t.title,
        "suitePath": list(t.suite_path),
        "project": t.project,
        "analysisStatus": t.analysis_status,
        "executionState": t.execution_state,
        "coverageState": t.coverage_state,
        "summary": t.summary,
        "steps": list(t.steps),
        "assertions": list(t.assertions),
        "testOutcomeSummaries": list(t.expected_outcomes),
        "preconditions": list(t.preconditions),
        "helpers": list(t.helpers),
        "unresolvedDependencies": list(t.unresolved_dependencies),
    }


def build_request(requirement: Requirement, candidates: list[Candidate]) -> dict:
    """The full request. Only `requirement` and `candidates` are shown to a model.

    `candidateTestIds` maps labels to tests. `outcomeStatus` and `outcomeIssues` qualify the inventory-owned
    outcome list; a request whose outcomes are not confirmed is never sent (ADR-23).
    """
    return {
        "promptVersion": PROMPT_VERSION,
        "requirementId": requirement.stable_id,
        "requirement": {
            "title": requirement.title,
            "statement": requirement.statement,
            "acceptanceCriteria": list(requirement.acceptance_criteria),
            "expectedOutcomes": [{"id": o.id, "text": o.text} for o in requirement.expected_outcomes],
        },
        "outcomeStatus": requirement.outcome_status,
        "outcomeIssues": list(requirement.outcome_issues),
        "candidates": [candidate_view(c) for c in candidates],
        "candidateTestIds": {c.label: c.test.stable_id for c in candidates},
    }


def request_digest(request: dict) -> str:
    return digest({"request": request, "instructions": INSTRUCTIONS, "schema": RESPONSE_SCHEMA})


def render_prompt(request: dict) -> str:
    """Text for a host agent: instructions, requirement and candidates (without test IDs)."""
    payload = {"requirement": request["requirement"], "candidates": request["candidates"]}
    return (
        f"{INSTRUCTIONS}\n\nOutput schema:\n{json.dumps(RESPONSE_SCHEMA, indent=2)}\n\n"
        f"Input:\n{json.dumps(payload, indent=2, ensure_ascii=False)}\n"
    )
