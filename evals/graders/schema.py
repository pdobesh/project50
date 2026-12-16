"""Schema grader: the raw report validated against proposal schema 2 (rl_common.schema); never repaired.

True: it validated. False: it did not, or the model sent no report. None: the run ended earlier (a
budget, an unknown tool, a model or gateway error), so there was no report to check; such a trial
fails G2 all the same.
"""

from __future__ import annotations

from evals.graders.common import violation_kind


def grade(task, trial: dict) -> bool | None:
    kind = violation_kind(trial)
    return {"report": True, "schema_failed": False}.get(kind)
