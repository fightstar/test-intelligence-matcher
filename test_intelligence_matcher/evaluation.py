"""Evaluation of a finished run against human-approved expected verdicts (provider-neutral).

The expected verdicts and golden labels are read only here, after the run. Nothing in this module is used
while a run adjudicates, so the labels cannot influence a live request.
"""

from __future__ import annotations

import re
from pathlib import Path

from .aggregate import VERDICTS
from .common import JsonReadError, read_json, sha256_file
from .config import Profile
from .durability import RunLock, RunLockError, atomic_write_json, atomic_write_text
from .prompt import CLASSIFICATIONS
from .report import USAGE_KEYS
from .run import EXIT_ATTENTION, EXIT_FAILURE, EXIT_OK, RunFormatError, RunOutcome, _check_run_name, write_report

EVALUATION_SCHEMA = "evaluation/1"
EXPECTED_SCHEMA = "expected-verdicts/1"
NOT_DECIDED = ("pending", "failed", "notRun")
PRICE_KEYS = {"input_tokens": "input", "output_tokens": "output",
              "cache_creation_input_tokens": "cacheWrite", "cache_read_input_tokens": "cacheRead"}
_LOG_TIME = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z) ")


class EvaluationError(Exception):
    pass


def load_expected(path: Path) -> dict:
    try:
        data = read_json(path)
    except JsonReadError as exc:
        raise EvaluationError(str(exc)) from exc
    if not isinstance(data, dict) or data.get("schemaVersion") != EXPECTED_SCHEMA:
        raise EvaluationError(f"{path.name}: schemaVersion must be '{EXPECTED_SCHEMA}'")
    approval = data.get("approval")
    if not isinstance(approval, dict) or approval.get("status") != "approved":
        raise EvaluationError(f"{path.name}: expected verdicts must be human-approved (approval.status 'approved')")
    verdicts = data.get("verdicts")
    if not isinstance(verdicts, dict) or not verdicts or any(v not in VERDICTS for v in verdicts.values()):
        raise EvaluationError(f"{path.name}: verdicts must map requirement IDs to {list(VERDICTS)}")
    return verdicts


def _row(rid: str, expected: str, actual: str, row: dict | None) -> dict:
    return {"requirementId": rid, "expected": expected, "actual": actual,
            "reasons": list(row.get("reasons", [])) if row else []}


def _cost(usage: dict, prices: dict | None) -> dict | None:
    if not prices:
        return None
    total = 0.0
    unpriced = []
    for key, price_key in PRICE_KEYS.items():
        tokens = usage.get(key, 0)
        price = prices.get(price_key)
        if price is None:
            if tokens:
                unpriced.append(key)
            continue
        total += tokens * price / 1_000_000
    return {"estimatedUsd": round(total, 6), "pricesPerMTok": dict(prices), "unpricedTokens": unpriced,
            "basis": "reported token usage x the prices given on the command line; an estimate, the provider's "
                     "billing is authoritative"}


def _log_span_seconds(run_dir: Path) -> int | None:
    try:
        lines = (run_dir / "run.log").read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    from datetime import datetime
    times = [datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%SZ") for m in map(_LOG_TIME.match, lines) if m]
    return int((times[-1] - times[0]).total_seconds()) if times else None


def _candidate_agreement(rows: dict[str, dict], expected: dict[str, str], golden: dict) -> dict:
    """Post-hoc comparison of candidate classifications with the golden labels (unlabelled = rejected)."""
    matrix = {g: {a: 0 for a in CLASSIFICATIONS} for g in CLASSIFICATIONS}
    disagreements = []
    agree = total = 0
    for rid in expected:
        row = rows.get(rid)
        if not row or row.get("verdict") is None:
            continue
        labels = golden.get("requirements", {}).get(rid, {}).get("labels", {})
        for candidate in row.get("candidates", []):
            actual = candidate.get("classification")
            if actual not in CLASSIFICATIONS:
                continue  # no valid response for this requirement
            wanted = labels.get(candidate["testId"], {}).get("classification", "rejected")
            matrix[wanted][actual] += 1
            total += 1
            if wanted == actual:
                agree += 1
            elif {"full", "partial"} & {wanted, actual}:
                disagreements.append({"requirementId": rid, "testId": candidate["testId"],
                                      "golden": wanted, "actual": actual})
    return {"classified": total, "agreement": round(agree / total, 4) if total else None,
            "matrix": matrix, "positiveDisagreements": disagreements}


def build_evaluation(report: dict, expected: dict[str, str], *, golden: dict | None = None,
                     prices: dict | None = None, run_log_span: int | None = None) -> dict:
    rows = {r["requirementId"]: r for r in report["results"]}
    columns = (*VERDICTS, *NOT_DECIDED)
    matrix = {e: {a: 0 for a in columns} for e in VERDICTS}
    false_covered, false_uncovered, partial_diff, indeterminate, failures, not_decided = [], [], [], [], [], []
    correct = decided = 0
    for rid, exp in expected.items():
        row = rows.get(rid)
        if row is None:
            actual = "notRun"
        elif row.get("verdict") is None:
            actual = "failed" if row.get("state") == "failed" else "pending"
        else:
            actual = row["verdict"]
        matrix[exp][actual] += 1
        item = _row(rid, exp, actual, row)
        if actual == exp:
            correct += 1
        if actual in NOT_DECIDED:
            not_decided.append(item)
            continue
        decided += 1
        if actual == "covered" and exp != "covered":
            false_covered.append(item)
        if actual == "uncovered" and exp != "uncovered":
            false_uncovered.append(item)
        if actual != exp and "partial" in (actual, exp):
            partial_diff.append(item)
        if actual == "indeterminate":
            indeterminate.append({**item, "expectedIndeterminate": exp == "indeterminate"})
        if (row.get("reasons") or [""])[0] == "invalid-response":
            failures.append({"requirementId": rid, "errors": list(row.get("validationErrors", []))
                             or row["reasons"][1:]})
    usage = report["run"]["usage"]
    responses = usage.get("responses", 0)
    return {
        "schemaVersion": EVALUATION_SCHEMA,
        "run": {"name": report["run"]["name"], "identityDigest": report["run"]["identityDigest"],
                "adapter": report["run"]["adapter"], "configuredModel": report["run"].get("configuredModel"),
                "complete": report["run"]["complete"]},
        "requirements": {"expected": len(expected), "decided": decided,
                         "notExpected": sorted(set(rows) - set(expected))},
        "accuracy": round(correct / len(expected), 4),
        "accuracyOfDecided": round(correct / decided, 4) if decided else None,
        "confusionMatrix": {"rows": "expected", "columns": "actual", "matrix": matrix},
        "falseCovered": false_covered,
        "falseUncovered": false_uncovered,
        "partialDiscrepancies": partial_diff,
        "indeterminate": indeterminate,
        "notDecided": not_decided,
        "evidenceValidationFailures": failures,
        "usage": {**{k: usage.get(k, 0) for k in USAGE_KEYS},
                  "totalTokens": sum(usage.get(k, 0) for k in USAGE_KEYS),
                  "responses": responses, "attempts": report["run"].get("adjudicatorAttempts"),
                  "responsesNotComplete": usage.get("notComplete", 0),
                  "rateLimitRetries": usage.get("rateLimitRetries", 0), "models": usage.get("models", [])},
        "duration": {"providerMs": usage.get("durationMs", 0),
                     "providerMsPerResponse": round(usage.get("durationMs", 0) / responses) if responses else None,
                     "runLogSpanSeconds": run_log_span},
        "cost": _cost(usage, prices),
        "candidateAgreement": _candidate_agreement(rows, expected, golden) if golden else None,
    }


def _ids_text(items: list[dict]) -> list[str]:
    return [f"- `{i['requirementId']}`: expected {i['expected']}, actual {i['actual']}"
            + (f" ({i['reasons'][0]})" if i.get("reasons") else "") for i in items] or ["- none"]


def render_evaluation(ev: dict) -> str:
    m = ev["confusionMatrix"]["matrix"]
    columns = list(next(iter(m.values())))
    u, d = ev["usage"], ev["duration"]
    lines = [
        "# Evaluation against approved expected verdicts", "",
        f"- Run: `{ev['run']['name']}` (identity `{ev['run']['identityDigest'][:12]}`), adapter "
        f"`{ev['run']['adapter']}`, configured model `{ev['run']['configuredModel'] or 'n/a'}`, complete "
        f"{'yes' if ev['run']['complete'] else 'no'}",
        f"- Accuracy: {ev['accuracy']:.2%} of {ev['requirements']['expected']} expected verdicts"
        + (f"; {ev['accuracyOfDecided']:.2%} of {ev['requirements']['decided']} decided"
           if ev["accuracyOfDecided"] is not None else ""),
        "- Static evidence only. Agreement with these labels does not show that any test passes.", "",
        "## Confusion matrix (rows expected, columns actual)", "",
        "| Expected | " + " | ".join(columns) + " |", "|---|" + "---:|" * len(columns),
        *[f"| {e} | " + " | ".join(str(m[e][a]) for a in columns) + " |" for e in m], "",
        "## False covered", "", *_ids_text(ev["falseCovered"]), "",
        "## False uncovered", "", *_ids_text(ev["falseUncovered"]), "",
        "## Partial discrepancies", "", *_ids_text(ev["partialDiscrepancies"]), "",
        "## Indeterminate", "", *_ids_text(ev["indeterminate"]), "",
        "## Not decided (pending, failed, not run)", "", *_ids_text(ev["notDecided"]), "",
        "## Evidence validation failures", "",
        *([f"- `{f['requirementId']}`: " + "; ".join(f["errors"][:5]) for f in ev["evidenceValidationFailures"]]
          or ["- none"]), "",
        "## Usage", "",
        f"- Responses {u['responses']}, attempts {u['attempts']}, not complete {u['responsesNotComplete']}, "
        f"rate-limit retries {u['rateLimitRetries']}, models {', '.join(u['models']) or 'n/a'}",
        f"- Tokens: input {u['input_tokens']}, output {u['output_tokens']}, cache write "
        f"{u['cache_creation_input_tokens']}, cache read {u['cache_read_input_tokens']}, total {u['totalTokens']}",
        f"- Provider time {d['providerMs'] / 1000:.1f} s"
        + (f" ({d['providerMsPerResponse'] / 1000:.1f} s per response)" if d["providerMsPerResponse"] else "")
        + (f"; run log span {d['runLogSpanSeconds']} s" if d["runLogSpanSeconds"] is not None else ""),
        (f"- Estimated cost: USD {ev['cost']['estimatedUsd']:.4f} ({ev['cost']['basis']})"
         + (f"; unpriced: {', '.join(ev['cost']['unpricedTokens'])}" if ev["cost"]["unpricedTokens"] else ""))
        if ev["cost"] else "- Estimated cost: not computed (no prices given)",
    ]
    agreement = ev.get("candidateAgreement")
    if agreement:
        cm = agreement["matrix"]
        lines += ["", "## Candidate classifications against golden labels (post hoc)", "",
                  f"- Agreement: {agreement['agreement']:.2%} of {agreement['classified']} classified candidates"
                  if agreement["agreement"] is not None else "- No classified candidates", "",
                  "| Golden | " + " | ".join(CLASSIFICATIONS) + " |", "|---|" + "---:|" * len(CLASSIFICATIONS),
                  *[f"| {g} | " + " | ".join(str(cm[g][a]) for a in CLASSIFICATIONS) + " |" for g in cm], "",
                  "Disagreements involving full or partial:", "",
                  *([f"- `{x['requirementId']}` `{x['testId']}`: golden {x['golden']}, actual {x['actual']}"
                     for x in agreement["positiveDisagreements"]] or ["- none"])]
    return "\n".join(lines).rstrip() + "\n"


def evaluate_run(profile: Profile, run_name: str, expected_path: Path, *, golden_path: Path | None = None,
                 prices: dict | None = None) -> RunOutcome:
    """Re-render the run report under the run lock, then write evaluation.json and evaluation.md."""
    error = _check_run_name(run_name)
    if error:
        return RunOutcome(EXIT_FAILURE, error)
    if prices and any(p < 0 for p in prices.values()):
        return RunOutcome(EXIT_FAILURE, "prices must not be negative")
    output_dir = profile.matcher.output_dir
    run_dir = output_dir / run_name
    try:
        expected = load_expected(Path(expected_path))
        golden = read_json(Path(golden_path)) if golden_path else None
        with RunLock(output_dir / ".locks" / f"{run_name}.lock"):
            report = write_report(run_dir)
            evaluation = build_evaluation(report, expected, golden=golden, prices=prices,
                                          run_log_span=_log_span_seconds(run_dir))
            evaluation["inputs"] = {"expectedVerdictsSha256": sha256_file(Path(expected_path)),
                                    "goldenLabelsSha256": sha256_file(Path(golden_path)) if golden_path else None}
            atomic_write_json(run_dir / "evaluation.json", evaluation)
            atomic_write_text(run_dir / "evaluation.md", render_evaluation(evaluation))
    except (EvaluationError, JsonReadError) as exc:
        return RunOutcome(EXIT_FAILURE, f"evaluation error: {exc}", run_dir)
    except RunLockError as exc:
        return RunOutcome(EXIT_FAILURE, str(exc), run_dir)
    except RunFormatError as exc:
        return RunOutcome(EXIT_FAILURE, f"incompatible run: {exc}", run_dir)
    text = (f"evaluation written: {run_name}/evaluation.json, evaluation.md (accuracy {evaluation['accuracy']:.2%}, "
            f"false covered {len(evaluation['falseCovered'])}, false uncovered {len(evaluation['falseUncovered'])}, "
            f"indeterminate {len(evaluation['indeterminate'])}, not decided {len(evaluation['notDecided'])})")
    return RunOutcome(EXIT_OK if report["run"]["complete"] else EXIT_ATTENTION, text, run_dir)
