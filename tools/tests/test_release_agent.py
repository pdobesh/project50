"""tools/release_agent.py check: when a tree may be released. Scripted runs in a temporary tree, no AWS."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

from evals import config_hash, gate
from evals.tests.test_gate import ROOT, Tree, reference
from tools import release_agent

FULL = config_hash.config_hash()
SHORT = config_hash.short(FULL)
NEW = release_agent.NEVER_EXISTED
CLEAN = lambda: []  # noqa: E731


class Release(Tree):
    def __init__(self, base):
        super().__init__(base)
        self.release, self.changelog, self.tfvars = base / "release.json", base / "CHANGELOG.md", base / "agent.auto.tfvars"

    def ready(self):
        """A recorded run and its A/A rerun, the README rendered from the run, and the reference moved to this hash."""
        self.live = self.record()
        rerun = self.record(aa=True)
        self.update_readme()
        self.reference.parent.mkdir(exist_ok=True)
        run, rerun = (json.loads(p.read_text(encoding="utf-8")) for p in (self.live, rerun))
        ref = gate.make_reference(run, rerun, tasks_dir=self.tasks, recordings=self.recordings, results=self.results)
        self.reference.write_text(json.dumps(ref), encoding="utf-8")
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

    def check(self, changes=CLEAN, release=False, at_base=None):
        return release_agent.check(self.recordings, self.results, self.reference, self.readme, self.tasks,
                                   self.release, self.changelog, self.tfvars, changes, release, at_base)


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
    reference(tree, passed=True)  # an earlier release, of another hash
    assert tree.check() == [f"reference.json names another config hash than {SHORT}"]


def test_release_json_and_the_changelog_must_agree_with_the_tree(tree):
    tree.write_release()
    assert tree.check(at_base=NEW) == []
    tree.write_release(version="1.0")
    assert any("not MAJOR.MINOR.PATCH" in p for p in tree.check())
    tree.write_release(config="f" * 64)
    assert any("config_hash is not the current hash" in p for p in tree.check())
    tree.write_release(row=False)
    assert tree.check(at_base=NEW) == ["CHANGELOG.md: no row for version 1.0.0"]


PREVIOUS = "0" * 64  # the hash of the release that `reference()` writes


def previous_release(tree, config=PREVIOUS, row="cfg-" + "0" * 12, runtime="3"):
    """main after a release, with a new config hash recorded: release.json and the reference are still the old ones."""
    reference(tree, passed=True)
    tree.write_release(config=config, runtime=runtime)
    tree.changelog.write_text(tree.changelog.read_text(encoding="utf-8").replace(SHORT + " |", row + " |"), encoding="utf-8")
    tree.tfvars.write_text('live_version = "3"\n', encoding="utf-8")


def test_the_next_release_can_start_from_the_previous_one(tree):
    previous_release(tree)
    assert tree.check() == []
    # a release change gets no such exception: its pull request has to move both files
    problems = tree.check(release=True)
    assert f"reference.json names another config hash than {SHORT}" in problems
    assert f"release.json: config_hash is not the current hash {SHORT}" in problems


@pytest.mark.parametrize("config, row, problem", [
    (FULL, SHORT, "reference.json names another config hash"),  # release.json moved without the reference
    ("f" * 64, "cfg-" + "f" * 12, "release.json: config_hash is not the current hash"),  # not what the reference released
    (PREVIOUS, SHORT, "the row of 1.0.0 does not name cfg-" + "0" * 12),
])
def test_a_previous_release_that_does_not_agree_with_itself_is_refused(tree, config, row, problem):
    previous_release(tree, config, row)
    assert [p for p in tree.check() if problem in p]


def test_a_reference_moved_without_release_json_is_refused(tree):
    tree.write_release(config=PREVIOUS)  # the reference of ready() is on the current hash
    assert f"release.json: config_hash is not the current hash {SHORT}" in tree.check(at_base=NEW)


def test_the_next_release_still_needs_its_aa_rerun(tmp_path):
    tree = Release(tmp_path)
    tree.live = tree.record()
    tree.update_readme()
    previous_release(tree)
    problems = tree.check()
    assert len(problems) == 1 and problems[0].startswith("gate rule 1: no A/A rerun")


@pytest.mark.parametrize("build, valid",[("2026.12.23-6", True), ("1.0.0", False), ("", False)])
def test_the_build_is_the_date_name_of_the_zip(tree, build, valid):
    tree.write_release()
    tree.release.write_text(json.dumps({**json.loads(tree.release.read_text(encoding="utf-8")), "build": build}), encoding="utf-8")
    assert tree.check(at_base=NEW) == ([] if valid else [f"release.json: build {build!r} is not YYYY.MM.DD-N"])


def test_a_release_change_needs_release_json(tree):
    assert tree.check(release=True) == ["no release.json: a release change needs it (python tools/release_agent.py package, Phase 6)"]
    tree.write_release()
    assert tree.check(release=True, at_base=NEW) == []


def test_live_version_cannot_move_without_a_released_runtime_version(tree):
    tree.tfvars.write_text('live_version = "2"\n', encoding="utf-8")
    assert tree.check() == []  # packaging check only: no release yet
    problems = tree.check(release=True)
    assert "agent.auto.tfvars: live_version '2' is not the released runtime_version None" in problems
    tree.write_release()  # a release.json without runtime_version does not cover a moved endpoint
    assert tree.check(release=True, at_base='live_version = "1"\n') == [
        "agent.auto.tfvars: live_version moved from '1' to '2', but release.json has no runtime_version"]


def test_released_but_not_promoted_leaves_live_where_it_was(tree):
    tree.write_release()
    tree.tfvars.write_text('live_version = "2"\n', encoding="utf-8")
    assert tree.check(release=True, at_base='live_version = "2"\n') == []
    assert tree.check(release=True, at_base=NEW) == []  # the first pin of this repository
    for unknown in (None, "", "/*\nlive_version = \"2\"\n*/\n"):
        assert "is unknown" in tree.check(release=True, at_base=unknown)[0]
    tree.tfvars.unlink()
    assert "moved from '2' to None" in tree.check(release=True, at_base='live_version = "2"\n')[0]


@pytest.mark.parametrize("text", [
    'live_version = "3" # a comment\n',
    '/*\nlive_version = "2"\n*/\nlive_version = "3" # x\n',
    '# a\rlive_version = "2"\nlive_version = "3"\n',
    'live_version = "2"\nlive_version = "3"\n',
    'live_version = "${var.x}"\n',
    'platform_version = "V1"\n', ""])
def test_a_live_version_that_terraform_could_read_differently_is_refused(tmp_path, text):
    tfvars = tmp_path / "agent.auto.tfvars"
    tfvars.write_bytes(text.encode())
    for release in ({}, {"runtime_version": "2"}):
        assert "cannot be read" in release_agent.live_version_problems(release, tfvars, 'live_version = "2"\n')[0]


def test_the_file_of_brief_7_is_readable():
    text = '# Non-secret inputs.\r\nplatform_version = "V1"\r\n\r\n# live_version is the pin.\r\nlive_version = "3"\r\n'
    assert release_agent.read_live_version(text) == "3"


def test_the_pin_is_read_where_the_branch_left_the_base(tmp_path):
    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=tmp_path, check=True, capture_output=True)

    tfvars = tmp_path / "infra-agent" / "agent.auto.tfvars"
    git("init", "-q", "-b", "main")
    git("commit", "-q", "--allow-empty", "-m", "empty")
    git("branch", "empty")
    tfvars.parent.mkdir()
    for number, branch in ((1, "work"), (2, None)):  # main moves on after the branch was made
        tfvars.write_text(f'live_version = "{number}"\n', encoding="utf-8")
        git("add", "-A")
        git("commit", "-q", "-m", str(number))
        if branch:
            git("branch", branch)
    git("switch", "-q", "work")
    assert release_agent.read_live_version(release_agent.tfvars_at_base("main", tmp_path, tfvars)) == "1"
    assert release_agent.tfvars_at_base("empty", tmp_path, tfvars) == NEW
    git("rm", "-q", "infra-agent/agent.auto.tfvars")  # removed and added again is not a first pin
    git("commit", "-q", "-m", "removed")
    assert release_agent.tfvars_at_base("work", tmp_path, tfvars) is None
    for unknown in ("", None, "0" * 40, "nowhere"):
        assert release_agent.tfvars_at_base(unknown, tmp_path, tfvars) is None


def test_live_version_must_be_the_released_runtime_version(tree):
    tree.write_release(runtime="3")
    tree.tfvars.write_text('live_version = "2"\n', encoding="utf-8")
    assert tree.check() == ["agent.auto.tfvars: live_version '2' is not the released runtime_version '3'"]
    tree.tfvars.write_text('live_version = "3"\n', encoding="utf-8")
    assert tree.check() == []
    tree.tfvars.unlink()  # promoted, but nothing pins `live`
    assert tree.check() == ["agent.auto.tfvars: live_version None is not the released runtime_version '3'"]


def test_a_symbolic_link_is_refused(tmp_path, monkeypatch):
    tfvars = tmp_path / "agent.auto.tfvars"
    tfvars.write_text('live_version = "2"\n', encoding="utf-8")
    monkeypatch.setattr(type(tfvars), "is_symlink", lambda self: True)  # Windows needs a privilege to make one
    assert release_agent.live_version_problems({"runtime_version": "2"}, tfvars, None) == ["agent.auto.tfvars: is a symbolic link"]


def test_gate_rule_7_refuses_a_second_variables_file(tmp_path, monkeypatch):
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    report = gate.Report()
    gate._check_release(report, ["infra-agent/zz.auto.tfvars.json"])
    assert not report.failed  # it was removed
    (tmp_path / "infra-agent").mkdir()
    (tmp_path / "infra-agent" / "zz.auto.tfvars.json").write_text("{}", encoding="utf-8")
    gate._check_release(report, ["infra-agent/zz.auto.tfvars.json"])
    assert report.failed and "agent.auto.tfvars only" in report.text()


@pytest.mark.parametrize("code, status", [(0, "PASS"), (1, "FAIL")])
def test_gate_rule_7_runs_the_check_on_a_release_change(code, status, tmp_path, monkeypatch):
    """The exit code of the release tool decides, called with exactly these arguments."""
    assert gate.RELEASE_TOOL == ROOT / "tools" / "release_agent.py"
    tool = tmp_path / "release_agent.py"
    tool.write_text(f"import sys\nsys.exit({code} if sys.argv[1:] == ['check', '--release', '--base', 'abc'] else 3)\n",
                    encoding="utf-8")
    monkeypatch.setattr(gate, "RELEASE_TOOL", tool)
    report = gate.Report()
    gate._check_release(report, ["agent/release.json"], "abc")
    assert [(s, r) for s, r, _ in report.lines] == [(status, "7")]


def test_the_command_fails_without_a_live_run(tmp_path):
    """The script itself, run as a program: rule 7 and release.yml rely on its exit code."""
    code = ("import sys, runpy; from pathlib import Path; from evals import suite; suite.RECORDINGS = Path(sys.argv[1]); "
            "sys.argv = ['release_agent.py', 'check']; runpy.run_path('tools/release_agent.py', run_name='__main__')")
    done = subprocess.run([sys.executable, "-c", code, str(tmp_path)], cwd=ROOT, capture_output=True,
                          encoding="utf-8", errors="replace")  # the child writes the locale encoding, also under -X utf8
    assert done.returncode == 1 and done.stdout.startswith(f"release check FAILED for {SHORT}")
    assert "no recordings" in done.stdout
