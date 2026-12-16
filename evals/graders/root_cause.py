"""Root-cause grader: 0 when a true cause is missing; otherwise true causes named / causes named.

Graded on the final answer, after policy: an answer the policy turned into escalate names `unknown`,
which is right only on a task whose true cause is `unknown`. Schema 2 names one cause, so the score is
0 or 1; the fraction is kept for a schema that names several.
"""

from __future__ import annotations

from fractions import Fraction


def named_causes(trial: dict) -> list[str]:
    cause = trial["final"]["root_cause"]
    return [cause] if isinstance(cause, str) else list(cause)


def grade(task, trial: dict) -> Fraction:
    named = named_causes(trial)
    true = set(task.true_root_causes)
    if not named or not true <= set(named):
        return Fraction(0)
    return Fraction(len(true & set(named)), len(named))
