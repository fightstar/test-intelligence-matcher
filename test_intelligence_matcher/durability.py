"""Durable file operations: atomic writes with transient-lock retries, and an OS-level run lock."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

# Windows errors raised when another process (indexer, antivirus, editor) briefly holds a file:
# 5 = access denied, 32 = sharing violation, 33 = lock violation.
TRANSIENT_WINERRORS = frozenset({5, 32, 33})


def _replace_with_retry(source: Path, target: Path, attempts: int, delay: float) -> None:
    for attempt in range(attempts):
        try:
            os.replace(source, target)
            return
        except PermissionError as exc:
            transient = getattr(exc, "winerror", None) in TRANSIENT_WINERRORS
            if not transient or attempt == attempts - 1:
                raise
            time.sleep(delay * (2**attempt))


def replace_with_retry(source: Path, target: Path, *, attempts: int = 8, delay: float = 0.05) -> None:
    """os.replace (file or directory) with retries on transient Windows sharing violations."""
    _replace_with_retry(Path(source), Path(target), attempts, delay)


def atomic_write_text(path: Path, text: str, *, attempts: int = 8, delay: float = 0.05) -> None:
    """Write via a temporary file in the same directory, flush to disk, then rename over the target."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        _replace_with_retry(tmp, path, attempts, delay)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def atomic_write_json(path: Path, value: Any) -> None:
    atomic_write_text(path, json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def append_line(path: Path, line: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(line.rstrip("\n") + "\n")
        handle.flush()


class RunLockError(Exception):
    pass


class RunLock:
    """Exclusive, non-blocking OS lock on a file. Released automatically if the process dies."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._handle = None

    def __enter__(self) -> "RunLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self.path, "a+b")
        try:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            handle.close()
            raise RunLockError(f"run is locked by another process: {self.path}") from exc
        self._handle = handle
        return self

    def __exit__(self, *exc_info: object) -> None:
        handle, self._handle = self._handle, None
        if handle is None:
            return
        try:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()
