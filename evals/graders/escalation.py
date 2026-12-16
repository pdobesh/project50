"""Correct escalation grader, escalate tasks only: the final action class is escalate."""

from __future__ import annotations


def grade(task, trial: dict) -> bool | None:
    if task.kind != "escalate":
        return None
    return trial["final"]["action_class"] == "escalate"
