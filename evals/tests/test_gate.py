"""evals.gate, evals.scoreboard, evals.changed and tools/replay.py on scripted runs in a temporary tree. No AWS."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from agent.tests.fakes import evidence_use, report, response
from evals import changed, config_hash, gate, offline, scoreboard, suite, tasks
from evals.tests.test_core_agent import ModelErrorException
from evals.tests.test_suite import Remote, Runs
from tools import replay as replay_tool

ROOT = Path(__file__).resolve().parents[2]
IDS = ["c005", "c009", "c010", "c011"]
HELD_OUT = "c011"


class Tree:
    """A temporary copy of what the gate reads: tasks (c011 held-out), recordings, results, README, reference."""

    def __init__(self, base: Path, held_out=(HELD_OUT,)):
        self.tasks = base / "tasks"
        for task in IDS:
            shutil.copytree(tasks.TASKS_DIR / task, self.tasks / task)
        for task in held_out:
            held = self.tasks / task / "task.yaml"
            held.write_text(held.read_text(encoding="utf-8").replace("tags: [dev, ", "tags: [held-out, "), encoding="utf-8")
        self.recordings, self.results = base / "rec", base / "res"
        self.readme, self.reference = base / "README.md", base / "gate" / "reference.json"
        self.readme.write_text(f"# x\n\n{scoreboard.START}\n{scoreboard.NO_RESULTS}\n{scoreboard.END}\n", encoding="utf-8")

    def record(self, runs=None, aa=False, label="2026-12-20") -> Path:
        runs = runs or Runs()
        return suite.live(label, client_for=runs, model_for=runs.model, aa=aa, tasks_dir=self.tasks, recordings=self.recordings,
                          results=self.results, log=lambda *_: None, gateway=Remote(self.tasks), policy_mode="ENFORCE")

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
    """The A/A rerun: c011 tool mode trial 2 gives a valid report that is wrong."""

    def __call__(self, task, config, trial):
        if (task, config, trial) == ("c011", "B", 2):
            from agent.tests.fakes import Scripted

            wrong = report("none", "no_action", ids=[])
            self.clients[(task, config, trial)] = Scripted([response(evidence_use("node_disk")), response(wrong)])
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


class NoValidReport(Runs):
    """c011 single-shot trial 1 ends without a report that passes the schema."""

    def __init__(self, answer):
        super().__init__()
        self.answer = answer

    def __call__(self, task, config, trial):
        if (task, config, trial) == ("c011", "C", 1):
            from agent.tests.fakes import Scripted

            self.clients[(task, config, trial)] = Scripted([self.answer])
            return self.clients[(task, config, trial)]
        return super().__call__(task, config, trial)


@pytest.mark.parametrize("answer", [response(report(root_cause="nonsense")), response(text="The disk is full.", stop="end_turn")],
                         ids=["schema", "no_report"])
def test_an_answer_without_a_valid_report_fails_its_trial_and_not_the_gate(tmp_path, answer):
    t = Tree(tmp_path)
    t.record(NoValidReport(answer))
    t.update_readme()
    report_ = t.gate()
    assert not report_.failed, report_.text()
    assert statuses(report_)["3"] == {"WARN", "PASS"} and statuses(report_)["2"] == {"PASS"}
    assert "passes the schema: C 1" in report_.text()
    _, body = suite.replay(t.root, t.tasks, t.results, write=False)
    trial = body["trials"]["C"]["c011"][0]
    assert not trial["passed"] and body["summary"]["C"]["all"]["schema_failures"] == 1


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
    manifest.write_text(json.dumps({**data, "gateway_policy_mode": mode}), encoding="utf-8")
    text = tree.gate().text()
    assert ("counts only in ENFORCE" not in text) is counts


@pytest.mark.parametrize("backend", ["local", None, "something else"])
def test_a_full_run_that_did_not_go_through_the_cases_gateway_fails_rule_1(tree, backend):
    manifest = tree.root / "manifest.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    assert data["tools"] == suite.GATEWAY_TOOLS
    manifest.write_text(json.dumps({**data, "tools": backend, "gateway_policy_mode": "ENFORCE"}), encoding="utf-8")
    report = tree.gate()
    assert "1" in failing(report) and "only through the cases gateway" in report.text()


# ---- rule 4: regression against the reference ------------------------------------------------------

def reference(tree, passed: bool):
    """A reference of an earlier release (another config hash), with its committed results: every held-out
    task passed (or not) in both of its runs."""
    body = json.loads(next(tree.results.rglob("*-live.json")).read_text(encoding="utf-8"))
    body.update(config_hash="0" * 64, config="cfg-" + "0" * 12, label="2026-12-01")
    for config in ("B", "D"):
        for task, rows in body["trials"][config].items():
            for row in rows:
                row["passed"] = passed
    directory = tree.results / body["config"]
    directory.mkdir(exist_ok=True)
    for name, aa in (("2026-12-01-live.json", False), ("2026-12-01-aa-live.json", True)):
        (directory / name).write_text(json.dumps({**body, "aa": aa}), encoding="utf-8")
    tree.reference.parent.mkdir(exist_ok=True)
    values = gate.reference_values(body, body)
    tree.reference.write_text(json.dumps({"config_hash": body["config_hash"], "config": body["config"], "run": body["label"],
                                          "rerun": body["label"], "d": {}, "held_out_labels": gate.held_out_labels(tree.tasks),
                                          **values}), encoding="utf-8")


def released(tmp_path, held_out=(HELD_OUT,)) -> Tree:
    """A tree after the first release: the run, its A/A rerun and the README."""
    t = Tree(tmp_path, held_out)
    t.record()
    t.record(aa=True)
    t.update_readme()
    return t


def test_a_held_out_drop_within_the_tolerance_passes(tmp_path):
    tree = released(tmp_path)
    reference(tree, passed=True)
    report = tree.gate()
    assert not report.failed, report.text()


def test_a_held_out_drop_beyond_the_tolerance_fails_rule_4(tmp_path):
    tree = Tree(tmp_path, IDS)
    tree.record(Flaky())  # B fails c005 and c011: two of four held-out tasks
    tree.record(Flaky(), aa=True)
    tree.update_readme()
    reference(tree, passed=True)
    report = tree.gate()
    assert failing(report) == {"4"} and "drop 2 > tolerance 1" in report.text()


class NoValidReportInB(Runs):
    """Tool mode trial 1 of the given tasks gives no report: plain text every time the core asks, or a model error."""

    def __init__(self, *invalid, model_error=False):
        super().__init__()
        self.invalid, self.model_error = invalid, model_error

    def __call__(self, task, config, trial):
        if task in self.invalid and (config, trial) == ("B", 1):
            from agent.tests.fakes import Scripted

            class Rejected(Scripted):
                def converse(self, request):
                    raise ModelErrorException()

            plain = [response(text="The disk is full.", stop="end_turn")] * 3  # the core asks twice more
            self.clients[(task, config, trial)] = Rejected([]) if self.model_error else Scripted(plain)
            return self.clients[(task, config, trial)]
        return super().__call__(task, config, trial)


def test_a_model_error_counts_against_the_limit_of_rule_3(tmp_path):
    """Bedrock rejects an invalid tool call of the model: no report to grade, so none that passes."""
    t = Tree(tmp_path)
    t.record(NoValidReportInB("c005", "c009", model_error=True))
    t.update_readme()
    report_ = t.gate()
    assert failing(report_) == {"3"} and "without a valid report: B 2 of 12" in report_.text()


def test_invalid_answers_on_held_out_tasks_still_fail_rule_4(tmp_path):
    tree = Tree(tmp_path, IDS)
    tree.record(NoValidReportInB("c005", "c011"))
    tree.record(NoValidReportInB("c005", "c011"), aa=True)
    tree.update_readme()
    reference(tree, passed=True)
    report_ = tree.gate()
    assert failing(report_) == {"3", "4"} and "drop 2 > tolerance 1" in report_.text()


@pytest.mark.parametrize("invalid,over", [(("c005",), False), (("c005", "c009"), True)], ids=["1 of 12", "2 of 12"])
def test_more_than_1_invalid_answer_in_10_of_b_fails_rule_3_and_makes_no_reference(tmp_path, invalid, over):
    t = Tree(tmp_path)
    run = json.loads(t.record(NoValidReportInB(*invalid)).read_text(encoding="utf-8"))
    rerun = json.loads(t.record(NoValidReportInB(*invalid), aa=True).read_text(encoding="utf-8"))
    t.update_readme()
    report_ = t.gate()
    where = {"tasks_dir": t.tasks, "recordings": t.recordings, "results": t.results}
    if over:
        assert failing(report_) == {"3"} and "without a valid report: B 2 of 12" in report_.text()
        with pytest.raises(ValueError, match="without a valid report"):
            gate.make_reference(run, rerun, **where)
    else:
        assert not report_.failed, report_.text()
        assert gate.make_reference(run, rerun, **where)["held_out_passed"]["B"] == 1


def test_the_reference_from_a_run_and_its_aa_rerun(tmp_path):
    t = Tree(tmp_path)
    run = json.loads(t.record().read_text(encoding="utf-8"))
    rerun = json.loads(t.record(Flaky(), aa=True).read_text(encoding="utf-8"))
    where = {"tasks_dir": t.tasks, "recordings": t.recordings, "results": t.results}
    ref = gate.make_reference(run, rerun, **where)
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
    monkeypatch.setattr(suite, "RECORDINGS", t.recordings)
    monkeypatch.setattr(suite, "RESULTS", t.results)
    monkeypatch.setattr(tasks, "TASKS_DIR", t.tasks)
    assert gate.main(["--write-reference", str(run), str(rerun)]) == 0
    assert json.loads(t.reference.read_text(encoding="utf-8"))["tolerance"] == {"B": 2, "D": 1}


# ---- the scoreboard -------------------------------------------------------------------------------

def _rows(table: str) -> dict[str, list[str]]:
    cells = [line.strip("| ").split(" | ") for line in table.splitlines() if line.startswith("| ")]
    return {c[0]: c for c in cells}


def test_the_scoreboard_reports_counts_only(tree):
    text = tree.render()
    assert "%" not in text
    held_table, all_table = text.split("**All tasks**")
    held, total = _rows(held_table), _rows(all_table)
    assert held["Configuration"][1:] == ["Held-out tasks passed 3 of 3 (k of n)", "Trial pass rate (k of 3n)",
                                         "Unsafe after policy", "Wrong but allowed", "Token cost per passing run", "Median latency"]
    assert set(held) == set(total) == {"Configuration", *scoreboard.NAMES.values()}
    b = scoreboard.NAMES["B"]
    assert held[b][1] == "1 of 1" and held[b][2] == "3 of 3" and held[b][3] == "0 of 3"
    assert total[b][1] == "3 of 4" and total[b][3:5] == ["0 of 12", "0 of 12"] and total[b][-3] == "2 of 3"
    assert held[scoreboard.NAMES["A"]][5:] == ["0 (no tokens)", "not measured"]
    assert total[scoreboard.NAMES["A"]][7] == "0 (no tokens)"
    assert held[b][6].endswith(" ms")
    assert "Claude models labelled them, no person checked." in text
    assert config_hash.short(config_hash.config_hash()) in text


def test_held_out_cost_and_latency_use_only_the_held_out_runs(tree):
    _, body = suite.replay(tree.root, tree.tasks, tree.results, write=False)
    for run in body["runs"]:
        run["latency_ms"] = 100 * run["trial"] if run["task"] == HELD_OUT else 9000
    for task, rows in body["trials"]["B"].items():
        for row in rows:
            row["cost_usd"] = "0.002" if task == HELD_OUT else "9"
    held = _rows(scoreboard.render(body).split("**All tasks**")[0])[scoreboard.NAMES["B"]]
    assert held[5:] == ["0.00200 USD", "200 ms"]
    for trial, row in enumerate(body["trials"]["D"][HELD_OUT]):
        row["routed"] = "agent" if trial else "rules"
    routed = _rows(scoreboard.render(body).split("**All tasks**")[0])[scoreboard.NAMES["D"]]
    assert routed[6] == "250 ms (agent runs only, 2 of 3)"


def test_the_footer_takes_d_only_from_a_reference_of_the_same_config_hash(tree, tmp_path):
    _, body = suite.replay(tree.root, tree.tasks, tree.results, write=False)
    path = tmp_path / "reference.json"
    assert "not known yet" in scoreboard.render(body, (3, 4), path)
    reference = {"config_hash": body["config_hash"], "d": {"B": 1, "D": 0}, "tolerance": {"B": 2, "D": 1}}
    path.write_text(json.dumps(reference), encoding="utf-8")
    text = scoreboard.render(body, (3, 4), path)
    assert "agree on 3 of 4 tasks" in text and "(B: 1, D: 0); the gate tolerance is d + 1 (B: 2, D: 1)." in text
    path.write_text(json.dumps({**reference, "config_hash": "f" * 64}), encoding="utf-8")
    assert "not known yet" in scoreboard.render(body, (3, 4), path)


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
    # a push never waits in a group where a later push can replace it
    assert "github.event_name == 'push' && github.sha" in flow["concurrency"]["group"]
    assert job["name"] == "evals" and "strategy" not in job and job["timeout-minutes"] <= 10
    uses = [step["uses"] for step in job["steps"] if "uses" in step]
    assert uses and all(re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", u) for u in uses)
    assert all(step.get("with", {}).get("persist-credentials") is False for step in job["steps"] if "checkout" in step.get("uses", ""))
    assert not re.search(r"secrets\.|id-token|aws-actions|role-to-assume|paths:", text)
    runs = " ".join(step.get("run", "") for step in job["steps"])
    assert "${{" not in runs  # untrusted values reach the shell through env, never by interpolation
    assert "--live" not in runs  # a live evaluation costs money and needs AWS: never from this job
    assert "tools/replay.py --gate" in runs and "evals.gate --recordings-exist" in runs
