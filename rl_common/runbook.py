"""The runbook of Brief 8: which schema 2 step runs which SSM step (PLAN.md, decision P2).

Schema 2 names two stand-in steps (rl_common.schema.RUNBOOK_STEPS). Brief 8 runs them through the
SSM document rl-runbook, whose parameter Step takes the brief's names. The map below is the only
place that joins the two; schema 2 stays unchanged, so the Brief 6 and 7 recordings stay valid.

STEP_FOR_CAUSE is the step the policy allows for a root cause. A proposal whose root cause has no
entry cannot become a runbook change request. The approver sees both names.
"""

from __future__ import annotations

DOCUMENT = "rl-runbook"

# schema 2 runbook_step -> value of the document parameter Step
SSM_STEP = {
    "rerun_backup_job": "restart-backup-timer",
    "release_deleted_open_files": "release-deleted-file",
}

# root cause -> the one schema 2 runbook_step allowed for it
STEP_FOR_CAUSE = {
    "backup_stale": "rerun_backup_job",
    "disk_full_deleted_open": "release_deleted_open_files",
}

# The values of the document parameters, in the brief's order. The SSM document test compares them
# with infra-approval/ssm/rl-runbook.yaml.
SSM_STEPS = ("restart-backup-timer", "release-deleted-file")
MODES = ("dry-run", "execute", "verify")


def ssm_step(runbook_step: str) -> str | None:
    """The SSM Step value for a schema 2 runbook_step, or None if it has none."""
    return SSM_STEP.get(runbook_step)


def allowed_step(root_cause: str) -> str | None:
    """The schema 2 runbook_step allowed for a root cause, or None."""
    return STEP_FOR_CAUSE.get(root_cause)
