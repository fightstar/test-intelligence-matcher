"""Deterministic plumbing for FULL Test Inventory runs processed in independent batches.

The agent workflow (agents/test-inventory.agent.md) analyzes tests; these helpers never write semantic
fields. They:
- plan batches from the discovery manifest (`plan-test-batches`), with the resume hashes;
- derive each batch's status from its file (`test-batches`): a batch is complete only when its file passes
  `check-test-batch`, so an interrupted write is detected and only that batch is redone;
- check one batch file: exactly the planned stable IDs, discovery fields copied unchanged, record contract,
  and readable source references (`check-test-batch`);
- check shared dependency notes against the current source (`check-dependency-notes`), so that a later
  batch can reuse them without re-reading a whole file and without losing traceability;
- assemble the run-folder inventory in discovery order (`assemble-tests`), byte-identical for identical
  batch contents regardless of the order in which batches were completed.

Each batch can therefore be analyzed in a fresh agent context. The single-context workflow uses the same
files and commands.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .common import JsonReadError, contains_verbatim, read_json, sha256_file
from .config import Profile
from .durability import atomic_write_json
from .inventory import TESTS_SCHEMA, check_tests
from .scope import ReadScope

RUN_SCHEMA = "test-inventory-run/1"
NOTES_SCHEMA = "dependency-notes/1"
DEFAULT_BATCH_SIZE = 15
DISCOVERY_FIELDS = ("stableId", "file", "line", "suitePath", "title", "project", "tags", "category",
                    "matcherEligible")
NOTE_FIELDS = ("source", "sha256", "symbol", "startLine", "endLine", "role", "assertions", "calls", "complete")


class BatchError(Exception):
    pass


def default_instructions() -> Path:
    return Path(__file__).resolve().parent.parent / "agents" / "test-inventory.agent.md"


def _load_json(path: Path, what: str) -> Any:
    try:
        return read_json(path)
    except JsonReadError as exc:
        raise BatchError(f"{what}: {exc}") from exc


def plan_batches(tests: list[dict], batch_size: int) -> list[dict]:
    """Group discovered tests by spec file in discovery order. A batch takes whole files while it stays
    within `batch_size`; a file larger than `batch_size` is split into consecutive chunks."""
    if batch_size < 1:
        raise BatchError("batch size must be at least 1")
    files: list[tuple[str, list[str]]] = []
    for record in tests:
        if files and files[-1][0] == record["file"]:
            files[-1][1].append(record["stableId"])
        else:
            files.append((record["file"], [record["stableId"]]))
    batches: list[dict] = []
    current: dict | None = None
    for file, ids in files:
        chunks = [ids[i:i + batch_size] for i in range(0, len(ids), batch_size)]
        for chunk in chunks:
            if current is None or len(current["stableIds"]) + len(chunk) > batch_size:
                current = {"specs": [], "stableIds": []}
                batches.append(current)
            if file not in current["specs"]:
                current["specs"].append(file)
            current["stableIds"].extend(chunk)
    for index, batch in enumerate(batches, start=1):
        batch["id"] = f"batch-{index:02d}"
        batch["file"] = f"batch-{index:02d}.json"
        batch["notes"] = f"notes/batch-{index:02d}.json"
    return [{k: b[k] for k in ("id", "file", "notes", "specs", "stableIds")} for b in batches]


def _hashes(profile: Profile, discovery_path: Path, list_json: Path, instructions: Path) -> dict:
    return {
        "instructionsSha256": sha256_file(instructions),
        "listJsonSha256": sha256_file(list_json),
        "profileSha256": sha256_file(profile.path),
        "discoverySha256": sha256_file(discovery_path),
    }


def create_or_resume(profile: Profile, run_dir: Path, discovery_path: Path, list_json: Path,
                     instructions: Path | None = None, batch_size: int = DEFAULT_BATCH_SIZE) -> tuple[dict, bool]:
    """Write `manifest.json` in `run_dir`, or return the existing one when every hash is unchanged.
    Returns (manifest, resumed). A changed hash is an error: start a new run in an empty folder."""
    instructions = instructions or default_instructions()
    if not instructions.is_file():
        # The default lives in the source checkout (agents/), which an installed package does not include.
        raise BatchError(f"instruction file not found: {instructions}; run from a source checkout of the "
                         "project or pass --instructions with the Test Inventory instructions the run follows")
    discovery = _load_json(discovery_path, "discovery manifest")
    if discovery.get("issues"):
        raise BatchError("the discovery manifest reports issues; resolve them before planning batches")
    if discovery.get("source", {}).get("listJsonSha256") not in (None, "", sha256_file(list_json)):
        raise BatchError("list.json does not match the discovery manifest; rerun discover-tests")
    hashes = _hashes(profile, discovery_path, list_json, instructions)
    manifest_path = run_dir / "manifest.json"
    if manifest_path.exists():
        manifest = _load_json(manifest_path, "run manifest")
        if manifest.get("schemaVersion") != RUN_SCHEMA:
            raise BatchError(f"{manifest_path.name} is not a {RUN_SCHEMA} manifest; start a new run folder")
        changed = [k for k, v in hashes.items() if manifest.get(k) != v]
        if changed:
            raise BatchError(f"cannot resume: {', '.join(changed)} changed; start a new FULL run in an empty "
                             "folder (records made under other instructions or another test list are never mixed)")
        return manifest, True
    try:
        discovery_ref = discovery_path.resolve().relative_to(profile.path.parent).as_posix()
    except ValueError:
        discovery_ref = discovery_path.name
    manifest = {
        "schemaVersion": RUN_SCHEMA,
        "mode": "FULL",
        **hashes,
        "discovery": discovery_ref,
        "batchSize": batch_size,
        "stableIds": [t["stableId"] for t in discovery["tests"]],
        "batches": plan_batches(discovery["tests"], batch_size),
    }
    atomic_write_json(manifest_path, manifest)
    return manifest, False


def load_manifest(manifest_path: Path) -> dict:
    manifest = _load_json(manifest_path, "run manifest")
    if not isinstance(manifest, dict) or manifest.get("schemaVersion") != RUN_SCHEMA:
        raise BatchError(f"{manifest_path.name} is not a {RUN_SCHEMA} manifest")
    return manifest


def find_batch(manifest: dict, batch_id: str) -> dict:
    for batch in manifest["batches"]:
        if batch["id"] == batch_id:
            return batch
    raise BatchError(f"unknown batch '{batch_id}'")


def _discovery_records(profile: Profile, manifest: dict) -> dict[str, dict]:
    discovery = _load_json(profile.path.parent / manifest["discovery"], "discovery manifest")
    return {t["stableId"]: t for t in discovery["tests"]}


def _batch_records(path: Path) -> list:
    data = _load_json(path, f"batch file {path.name}")
    records = data.get("tests") if isinstance(data, dict) else data
    if not isinstance(records, list):
        raise BatchError(f"batch file {path.name} must hold a list of test records")
    return records


def check_sources(scope: ReadScope, records: list[dict]) -> list[str]:
    """Every implementation-trail file and execution-condition source must be readable and exist."""
    errors = []
    for i, record in enumerate(records):
        if not isinstance(record, dict):
            continue
        refs = [("implementationTrail", x.get("file")) for x in record.get("implementationTrail") or []
                if isinstance(x, dict)]
        refs += [("executionConditions", x.get("source")) for x in record.get("executionConditions") or []
                 if isinstance(x, dict) and x.get("source")]
        for field, ref in refs:
            try:
                path = scope.resolve(ref)
            except ValueError as exc:
                errors.append(f"tests[{i}].{field}: {exc}")
                continue
            if not path.is_file():
                errors.append(f"tests[{i}].{field}: '{ref}' does not exist")
    return errors


def check_batch(profile: Profile, manifest_path: Path, batch_id: str) -> list[str]:
    manifest = load_manifest(manifest_path)
    batch = find_batch(manifest, batch_id)
    path = manifest_path.parent / batch["file"]
    if not path.exists():
        return [f"{batch['file']} does not exist (batch pending)"]
    try:
        records = _batch_records(path)
    except BatchError as exc:
        return [str(exc)]
    errors: list[str] = []
    ids = [r.get("stableId") if isinstance(r, dict) else None for r in records]
    if ids != batch["stableIds"]:
        missing = [x for x in batch["stableIds"] if x not in ids]
        extra = [x for x in ids if x not in batch["stableIds"]]
        if missing or extra:
            errors.append(f"stable IDs differ from the plan: {len(missing)} missing, {len(extra)} not planned")
        else:
            errors.append("records are not in discovery order")
    discovered = _discovery_records(profile, manifest)
    for i, record in enumerate(records):
        if not isinstance(record, dict) or record.get("stableId") not in discovered:
            continue
        source = discovered[record["stableId"]]
        changed = [k for k in DISCOVERY_FIELDS if record.get(k) != source.get(k)]
        if changed:
            errors.append(f"tests[{i}]: {', '.join(changed)} must be copied unchanged from discovery")
        if record.get("analysisStatus") == "pending":
            errors.append(f"tests[{i}]: a completed batch cannot contain pending records")
    eligible = [r for r in records if isinstance(r, dict) and r.get("matcherEligible") is True]
    counts = {"discovered": len(records), "eligible": len(eligible),
              "resolved": sum(r.get("analysisStatus") == "resolved" for r in eligible),
              "unresolved": sum(r.get("analysisStatus") == "unresolved" for r in eligible), "pending": 0}
    counts["completed"] = counts["resolved"] + counts["unresolved"]
    record_errors, _, _ = check_tests({"schemaVersion": TESTS_SCHEMA,
                                       "metadata": {"mode": "FULL", "complete": True, "counts": counts},
                                       "tests": records})
    errors += [e for e in record_errors if not e.startswith("metadata.counts")]
    scope = ReadScope(profile)
    errors += check_sources(scope, [r for r in records if isinstance(r, dict)])
    notes_path = manifest_path.parent / batch["notes"]
    if notes_path.exists():
        errors += [f"{batch['notes']}: {e}" for e in check_notes(scope, notes_path)]
    return errors


def batch_status(profile: Profile, manifest_path: Path) -> list[tuple[str, str]]:
    manifest = load_manifest(manifest_path)
    rows = []
    for batch in manifest["batches"]:
        path = manifest_path.parent / batch["file"]
        if not path.exists():
            rows.append((batch["id"], "pending"))
        else:
            rows.append((batch["id"], "complete" if not check_batch(profile, manifest_path, batch["id"])
                         else "invalid"))
    return rows


def check_notes(scope: ReadScope, notes_path: Path) -> list[str]:
    """Each note must point at readable current source: same SHA-256, a valid line range, the symbol's name
    inside the range and every recorded assertion verbatim inside the range."""
    try:
        data = read_json(notes_path)
    except JsonReadError as exc:
        return [str(exc)]
    if not isinstance(data, dict) or data.get("schemaVersion") != NOTES_SCHEMA:
        return [f"schemaVersion must be '{NOTES_SCHEMA}'"]
    entries = data.get("entries")
    if not isinstance(entries, list):
        return ["entries must be a list"]
    errors = []
    texts: dict[Path, list[str]] = {}
    for i, entry in enumerate(entries):
        at = f"entries[{i}]"
        if not isinstance(entry, dict) or any(k not in entry for k in NOTE_FIELDS):
            errors.append(f"{at} must have {list(NOTE_FIELDS)}")
            continue
        try:
            path = scope.resolve(entry["source"])
        except ValueError as exc:
            errors.append(f"{at}: {exc}")
            continue
        if not path.is_file():
            errors.append(f"{at}: '{entry['source']}' does not exist")
            continue
        if sha256_file(path) != entry["sha256"]:
            errors.append(f"{at}: '{entry['source']}' changed since the note was written (stale SHA-256)")
            continue
        if path not in texts:
            texts[path] = path.read_text(encoding="utf-8", errors="replace").splitlines()
        lines = texts[path]
        start, end = entry["startLine"], entry["endLine"]
        if not (isinstance(start, int) and isinstance(end, int) and 1 <= start <= end <= len(lines)):
            errors.append(f"{at}: line range {start}-{end} is outside the file (1-{len(lines)})")
            continue
        block = "\n".join(lines[start - 1:end])
        name = str(entry["symbol"]).split(".")[-1]
        if not name or name not in block:
            errors.append(f"{at}: symbol '{entry['symbol']}' does not appear in lines {start}-{end}")
        if not isinstance(entry["assertions"], list) or not isinstance(entry["calls"], list):
            errors.append(f"{at}: assertions and calls must be lists")
            continue
        for quote in entry["assertions"]:
            if not isinstance(quote, str) or not contains_verbatim([block], quote):
                errors.append(f"{at}: assertion not found verbatim in lines {start}-{end}: {str(quote)[:80]}")
        if not isinstance(entry["complete"], bool):
            errors.append(f"{at}: complete must be true or false")
    return errors


def assemble(profile: Profile, manifest_path: Path, out_path: Path) -> dict:
    """Concatenate validated batch records in discovery order and set metadata. Raises BatchError."""
    manifest = load_manifest(manifest_path)
    problems = []
    for batch in manifest["batches"]:
        errors = check_batch(profile, manifest_path, batch["id"])
        if errors:
            problems.append(f"{batch['id']}: {errors[0]}" + (f" (+{len(errors) - 1} more)" if len(errors) > 1 else ""))
    if problems:
        raise BatchError("cannot assemble: " + "; ".join(problems))
    by_id = {}
    for batch in manifest["batches"]:
        for record in _batch_records(manifest_path.parent / batch["file"]):
            by_id[record["stableId"]] = record
    records = [by_id[sid] for sid in manifest["stableIds"]]
    eligible = [r for r in records if r["matcherEligible"]]
    counts = {"discovered": len(records), "eligible": len(eligible),
              "resolved": sum(r["analysisStatus"] == "resolved" for r in eligible),
              "unresolved": sum(r["analysisStatus"] == "unresolved" for r in eligible), "pending": 0}
    counts["completed"] = counts["resolved"] + counts["unresolved"]
    discovery = _load_json(profile.path.parent / manifest["discovery"], "discovery manifest")
    metadata = {
        "mode": "FULL", "complete": True, "corpusRoot": profile.tests.corpus_root_declared,
        "discovery": manifest["discovery"],
        "counts": {k: counts[k] for k in ("discovered", "eligible", "completed", "resolved", "unresolved",
                                          "pending")},
    }
    if isinstance(discovery.get("scope"), dict):
        metadata["discoveryScope"] = {**discovery["scope"], "counts": discovery.get("counts", {})}
    inventory = {"schemaVersion": TESTS_SCHEMA, "metadata": metadata, "tests": records}
    errors, _, _ = check_tests(inventory)
    if errors:
        raise BatchError("assembled inventory is invalid: " + "; ".join(errors[:5]))
    atomic_write_json(out_path, inventory)
    return inventory


def batch_brief(manifest: dict, batch_id: str, profile: Profile | None = None) -> str:
    """The worker's brief. With the profile it also carries the batch's discovery records (the fields to
    copy unchanged plus the execution-state hint), so a worker never needs the whole discovery manifest."""
    batch = find_batch(manifest, batch_id)
    brief = {"batch": batch["id"], "file": batch["file"], "notes": batch["notes"],
             "specs": batch["specs"], "stableIds": batch["stableIds"]}
    if profile is not None:
        records = _discovery_records(profile, manifest)
        brief["discoveryRecords"] = [
            {**{k: records[sid][k] for k in DISCOVERY_FIELDS},
             **{k: records[sid][k] for k in ("executionStateHint", "annotations") if k in records[sid]}}
            for sid in batch["stableIds"]]
    return json.dumps(brief, indent=1, ensure_ascii=False)
