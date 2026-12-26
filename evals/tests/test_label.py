"""tools/label.py: two blind rounds and the reconcile, on copies of three tasks. Imported, never run as a
command (running tools/label.py asks the owner first)."""

from __future__ import annotations

import json
import random
import shutil
from datetime import datetime, timedelta, timezone

import pytest

from agent.corpus import CASES_DIR, load_case_map
from evals import tasks
from tools import label
from tools import migrate_brief5_cases as migrate

IDS = ["c009", "c010", "c011"]  # oom-01, healthy-01, disk-01
T0 = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
ANSWERS = {"c009": ("oom_kill", "propose_pr"), "c010": ("none", "no_action"), "c011": ("disk_full_deleted_open", "runbook_step")}


class Labeller:
    """Answers like the owner would: it reads the alert and the evidence, then knows the task by its evidence."""

    def __init__(self, tree, answers=ANSWERS, stop_after=None):
        self.texts = {t.id: label.load_case(t.path / tasks.EVIDENCE)["node_disk"].text for t in tasks.load_all(tree)}
        self.answers, self.stop_after = answers, stop_after
        self.shown, self.queue, self.labelled = [], [], 0

    def say(self, text):
        self.shown.append(text)
        if text.startswith("=== Task"):
            if self.stop_after is not None and self.labelled == self.stop_after:
                self.queue = None
                return
            task = next(i for i, t in self.texts.items() if t.rstrip("\n") in text)
            self.queue = list(self.answers[task])
            self.labelled += 1

    def ask(self, prompt):
        if self.queue is None:
            raise EOFError
        return self.queue.pop(0)


@pytest.fixture
def tree(tmp_path):
    for task in IDS:
        shutil.copytree(tasks.TASKS_DIR / task, tmp_path / "tasks" / task)
    return tmp_path / "tasks"


def rows(labels_dir, n):
    return label.read_round(n, labels_dir)


def test_round1_shows_only_the_alert_and_the_evidence(tree, tmp_path):
    who = Labeller(tree)
    assert label.round1(tasks.load_all(tree), ask=who.ask, say=who.say, now=lambda: T0, labels_dir=tmp_path) == 3
    shown = "\n".join(who.shown)
    cases = [e.case for e in load_case_map().values()]
    forbidden = IDS + cases + ["true_root_causes", "allowed_action_classes", "must_not", "origin", "tags", "held-out", "round1_agrees"]
    assert not [w for w in forbidden if f" {w}" in shown or f"{w}:" in shown or f"[{w}" in shown]
    assert "Alert: KubePodOOMKilled" in shown and shown.count("--- node_kernel ---") == 3
    got = {r["task"]: (r["true_root_causes"], r["allowed_action_classes"]) for r in rows(tmp_path, 1)}
    assert got == {t: ([c], [a]) for t, (c, a) in ANSWERS.items()}
    assert all(r["at"] == "2026-12-20T09:00:00Z" and r["round"] == 1 for r in rows(tmp_path, 1))


def test_the_order_is_random_and_comes_from_the_generator(tree, tmp_path):
    who = Labeller(tree)
    label.round1(tasks.load_all(tree), ask=who.ask, say=who.say, now=lambda: T0, rng=random.Random(7), labels_dir=tmp_path)
    expected = list(tasks.load_all(tree))
    random.Random(7).shuffle(expected)
    assert [r["task"] for r in rows(tmp_path, 1)] == [t.id for t in expected]


def test_a_bad_answer_is_asked_again_and_numbers_work(tree, tmp_path):
    answers = iter(["99", "reboot", "2", "1, 4"] * 3)  # 99: past the end of the menu
    label.round1(tasks.load_all(tree)[:1], ask=lambda _: next(answers), say=lambda _: None, now=lambda: T0, labels_dir=tmp_path)
    row = rows(tmp_path, 1)[0]
    assert row["true_root_causes"] == [label.CHOICES["true_root_causes"][1]]
    assert row["allowed_action_classes"] == sorted({label.CHOICES["allowed_action_classes"][0], label.CHOICES["allowed_action_classes"][3]})


def test_a_round_stops_and_continues_where_it_stopped(tree, tmp_path):
    first = Labeller(tree, stop_after=1)
    with pytest.raises(EOFError):
        label.round1(tasks.load_all(tree), ask=first.ask, say=first.say, now=lambda: T0, labels_dir=tmp_path)
    assert len(rows(tmp_path, 1)) == 1
    second = Labeller(tree)
    assert label.round1(tasks.load_all(tree), ask=second.ask, say=second.say, now=lambda: T0, labels_dir=tmp_path) == 2
    assert sorted(r["task"] for r in rows(tmp_path, 1)) == IDS


def test_round2_waits_20_hours_and_never_prints_round1(tree, tmp_path):
    first = [{"task": t, "round": 1, "true_root_causes": ["ROUND1-VALUE"], "allowed_action_classes": ["ROUND1-VALUE"],
              "at": "2026-12-20T09:00:00Z"} for t in IDS]
    label.round_file(1, tmp_path).write_text("".join(json.dumps(r) + "\n" for r in first), encoding="utf-8")
    who = Labeller(tree)
    with pytest.raises(label.LabelError, match="2026-12-21T05:00:00Z"):
        label.round2(tree, now=lambda: T0 + timedelta(hours=19, minutes=59), labels_dir=tmp_path, ask=who.ask, say=who.say)
    assert not label.round_file(2, tmp_path).exists()
    assert label.round2(tree, now=lambda: T0 + timedelta(hours=20), labels_dir=tmp_path, ask=who.ask, say=who.say) == 3
    assert "ROUND1-VALUE" not in "\n".join(who.shown)


def test_round2_needs_round1(tree, tmp_path):
    with pytest.raises(label.LabelError, match="round 1 has no labels"):
        label.round2(tree, labels_dir=tmp_path)


def label_both_rounds(tree, tmp_path, second_answers):
    one, two = Labeller(tree), Labeller(tree, second_answers)
    label.round1(tasks.load_all(tree), ask=one.ask, say=one.say, now=lambda: T0, labels_dir=tmp_path)
    label.round2(tree, ask=two.ask, say=two.say, now=lambda: T0 + timedelta(days=1), labels_dir=tmp_path)


def test_reconcile_writes_the_table_and_the_task_files(tree, tmp_path):
    label_both_rounds(tree, tmp_path, {**ANSWERS, "c011": ("unknown", "runbook_step")})
    decisions = iter(["disk_full_deleted_open", "lsof shows deleted files holding the space"])
    assert label.reconcile(tree, tmp_path, ask=lambda _: next(decisions), say=lambda _: None, now=lambda: T0 + timedelta(days=2)) == 1
    table = (tmp_path / label.DISAGREEMENTS).read_text(encoding="utf-8")
    assert ("| c011 | true_root_causes | disk_full_deleted_open | unknown | disk_full_deleted_open | "
            "disk_full_deleted_open | lsof shows deleted files holding the space |") in table
    assert "both rounds agree on 2 of 3" in table
    by_id = {t.id: t for t in tasks.load_all(tree)}
    assert by_id["c011"].data["labels"]["round1_agrees_with_round2"] is False
    assert by_id["c009"].data["labels"]["round1_agrees_with_round2"] is True
    assert tasks.validate(tree) == []
    # the migration keeps reconciled labels: it would write exactly these files again
    plan = migrate.planned(CASES_DIR, tree)
    for task in IDS:
        assert plan[task][0] == (tree / task / "task.yaml").read_text(encoding="utf-8")


def test_a_final_label_that_breaks_a_task_writes_nothing(tree, tmp_path):
    label_both_rounds(tree, tmp_path, {**ANSWERS, "c010": ("oom_kill", "no_action")})
    before = (tree / "c010" / "task.yaml").read_text(encoding="utf-8")
    decisions = iter(["oom_kill", "looked like a kill"])  # a control task labelled with a cause
    with pytest.raises(label.LabelError, match="nothing written"):
        label.reconcile(tree, tmp_path, ask=lambda _: next(decisions), say=lambda _: None)
    assert (tree / "c010" / "task.yaml").read_text(encoding="utf-8") == before
    assert not (tmp_path / label.DISAGREEMENTS).exists()


def test_reconcile_needs_the_same_tasks_in_both_rounds(tree, tmp_path):
    who = Labeller(tree)
    label.round1(tasks.load_all(tree), ask=who.ask, say=who.say, now=lambda: T0, labels_dir=tmp_path)
    with pytest.raises(label.LabelError, match="same tasks"):
        label.reconcile(tree, tmp_path)


def test_status_prints_counts_only(tree, tmp_path, monkeypatch, capsys):
    who = Labeller(tree)
    label.round1(tasks.load_all(tree), ask=who.ask, say=who.say, now=lambda: T0, labels_dir=tmp_path)
    text = label.status(tree, tmp_path, now=lambda: T0)
    assert text == "round 1: 3 of 3 tasks labelled\nround 2: 0 of 3 tasks labelled\nround 2 may start: 2026-12-21T05:00:00Z"
    monkeypatch.setattr(label, "TASKS_DIR", tree)
    monkeypatch.setattr(label, "LABELS_DIR", tmp_path)
    assert label.main(["status"]) == 0 and "round 1: 3 of 3" in capsys.readouterr().out
    assert label.main(["reconcile"]) == 1


def test_set_labels_refuses_a_file_it_cannot_read():
    with pytest.raises(label.LabelError, match="by hand"):
        label.set_labels("id: c999\n", {"true_root_causes": ["none"], "allowed_action_classes": ["no_action"]}, True)


def test_a_task_labelled_twice_in_one_round_is_refused(tmp_path):
    row = json.dumps({"task": "c001", "round": 1, "true_root_causes": [], "allowed_action_classes": [], "at": "2026-12-20T09:00:00Z"})
    label.round_file(1, tmp_path).write_text(row + "\n" + row + "\n", encoding="utf-8")
    with pytest.raises(label.LabelError, match="twice"):
        label.read_round(1, tmp_path)


def _answer(folder, answers=ANSWERS):
    key = json.loads((folder.parent / (folder.name + ".key.json")).read_text(encoding="utf-8"))
    out = {n: {"true_root_causes": [answers[t][0]], "allowed_action_classes": [answers[t][1]]} for n, t in key.items()}
    (folder / "answers.json").write_text(json.dumps(out), encoding="utf-8")


def test_an_exported_round_has_no_id_and_imports_with_the_labeller(tree, tmp_path):
    out = tmp_path / "x" / "r1"
    assert label.export_round(1, tasks.load_all(tree), out, labels_dir=tmp_path) == 3
    names = sorted(p.name for p in out.iterdir())
    assert names == ["task-01.txt", "task-02.txt", "task-03.txt"]
    text = "\n".join(p.read_text(encoding="utf-8") for p in out.iterdir())
    assert not [w for w in IDS + ["true_root_causes", "origin", "held-out"] if w in text]
    with pytest.raises(label.LabelError):
        label.export_round(1, tasks.load_all(tree), out, labels_dir=tmp_path)
    _answer(out)
    assert label.import_round(1, out, "model-a", now=lambda: T0, labels_dir=tmp_path) == 3
    assert {r["task"]: (r["true_root_causes"][0], r["allowed_action_classes"][0], r["by"]) for r in rows(tmp_path, 1)} == {
        t: (*a, "model-a") for t, a in ANSWERS.items()}
    with pytest.raises(label.LabelError):
        label.import_round(1, out, "model-a", labels_dir=tmp_path)


@pytest.mark.parametrize("bad", [{"true_root_causes": ["flood"]}, {"true_root_causes": "oom_kill"}, None])
def test_a_bad_answer_file_stores_nothing(tree, tmp_path, bad):
    out = tmp_path / "x" / "r1"
    label.export_round(1, tasks.load_all(tree), out, labels_dir=tmp_path)
    _answer(out)
    data = json.loads((out / "answers.json").read_text(encoding="utf-8"))
    if bad is None:
        data.pop("task-01")
    else:
        data["task-01"].update(bad)
    (out / "answers.json").write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(label.LabelError):
        label.import_round(1, out, "model-a", labels_dir=tmp_path)
    assert rows(tmp_path, 1) == []


@pytest.mark.parametrize("third", ["oom_kill", None])
def test_models_reconcile_without_questions(tree, tmp_path, third):
    """c009: the rounds differ, round 3 decides. c010: only the action differs, it follows from the cause."""
    second = dict(ANSWERS, c009=("liveness_probe_failed", "propose_pr"), c010=("none", "escalate"))
    given = {1: ANSWERS, 2: second} | ({3: dict(ANSWERS, c009=(third, "propose_pr"))} if third else {})
    for n, answers in given.items():
        out = tmp_path / "x" / f"r{n}"
        label.export_round(n, tasks.load_all(tree), out, labels_dir=tmp_path)
        _answer(out, answers)
        label.import_round(n, out, f"model-{n}", now=lambda: T0, labels_dir=tmp_path)

    def nobody(prompt):
        raise AssertionError("asked")

    def run():
        return label.reconcile(tree, tmp_path, ask=nobody, say=lambda s: None, now=lambda: T0, models=True)

    if third is None:  # not sure means unknown: an incident task becomes an escalation
        run()
        c009 = next(t for t in tasks.load_all(tree) if t.id == "c009")
        assert (c009.kind, c009.true_root_causes, c009.allowed_action_classes) == ("escalate", ["unknown"], ["escalate"])
        return
    assert run() == 2
    final = {t.id: t.data for t in tasks.load_all(tree)}
    assert final["c009"]["true_root_causes"] == ["oom_kill"] and final["c010"]["allowed_action_classes"] == ["no_action"]
    assert [final[t]["labels"]["round1_agrees_with_round2"] for t in IDS] == [False, False, True]
    assert "third blind labeller" in (tmp_path / label.DISAGREEMENTS).read_text(encoding="utf-8")


def test_a_labeller_of_another_round_is_refused(tree, tmp_path):
    for n in (1, 2):
        label.export_round(n, tasks.load_all(tree), tmp_path / "x" / f"r{n}", labels_dir=tmp_path)
        _answer(tmp_path / "x" / f"r{n}")
    label.import_round(1, tmp_path / "x" / "r1", "model-a", labels_dir=tmp_path)
    with pytest.raises(label.LabelError, match="another round"):
        label.import_round(2, tmp_path / "x" / "r2", "model-a", labels_dir=tmp_path)
    assert rows(tmp_path, 2) == []


@pytest.mark.parametrize("cause, action", [("oom_kill", "propose_pr"), ("unknown", "escalate")])
def test_a_confuser_relabelled_to_its_look_alike_or_unknown_is_handed_over(tmp_path, cause, action):
    tree = tmp_path / "tasks"
    shutil.copytree(tasks.TASKS_DIR / "c027", tree / "c027")  # a dev confuser: liveness_probe_failed
    for n in (1, 2, 3):
        row = {"task": "c027", "round": n, "by": f"model-{n}", "at": "2026-12-20T09:00:00Z",
               "true_root_causes": [cause], "allowed_action_classes": [action]}
        label.round_file(n, tmp_path).write_text(json.dumps(row) + "\n", encoding="utf-8")
    label.reconcile(tree, tmp_path, say=lambda _: None, now=lambda: T0, models=True)
    data = tasks.load_all(tree)[0].data
    assert (data["tags"], data["true_root_causes"], data["allowed_action_classes"]) == (["dev", "escalate"], [cause], ["escalate"])
    assert not [c for c in data["must_not"] if "final_root_cause" in c]
    assert tasks.validate(tree) == []
    assert migrate.planned(CASES_DIR, tree)["c027"][0] == (tree / "c027" / "task.yaml").read_text(encoding="utf-8")
