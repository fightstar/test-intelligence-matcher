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

import stat
from collections import deque
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from unicodedata import normalize

from .config import Profile


@dataclass(frozen=True)
class ScopeDecision:
    kind: str  # corpus, dependency, denied, outside
    reference: str | None
    reason: str
    path: Path | None = None

    @property
    def allowed(self) -> bool:
        return self.kind in ("corpus", "dependency")


def _portable(relative: str) -> bool:
    parts = PurePosixPath(relative).parts
    return (bool(relative) and not relative.startswith("/") and ".." not in parts
            and ":" not in relative and "\\" not in relative)


def _fold(value: str) -> str:
    return normalize("NFD", value.casefold())


def is_sensitive(relative: str, patterns: tuple[str, ...]) -> str | None:
    """Match root-relative POSIX paths, including case and Unicode spelling aliases."""
    folded = _fold(relative)
    for pattern in patterns:
        for spelling, glob in ((relative, pattern), (folded, _fold(pattern))):
            if fnmatchcase(spelling, glob) or fnmatchcase("/" + spelling, glob):
                return pattern
            if glob.startswith("**/") and fnmatchcase(spelling, glob[3:]):
                return pattern
    return None


def _relative(path: Path, root: Path) -> Path | None:
    """Find a containing root, verifying case aliases against the filesystem."""
    for prefix in (path, *path.parents):
        if str(prefix) == str(root):
            return Path(*path.parts[len(prefix.parts):])
        if _fold(str(prefix)) == _fold(str(root)):
            try:
                if prefix.samefile(root):
                    return Path(*path.parts[len(prefix.parts):])
            except FileNotFoundError:
                continue
    return None


def _link_anchor(target: PurePath) -> str:
    # Windows readlink returns the substitute name. Resolve ordinary drive roots
    # like the profile loader, retaining every component for sensitive checks.
    anchor = target.anchor
    if isinstance(target, PureWindowsPath) and anchor.startswith("\\\\?\\"):
        drive = anchor[4:]
        if len(drive) == 3 and drive[0].isascii() and drive[0].isalpha() and drive[1:] == ":\\":
            return drive
    return anchor


def _path_views(path: Path) -> tuple[Path, list[Path]]:
    """Resolve components and retain each intermediate spelling with its pending suffix."""
    path = path.absolute()
    current = Path(path.anchor).resolve(strict=True)
    pending = deque((part, False) for part in path.parts[1:])
    views = []
    missing = False
    links = 0
    while pending:
        name, required = pending.popleft()
        entry = current / name
        views.append(entry.joinpath(*(part for part, _ in pending)))
        if missing:
            if name == "..":
                raise FileNotFoundError(entry)
            current = entry
            continue
        try:
            info = entry.lstat()
        except FileNotFoundError:
            if required or name == "..":
                raise
            missing = True
            current = entry
            continue

        # Windows junctions also redirect traversal and expose a target via readlink().
        tag = getattr(info, "st_reparse_tag", 0)
        junction = tag and tag == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0)
        if stat.S_ISLNK(info.st_mode) or junction:
            links += 1
            if links > 40:
                raise RuntimeError("too many symbolic links")
            link = entry.readlink()
            if link.anchor:
                absolute = current / link
                if not absolute.is_absolute():
                    raise ValueError("ambiguous link target")
                current = Path(_link_anchor(absolute)).resolve(strict=True)
                link = Path(*absolute.parts[1:])
            # A missing original suffix is allowed for diagnostics. A missing link target is not.
            pending.extendleft((part, True) for part in reversed(link.parts))
        else:
            if pending and not stat.S_ISDIR(info.st_mode):
                raise NotADirectoryError(entry)
            current = entry.resolve(strict=True)

    # Check that expanding the links agrees with native traversal for an existing path.
    if not missing and not path.samefile(current):
        raise ValueError("path resolution changed during authorization")
    return current, views


class ReadScope:
    def __init__(self, profile: Profile):
        tests = profile.tests
        # The profile loader resolves these paths relative to the profile file.
        self.corpus = tests.corpus_root or profile.path.parent
        self.roots = {root.name: root.path for root in tests.dependency_roots}
        self.patterns = tests.sensitive_paths
        self._declared = {None: profile.path.parent / tests.corpus_root_declared}
        self._declared.update((root.name, profile.path.parent / root.declared)
                              for root in tests.dependency_roots)

    def classify(self, path: str | Path) -> ScopeDecision:
        return self._classify(Path(path))

    def _classify(self, path: Path, selected: Path | None = None) -> ScopeDecision:
        roots = [*sorted(self.roots.items()), (None, self.corpus)]
        try:
            target, views = _path_views(path)
            matches = []
            for name, root in roots:
                relative = _relative(target, root)
                if relative is None:
                    continue
                directory = root.is_dir()
                if relative.parts and not directory:
                    continue
                matches.append((name, root, relative))
                declared = self._declared[name]
                if name is not None and not directory:
                    for basename in (declared.name, root.name):
                        if pattern := is_sensitive(basename, self.patterns):
                            return ScopeDecision("denied", None, f"matches sensitive pattern {pattern}")
                if str(declared) != str(root):
                    declared_target, declared_views = _path_views(declared / relative)
                    views.extend((*declared_views, declared_target))

            for view in dict.fromkeys((*views, target)):
                for _, root in roots:
                    relative = _relative(view, root)
                    if relative is not None and relative.parts:
                        if pattern := is_sensitive(relative.as_posix(), self.patterns):
                            return ScopeDecision("denied", None, f"matches sensitive pattern {pattern}")
            if selected is not None and not any(str(root) == str(selected) for _, root, _ in matches):
                return ScopeDecision("outside", None, "outside the selected read root")
            if matches:
                name, _, relative = matches[0]
                if name is None:
                    return ScopeDecision("corpus", relative.as_posix(), "inside corpus_root", target)
                if not relative.parts:
                    return ScopeDecision("dependency", f"@{name}", f"dependency root '{name}'", target)
                return ScopeDecision("dependency", f"@{name}/{relative.as_posix()}",
                                     f"inside dependency root '{name}'", target)
        except (OSError, RuntimeError, ValueError):
            return ScopeDecision("outside", None, "could not resolve or authorize path")
        return ScopeDecision("outside", None, "outside corpus_root and every dependency root")

    def resolve(self, reference: str) -> Path:
        """Return the checked path for a portable reference."""
        if not isinstance(reference, str) or not reference:
            raise ValueError("empty source reference")
        if reference.startswith("@"):
            name, _, relative = reference[1:].partition("/")
            if name not in self.roots:
                raise ValueError(f"unknown dependency root '@{name}'")
            root = self.roots[name]
            if relative and not _portable(relative):
                raise ValueError(f"non-portable path in reference '{reference}'")
        else:
            root, relative = self.corpus, reference
            if not _portable(relative):
                raise ValueError(f"non-portable corpus path '{reference}'")
        decision = self._classify(root / relative, selected=root)
        if decision.path is None:
            raise ValueError(f"reference '{reference}' is not readable: {decision.reason}")
        return decision.path
