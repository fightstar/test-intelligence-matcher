"""File-based adjudication by a host AI agent (ADR-26). Nothing is sent to any external service.

The engine writes each request as a prompt file in the run directory. A host agent (an AI coding
environment, or a person) reads the prompt, writes its JSON answer to a file and hands it over with
`submit`. The next `run --resume` reads the submitted answer as the adjudicator response: it is stored as
a receipt, validated and aggregated by the same deterministic code as every other adapter. The agent
never assigns a verdict.

Layout under <run>/agent/:
  requests/NNNN.prompt.md   the exact prompt (instructions, output schema, requirement, candidates)
  requests/NNNN.json        requirement ID, request digest and prompt file name
  responses/NNNN.json       the submitted answer, verbatim, with its request digest (final once written)
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from .adjudicators import AdapterError, AdjudicatorResponse, ResponsePending
from .common import JsonReadError, read_json, sha256_text
from .durability import RunLock, RunLockError, atomic_write_json, atomic_write_text
from .prompt import PROMPT_VERSION, render_prompt, request_digest

EXCHANGE_FORMAT = "agent-exchange/1"
REQUEST_FILE_SCHEMA = "agent-request/1"
RESPONSE_FILE_SCHEMA = "agent-response/1"
ADAPTER_NAME = "agent"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _stem(index: int) -> str:
    return f"{index:04d}"


def requests_dir(run_dir: Path) -> Path:
    return run_dir / "agent" / "requests"


def responses_dir(run_dir: Path) -> Path:
    return run_dir / "agent" / "responses"


class AgentExchangeAdjudicator:
    """Adjudicator whose answers come from files submitted by a host agent.

    adjudicate() returns a submitted answer, or exports the request and raises ResponsePending.
    Reading a file twice has no external effect, so an interrupted call is safe to repeat (resend_safe).
    """

    name = ADAPTER_NAME
    resend_safe = True

    def __init__(self) -> None:
        self._run_dir: Path | None = None
        self._index: dict[str, int] = {}

    def identity(self) -> dict:
        return {"adapter": self.name, "exchange": EXCHANGE_FORMAT, "promptVersion": PROMPT_VERSION}

    def bind_run(self, run_dir: Path, order: list[str]) -> None:
        self._run_dir = Path(run_dir)
        self._index = {rid: i for i, rid in enumerate(order, start=1)}

    def adjudicate(self, request: dict) -> AdjudicatorResponse:
        if self._run_dir is None or request["requirementId"] not in self._index:
            raise AdapterError("the agent adapter is not bound to this run", request_sent=False)
        stem = _stem(self._index[request["requirementId"]])
        rdigest = request_digest(request)
        response_path = responses_dir(self._run_dir) / f"{stem}.json"
        if response_path.exists():
            try:
                doc = read_json(response_path)
            except JsonReadError as exc:
                raise AdapterError(f"submitted response is unreadable: {exc}", request_sent=False) from exc
            if (not isinstance(doc, dict) or doc.get("schemaVersion") != RESPONSE_FILE_SCHEMA
                    or doc.get("requirementId") != request["requirementId"]
                    or not isinstance(doc.get("rawText"), str)):
                raise AdapterError(f"{response_path.name} is not a submitted response for "
                                   f"{request['requirementId']}", request_sent=False)
            if doc.get("requestDigest") != rdigest:
                raise AdapterError(f"{response_path.name} answers a different request (digest mismatch)",
                                   request_sent=False)
            return AdjudicatorResponse(doc["rawText"], self.name, doc.get("agent"), "complete", {
                "submittedAt": doc.get("submittedAt"), "responseSha256": sha256_text(doc["rawText"]),
                "modelSelfReported": doc.get("agent") is not None,
            })
        self._export(stem, request, rdigest)
        raise ResponsePending(f"awaiting a submitted response ({stem}.prompt.md)")

    def _export(self, stem: str, request: dict, rdigest: str) -> None:
        folder = requests_dir(self._run_dir)
        meta_path = folder / f"{stem}.json"
        if meta_path.exists():
            try:
                if read_json(meta_path).get("requestDigest") == rdigest:
                    return
            except JsonReadError:
                pass
        # The prompt is written first: a request record never points at a missing prompt.
        atomic_write_text(folder / f"{stem}.prompt.md", render_prompt(request))
        atomic_write_json(meta_path, {
            "schemaVersion": REQUEST_FILE_SCHEMA, "requirementId": request["requirementId"],
            "requestDigest": rdigest, "promptFile": f"{stem}.prompt.md", "promptVersion": PROMPT_VERSION,
        })


def _agent_run(profile, run_name: str):
    """Return (run_dir, checkpoint) for an agent run, or an error message."""
    run_dir = profile.matcher.output_dir / run_name
    try:
        identity = read_json(run_dir / "identity.json")
        checkpoint = read_json(run_dir / "checkpoint.json")
    except JsonReadError:
        return None, None, f"no run named {run_name}: start it with `run` first"
    if identity.get("identity", {}).get("adjudicator", {}).get("adapter") != ADAPTER_NAME:
        return None, None, f"run {run_name} does not use the agent adapter"
    return run_dir, checkpoint, None


def awaiting(run_dir: Path, checkpoint: dict) -> list[tuple[str, Path]]:
    """Requirements whose request is exported and not yet answered, in run order."""
    rows = []
    for rid in checkpoint["order"]:
        entry = checkpoint["entries"][rid]
        stem = _stem(entry["index"])
        if entry["state"] == "done" or not (requests_dir(run_dir) / f"{stem}.json").exists():
            continue
        if not (responses_dir(run_dir) / f"{stem}.json").exists():
            rows.append((rid, requests_dir(run_dir) / f"{stem}.prompt.md"))
    return rows


def list_pending(profile, run_name: str, as_json: bool = False):
    from .run import EXIT_FAILURE, EXIT_OK, RunOutcome

    run_dir, checkpoint, error = _agent_run(profile, run_name)
    if error:
        return RunOutcome(EXIT_FAILURE, error)
    rows = awaiting(run_dir, checkpoint)
    if as_json:
        # Machine-readable form: host scripts need no tab or path parsing (Windows paths contain backslashes).
        return RunOutcome(EXIT_OK, json.dumps(
            [{"requirementId": rid, "prompt": str(path)} for rid, path in rows], indent=1, ensure_ascii=False),
            run_dir)
    lines = [f"{rid}\t{path}" for rid, path in rows]
    lines.append(f"{len(rows)} request(s) awaiting a response")
    return RunOutcome(EXIT_OK, "\n".join(lines), run_dir)


def submit_response(profile, run_name: str, requirement_id: str, response_file: Path,
                    agent: str | None = None):
    """Store one answer verbatim. Only a JSON object is accepted; everything else is checked by `run`.

    A stored answer is final: a second submission for the same requirement is refused.
    """
    from .run import EXIT_FAILURE, EXIT_OK, RunOutcome, _check_run_name

    error = _check_run_name(run_name)
    if error:
        return RunOutcome(EXIT_FAILURE, error)
    if agent is not None and (not agent.strip() or len(agent) > 200):
        return RunOutcome(EXIT_FAILURE, "--agent must be a non-empty label of at most 200 characters")
    try:
        raw_text = Path(response_file).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        return RunOutcome(EXIT_FAILURE, f"cannot read response file: {exc}")
    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        return RunOutcome(EXIT_FAILURE, f"not stored: the response is not valid JSON ({exc}); submit only the "
                                        "JSON object, without code fences or other text")
    if not isinstance(parsed, dict):
        return RunOutcome(EXIT_FAILURE, "not stored: the response must be a JSON object")

    output_dir = profile.matcher.output_dir
    try:
        with RunLock(output_dir / ".locks" / f"{run_name}.lock"):
            run_dir, checkpoint, error = _agent_run(profile, run_name)
            if error:
                return RunOutcome(EXIT_FAILURE, error)
            entry = checkpoint["entries"].get(requirement_id)
            if entry is None:
                return RunOutcome(EXIT_FAILURE, f"{requirement_id} is not part of run {run_name}", run_dir)
            if entry["state"] == "done":
                return RunOutcome(EXIT_FAILURE, f"{requirement_id} is already adjudicated; responses are final",
                                  run_dir)
            stem = _stem(entry["index"])
            response_path = responses_dir(run_dir) / f"{stem}.json"
            if response_path.exists():
                return RunOutcome(EXIT_FAILURE, f"a response for {requirement_id} was already submitted; "
                                                "submitted responses are final", run_dir)
            try:
                request_meta = read_json(requests_dir(run_dir) / f"{stem}.json")
            except JsonReadError:
                return RunOutcome(EXIT_FAILURE, f"no request for {requirement_id} is awaiting a response",
                                  run_dir)
            atomic_write_json(response_path, {
                "schemaVersion": RESPONSE_FILE_SCHEMA, "requirementId": requirement_id,
                "requestDigest": request_meta.get("requestDigest"), "agent": agent,
                "submittedAt": _now(), "rawText": raw_text,
            })
    except RunLockError as exc:
        return RunOutcome(EXIT_FAILURE, str(exc))
    return RunOutcome(EXIT_OK, f"stored response for {requirement_id}; it is validated by the next "
                               "`run --resume`", run_dir)


def create(settings) -> AgentExchangeAdjudicator:
    return AgentExchangeAdjudicator()
