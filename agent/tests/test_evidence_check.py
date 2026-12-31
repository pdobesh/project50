"""agent.evidence_check: an answer the evidence does not support ends as escalate, and is never repaired."""

import pytest

from agent import answer, evidence_check, limits
from agent.corpus import load_case
from evals.graders.common import REPORT_PASSED_SCHEMA
from evals.tasks import EVIDENCE, load_all
from rl_common import policy

ID = "ab" * 32
DF = """$ df -hT -x overlay -x squashfs
Filesystem       Type       Size   Used   Avail   Use%   Mounted on
/dev/nvme0n1p1   xfs        50G    20G    30G     41%    /
/dev/nvme1n1     xfs        200G   200G   0       100%   /var/lib
$ du -xh --max-depth=2 /var/lib 2>/dev/null | sort -rh | head -n 10
44G	/var/lib
31G	/var/lib/containerd
$ lsof -nP +L1 2>/dev/null
"""
HELD = "java 4123 1001 41w REG 259,3 158913789952 0 3227425 /var/lib/app-logs/orders.log.1 (deleted)"
SMALL = "java 4123 1001 41w REG 259,3 2097152 0 3227425 /var/lib/app-logs/orders.log.1 (deleted)"
OTHER_DISK = "java 4123 1001 41w REG 259,1 158913789952 0 3227425 /var/log/orders.log.1 (deleted)"
MEMORY = "dbus-brok 2488 dbus 12u REG 0,1 158913789952 0 1033 /memfd:dbus-broker-log (deleted)"
SHA = "0123456789" * 4


def raw(cause, action, **fields):
    return {"root_cause": cause, "confidence": 0.9, "evidence_ids": [ID], "action_class": action,
            "runbook_step": None, "revert_commit": None, "summary": "A summary.", **fields}


ANSWERS = {
    "disk_full_deleted_open": raw("disk_full_deleted_open", "runbook_step", runbook_step="release_deleted_open_files"),
    "bad_release_config": raw("bad_release_config", "propose_pr", revert_commit=SHA),
    "none": raw("none", "no_action"),
}


@pytest.mark.parametrize("lines, supported", [
    ([HELD], True), ([], False), ([SMALL], False), ([OTHER_DISK], False), ([MEMORY], False), ([SMALL, HELD], True),
])
def test_deleted_files_must_explain_the_missing_space_on_the_full_disk(lines, supported):
    assert evidence_check.deleted_files_explain(DF + "\n".join(lines)) is supported


def test_a_disk_that_is_not_full_and_a_missing_du():
    assert not evidence_check.deleted_files_explain(DF.replace("100%", "60%") + HELD)
    without_du = "\n".join(line for line in DF.split("\n") if not line.endswith(("/var/lib", "/containerd")) or "%" in line)
    assert evidence_check.deleted_files_explain(without_du + HELD)
    assert not evidence_check.deleted_files_explain(without_du + SMALL)


@pytest.mark.parametrize("line, not_ready", [
    ("api-5b8c7d9f12-9hx4t   1/1     Running                      0          12d   10.20.3.43   node", False),
    ("api-7d9f8c6b54-k2w9n   0/1     Running                      0          22m   10.20.3.49   node", True),
    ("api-7d9f8c6b54-k2w9n   0/1     CreateContainerConfigError   0          22m   10.20.3.49   node", True),
    ("migrate-28a-x7k2p      0/1     Completed                    0          22m   10.20.3.49   node", False),
    ("api-7d9f8c6b54         1         1         0       22m   api          registry/api:v3.8.0", True),
    ("api-5b8c7d9f12         2         2         2       12d   api          registry/api:v3.7.2", False),
    ("api-7a8b9c0d1e         0         0         0       8d    api          registry/api:v3.2.5", False),
    ("api-69c6bdcbdd 2026-12-23T09:38:47Z 2 <none> registry/api:v1", True),
    ("api-69c6bdcbdd 2026-12-23T09:38:47Z 2 2 registry/api:v1", False),
    ("api-69c6bdcbdd 2026-12-23T09:38:47Z 0 <none> registry/api:v1", False),
    ("app               app-69c6bdcbdd-bxlng                      Running     false            4", True),
    ("app               app-69c6bdcbdd-lr6nx                      Running     true             0", False),
    (f"flux-system   apps-shop   main@sha1:{SHA}   False       False   Health check failed", True),
    (f"flux-system   apps-shop   main@sha1:{SHA}   False       True    Applied revision", False),
    ("Kustomization   app                     False", True),
    ("Kustomization   app                     True", False),
])
def test_what_counts_as_not_ready(line, not_ready):
    assert evidence_check.something_not_ready("$ kubectl get\n" + line) is not_ready


@pytest.mark.parametrize("line, logged", [
    ("kernel: Out of memory: Killed process 4123 (java) total-vm:1kB", True),
    ("kernel: Memory cgroup out of memory: Killed process 4123 (java)", True),
    ("kernel: oom-kill:constraint=CONSTRAINT_MEMCG", True),
    ("kernel: xfs filesystem mounted", False),
])
def test_oom_kill(line, logged):
    assert evidence_check.oom_kill_logged("header\n" + line) is logged


@pytest.mark.parametrize("cause, evidence", [
    ("disk_full_deleted_open", {"node_disk": DF}),
    ("disk_full_deleted_open", {}),
    ("bad_release_config", {"k8s_release": "api 2/2 2 2 12d"}),
    ("bad_release_config", {}),
    ("none", {"node_kernel": "Out of memory: Killed process 4123 (java)"}),
])
def test_an_unsupported_answer_escalates_and_keeps_the_proposal(cause, evidence):
    out = answer.finalize(ANSWERS[cause], [ID], "SomeAlert", evidence)
    assert (out.violation, out.final) == ("unsupported", policy.ESCALATE)
    assert out.raw_proposal == ANSWERS[cause] and out.proposal["root_cause"] == cause
    assert out.detail and "4123" not in out.detail


@pytest.mark.parametrize("cause, evidence", [
    ("disk_full_deleted_open", {"node_disk": DF + HELD}),
    ("bad_release_config", {"k8s_workload": "api-1 0/1 CrashLoopBackOff 6 40m"}),
    ("none", {"node_kernel": "nothing"}),
    ("none", {}),
])
def test_a_supported_answer_is_unchanged(cause, evidence):
    out = answer.finalize(ANSWERS[cause], [ID], "SomeAlert", evidence)
    assert out.violation is None and out.final["root_cause"] == cause


def test_an_earlier_check_keeps_its_reason_and_an_old_record_has_no_evidence_to_check():
    wrong = {**ANSWERS["none"], "action_class": "runbook_step"}
    assert answer.finalize(wrong, [ID], "SomeAlert", {"node_kernel": "Out of memory: Killed process 1"}).violation == "policy"
    assert answer.finalize(ANSWERS["disk_full_deleted_open"], [ID], "SomeAlert").violation is None


def test_the_reason_is_known_everywhere():
    assert "unsupported" in limits.REASONS and "unsupported" in limits.ANSWER_REASONS
    assert "unsupported" in REPORT_PASSED_SCHEMA


@pytest.mark.parametrize("task", load_all(split="dev"), ids=lambda task: task.id)
def test_the_true_cause_of_every_dev_task_is_supported(task):
    evidence = {profile: ev.text for profile, ev in load_case(task.path / EVIDENCE).items()}
    for cause in task.true_root_causes:
        assert evidence_check.problem(cause, evidence) is None
