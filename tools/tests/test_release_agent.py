"""tools/release_agent.py check: when a tree may be released. Scripted runs in a temporary tree, no AWS."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

from evals import config_hash, gate
from evals.tests.test_gate import ROOT, Tree
from tools import release_agent

FULL = config_hash.config_hash()
SHORT = config_hash.short(FULL)
CLEAN = lambda: []  # noqa: E731


class Release(Tree):
    def __init__(self, base):
        super().__init__(base)
        self.release, self.changelog, self.tfvars = base / "release.json", base / "CHANGELOG.md", base / "agent.auto.tfvars"

    def ready(self):
        """A recorded run, the README rendered from it, and the reference moved to this hash."""
        self.live = self.record()
        self.update_readme()
        self.reference.parent.mkdir(exist_ok=True)
        self.reference.write_text(json.dumps({"config_hash": FULL, "held_out_passed": {"B": 1, "D": 1},
                                              "tolerance": {"B": 1, "D": 1}}), encoding="utf-8")
        return self

    def write_release(self, version="1.0.0", config=FULL, runtime=None, row=True):
        body = {"version": version, "config_hash": config, "results": f"evals/results/{SHORT}/{self.live.name}"}
        if runtime is not None:
            body["runtime_version"] = runtime
        self.release.write_text(json.dumps(body), encoding="utf-8")
        rows = ["| Version | Date | Config | Result | Results file |", "|---|---|---|---|---|"]
        if row:
            rows.append(f"| {version} | 2026-12-20 | {SHORT} | D: held-out 1 of 1 | {body['results']} |")
        self.changelog.write_text("\n".join(rows) + "\n", encoding="utf-8")

    def check(self, changes=CLEAN, release=False):
        return release_agent.check(self.recordings, self.results, self.reference, self.readme, self.tasks,
                                   self.release, self.changelog, self.tfvars, changes, release)


@pytest.fixture
def tree(tmp_path):
    return Release(tmp_path).ready()


def test_a_recorded_gated_tree_with_its_reference_may_be_released(tree):
    assert tree.check() == []


def test_without_a_live_run_nothing_is_released(tmp_path):
    problems = Release(tmp_path).check()
    assert any("gate rule 1" in p and "no recordings" in p for p in problems)
    assert any("reference.json" in p for p in problems)


def test_uncommitted_changes_block_a_release(tree):
    assert tree.check(lambda: ["agent/local.py"]) == ["uncommitted changes in 1 tracked file(s), first: agent/local.py"]
    assert "git cannot tell" in tree.check(lambda: None)[0]


def test_a_failing_gate_rule_blocks_a_release(tree):
    tree.readme.write_text(tree.readme.read_text(encoding="utf-8").replace("1 of 1", "0 of 1", 1), encoding="utf-8")
    assert [p for p in tree.check() if p.startswith("gate rule 6")]


def test_the_reference_must_name_the_released_hash(tree):
    tree.reference.write_text(json.dumps({"config_hash": "0" * 64, "held_out_passed": {"B": 1, "D": 1},
                                          "tolerance": {"B": 1, "D": 1}}), encoding="utf-8")
    assert tree.check() == [f"reference.json names another config hash than {SHORT}"]


def test_release_json_and_the_changelog_must_agree_with_the_tree(tree):
    tree.write_release()
    assert tree.check() == []
    tree.write_release(version="1.0")
    assert any("not MAJOR.MINOR.PATCH" in p for p in tree.check())
    tree.write_release(config="f" * 64)
    assert any("config_hash is not the current hash" in p for p in tree.check())
    tree.write_release(row=False)
    assert tree.check() == ["CHANGELOG.md: no row for version 1.0.0"]


def test_a_release_change_needs_release_json(tree):
    assert tree.check(release=True) == ["no release.json: a release change needs it (python tools/release_agent.py package, Phase 6)"]
    tree.write_release()
    assert tree.check(release=True) == []


def test_live_version_cannot_move_without_a_released_runtime_version(tree):
    tree.tfvars.write_text('live_version = "2"\n', encoding="utf-8")
    assert tree.check() == []  # packaging check only: no release yet
    problems = tree.check(release=True)
    assert "agent.auto.tfvars: live_version '2' is not the released runtime_version None" in problems
    tree.write_release()  # a release.json without runtime_version does not cover a moved endpoint
    assert tree.check(release=True) == ["agent.auto.tfvars: live_version '2' is not the released runtime_version None"]


def test_live_version_must_be_the_released_runtime_version(tree):
    tree.write_release(runtime="3")
    tree.tfvars.write_text('live_version = "2"\n', encoding="utf-8")
    assert tree.check() == ["agent.auto.tfvars: live_version '2' is not the released runtime_version '3'"]
    tree.tfvars.write_text('live_version = "3"\n', encoding="utf-8")
    assert tree.check() == []


def test_gate_rule_7_runs_the_check_on_a_release_change():
    """In this repository there is no live run yet, so a release change must fail rule 7."""
    report = gate.Report()
    gate._check_release(report, ["agent/release.json"])
    assert [(s, r) for s, r, _ in report.lines] == [("FAIL", "7")]


def test_the_command_blocks_the_aws_sdk_and_fails_without_a_live_run():
    done = subprocess.run([sys.executable, "tools/release_agent.py", "check"], cwd=ROOT, capture_output=True, text=True)
    assert done.returncode == 1 and done.stdout.startswith(f"release check FAILED for {SHORT}")
    code = "from tools import release_agent; release_agent.block_aws_sdk()\ntry:\n import botocore\nexcept ImportError:\n print('blocked')"
    assert subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True).stdout.strip() == "blocked"
