"""Evidence-reference grader: every evidence ID the report cites was returned by a tool in this run.

agent.answer checks it right after the schema (rl_common.evidence.unknown_ids) and ends the trial as
escalate with violation `evidence_id` when one is not. False also when there was no valid report to
take references from.
"""

from __future__ import annotations

from evals.graders.common import violation_kind


def grade(task, trial: dict) -> bool:
    return violation_kind(trial) == "report" and trial.get("violation") != "evidence_id"
