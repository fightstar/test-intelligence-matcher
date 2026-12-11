"""Project profile (TOML). Paths resolve relative to the profile file."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

# golden: replay of approved labels. agent: a host AI agent answers through files (ADR-26), the primary
# scenario. anthropic: optional direct API calls (ADR-24).
SUPPORTED_ADAPTERS = ("golden", "agent", "anthropic")
# Adapters that contact an external, possibly billed service. They run only with `run --live` and need
# `matcher.max_calls_per_invocation`. Their settings live in a profile table named after the adapter.
LIVE_ADAPTERS = ("anthropic",)


class ProfileError(Exception):
    pass


@dataclass(frozen=True)
class MatcherSettings:
    requirements_inventory: Path
    test_inventory: Path
    output_dir: Path
    top_k: int
    k1: float
    b: float
    adapter: str
    golden_labels: Path | None
    max_calls_per_invocation: int | None = None
    adapter_settings: dict | None = None  # the profile table named after a live adapter, e.g. [anthropic]

    @property
    def live(self) -> bool:
        return self.adapter in LIVE_ADAPTERS


# Files that no agent may read, whatever the read scope: credentials, authentication state and generated
# reports. Patterns are matched against POSIX paths relative to the corpus or dependency root (see scope.py).
DEFAULT_SENSITIVE_PATHS = (
    "**/.env", "**/.env.*", "**/*.pem", "**/*.key", "**/*.pfx", "**/*.p12", "**/*.crt",
    "**/.auth/**", "**/auth-state*", "**/storageState*", "**/storage-state*", "**/*credential*",
    "**/*secret*", "**/node_modules/**", "**/playwright-report/**", "**/test-results/**",
)
DEPENDENCY_ROOT_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")


@dataclass(frozen=True)
class DependencyRoot:
    """A read-only file or folder outside the discovery scope that agents may inspect (never discovered)."""

    name: str
    declared: str  # as written in the profile (relative to the profile file)
    path: Path


@dataclass(frozen=True)
class TestSettings:
    __test__ = False  # not a unittest/pytest test class

    non_product_projects: tuple[str, ...]
    excluded_paths: tuple[str, ...]
    external_skip_list: Path | None
    included_paths: tuple[str, ...] = ()
    corpus_root: Path | None = None
    corpus_root_declared: str = "."
    dependency_roots: tuple[DependencyRoot, ...] = ()
    sensitive_paths: tuple[str, ...] = DEFAULT_SENSITIVE_PATHS


@dataclass(frozen=True)
class Profile:
    path: Path
    project_name: str
    matcher: MatcherSettings
    tests: TestSettings


def _str(section: dict, key: str, where: str, default: str | None = None) -> str:
    value = section.get(key, default)
    if not isinstance(value, str) or not value:
        raise ProfileError(f"{where}.{key} must be a non-empty string")
    return value


def _str_list(section: dict, key: str, where: str) -> tuple[str, ...]:
    value = section.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ProfileError(f"{where}.{key} must be a list of strings")
    return tuple(value)


def _number(section: dict, key: str, where: str, default: float) -> float:
    value = section.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ProfileError(f"{where}.{key} must be a number")
    return float(value)


def load_profile(path: str | Path) -> Profile:
    path = Path(path).resolve()
    try:
        with open(path, "rb") as handle:
            data = tomllib.load(handle)
    except FileNotFoundError as exc:
        raise ProfileError(f"profile not found: {path}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ProfileError(f"invalid TOML in {path}: {exc}") from exc

    base = path.parent

    def rel(value: str) -> Path:
        return (base / value).resolve()

    project = data.get("project", {})
    if not isinstance(project, dict):
        raise ProfileError("[project] must be a table")
    project_name = _str(project, "name", "project")

    m = data.get("matcher")
    if not isinstance(m, dict):
        raise ProfileError("[matcher] table is required")
    top_k = m.get("top_k", 20)
    if isinstance(top_k, bool) or not isinstance(top_k, int) or not 1 <= top_k <= 99:
        raise ProfileError("matcher.top_k must be an integer between 1 and 99")
    adapter = _str(m, "adapter", "matcher", "golden")
    if adapter not in SUPPORTED_ADAPTERS:
        raise ProfileError(
            f"matcher.adapter '{adapter}' is not available; supported: {', '.join(SUPPORTED_ADAPTERS)}"
        )
    golden = m.get("golden_labels")
    if adapter == "golden" and not golden:
        raise ProfileError("matcher.golden_labels is required for the golden adapter")
    if golden is not None and not isinstance(golden, str):
        raise ProfileError("matcher.golden_labels must be a string")
    max_calls = m.get("max_calls_per_invocation")
    if max_calls is not None and (isinstance(max_calls, bool) or not isinstance(max_calls, int)
                                  or not 1 <= max_calls <= 100_000):
        raise ProfileError("matcher.max_calls_per_invocation must be an integer between 1 and 100000")
    adapter_settings = None
    if adapter in LIVE_ADAPTERS:
        if max_calls is None:
            raise ProfileError(f"matcher.max_calls_per_invocation is required for the live adapter '{adapter}'")
        adapter_settings = data.get(adapter)
        if not isinstance(adapter_settings, dict):
            raise ProfileError(f"[{adapter}] table is required for the live adapter '{adapter}'")
    k1 = _number(m, "k1", "matcher", 1.5)
    b = _number(m, "b", "matcher", 0.75)
    if k1 < 0 or not 0 <= b <= 1:
        raise ProfileError("matcher.k1 must be >= 0 and matcher.b between 0 and 1")
    matcher = MatcherSettings(
        requirements_inventory=rel(_str(m, "requirements_inventory", "matcher")),
        test_inventory=rel(_str(m, "test_inventory", "matcher")),
        output_dir=rel(_str(m, "output_dir", "matcher", "runs")),
        top_k=top_k,
        k1=k1,
        b=b,
        adapter=adapter,
        golden_labels=rel(golden) if isinstance(golden, str) and golden else None,
        max_calls_per_invocation=max_calls,
        adapter_settings=dict(adapter_settings) if adapter_settings is not None else None,
    )

    t = data.get("tests", {})
    if not isinstance(t, dict):
        raise ProfileError("[tests] must be a table")
    skip_list = t.get("external_skip_list", "")
    if not isinstance(skip_list, str):
        raise ProfileError("tests.external_skip_list must be a string")
    corpus = t.get("corpus_root", ".")
    if not isinstance(corpus, str) or not corpus:
        raise ProfileError("tests.corpus_root must be a non-empty string")
    roots_table = t.get("dependency_roots", {})
    if not isinstance(roots_table, dict):
        raise ProfileError("[tests.dependency_roots] must be a table of name = \"path\" entries")
    roots = []
    for name, value in roots_table.items():
        if not DEPENDENCY_ROOT_NAME_RE.match(name):
            raise ProfileError(f"tests.dependency_roots: invalid name '{name}' (letters, digits, '_' and '-')")
        if not isinstance(value, str) or not value:
            raise ProfileError(f"tests.dependency_roots.{name} must be a non-empty path string")
        roots.append(DependencyRoot(name=name, declared=value, path=rel(value)))
    tests = TestSettings(
        non_product_projects=_str_list(t, "non_product_projects", "tests"),
        excluded_paths=_str_list(t, "excluded_paths", "tests"),
        external_skip_list=rel(skip_list) if skip_list else None,
        included_paths=_str_list(t, "included_paths", "tests"),
        corpus_root=rel(corpus),
        corpus_root_declared=corpus,
        dependency_roots=tuple(roots),
        sensitive_paths=DEFAULT_SENSITIVE_PATHS + _str_list(t, "sensitive_paths", "tests"),
    )
    return Profile(path=path, project_name=project_name, matcher=matcher, tests=tests)
