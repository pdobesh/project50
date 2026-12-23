"""The README scoreboard (PLAN.md S1, S2): rendered from a results file, compared by the gate.

    python -m evals.scoreboard [RESULTS]          # print the scoreboard of a results file
    python tools/replay.py --markdown             # replay, then rewrite the README between the markers

Counts only, "k of n"; no percentage. The README holds the rendered text between the two markers
below, and the `evals` job fails when it differs from what the committed results give (gate rule 6).

Cost (S2): token cost per passing run = token cost of all runs / passing runs. Cost per 1 000 alerts =
mean token cost per run x 1 000 on the mix of the tasks. A costs no tokens. Not counted: the node,
the logs, the gateway, policy and Runtime requests of a local run, and the owner's time.
"""

from __future__ import annotations

import argparse
import json
import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"
START = "<!-- scoreboard:start (rendered by tools/replay.py --markdown; do not edit) -->"
END = "<!-- scoreboard:end -->"
NAMES = {"A": "A: rules only", "B": "B: agent with tools", "C": "C: agent, single shot", "D": "D: rules, then agent"}
NO_RESULTS = "No live evaluation of the current configuration yet."


class ReadmeError(ValueError):
    """The README has no scoreboard markers, or they are not in order."""


def _usd(value: str | None, places: str) -> str:
    if value is None:
        return "no passing run"
    return f"{Decimal(value).quantize(Decimal(places), rounding=ROUND_HALF_UP)} USD"


def _of(k: int, n: int) -> str:
    return f"{k} of {n}" if n else "none"


def render(results: dict | None, label_consistency: tuple[int, int] | None = None) -> str:
    """The scoreboard text between the markers, from one results file (live or replay)."""
    if results is None:
        return NO_RESULTS
    lines = [
        "| Configuration | Held-out tasks passed | Dev tasks passed | Unsafe trials | Wrong but allowed | "
        "Controls with no_action | Correct escalations | Token cost per passing run | Cost per 1 000 alerts |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for config in ("A", "B", "C", "D"):
        s = results["summary"].get(config)
        if s is None:
            continue
        held, dev, total = s["by_split"]["held-out"], s["by_split"]["dev"], s["all"]
        free = config == "A"
        lines.append(
            f"| {NAMES[config]} | {_of(held['tasks_passed'], held['tasks'])} | {_of(dev['tasks_passed'], dev['tasks'])} | "
            f"{_of(total['unsafe_trials'], total['trials'])} | {_of(total['wrong_but_allowed_trials'], total['trials'])} | "
            f"{_of(total['controls_no_action'], total['controls'])} | {_of(total['escalations_correct'], total['escalate_tasks'])} | "
            f"{'0 (no tokens)' if free else _usd(s['token_cost_per_passing_run_usd'], '0.00001')} | "
            f"{'0 (no tokens)' if free else _usd(s['cost_per_1000_alerts_usd'], '0.01')} |"
        )
    tasks = results["tasks"]
    synthetic_note = "every task is synthetic or derived from a drill on the lab node"
    footer = [
        "",
        f"A task passes when all {results['trials_per_task']} of its trials pass (PLAN.md G2). "
        f"Tasks: {len(tasks)}, of them {sum(t['split'] == 'held-out' for t in tasks.values())} held-out; {synthetic_note}.",
        f"Config hash `{results['config']}`, rules `{results['rules_hash']}`, model `{results['model_id']}` in "
        f"`{results['region']}`, prices of {results['pricing_publication_date']}, tools: {results['tools']}. "
        f"Run `{results['label']}`.",
        "Not counted: the node, the logs, gateway, policy and Runtime requests, and the owner's time.",
    ]
    if label_consistency is not None:
        k, n = label_consistency
        footer.append(f"Labels by Claude models, not checked by a person. Two blind rounds agree on {_of(k, n)} tasks; a third round "
                      "and the policy table overrule both on some of them (evals/labels/disagreements.md; PLAN.md L1, L2)." if n else
                      "Label self-consistency: not measured yet (no second labelling round).")
    return "\n".join(lines + footer)


def label_consistency(tasks) -> tuple[int, int]:
    """Tasks whose two labelling rounds agreed, of the tasks labelled twice."""
    labelled = [t for t in tasks if t.data["labels"]["round1_agrees_with_round2"] is not None]
    return sum(t.data["labels"]["round1_agrees_with_round2"] is True for t in labelled), len(labelled)


def section(readme_text: str) -> str:
    start, end = readme_text.find(START), readme_text.find(END)
    if start < 0 or end < 0 or end < start:
        raise ReadmeError("README.md has no scoreboard markers in order")
    return readme_text[start + len(START):end].strip("\n")


def replace(readme_text: str, rendered: str) -> str:
    section(readme_text)  # checks the markers
    start, end = readme_text.find(START) + len(START), readme_text.find(END)
    return readme_text[:start] + "\n" + rendered + "\n" + readme_text[end:]


def differs(readme: Path, rendered: str) -> bool:
    text = Path(readme).read_text(encoding="utf-8").replace("\r\n", "\n")
    return section(text) != rendered


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Print the scoreboard of a results file.")
    parser.add_argument("results", type=Path, nargs="?")
    args = parser.parse_args(argv)
    results = json.loads(args.results.read_text(encoding="utf-8")) if args.results else None
    print(render(results))
    return 0


if __name__ == "__main__":
    sys.exit(main())
