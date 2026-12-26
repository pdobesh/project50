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
    # rule 4 too: a changed reference is checked against recordings, and this one has none
    assert failing(report) == {"4", "7"} and "release pull request" in report.text()
    monkeypatch.setattr(gate.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess([], 1, "no release", ""))
    report = t.gate(files=list(BOTH), base="abc")
    # rule 4 too: no recording stands behind this made-up reference
    assert failing(report) == {"4", "7"} and "no release" in report.text()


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


# ---- rule 4: a reference needs recordings, and held-out labels stay ---------------------------------

def released_with_reference(tmp_path, held_out=("c011",)):
    t = Tree(tmp_path, held_out)
    run, rerun = (json.loads(p.read_text(encoding="utf-8")) for p in (t.record(), t.record(Flaky(), aa=True)))
    t.update_readme()
    t.reference.parent.mkdir()
    t.reference.write_text(json.dumps(gate.make_reference(run, rerun, **where(t))), encoding="utf-8")
    t.update_readme()
    return t


def rule4(report):
    return {status for status, rule, _ in report.lines if rule == "4"}


def forge(t, names, run_label, rerun_label):
    """Results files with every trial failed, and a reference that agrees with them."""
    body = json.loads(next(t.results.rglob("*-live.json")).read_text(encoding="utf-8"))
    for config in ("B", "D"):
        for rows in body["trials"][config].values():
            for row in rows:
                row["passed"] = False
    for name, label, aa in ((names[0], run_label, False), (names[1], rerun_label, True)):
        (t.results / body["config"] / name).write_text(json.dumps({**body, "label": label, "aa": aa}), encoding="utf-8")
    ref = json.loads(t.reference.read_text(encoding="utf-8"))
    ref.update(run=run_label, rerun=rerun_label, **gate.reference_values(body, body))
    t.reference.write_text(json.dumps(ref), encoding="utf-8")


def test_a_reference_from_recordings_passes_a_release_change(tmp_path):
    t = released_with_reference(tmp_path)
    assert rule4(t.gate()) == {"PASS"}
    assert rule4(t.gate(files=list(BOTH))) == {"PASS"}


def test_a_reference_of_the_current_hash_names_the_recorded_run_and_rerun(tmp_path):
    t = released_with_reference(tmp_path)
    forge(t, ("2000-01-01-live.json", "2000-01-01-aa-live.json"), "2000-01-01", "2000-01-01")
    report = t.gate()
    assert "4" in failing(report) and "labelled '2026-12-20'" in report.text()


def test_a_release_change_checks_the_results_files_the_reference_names(tmp_path):
    t = released_with_reference(tmp_path)
    # both named files and the reference agree, but the grades are not what the recordings replay to
    forge(t, ("2026-12-20-live.json", "2026-12-20-aa-live.json"), "2026-12-20", "2026-12-20")
    report = t.gate(files=["evals/gate/reference.json"])
    assert "4" in failing(report) and "release change: cfg-" in report.text()


@pytest.mark.parametrize("field, value", [("allowed_action_classes", "escalate"), ("true_root_causes", "database_down")])
def test_a_relabelled_held_out_task_fails_rule_4(tmp_path, field, value):
    import yaml

    t = released_with_reference(tmp_path)
    path = t.tasks / "c011" / "task.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data[field] = sorted({*data[field], value})
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    t.update_readme()
    report = t.gate(files=["evals/tasks/c011/task.yaml"])
    assert "4" in failing(report) and "labels of held-out task(s) c011" in report.text()


def test_rule_5_prints_the_command_that_grades_again(tmp_path):
    t = released_with_reference(tmp_path)
    for path in t.results.rglob("*-live.json"):
        edit(path, lambda b: b["trials"]["B"]["c011"][0].update(cost_usd="9"))
    text = t.gate(files=["agent/release.json"]).text()
    assert "--live --resume --policy-mode ENFORCE --label 2026-12-20)" in text
    assert "--live --resume --policy-mode ENFORCE --label 2026-12-20 --aa)" in text
