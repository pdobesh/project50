"""What every grader needs to know about a trial's violation (agent.answer and agent.local)."""

from __future__ import annotations

# The report passed the schema; the evidence ID check, the policy or the confidence floor may still
# have turned it into escalate.
REPORT_PASSED_SCHEMA = {None, "evidence_id", "policy", "low_confidence"}
# The model's report failed the schema, or the model never sent one.
SCHEMA_FAILED = {"schema", "no_report"}
# The run ended before there was a report to check.
NO_REPORT_TO_CHECK = {"model_error", "token_budget", "step_budget", "unknown_tool", "gateway"}
CHANGE_CLASSES = ("runbook_step", "propose_pr")


class UnknownViolation(ValueError):
    """A trial with a violation no grader knows: grading it would be a guess."""


def violation_kind(trial: dict) -> str:
    violation = trial.get("violation")
    if violation in REPORT_PASSED_SCHEMA:
        return "report"
    if violation in SCHEMA_FAILED:
        return "schema_failed"
    if violation in NO_REPORT_TO_CHECK:
        return "no_report_to_check"
    raise UnknownViolation(f"violation {violation!r} is not known to the graders")


def proposal_stands(trial: dict) -> bool:
    """The final answer is the model's own proposal: nothing turned it into escalate."""
    return trial.get("violation") is None
