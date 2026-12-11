"""Run orchestration: identity, checkpoint journal, receipts, resume rules and exit codes."""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import PRODUCT_NAME
from .adjudicators import AdapterError, Adjudicator, ResponsePending, create_adjudicator
from .aggregate import aggregate
from .common import JsonReadError, digest, read_json, sha256_file, sha256_text
from .config import Profile
from .durability import (RunLock, RunLockError, append_line, atomic_write_json, atomic_write_text,
                         replace_with_retry)
from .inventory import (REQUIREMENTS_SCHEMA, TESTS_SCHEMA, InventoryError, Requirement, load_requirements,
                        load_tests)
from .prompt import INSTRUCTIONS, PROMPT_VERSION, RESPONSE_SCHEMA, build_request, request_digest
from .report import build_report, render_markdown
from .retrieval import Retriever
from .validation import ValidationOutcome, validate_response

CHECKPOINT_SCHEMA = "checkpoint/1"
RECEIPT_SCHEMA = "receipt/2"
RESULT_SCHEMA = "result/4"
RUN_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
PACKAGE_DIR = Path(__file__).resolve().parent

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_ATTENTION = 2


class RunFormatError(Exception):
    """A run directory written under an incompatible contract. It is never resumed or re-rendered."""


@dataclass
class RunOutcome:
    exit_code: int
    message: str
    run_dir: Path | None = None


def engine_sources() -> dict[str, str]:
    """SHA-256 of every engine source file. Any code change yields a new run identity."""
    return {p.name: sha256_file(p) for p in sorted(PACKAGE_DIR.glob("*.py"))}


def _check_run_name(run_name: str) -> str | None:
    if RUN_NAME_RE.match(run_name):
        return None
    return "run name must be 1-64 characters: letters, digits, '.', '_' or '-', starting with a letter or digit"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class _Run:
    def __init__(self, run_dir: Path):
        self.dir = run_dir
        self.checkpoint_path = run_dir / "checkpoint.json"

    def log(self, message: str) -> None:
        append_line(self.dir / "run.log", f"{_now()} {message}")

    def save(self, checkpoint: dict) -> None:
        atomic_write_json(self.checkpoint_path, checkpoint)

    def path(self, kind: str, index: int, suffix: str = "") -> Path:
        return self.dir / kind / f"{index:04d}{suffix}.json"


def _prepare(profile: Profile, requirement_ids: list[str] | None, adjudicator: Adjudicator | None):
    requirements = load_requirements(profile.matcher.requirements_inventory)
    tests = load_tests(profile.matcher.test_inventory)
    selection: list[Requirement] = list(requirements.items)
    if requirement_ids:
        known = {r.stable_id for r in selection}
        unknown = [rid for rid in requirement_ids if rid not in known]
        if unknown:
            raise ValueError(f"unknown or not matcher-eligible requirement IDs: {unknown}")
        wanted = set(requirement_ids)
        selection = [r for r in selection if r.stable_id in wanted]
    if adjudicator is None:
        adjudicator = create_adjudicator(profile.matcher)
    m = profile.matcher
    retriever = Retriever(tests.items, k1=m.k1, b=m.b, top_k=m.top_k)
    identity = {
        "product": PRODUCT_NAME,
        "requirementsInventorySha256": requirements.sha256,
        "testInventorySha256": tests.sha256,
        "inventoryModes": {"requirements": requirements.metadata.get("mode"), "tests": tests.metadata.get("mode")},
        "testDiscoveryScope": tests.metadata.get("discoveryScope"),
        "engineSources": engine_sources(),
        "promptVersion": PROMPT_VERSION,
        "contracts": {"requirementsInventory": REQUIREMENTS_SCHEMA, "testInventory": TESTS_SCHEMA,
                      "checkpoint": CHECKPOINT_SCHEMA, "receipt": RECEIPT_SCHEMA, "result": RESULT_SCHEMA},
        "instructionsSha256": sha256_text(INSTRUCTIONS),
        "responseSchemaSha256": digest(RESPONSE_SCHEMA),
        "retrieval": {"algorithm": "bm25", "k1": m.k1, "b": m.b, "topK": m.top_k},
        "selection": [r.stable_id for r in selection],
        "adjudicator": adjudicator.identity(),
    }
    return selection, tests, retriever, adjudicator, identity


def _check_checkpoint(checkpoint: dict) -> None:
    version = checkpoint.get("schemaVersion") if isinstance(checkpoint, dict) else None
    if version != CHECKPOINT_SCHEMA:
        raise RunFormatError(f"checkpoint format {version!r} is not {CHECKPOINT_SCHEMA!r}; start a new run")


def _load_results(run: _Run, checkpoint: dict) -> dict[str, dict]:
    results = {}
    for requirement_id, entry in checkpoint["entries"].items():
        if entry.get("result"):
            result = read_json(run.dir / "results" / entry["result"])
            if result.get("schemaVersion") != RESULT_SCHEMA:
                raise RunFormatError(
                    f"result {entry['result']} has format {result.get('schemaVersion')!r}, not {RESULT_SCHEMA!r}: "
                    "the run was written by an incompatible engine; start a new run")
            results[requirement_id] = result
    return results


def write_report(run_dir: Path) -> dict:
    run = _Run(run_dir)
    identity_doc = read_json(run_dir / "identity.json")
    checkpoint = read_json(run.checkpoint_path)
    _check_checkpoint(checkpoint)
    report = build_report(run_dir.name, identity_doc, checkpoint, _load_results(run, checkpoint))
    atomic_write_json(run_dir / "report.json", report)
    atomic_write_text(run_dir / "report.md", render_markdown(report))
    return report


def execute_run(
    profile: Profile,
    *,
    run_name: str,
    resume: bool = False,
    retry_interrupted: bool = False,
    max_new: int | None = None,
    requirement_ids: list[str] | None = None,
    adjudicator: Adjudicator | None = None,
    live: bool = False,
) -> RunOutcome:
    error = _check_run_name(run_name)
    if error:
        return RunOutcome(EXIT_FAILURE, error)
    if max_new is not None and max_new < 1:
        return RunOutcome(EXIT_FAILURE, "--max-new must be a positive integer")
    m = profile.matcher
    # Live mode is never implicit: a live adapter needs --live, and --live needs a live adapter.
    if m.live and not live:
        return RunOutcome(EXIT_FAILURE, f"adapter '{m.adapter}' sends requests to an external, possibly billed "
                                        "service; start the run with --live to authorize it")
    if live and not m.live:
        return RunOutcome(EXIT_FAILURE, f"--live was given, but adapter '{m.adapter}' is not a live adapter")
    limits = [n for n in (max_new, m.max_calls_per_invocation) if n is not None]
    max_new = min(limits) if limits else None
    try:
        selection, tests, retriever, adjudicator, identity = _prepare(profile, requirement_ids, adjudicator)
    except (InventoryError, AdapterError, ValueError) as exc:
        return RunOutcome(EXIT_FAILURE, f"input error: {exc}")

    identity_digest = digest(identity)
    output_dir = profile.matcher.output_dir
    run_dir = output_dir / run_name
    try:
        with RunLock(output_dir / ".locks" / f"{run_name}.lock"):
            return _execute_locked(
                run_dir, identity, identity_digest, selection, tests, retriever, adjudicator,
                resume=resume, retry_interrupted=retry_interrupted, max_new=max_new,
            )
    except RunLockError as exc:
        return RunOutcome(EXIT_FAILURE, str(exc), run_dir)
    except JsonReadError as exc:
        return RunOutcome(EXIT_FAILURE, f"checkpoint error: {exc}", run_dir)
    except RunFormatError as exc:
        return RunOutcome(EXIT_FAILURE, f"incompatible run: {exc}", run_dir)


def _execute_locked(run_dir, identity, identity_digest, selection, tests, retriever, adjudicator, *,
                    resume, retry_interrupted, max_new) -> RunOutcome:
    run = _Run(run_dir)
    if run_dir.exists():
        if not resume:
            return RunOutcome(EXIT_FAILURE, f"run directory already exists: {run_dir.name} (use --resume)", run_dir)
        stored = read_json(run_dir / "identity.json")
        if stored.get("identityDigest") != identity_digest:
            old = stored.get("identity", {})
            changed = sorted(k for k in set(old) | set(identity) if old.get(k) != identity.get(k))
            return RunOutcome(
                EXIT_FAILURE,
                f"cannot resume: run identity changed ({', '.join(changed)}); start a new run instead",
                run_dir,
            )
        checkpoint = read_json(run.checkpoint_path)
        _check_checkpoint(checkpoint)
        run.log("resume")
    else:
        if resume:
            return RunOutcome(EXIT_FAILURE, f"no run to resume: {run_dir.name}", run_dir)
        checkpoint = {
            "schemaVersion": CHECKPOINT_SCHEMA,
            "identityDigest": identity_digest,
            "order": [r.stable_id for r in selection],
            "entries": {
                r.stable_id: {"index": i, "state": "pending", "attempts": 0, "requestDigest": None,
                              "receipt": None, "result": None, "failureSent": None, "lastError": None}
                for i, r in enumerate(selection, start=1)
            },
        }
        # Build the run in a staging directory and rename it into place, so an interruption here never
        # leaves a run directory without identity or checkpoint. Nothing has been sent yet.
        staging = run_dir.with_name(f".{run_dir.name}.staging")
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True)
        atomic_write_json(staging / "identity.json", {"identity": identity, "identityDigest": identity_digest})
        atomic_write_json(staging / "checkpoint.json", checkpoint)
        replace_with_retry(staging, run_dir)
        run.log(f"start: {len(selection)} requirements, identity {identity_digest[:12]}")

    bind_run = getattr(adjudicator, "bind_run", None)
    if bind_run is not None:  # the agent adapter exchanges files inside the run directory (ADR-26)
        bind_run(run_dir, checkpoint["order"])
    # An adapter whose call has no external effect (reading a submitted file) may repeat an interrupted call.
    resend_safe = getattr(adjudicator, "resend_safe", False) is True
    tests_by_id = {t.stable_id: t for t in tests.items}
    calls = 0
    stop_message = None
    paused = False
    awaiting: list[str] = []

    def finish(requirement: Requirement, entry: dict, request: dict, raw_text: str | None,
               candidates: list, receipt: dict | None = None) -> None:
        if raw_text is None:
            outcome = None
        elif receipt["completion"] != "complete":
            # Truncated, refused, incomplete or malformed output is never trusted, even if it parses.
            stop = receipt["metadata"].get("stopReason")
            outcome = ValidationOutcome(False, [f"response-not-complete: {receipt['completion']}"
                                                + (f" (stop reason {stop})" if stop else "")])
        else:
            outcome = validate_response(request, raw_text, tests_by_id)
        verdict = aggregate(request, outcome)
        ranking = {c.label: c for c in candidates}
        classes = {}
        if outcome is not None and outcome.valid:
            classes = {i["label"]: i["classification"] for i in outcome.response["candidates"]}
        result = {
            "schemaVersion": RESULT_SCHEMA,
            "requirementId": requirement.stable_id,
            "title": requirement.title,
            **verdict,
            "candidates": [
                {"label": v["label"], "testId": request["candidateTestIds"][v["label"]],
                 "rank": ranking[v["label"]].rank, "score": ranking[v["label"]].score,
                 "classification": classes.get(v["label"])}
                for v in request["candidates"]
            ],
            "validationErrors": [] if outcome is None else outcome.errors,
            "retrieval": retriever.cutoff_diagnostics(requirement),
            "requestDigest": entry["requestDigest"],
            "adjudication": None if receipt is None else {
                "adapter": receipt["adapter"], "model": receipt["model"], "attempt": receipt["attempt"],
                "completion": receipt["completion"],
                **{k: receipt["metadata"].get(k) for k in
                   ("requestId", "stopReason", "usage", "durationMs", "rateLimitRetries")},
            },
        }
        name = f"{entry['index']:04d}.json"
        atomic_write_json(run_dir / "results" / name, result)
        entry.update(state="done", result=name)
        run.save(checkpoint)
        run.log(f"done {requirement.stable_id}: {verdict['verdict']}")

    for requirement in selection:
        entry = checkpoint["entries"][requirement.stable_id]
        if entry["state"] == "done":
            continue
        candidates = retriever.candidates(requirement)
        request = build_request(requirement, candidates)
        rdigest = request_digest(request)
        receipt_path = run.path("receipts", entry["index"])

        if entry["state"] == "in_flight":
            if receipt_path.exists():
                receipt = read_json(receipt_path)
                if receipt.get("schemaVersion") != RECEIPT_SCHEMA:
                    raise RunFormatError(f"receipt {receipt_path.name} has format "
                                         f"{receipt.get('schemaVersion')!r}, not {RECEIPT_SCHEMA!r}")
                if receipt.get("requestDigest") != rdigest:
                    stop_message = f"{requirement.stable_id}: stored receipt does not match the request"
                    break
                run.log(f"validate stored receipt for {requirement.stable_id} (not resent)")
                finish(requirement, entry, request, receipt["rawText"], candidates, receipt)
                continue
            if not retry_interrupted and not resend_safe:
                stop_message = (
                    f"{requirement.stable_id}: a request was in flight when the run stopped and its outcome "
                    f"is unknown ({entry['attempts']} attempt(s) possibly billed). It was not resent. "
                    "Use --resume --retry-interrupted to authorize resending."
                )
                run.log(f"stop: ambiguous in-flight request for {requirement.stable_id}")
                break
            run.log(f"retry authorized for interrupted request {requirement.stable_id}")
        elif entry["state"] == "failed" and entry.get("failureSent") is not False:
            if not retry_interrupted:
                stop_message = (
                    f"{requirement.stable_id}: the previous attempt failed after the request may have been "
                    "sent. It was not resent. Use --resume --retry-interrupted to authorize resending."
                )
                break

        # Nothing is sent when no verdict could follow: no candidates, or outcomes not confirmed (ADR-23).
        if not request["candidates"] or not requirement.outcomes_confirmed:
            entry["requestDigest"] = rdigest
            finish(requirement, entry, request, None, candidates)
            continue
        if max_new is not None and calls >= max_new:
            paused = True
            break

        prior = {"state": "pending", "attempts": entry["attempts"]}
        entry.update(state="in_flight", attempts=entry["attempts"] + 1, requestDigest=rdigest)
        run.save(checkpoint)
        run.log(f"call {requirement.stable_id} attempt {entry['attempts']}")
        calls += 1
        try:
            response = adjudicator.adjudicate(request)
        except ResponsePending as exc:
            # Handed to a host agent: nothing was sent and nothing was answered. Not an attempt.
            entry.update(prior)
            run.save(checkpoint)
            calls -= 1
            awaiting.append(requirement.stable_id)
            run.log(f"awaiting {requirement.stable_id}: {exc}")
            continue
        except Exception as exc:  # noqa: BLE001 - every adapter failure is recorded, then the run stops
            sent = exc.request_sent if isinstance(exc, AdapterError) else None
            atomic_write_json(run.path("failures", entry["index"], f"-attempt{entry['attempts']}"), {
                "requirementId": requirement.stable_id, "attempt": entry["attempts"],
                "requestSent": sent, "error": f"{type(exc).__name__}: {exc}", "at": _now(),
            })
            entry.update(state="failed", failureSent=sent, lastError=str(exc))
            run.save(checkpoint)
            run.log(f"failure {requirement.stable_id}: {exc}")
            stop_message = f"{requirement.stable_id}: adjudicator failure: {exc}"
            break
        # The response is persisted before it is validated, so a crash never loses a billed answer.
        receipt = {
            "schemaVersion": RECEIPT_SCHEMA, "requirementId": requirement.stable_id,
            "requestDigest": rdigest, "attempt": entry["attempts"], "adapter": response.adapter,
            "model": response.model, "completion": response.completion, "metadata": dict(response.metadata),
            "rawText": response.raw_text, "receivedAt": _now(),
        }
        atomic_write_json(receipt_path, receipt)
        entry["receipt"] = receipt_path.name
        run.save(checkpoint)
        usage = response.metadata.get("usage") or {}
        run.log(f"response {requirement.stable_id}: {response.completion}"
                + (f", request-id {response.metadata['requestId']}" if response.metadata.get("requestId") else "")
                + (f", tokens in {usage.get('input_tokens')} out {usage.get('output_tokens')}" if usage else ""))
        finish(requirement, entry, request, response.raw_text, candidates, receipt)

    report = write_report(run_dir)
    summary = report["summary"]
    text = ", ".join(f"{k} {v}" for k, v in summary.items())
    if stop_message:
        return RunOutcome(EXIT_FAILURE, f"stopped: {stop_message} [{text}]", run_dir)
    if awaiting:
        return RunOutcome(EXIT_ATTENTION, f"awaiting agent responses for {len(awaiting)} requirement(s): list them "
                                          "with `pending`, store each answer with `submit`, then run with "
                                          f"--resume [{text}]", run_dir)
    if paused or not report["run"]["complete"]:
        limit = f" after {max_new} call(s), the limit for one invocation" if paused else ""
        return RunOutcome(EXIT_ATTENTION, f"paused with pending work{limit} (resume with --resume) [{text}]",
                          run_dir)
    if summary["indeterminate"]:
        return RunOutcome(EXIT_ATTENTION, f"complete with indeterminate verdicts [{text}]", run_dir)
    return RunOutcome(EXIT_OK, f"complete [{text}]", run_dir)


def run_status(profile: Profile, run_name: str) -> RunOutcome:
    error = _check_run_name(run_name)
    if error:
        return RunOutcome(EXIT_FAILURE, error)
    run_dir = profile.matcher.output_dir / run_name
    try:
        checkpoint = read_json(run_dir / "checkpoint.json")
    except JsonReadError as exc:
        return RunOutcome(EXIT_FAILURE, str(exc), run_dir)
    states: dict[str, int] = {}
    for entry in checkpoint["entries"].values():
        states[entry["state"]] = states.get(entry["state"], 0) + 1
    attempts = sum(e["attempts"] for e in checkpoint["entries"].values())
    text = ", ".join(f"{k} {v}" for k, v in sorted(states.items()))
    return RunOutcome(EXIT_OK, f"{run_name}: {text}; adjudicator attempts {attempts}", run_dir)


def regenerate_report(profile: Profile, run_name: str) -> RunOutcome:
    """Re-render report.json and report.md under the run lock, so it never races a running writer."""
    error = _check_run_name(run_name)
    if error:
        return RunOutcome(EXIT_FAILURE, error)
    output_dir = profile.matcher.output_dir
    run_dir = output_dir / run_name
    try:
        with RunLock(output_dir / ".locks" / f"{run_name}.lock"):
            report = write_report(run_dir)
    except RunLockError as exc:
        return RunOutcome(EXIT_FAILURE, str(exc), run_dir)
    except JsonReadError as exc:
        return RunOutcome(EXIT_FAILURE, f"report error: {exc}", run_dir)
    except RunFormatError as exc:
        return RunOutcome(EXIT_FAILURE, f"incompatible run: {exc}", run_dir)
    return RunOutcome(EXIT_OK, f"report written: {run_name}/report.json, report.md "
                               f"(complete: {report['run']['complete']})", run_dir)


def dry_run_retrieval(profile: Profile, out_path: Path, requirement_ids: list[str] | None = None) -> RunOutcome:
    """Rankings and request digests without any adjudicator call. Never overwrites an existing file."""
    if out_path.exists():
        return RunOutcome(EXIT_FAILURE, f"refusing to overwrite existing file: {out_path}")
    try:
        selection, _, retriever, _, identity = _prepare(profile, requirement_ids, _NoAdjudicator())
    except (InventoryError, AdapterError, ValueError) as exc:
        return RunOutcome(EXIT_FAILURE, f"input error: {exc}")
    rows = []
    for requirement in selection:
        candidates = retriever.candidates(requirement)
        request = build_request(requirement, candidates)
        rows.append({
            "requirementId": requirement.stable_id,
            "requestDigest": request_digest(request),
            "candidates": [{"label": c.label, "rank": c.rank, "score": c.score, "testId": c.test.stable_id}
                           for c in candidates],
            "cutoff": retriever.cutoff_diagnostics(requirement),
        })
    identity.pop("adjudicator")
    atomic_write_json(out_path, {"schemaVersion": "retrieval/2", "identity": identity, "requirements": rows})
    return RunOutcome(EXIT_OK, f"wrote rankings for {len(rows)} requirements to {out_path.name}")


class _NoAdjudicator:
    name = "none"

    def identity(self) -> dict:
        return {"adapter": "none"}

    def adjudicate(self, request: dict):  # pragma: no cover - never called
        raise AdapterError("dry run does not adjudicate", request_sent=False)
