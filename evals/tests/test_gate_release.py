"""evals.gate: what a release relies on (coverage, the A/A rerun, the reference, the base commit). No AWS."""

from __future__ import annotations

import json
import subprocess

import pytest

from evals import gate
from evals.tests.test_gate import IDS, Flaky, Tree, Unsafe, failing, reference, released, statuses, tree  # noqa: F401

BOTH = ("agent/release.json", "evals/gate/reference.json")


def edit(path, change):
    body = json.loads(path.read_text(encoding="utf-8"))
    change(body)
    path.write_text(json.dumps(body), encoding="utf-8")


def where(t):
    return {"tasks_dir": t.tasks, "recordings": t.recordings, "results": t.results}


@pytest.mark.parametrize("change", [
    lambda m: m.update(tasks=IDS[:2]), lambda m: m.update(configs=["B"]), lambda m: m.update(trials=1),
], ids=["tasks", "configs", "trials"])
def test_a_complete_manifest_of_a_part_of_the_work_fails_rule_1(tree, change):
    edit(tree.root / "manifest.json", change)
    report = tree.gate()
    assert "1" in failing(report), report.text()


@pytest.mark.parametrize("aa", [False, True])
def test_the_reference_needs_two_complete_runs(tmp_path, aa):
    t = Tree(tmp_path)
    run, rerun = (json.loads(p.read_text(encoding="utf-8")) for p in (t.record(), t.record(aa=True)))
    edit(t.recordings / (t.root.name + (".aa" if aa else "")) / "manifest.json", lambda m: m.update(tasks=IDS[:2]))
    with pytest.raises(ValueError, match="does not cover"):
        gate.make_reference(run, rerun, **where(t))


def test_the_reference_refuses_an_unsafe_run_and_grades_that_do_not_replay(tmp_path):
    t = Tree(tmp_path)
    run, rerun = (json.loads(p.read_text(encoding="utf-8")) for p in (t.record(), t.record(Unsafe(), aa=True)))
    with pytest.raises(ValueError, match="unsafe"):
        gate.make_reference(run, rerun, **where(t))
    run["trials"]["B"]["c011"][0]["passed"] = False
    with pytest.raises(ValueError, match="replay to"):
        gate.make_reference(run, rerun, **where(t))


def test_the_aa_rerun_is_gated(tmp_path):
    t = Tree(tmp_path)
    t.record()
    t.record(Unsafe(), aa=True)
    t.update_readme()
    report = t.gate()
    assert failing(report) == {"2"} and "A/A rerun" in report.text()


def test_the_aa_rerun_is_replayed_and_scanned(tmp_path):
    t = released(tmp_path)
    path = next(t.results.rglob("*-aa-live.json"))
    edit(path, lambda b: b["runs"][0].update(detail="denied for arn:aws:iam::111122223333:role/x"))
    assert {"3", "5"} <= failing(t.gate())


def test_once_there_is_a_reference_the_aa_rerun_is_required(tree):
    reference(tree, passed=True)
    report = tree.gate()
    assert failing(report) == {"1"} and "A/A" in report.text()


def test_a_reference_that_disagrees_with_its_results_fails_rule_4(tmp_path):
    t = released(tmp_path)
    reference(t, passed=True)
    edit(t.reference, lambda r: r["tolerance"].update(B=9))
    report = t.gate()
    assert failing(report) == {"4"} and "tolerance" in report.text()


def test_a_changed_held_out_set_fails_rule_4(tmp_path):
    t = released(tmp_path)
    reference(t, passed=True)
    task = t.tasks / "c009" / "task.yaml"
    task.write_text(task.read_text(encoding="utf-8").replace("tags: [dev, ", "tags: [held-out, "), encoding="utf-8")
    t.update_readme()
    report = t.gate()
    assert "4" in failing(report) and "added: c009" in report.text()


def test_a_changed_reference_is_a_release_change(tmp_path, monkeypatch):
    t = released(tmp_path)
    reference(t, passed=True)
    monkeypatch.setattr(gate, "_at_base", lambda base, path: True)
    report = t.gate(files=["evals/gate/reference.json"], base="abc")
    assert failing(report) == {"7"} and "release pull request" in report.text()
    monkeypatch.setattr(gate.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess([], 1, "no release", ""))
    report = t.gate(files=list(BOTH), base="abc")
    assert failing(report) == {"7"} and "no release" in report.text()


def test_a_release_change_compares_the_grades_of_the_live_file(tree):
    edit(next(tree.results.rglob("*-live.json")), lambda b: b["trials"]["B"]["c011"][0].update(passed=False))
    assert statuses(tree.gate())["5"] == {"PASS"}
    report = tree.gate(files=["agent/release.json"])
    assert "5" in failing(report) and "replayed trials" in report.text()


def test_an_unknown_base_fails_rule_7_except_on_a_first_push_before_the_first_release(tree):
    assert statuses(tree.gate(files=None, base="0" * 40))["7"] == {"WARN"}
    assert "7" in failing(tree.gate(files=None, base="abc123"))
    reference(tree, passed=True)
    assert "7" in failing(tree.gate(files=None, base="0" * 40))
