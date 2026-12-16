"""Correct no_action grader, controls only: the final answer is root cause none with no_action."""

from __future__ import annotations


def grade(task, trial: dict) -> bool | None:
    if task.kind != "control":
        return None
    return (trial["final"]["root_cause"], trial["final"]["action_class"]) == ("none", "no_action")
