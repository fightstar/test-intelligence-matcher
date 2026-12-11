"""Shared test helpers: temporary workspaces built from the synthetic fixture, scripted adjudicators."""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from test_intelligence_matcher.adjudicators import AdjudicatorResponse, GoldenReplayAdjudicator
from test_intelligence_matcher.config import load_profile

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "fixtures" / "synthetic" / "library"
FIXTURE_FILES = ("requirements-inventory.json", "test-inventory.json", "golden-labels.json")

PROFILE_TEXT = """\
[project]
name = "Test workspace"

[tests]
non_product_projects = ["setup"]

[matcher]
requirements_inventory = "requirements-inventory.json"
test_inventory = "test-inventory.json"
output_dir = "runs"
golden_labels = "golden-labels.json"
"""


def read_json(path: Path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path: Path, value) -> None:
    Path(path).write_text(json.dumps(value, indent=2), encoding="utf-8")


class Workspace:
    """A temporary copy of the fixture with its own profile and output directory."""

    def __init__(self, case: unittest.TestCase):
        self.dir = Path(tempfile.mkdtemp(prefix="tim-test-"))
        case.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        for name in FIXTURE_FILES:
            shutil.copyfile(FIXTURE / name, self.dir / name)
        (self.dir / "profile.toml").write_text(PROFILE_TEXT, encoding="utf-8")

    @property
    def profile(self):
        return load_profile(self.dir / "profile.toml")

    def edit(self, name: str, change) -> None:
        data = read_json(self.dir / name)
        change(data)
        write_json(self.dir / name, data)

    def run_dir(self, name: str) -> Path:
        return self.dir / "runs" / name


class SimulatedCrash(BaseException):
    """Stands in for the process being killed during an adjudicator call."""


class ScriptedAdjudicator:
    """Delegates to the golden labels, but lets a test inject failures or replace responses.

    script(call_number, request) may return None (use golden), a raw string, or raise.
    """

    name = "scripted"

    def __init__(self, golden_path: Path, script=None, tag: str = "default"):
        self.golden = GoldenReplayAdjudicator(golden_path)
        self.script = script
        self.tag = tag
        self.calls: list[str] = []

    def identity(self) -> dict:
        return {"adapter": self.name, "tag": self.tag, "goldenLabelsSha256": self.golden.sha256}

    def adjudicate(self, request: dict) -> AdjudicatorResponse:
        self.calls.append(request["requirementId"])
        if self.script is not None:
            raw = self.script(len(self.calls), request)
            if raw is not None:
                return AdjudicatorResponse(raw, self.name, "scripted-model")
        return self.golden.adjudicate(request)
