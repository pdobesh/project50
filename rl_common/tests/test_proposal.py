"""rl_common.proposal: schema 2 without jsonschema, the change request rules, the execution name."""

import copy
import itertools

import pytest

from rl_common import proposal as rules
from rl_common import schema

BASE = {
    "schema_version": 2,
    "alert": "DatabaseBackupStale",
    "root_cause": "backup_stale",
    "confidence": 0.82,
    "evidence_ids": ["a" * 64],
    "action_class": "runbook_step",
    "runbook_step": "rerun_backup_job",
    "revert_commit": None,
    "summary": "Rerun the backup job.",
}

VALUES = {
    "schema_version": [2, 2.0, 1, "2", True, None],
    "alert": ["DatabaseBackupStale", None, "", "bad alert", "a\n", "x" * 129, 5],
    "root_cause": list(schema.ROOT_CAUSES) + ["other", None],
    "confidence": [0, 0.5, 1, 1.5, -0.1, "0.9", True, float("nan")],
    "evidence_ids": [["a" * 64], [], ["A" * 64], ["a" * 64 + "\n"], "a" * 64, ["a" * 63], [1]],
    "action_class": list(schema.ACTION_CLASSES) + ["fix", None],
    "runbook_step": list(schema.RUNBOOK_STEPS) + [None, "restart-backup-timer"],
    "revert_commit": [None, "c" * 40, "C" * 40, "c" * 39, 1],
    "summary": ["ok", "", "x" * 600, "x" * 601, None],
}


def variants():
    yield BASE
    for field, values in VALUES.items():
        for value in values:
            yield {**BASE, field: value}
    for cls, step, commit in itertools.product(schema.ACTION_CLASSES, [None, "rerun_backup_job"], [None, "c" * 40]):
        yield {**BASE, "action_class": cls, "runbook_step": step, "revert_commit": commit}
    yield {**BASE, "origin": "live"}
    yield {k: v for k, v in BASE.items() if k != "summary"}
    yield {**BASE, "root_cause": "none", "evidence_ids": []}
    yield []
    yield "proposal"


@pytest.mark.parametrize("p", list(variants()))
def test_the_stdlib_check_agrees_with_jsonschema(p):
    if isinstance(p, dict) and isinstance(p.get("confidence"), float) and p["confidence"] != p["confidence"]:
        assert rules.schema_problems(p)  # NaN: jsonschema has no opinion, the check refuses it
        return
    assert (rules.schema_problems(p) == []) == schema.is_valid(p), (rules.schema_problems(p), schema.problems(p))


def test_a_change_request_needs_more_than_schema_2():
    assert rules.change_request_problems(BASE) == []
    assert rules.change_request_problems({**BASE, "alert": None})
    assert rules.change_request_problems({**BASE, "action_class": "escalate", "runbook_step": None})
    assert rules.change_request_problems({**BASE, "runbook_step": None})
    assert rules.change_request_problems({**BASE, "runbook_step": "release_deleted_open_files"})
    assert rules.change_request_problems({**BASE, "confidence": 0.59})
    assert rules.change_request_problems({**BASE, "evidence_ids": ["a" * 64, "a" * 64]})
    assert rules.change_request_problems({**BASE, "evidence_ids": [f"{i:064x}" for i in range(11)]})
    pr = {**BASE, "root_cause": "oom_kill", "action_class": "propose_pr", "runbook_step": None, "revert_commit": "c" * 40}
    assert rules.change_request_problems(pr) == []
    assert rules.change_request_problems({**pr, "revert_commit": None})


def test_the_execution_name_is_the_dedup_key():
    t = 1_800_000_000
    name = rules.execution_name("live", BASE, t)
    assert rules.NAME.fullmatch(name)
    assert rules.execution_name("live", {**BASE, "summary": "other words", "confidence": 0.99}, t + 1) == name
    assert rules.execution_name("dev", BASE, t) != name
    assert rules.execution_name("live", {**BASE, "alert": "Other"}, t) != name
    assert rules.execution_name("live", BASE, t + rules.BUCKET_SECONDS) != name
    with pytest.raises(ValueError):
        rules.execution_name("prod", BASE, t)


def test_check_input_accepts_the_previous_bucket_only():
    started = "2026-12-16T10:10:00.500Z"  # just after a bucket boundary
    from datetime import datetime

    epoch = datetime.fromisoformat(started.replace("Z", "+00:00")).timestamp()
    for offset, ok in ((0, True), (-rules.BUCKET_SECONDS, True), (-2 * rules.BUCKET_SECONDS, False), (rules.BUCKET_SECONDS, False)):
        name = rules.execution_name("dev", BASE, epoch + offset)
        origin, p, found = rules.check_input({"origin": "dev", "proposal": copy.deepcopy(BASE)}, name, started)
        assert (found == []) is ok, (offset, found)


def test_check_input_refuses_a_bad_envelope():
    assert rules.check_input({"origin": "dev"}, "dev-x", "2026-12-16T10:00:00Z")[2]
    assert rules.check_input({"origin": "live", "proposal": BASE, "extra": 1}, "x", "2026-12-16T10:00:00Z")[2]
    assert rules.check_input({"origin": "dev", "proposal": BASE}, "x", "yesterday")[2]


def test_the_nullable_fields_are_alert_runbook_step_and_revert_commit():
    assert schema.NULLABLE_FIELDS == ("alert", "runbook_step", "revert_commit")


def test_with_nulls_puts_back_only_the_absent_nullable_fields():
    p = {"schema_version": 2, "runbook_step": "rerun_backup_job", "summary": "s"}
    assert rules.with_nulls(p) == {**p, "alert": None, "revert_commit": None}
    assert rules.with_nulls({**p, "alert": "X"})["alert"] == "X"
    assert "root_cause" not in rules.with_nulls(p) and "confidence" not in rules.with_nulls(p)
    assert rules.with_nulls(p) is not p and "alert" not in p


@pytest.mark.parametrize("value", [None, [], "text", 3])
def test_with_nulls_leaves_anything_but_an_object_alone(value):
    assert rules.with_nulls(value) is value
