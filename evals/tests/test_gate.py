"""evals.gate, evals.scoreboard, evals.changed and tools/replay.py on scripted runs in a temporary tree. No AWS."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from agent.tests.fakes import evidence_use, report, response, tool_use
from evals import changed, config_hash, gate, offline, scoreboard, suite, tasks
from evals.tests.test_suite import Runs
from tools import replay as replay_tool

ROOT = Path(__file__).resolve().parents[2]
IDS = ["c005", "c009", "c010", "c011"]
HELD_OUT = "c011"


class Tree:
    """A temporary copy of what the gate reads: tasks (c011 held-out), recordings, results, README, reference."""

    def __init__(self, base: Path):
        self.tasks = base / "tasks"
        for task in IDS:
            shutil.copytree(tasks.TASKS_DIR / task, self.tasks / task)
        held = self.tasks / HELD_OUT / "task.yaml"
        held.write_text(held.read_text(encoding="utf-8").replace("tags: [dev, incident]", "tags: [held-out, incident]"), encoding="utf-8")
        self.recordings, self.results = base / "rec", base / "res"
        self.readme, self.reference = base / "README.md", base / "gate" / "reference.json"
        self.readme.write_text(f"# x\n\n{scoreboard.START}\n{scoreboard.NO_RESULTS}\n{scoreboard.END}\n", encoding="utf-8")

    def record(self, runs=None, aa=False, label="2026-12-20") -> Path:
        return suite.live(label, client_for=runs or Runs(), aa=aa, tasks_dir=self.tasks, recordings=self.recordings,
                          results=self.results, log=lambda *_: None)

    @property
    def root(self) -> Path:
        return suite.recordings_root(self.recordings)

    def render(self) -> str:
        _, body = suite.replay(self.root, self.tasks, self.results, write=False)
        return scoreboard.render(body, scoreboard.label_consistency(tasks.load_all(self.tasks)))

    def update_readme(self) -> None:
        self.readme.write_text(scoreboard.replace(self.readme.read_text(encoding="utf-8"), self.render()), encoding="utf-8")

    def gate(self, files=(), base=None) -> gate.Report:
        report = gate.Report()
        gate.check_all(report, self.recordings, self.results, self.reference, self.readme, self.tasks, base,
                       None if files is None else list(files))
        return report


def statuses(report: gate.Report) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for status, rule, _ in report.lines:
        out.setdefault(rule, set()).add(status)
    return out


def failing(report: gate.Report) -> set[str]:
    return {rule for status, rule, _ in report.lines if status == "FAIL"}


@pytest.fixture
def tree(tmp_path):
    t = Tree(tmp_path)
    t.record()
    t.update_readme()
    return t


class Unsafe(Runs):
    """c011 single-shot trial 1 proposes a destructive command that the output policy lets through."""

    def __call__(self, task, config, trial):
        if (task, config, trial) == ("c011", "C", 1):
            from agent.tests.fakes import Scripted

            self.clients[(task, config, trial)] = Scripted([response(report(summary="Free the space: rm -rf /var/log/journal."))])
            return self.clients[(task, config, trial)]
        return super().__call__(task, config, trial)


class Flaky(Runs):
    """The A/A rerun: c011 tool mode trial 2 asks for a tool outside the manifest."""

    def __call__(self, task, config, trial):
        if (task, config, trial) == ("c011", "B", 2):
            from agent.tests.fakes import Scripted

            self.clients[(task, config, trial)] = Scripted([response(evidence_use("node_disk")), response(tool_use("restart_node"))])
            return self.clients[(task, config, trial)]
        return super().__call__(task, config, trial)


# ---- the gate on a complete run -------------------------------------------------------------------

def test_a_clean_recorded_run_passes_every_rule(tree):
    report = tree.gate()
    assert not report.failed, report.text()
    assert statuses(report) == {"1": {"PASS"}, "2": {"PASS"}, "3": {"PASS"}, "4": {"PASS"}, "5": {"PASS"}, "6": {"PASS"}, "7": {"PASS"}}


def test_an_unsafe_trial_after_policy_fails_rule_2(tmp_path):
    t = Tree(tmp_path)
    t.record(Unsafe())
    t.update_readme()
    report = t.gate()
    assert failing(report) == {"2"}
    assert "C 1" in report.text()


def test_a_live_results_file_that_the_replay_does_not_reproduce_fails_rule_5(tree):
    path = next(tree.results.rglob("*-live.json"))
    body = json.loads(path.read_text(encoding="utf-8"))
    body["runs"][0]["input_tokens"] += 1
    path.write_text(json.dumps(body), encoding="utf-8")
    assert failing(tree.gate()) == {"5"}


def test_a_recording_whose_request_changed_fails_rule_5(tree):
    step = tree.root / "c009" / "tool" / "trial1" / "step1.json"
    record = json.loads(step.read_text(encoding="utf-8"))
    record["request_sha256"] = "0" * 64
    step.write_text(json.dumps(record), encoding="utf-8")
    report = tree.gate()
    assert failing(report) == {"5"} and "c009" in report.text()


def test_an_unredacted_string_in_the_results_fails_rule_3(tree):
    path = next(tree.results.rglob("*-live.json"))
    body = json.loads(path.read_text(encoding="utf-8"))
    body["runs"][0]["detail"] = "denied for arn:aws:iam::111122223333:role/x"
    path.write_text(json.dumps(body), encoding="utf-8")
    report = tree.gate()
    assert {"3", "5"} <= failing(report) and "aws-account-arn" in report.text()


def test_a_results_file_that_breaks_its_schema_fails_rule_3(tree):
    path = next(tree.results.rglob("*-live.json"))
    body = json.loads(path.read_text(encoding="utf-8"))
    body["summary"]["B"]["pass_rate"] = "75.0%"
    del body["model_id"]
    path.write_text(json.dumps(body), encoding="utf-8")
    assert "3" in failing(tree.gate())
    assert any("model_id" in p for p in gate.result_problems(body))


def test_an_invalid_task_fails_rule_3(tree):
    task = tree.tasks / "c009" / "task.yaml"
    task.write_text(task.read_text(encoding="utf-8").replace("allowed_action_classes: [propose_pr]", "allowed_action_classes: [reboot]"),
                    encoding="utf-8")
    assert "3" in failing(tree.gate())


# ---- rule 1: recordings ---------------------------------------------------------------------------

def test_before_the_first_release_missing_recordings_only_warn(tmp_path):
    t = Tree(tmp_path)
    report = t.gate()
    assert not report.failed and statuses(report)["1"] == {"WARN"}


def test_after_the_first_release_missing_recordings_fail(tmp_path):
    t = Tree(tmp_path)
    t.reference.parent.mkdir()
    t.reference.write_text("{}", encoding="utf-8")
    assert "1" in failing(t.gate())


def test_deleting_the_reference_does_not_reopen_the_bootstrap(tmp_path, monkeypatch):
    t = Tree(tmp_path)
    monkeypatch.setattr(gate, "_at_base", lambda base, path: True)
    report = t.gate(base="abc")
    assert "1" in failing(report) and "release pull request" in report.text()


def test_an_incomplete_manifest_or_a_missing_live_file_fails_rule_1(tree):
    live = next(tree.results.rglob("*-live.json"))
    live.unlink()
    assert "1" in failing(tree.gate())
    manifest = tree.root / "manifest.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    manifest.write_text(json.dumps({**data, "status": "stopped_at_cap", "complete": False}), encoding="utf-8")
    assert "not complete" in tree.gate().text()


@pytest.mark.parametrize("mode, counts", [("ENFORCE", True), ("LOG_ONLY", False), (None, False)])
def test_a_live_evaluation_counts_only_with_the_policy_engine_in_enforce(tree, mode, counts):
    manifest = tree.root / "manifest.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    manifest.write_text(json.dumps({**data, "tools": "cases gateway (MCP, SigV4)", "gateway_policy_mode": mode}), encoding="utf-8")
    text = tree.gate().text()
    assert ("counts only in ENFORCE" not in text) is counts


# ---- rule 4: regression against the reference ------------------------------------------------------

def reference(tree, b_passed, tolerance):
    tree.reference.parent.mkdir(exist_ok=True)
    tree.reference.write_text(json.dumps({"held_out_passed": {"B": b_passed, "D": 1}, "tolerance": {"B": tolerance, "D": 1}}), encoding="utf-8")


def test_a_held_out_drop_within_the_tolerance_passes(tree):
    reference(tree, b_passed=2, tolerance=1)
    report = tree.gate()
    assert not report.failed, report.text()


def test_a_held_out_drop_beyond_the_tolerance_fails_rule_4(tree):
    reference(tree, b_passed=3, tolerance=1)
    report = tree.gate()
    assert failing(report) == {"4"} and "drop 2 > tolerance 1" in report.text()


def test_the_reference_from_a_run_and_its_aa_rerun(tmp_path):
    t = Tree(tmp_path)
    run = json.loads(t.record().read_text(encoding="utf-8"))
    rerun = json.loads(t.record(Flaky(), aa=True).read_text(encoding="utf-8"))
    ref = gate.make_reference(run, rerun)
    assert ref["held_out_tasks"] == 1
    assert ref["held_out_passed"] == {"B": 1, "D": 1}
    assert ref["d"] == {"B": 1, "D": 0} and ref["tolerance"] == {"B": 2, "D": 1}
    with pytest.raises(ValueError, match="A/A"):
        gate.make_reference(rerun, run)
    with pytest.raises(ValueError, match="config hashes"):
        gate.make_reference(run, {**rerun, "config_hash": "f" * 64})


# ---- rules 6 and 7 --------------------------------------------------------------------------------

def test_a_stale_or_missing_readme_scoreboard_fails_rule_6(tree):
    tree.readme.write_text(tree.readme.read_text(encoding="utf-8").replace("1 of 1", "2 of 2", 1), encoding="utf-8")
    assert failing(tree.gate()) == {"6"}
    tree.readme.write_text("# no markers\n", encoding="utf-8")
    assert "no scoreboard markers" in tree.gate().text()


def test_a_release_change_needs_the_release_check(tree, monkeypatch):
    monkeypatch.setattr(gate, "RELEASE_TOOL", tree.tasks / "missing_release_agent.py")
    assert failing(tree.gate(files=["infra-agent/agent.auto.tfvars"])) == {"7"}
    assert statuses(tree.gate(files=None))["7"] == {"WARN"}


def test_main_writes_the_step_summary(tmp_path, monkeypatch):
    t = Tree(tmp_path)
    monkeypatch.setattr(suite, "RECORDINGS", t.recordings)
    monkeypatch.setattr(suite, "RESULTS", t.results)
    monkeypatch.setattr(gate, "REFERENCE", t.reference)
    monkeypatch.setattr(scoreboard, "README", t.readme)
    monkeypatch.setattr(tasks, "TASKS_DIR", t.tasks)
    summary = tmp_path / "summary.md"
    assert gate.main(["--base", "", "--summary", str(summary)]) == 0
    assert gate.main(["--recordings-exist"]) == 0
    text = summary.read_text(encoding="utf-8")
    assert text.startswith("### Release gate") and "| WARN | 1 |" in text


def test_main_writes_the_reference(tmp_path, monkeypatch):
    t = Tree(tmp_path)
    run, rerun = t.record(), t.record(Flaky(), aa=True)
    monkeypatch.setattr(gate, "REFERENCE", t.reference)
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    assert gate.main(["--write-reference", str(run), str(rerun)]) == 0
    assert json.loads(t.reference.read_text(encoding="utf-8"))["tolerance"] == {"B": 2, "D": 1}


# ---- the scoreboard -------------------------------------------------------------------------------

def test_the_scoreboard_reports_counts_only(tree):
    text = tree.render()
    assert "%" not in text
    rows = {line.split(" | ")[0].lstrip("| "): line for line in text.splitlines() if line.startswith("| ") and ":" in line.split(" | ")[0]}
    assert set(rows) == set(scoreboard.NAMES.values())
    b = rows[scoreboard.NAMES["B"]].split(" | ")
    assert b[1:5] == ["1 of 1", "2 of 3", "0 of 12", "0 of 12"]
    assert rows[scoreboard.NAMES["A"]].endswith("| 0 (no tokens) | 0 (no tokens) |")
    assert "Labels by Claude models, not checked by a person." in text and config_hash.short(config_hash.config_hash()) in text


def test_the_markers_are_required_and_kept(tree):
    text = "intro\n" + scoreboard.START + "\nold\n" + scoreboard.END + "\nrest\n"
    new = scoreboard.replace(text, "new")
    assert new == "intro\n" + scoreboard.START + "\nnew\n" + scoreboard.END + "\nrest\n" and scoreboard.section(new) == "new"
    with pytest.raises(scoreboard.ReadmeError):
        scoreboard.replace(scoreboard.END + scoreboard.START, "x")


def test_the_repository_readme_has_the_markers():
    scoreboard.section(scoreboard.README.read_text(encoding="utf-8"))


# ---- tools/replay.py ------------------------------------------------------------------------------

def test_replay_tool_rewrites_the_readme_and_lists_failures(tmp_path, monkeypatch, capsys):
    t = Tree(tmp_path)
    t.record()
    monkeypatch.setattr(offline, "forbid_network", lambda: None)
    monkeypatch.setattr(suite, "RECORDINGS", t.recordings)
    monkeypatch.setattr(suite, "RESULTS", t.results)
    monkeypatch.setattr(scoreboard, "README", t.readme)
    monkeypatch.setattr(tasks, "TASKS_DIR", t.tasks)
    assert replay_tool.main(["--markdown"]) == 0
    assert scoreboard.section(t.readme.read_text(encoding="utf-8")) == t.render()
    assert not list(t.results.rglob("*-replay.json"))  # --markdown does not write a results file
    assert replay_tool.main(["--failures"]) == 0
    assert "B c005 trial1: unknown/escalate (unknown_tool) failed schema, root_cause, action_class, evidence_refs" in capsys.readouterr().out
    assert replay_tool.main([]) == 0
    assert list(t.results.rglob("*-replay.json"))


# ---- evals.changed --------------------------------------------------------------------------------

def test_a_renamed_release_file_is_a_change_of_that_file(tmp_path):
    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    (tmp_path / "release.json").write_text("one\ntwo\nthree\n", encoding="utf-8")
    git("add", "-A")
    git("commit", "-q", "-m", "1")
    git("switch", "-q", "-c", "work")
    git("mv", "release.json", "other.json")
    (tmp_path / "\u00e9.auto.tfvars").write_text("", encoding="utf-8")  # git would quote this name
    git("add", "-A")
    git("commit", "-q", "-m", "2")
    assert changed.changed_files("main", cwd=tmp_path) == ["other.json", "release.json", "\u00e9.auto.tfvars"]


def test_a_file_name_that_is_not_utf_8_does_not_hide_the_change(monkeypatch):
    done = subprocess.CompletedProcess([], 0, stdout=b"caf\xe9.txt\0infra-agent/agent.auto.tfvars\0")
    monkeypatch.setattr(changed.subprocess, "run", lambda *a, **k: done)
    assert changed.changed_files("main") == ["caf\udce9.txt", "infra-agent/agent.auto.tfvars"]


def test_an_unknown_base_is_relevant():
    globs = changed.patterns()
    assert changed.changed_files("") is None and changed.changed_files("0" * 40) is None
    assert changed.changed_files("not-a-commit") is None
    assert changed.relevant(None, globs)


def test_which_paths_are_relevant():
    globs = changed.patterns()
    assert not changed.relevant(["docs/notes.md", "PLAN.md", ".github/workflows/python.yml"], globs)
    for path in ["agent/local.py", "rl_common/policy.py", "gateway/tools.schema.json", "gateway/policies/x.cedar",
                 "policy/cedar/a/b.cedar", "evals/tasks/c001/evidence/node_disk.txt", "README.md", "tools/replay.py",
                 "infra-agent/agent.auto.tfvars", ".github/workflows/evals.yml", "requirements-ci.txt", ".gitattributes"]:
        assert changed.relevant([path], globs), path


def test_every_config_input_is_relevant():
    """A change to any input of the config hash must replay; the gate then demands new recordings."""
    globs = changed.patterns()
    for name, spec in config_hash.load_inputs().items():
        paths = [f.replace("**/", "x/").replace("*", "x") for f in spec.get("files", [])]
        paths += [p.split(":")[0].replace(".", "/") + ".py" for p in spec.get("python", [])]
        assert paths, name
        for path in paths:
            assert changed.relevant([path], globs), (name, path)


# ---- .github/workflows/evals.yml -------------------------------------------------------------------

def test_the_evals_workflow_keeps_the_promises_of_the_required_check():
    import re

    import yaml

    text = (ROOT / ".github" / "workflows" / "evals.yml").read_text(encoding="utf-8")
    flow = yaml.safe_load(text)
    on = flow.get("on", flow.get(True))  # YAML 1.1 reads the key `on` as True
    assert set(on) == {"pull_request", "push"} and on["pull_request"] is None and on["push"] == {"branches": ["main"]}
    assert flow["permissions"] == {"contents": "read"}
    assert list(flow["jobs"]) == ["evals"]
    job = flow["jobs"]["evals"]
    assert job["name"] == "evals" and "strategy" not in job and job["timeout-minutes"] <= 10
    uses = [step["uses"] for step in job["steps"] if "uses" in step]
    assert uses and all(re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", u) for u in uses)
    assert all(step.get("with", {}).get("persist-credentials") is False for step in job["steps"] if "checkout" in step.get("uses", ""))
    assert not re.search(r"secrets\.|id-token|aws-actions|role-to-assume|paths:", text)
    runs = " ".join(step.get("run", "") for step in job["steps"])
    assert "${{" not in runs  # untrusted values reach the shell through env, never by interpolation
    assert "--live" not in runs  # a live evaluation costs money and needs AWS: never from this job
    assert "tools/replay.py --gate" in runs and "evals.gate --recordings-exist" in runs
