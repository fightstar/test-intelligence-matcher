"""Shared helpers: canonical JSON, hashing, whitespace normalization, JSON reading."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def canonical_json(value: Any) -> str:
    """Serialize deterministically for hashing."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def sha256_file(path: Path) -> str:
    return sha256_bytes(Path(path).read_bytes())


def digest(value: Any) -> str:
    """SHA-256 of the canonical JSON form of a value."""
    return sha256_text(canonical_json(value))


def normalize_ws(text: str) -> str:
    """Collapse every whitespace run to one space and trim. Case is preserved."""
    return " ".join(text.split())


def contains_verbatim(haystacks: list[str], quote: str) -> bool:
    """True when the quote appears verbatim (after whitespace normalization) in one haystack."""
    needle = normalize_ws(quote)
    if not needle:
        return False
    return any(needle in normalize_ws(h) for h in haystacks)


class JsonReadError(Exception):
    pass


def read_json(path: Path) -> Any:
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError as exc:
        raise JsonReadError(f"{path}: file not found") from exc
    except json.JSONDecodeError as exc:
        raise JsonReadError(f"{path}: invalid JSON ({exc.msg} at line {exc.lineno})") from exc
