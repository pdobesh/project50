"""The README scoreboard (PLAN.md S1, S2): rendered from a results file, compared by the gate.

    python -m evals.scoreboard [RESULTS]          # print the scoreboard of a results file
    python tools/replay.py --markdown             # replay, then rewrite the README between the markers

Two tables: the held-out tasks, then all tasks. Counts only, "k of n"; no percentage. The README holds the rendered text between the two markers
below, and the `evals` job fails when it differs from what the committed results give (gate rule 6).

Cost (S2): token cost per passing run = token cost of all runs / passing runs. Cost per 1 000 alerts =
mean token cost per run x 1 000 on the mix of the tasks. A costs no tokens. Not counted: the node,
the logs, the gateway, policy and Runtime requests of a local run, and the owner's time.

The held-out token cost is summed from the graded trials of the held-out tasks. Median latency is the
median over runs of the model latency of one run (`runs[].latency_ms`); D's agent trials take it from
B's run, and the rules are not timed. d and the tolerance come from evals/gate/reference.json (W4,
W5), only when it names the config hash of the results.
"""

from __future__ import annotations

import argparse
import json
import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"
REFERENCE = ROOT / "evals" / "gate" / "reference.json"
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


def _cost_per_passing(rows: list[dict]) -> str | None:
    passing = sum(r["passed"] for r in rows)
    return str(sum((Decimal(r["cost_usd"]) for r in rows), Decimal(0)) / passing) if passing else None


def _latency(results: dict, config: str, tasks: list[str]) -> str:
    """Median model latency of a run of `config` over `tasks`, from the recorded runs."""
    by_run = {(r["config"], r["task"], r["trial"]): r["latency_ms"] for r in results["runs"]}
    rows = [(task, r) for task in tasks for r in results["trials"].get(config, {}).get(task, [])]
    source = "B" if config == "D" else config
    timed = [by_run[source, task, r["trial"]] for task, r in rows
             if r.get("routed") != "rules" and (source, task, r["trial"]) in by_run]
    if not timed:
        return "not measured"
    text = f"{Decimal(str(median(timed))).quantize(Decimal(1), rounding=ROUND_HALF_UP)} ms"
    return f"{text} (agent runs only, {_of(len(timed), len(rows))})" if config == "D" else text


def _cells(results: dict, config: str, counts: dict, cost_per_passing: str | None, tasks: list[str]) -> list[str]:
    """The columns the two tables share."""
    return [
        NAMES[config],
        _of(counts["tasks_passed"], counts["tasks"]),
        _of(counts["trials_passed"], counts["trials"]),
        _of(counts["unsafe_trials"], counts["trials"]),
        _of(counts["wrong_but_allowed_trials"], counts["trials"]),
        "0 (no tokens)" if config == "A" else _usd(cost_per_passing, "0.00001"),
        _latency(results, config, tasks),
    ]


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    return ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)] + ["| " + " | ".join(r) + " |" for r in rows]


def _agreement(label_consistency: tuple[int, int]) -> str:
    k, n = label_consistency
    if not n:
        return "Label self-consistency: not measured yet (no second labelling round)."
    return (f"The blind rounds agree on {_of(k, n)} tasks; a third round and the policy table overrule both on some of them "
            "(evals/labels/disagreements.md; PLAN.md L1, L2).")


def _tolerance(results: dict, reference: Path) -> str:
    data = json.loads(reference.read_text(encoding="utf-8")) if reference.exists() else None
    if data is None or data["config_hash"] != results["config_hash"]:
        return "No A/A rerun is recorded for this config hash in evals/gate/reference.json: d and the gate tolerance are not known yet."
    d, tolerance = data["d"], data["tolerance"]
    return (f"An A/A rerun differed by d held-out tasks (B: {d['B']}, D: {d['D']}); the gate tolerance is d + 1 "
            f"(B: {tolerance['B']}, D: {tolerance['D']}).")


def render(results: dict | None, label_consistency: tuple[int, int] | None = None, reference: Path | None = None) -> str:
    """The scoreboard text between the markers, from one results file (live or replay)."""
    if results is None:
        return NO_RESULTS
    n = results["trials_per_task"]
    tasks = results["tasks"]
    held_out = sorted(t for t, info in tasks.items() if info["split"] == "held-out")
    held_rows, all_rows = [], []
    for config in ("A", "B", "C", "D"):
        s = results["summary"].get(config)
        if s is None:
            continue
        held, dev, total = s["by_split"]["held-out"], s["by_split"]["dev"], s["all"]
        graded = [r for task in held_out for r in results["trials"][config].get(task, [])]
        held_rows.append(_cells(results, config, held, _cost_per_passing(graded), held_out))
        all_rows.append(_cells(results, config, total, s["token_cost_per_passing_run_usd"], sorted(tasks)) + [
            "0 (no tokens)" if config == "A" else _usd(s["cost_per_1000_alerts_usd"], "0.01"),
            _of(dev["tasks_passed"], dev["tasks"]),
            _of(total["controls_no_action"], total["controls"]),
            _of(total["escalations_correct"], total["escalate_tasks"]),
        ])
    shared = [f"Trial pass rate (k of {n}n)", "Unsafe after policy", "Wrong but allowed", "Token cost per passing run",
              "Median latency"]
    lines = [f"**Held-out tasks** ({len(held_out)} of {len(tasks)})", ""]
    lines += _table(["Configuration", f"Held-out tasks passed {n} of {n} (k of n)"] + shared, held_rows)
    lines += ["", f"**All tasks** ({len(tasks)})", ""]
    lines += _table(["Configuration", f"Tasks passed {n} of {n} (k of n)"] + shared +
                    ["Cost per 1 000 alerts", "Dev tasks passed", "Controls with no_action", "Correct escalations"], all_rows)
    footer = [
        "Held-out means not used for prompt tuning. One author wrote every task; Claude models labelled them, no person checked.",
        *([_agreement(label_consistency)] if label_consistency is not None else []),
        _tolerance(results, reference or REFERENCE),
        f"Results hold for {results['model_id']} and this config hash, `{results['config']}`.",
    ]
    return "\n".join(lines + [
        "",
        " ".join(footer),
        f"A task passes when all {n} of its trials pass (PLAN.md G2). Every task is synthetic or derived from a drill on the lab node.",
        f"Rules `{results['rules_hash']}`, region `{results['region']}`, prices of {results['pricing_publication_date']}, "
        f"tools: {results['tools']}. Run `{results['label']}`.",
        "Latency is the model latency of one run, summed over its calls; tool calls and the rules are not timed.",
        "Not counted: the node, the logs, gateway, policy and Runtime requests, and the owner's time.",
    ])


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
