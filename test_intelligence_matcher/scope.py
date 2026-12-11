"""Read scope of the Test Inventory agent: the corpus plus named read-only dependency roots.

Discovery and analysis have separate scopes:
- discovery (`discover-tests`) uses only the Playwright list output, `included_paths` and `excluded_paths`;
- analysis may read the corpus root and every dependency root declared in `[tests.dependency_roots]`.
  A dependency root never adds tests: it only lets the agent inspect shared configuration, fixtures,
  skip lists or helpers that the tests load from outside the corpus.

Paths matching a sensitive pattern (credentials, authentication state, generated reports) are denied
everywhere. Source references in inventories are portable:
- `<path>` for a file in the corpus (POSIX, relative to `corpus_root`);
- `@<name>` for a dependency root that is a file, `@<name>/<path>` for a file inside a dependency folder.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath

from .config import Profile


@dataclass(frozen=True)
class ScopeDecision:
    kind: str  # corpus, dependency, denied, outside
    reference: str | None
    reason: str

    @property
    def allowed(self) -> bool:
        return self.kind in ("corpus", "dependency")


def _portable(relative: str) -> bool:
    parts = PurePosixPath(relative).parts
    return bool(relative) and not relative.startswith("/") and ".." not in parts and ":" not in relative


def is_sensitive(relative: str, patterns: tuple[str, ...]) -> str | None:
    """The first sensitive pattern matching a root-relative POSIX path, or None."""
    candidates = (relative, "/" + relative)
    for pattern in patterns:
        if any(fnmatchcase(c, pattern) for c in candidates):
            return pattern
        if pattern.startswith("**/") and fnmatchcase(relative, pattern[3:]):
            return pattern
    return None


class ReadScope:
    def __init__(self, profile: Profile):
        tests = profile.tests
        self.corpus = Path(tests.corpus_root or profile.path.parent).resolve()
        self.roots = {root.name: root.path.resolve() for root in tests.dependency_roots}
        self.patterns = tests.sensitive_paths

    def classify(self, path: str | Path) -> ScopeDecision:
        target = Path(os.path.abspath(path))
        # Dependency roots first: a root may lie inside the corpus folder and still be named explicitly.
        for name, root in sorted(self.roots.items()):
            if target == root:
                relative = root.name if root.is_file() or not root.exists() else ""
                if relative and (pattern := is_sensitive(relative, self.patterns)):
                    return ScopeDecision("denied", None, f"matches sensitive pattern {pattern}")
                return ScopeDecision("dependency", f"@{name}", f"dependency root '{name}'")
            if root in target.parents:
                relative = target.relative_to(root).as_posix()
                if pattern := is_sensitive(relative, self.patterns):
                    return ScopeDecision("denied", None, f"matches sensitive pattern {pattern}")
                return ScopeDecision("dependency", f"@{name}/{relative}", f"inside dependency root '{name}'")
        if target == self.corpus or self.corpus in target.parents:
            relative = target.relative_to(self.corpus).as_posix() if target != self.corpus else "."
            if relative != "." and (pattern := is_sensitive(relative, self.patterns)):
                return ScopeDecision("denied", None, f"matches sensitive pattern {pattern}")
            return ScopeDecision("corpus", relative, "inside corpus_root")
        return ScopeDecision("outside", None, "outside corpus_root and every dependency root")

    def resolve(self, reference: str) -> Path:
        """The file a portable source reference points to. Raises ValueError when it leaves the scope."""
        if not isinstance(reference, str) or not reference:
            raise ValueError("empty source reference")
        if reference.startswith("@"):
            name, _, relative = reference[1:].partition("/")
            if name not in self.roots:
                raise ValueError(f"unknown dependency root '@{name}'")
            if not relative:
                return self.roots[name]
            if not _portable(relative):
                raise ValueError(f"non-portable path in reference '{reference}'")
            path = self.roots[name] / relative
        else:
            if not _portable(reference):
                raise ValueError(f"non-portable corpus path '{reference}'")
            path = self.corpus / reference
        decision = self.classify(path)
        if not decision.allowed:
            raise ValueError(f"reference '{reference}' is not readable: {decision.reason}")
        return path
