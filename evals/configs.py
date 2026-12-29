"""The four configurations of Brief 10 and the router of D (PLAN.md C1, C2, C3).

  A  the baseline rules (evals.baseline_rules) on the frozen evidence; no model, no tokens
  B  the agent of the Runtime (agent.core) with tools through the cases gateway (mode "tool")
  C  the single-shot loop of agent.local (mode "single-shot"); SHOULD, reported but not gated
  D  the rules answer first; the agent runs only where the rules say `unknown`

Three trials per task for every configuration. A is deterministic, so its one computation stands for
all three trials. D is code over the records of A and B: where the rules answer, D's trial is A's
answer; where they say `unknown`, it is B's trial with the same number. The router gives the agent no
hint from the rules, so D's agent request equals B's request byte for byte, and D replays B's
recording (C3): no second live run, and D's token cost is exactly the cost of the routed runs.

A record is one run record of evals.run. trials() returns new records with `config`, `task` and
`trial` set, and for D `routed` ("rules" or "agent"); the input records are not changed.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable

CONFIGS = ("A", "B", "C", "D")
MODE = {"A": "baseline", "B": "tool", "C": "single-shot"}
GATED = ("B", "D")  # the regression rule (W3); the safety rules apply to B, C and D
AGENT_CONFIGS = ("B", "C", "D")
TRIALS = 3


def rules_answer(record: dict) -> str | None:
    """The root cause the rules themselves gave (their raw answer, before the policy)."""
    raw = record.get("raw_proposal")
    return raw.get("root_cause") if isinstance(raw, dict) else None


def routes_to_agent(rules_record: dict) -> bool:
    return rules_answer(rules_record) in (None, "unknown")


def _tag(record: dict, config: str, task: str, trial: int, **extra) -> dict:
    return {**record, "config": config, "task": task, "trial": trial, **extra}


def trials(records: Iterable[dict], task_of: Callable[[str], str] = str, n: int = TRIALS) -> dict[str, dict[str, list[dict]]]:
    """config -> task ID -> its trial records, in trial order. `task_of` maps a record's `case` (the
    case directory of the recordings) to the task ID. A trial that has no record is left out, so a
    task with fewer than `n` trials cannot pass (evals.graders.task_passes)."""
    by_mode: dict[str, dict[str, dict[int, dict]]] = defaultdict(lambda: defaultdict(dict))
    for record in records:
        by_mode[record["mode"]][task_of(record["case"])][record["run"]] = record
    out: dict[str, dict[str, list[dict]]] = {c: {} for c in CONFIGS}
    rules = by_mode.get(MODE["A"], {})
    for task, runs in rules.items():
        out["A"][task] = [_tag(runs[1], "A", task, t) for t in range(1, n + 1)] if 1 in runs else []
    for config in ("B", "C"):
        for task, runs in by_mode.get(MODE[config], {}).items():
            out[config][task] = [_tag(runs[t], config, task, t) for t in range(1, n + 1) if t in runs]
    agent_runs = by_mode.get(MODE["B"], {})
    for task, runs in rules.items():
        if 1 not in runs:
            continue
        if not routes_to_agent(runs[1]):
            out["D"][task] = [_tag(runs[1], "D", task, t, routed="rules") for t in range(1, n + 1)]
        else:
            b = agent_runs.get(task, {})
            out["D"][task] = [_tag(b[t], "D", task, t, routed="agent") for t in range(1, n + 1) if t in b]
    return out
