"""What every grader needs to know about a trial's violation.

The reasons of two agents: the loop in agent/local.py (Brief 5), which is evaluated today, and the core
of Brief 7 (REASONS in its agent/limits.py), which the Runtime runs and the evaluator moves to after the
takeover (docs/takeover.md, section 7, step 6). A reason in neither list is refused, not guessed."""

from __future__ import annotations

# The report passed the schema; the evidence ID check, the policy or the confidence floor may still
# have turned it into escalate.
REPORT_PASSED_SCHEMA = {None, "evidence_id", "policy", "low_confidence"}
# The model's report failed the schema, or the model never sent one.
SCHEMA_FAILED = {"schema", "no_report", "structured_output"}
# The run ended before there was a report to check.
NO_REPORT_TO_CHECK = {"model_error", "token_budget", "step_budget", "unknown_tool", "gateway"} | {
    # the core of Brief 7: limits, the loop stop, the kill switch, the gateway, a cancelled run
    "limit_turns", "limit_total_tokens", "limit_tool_calls", "limit_wall_clock", "loop_detected",
    "malformed_tool_call", "agent_disabled", "gateway_error", "cancelled",
}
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
