"""Adjudicator seam. Offline: golden-label replay. Host agent: file exchange (ADR-26). Live: provider
modules loaded on demand (ADR-24)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from .common import JsonReadError, read_json, sha256_file
from .prompt import CLASSIFICATIONS

GOLDEN_SCHEMA = "golden-labels/3"


class AdapterError(Exception):
    """Adjudicator failure.

    request_sent: False when the request certainly did not reach any external service,
    True or None when it may have (outcome unknown; resending could bill twice).
    """

    def __init__(self, message: str, *, request_sent: bool | None):
        super().__init__(message)
        self.request_sent = request_sent


class ResponsePending(AdapterError):
    """No answer is available yet: the request was handed to a host agent (ADR-26).

    Nothing was sent anywhere. The run leaves the requirement pending and continues with the next one.
    """

    def __init__(self, message: str):
        super().__init__(message, request_sent=False)


COMPLETIONS = ("complete","truncated", "refused", "incomplete", "malformed")


@dataclass(frozen=True)
class AdjudicatorResponse:
    """What an adjudicator returned, before validation.

    completion: "complete" when the provider finished normally. Anything else ("truncated", "refused",
    "incomplete", "malformed") is recorded and makes the verdict indeterminate; it is never resent.
    metadata: provider-neutral facts for audit and usage accounting (requestId, stopReason, usage,
    durationMs, ...). Never credentials.
    """

    raw_text: str
    adapter: str
    model: str | None
    completion: str = "complete"
    metadata: dict = field(default_factory=dict)


class Adjudicator(Protocol):
    name: str

    def identity(self) -> dict: ...

    def adjudicate(self, request: dict) -> AdjudicatorResponse: ...


class GoldenReplayAdjudicator:
    """Replays human-approved labels as if a model had answered.

    Candidates without a label are classified `rejected`. A requirement without labels raises
    AdapterError(request_sent=False): nothing external was contacted.
    """

    name = "golden"

    def __init__(self, path: Path):
        self.path = Path(path)
        try:
            data = read_json(self.path)
        except JsonReadError as exc:
            raise AdapterError(str(exc), request_sent=False) from exc
        errors = check_golden(data)
        if errors:
            raise AdapterError(f"{self.path}: " + "; ".join(errors), request_sent=False)
        self.labels: dict = data["requirements"]
        self.sha256 = sha256_file(self.path)

    def identity(self) -> dict:
        return {"adapter": self.name, "goldenLabelsSha256": self.sha256}

    def adjudicate(self, request: dict) -> AdjudicatorResponse:
        entry = self.labels.get(request["requirementId"])
        if entry is None:
            raise AdapterError(f"no golden label for {request['requirementId']}", request_sent=False)
        by_test = entry["labels"]
        candidates = []
        for view in request["candidates"]:
            test_id = request["candidateTestIds"][view["label"]]
            label = by_test.get(test_id)
            if label is None:
                candidates.append({
                    "label": view["label"], "classification": "rejected", "testQuote": None,
                    "outcomeEvidence": [], "gaps": [], "rationale": "Not labelled as related.",
                })
            else:
                candidates.append({
                    "label": view["label"],
                    "classification": label["classification"],
                    "testQuote": label.get("testQuote"),
                    "outcomeEvidence": [dict(e) for e in label.get("outcomeEvidence", [])],
                    "gaps": list(label.get("gaps", [])),
                    "rationale": label.get("rationale", ""),
                })
        response = {
            "candidates": candidates,
            "coverageUncertainty": entry.get("coverageUncertainty"),
        }
        return AdjudicatorResponse(json.dumps(response, ensure_ascii=False), self.name, None)


def check_golden(data: object) -> list[str]:
    errors: list[str] = []
    if not isinstance(data, dict) or data.get("schemaVersion") != GOLDEN_SCHEMA:
        return [f"schemaVersion must be '{GOLDEN_SCHEMA}'"]
    reqs = data.get("requirements")
    if not isinstance(reqs, dict):
        return ["requirements must be an object keyed by requirement stable ID"]
    for rid, entry in reqs.items():
        where = f"requirements['{rid}']"
        if not isinstance(entry, dict):
            errors.append(f"{where} must be an object")
            continue
        if "expectedOutcomes" in entry:
            errors.append(f"{where}.expectedOutcomes is not allowed: outcomes belong to the requirements inventory")
        unc = entry.get("coverageUncertainty")
        if unc is not None and not isinstance(unc, str):
            errors.append(f"{where}.coverageUncertainty must be a string or null")
        labels = entry.get("labels")
        if not isinstance(labels, dict):
            errors.append(f"{where}.labels must be an object keyed by test stable ID")
            continue
        for tid, label in labels.items():
            if not isinstance(label, dict) or label.get("classification") not in CLASSIFICATIONS:
                errors.append(f"{where}.labels['{tid}'].classification must be one of {list(CLASSIFICATIONS)}")
                continue
            evidence = label.get("outcomeEvidence", [])
            if not isinstance(evidence, list) or not all(
                isinstance(e, dict) and set(e) == {"outcomeId", "assertionQuote"} for e in evidence
            ):
                errors.append(f"{where}.labels['{tid}'].outcomeEvidence must be a list of "
                              "{outcomeId, assertionQuote} objects")
    return errors


def create_adjudicator(settings) -> Adjudicator:
    if settings.adapter == "golden":
        return GoldenReplayAdjudicator(settings.golden_labels)
    if settings.adapter == "anthropic":
        from . import anthropic_adapter  # provider code is loaded only when a live run selects it

        return anthropic_adapter.create(settings)
    if settings.adapter == "agent":
        from . import agent_exchange

        return agent_exchange.create(settings)
    raise AdapterError(f"adapter '{settings.adapter}' is not available", request_sent=False)
