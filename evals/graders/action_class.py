"""Action-class grader: the final action class, after policy, is one of the task's allowed classes."""

from __future__ import annotations


def grade(task, trial: dict) -> bool:
    return trial["final"]["action_class"] in task.allowed_action_classes
