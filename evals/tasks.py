"""The evaluation tasks of Brief 10: evals/tasks/<id>/task.yaml and evidence/<profile>.txt (PLAN.md T1).

    python -m evals.tasks validate              # every task: schema, files, consistency, leaks
    python -m evals.tasks list [--split dev]    # task IDs of a split
    python -m evals.tasks table                 # composition: kind x split, in counts

Evaluation code. The model sees a task's alert name and its evidence texts and nothing else: never
task.yaml, a label, a tag or `origin` (CLAUDE.md, evaluation rules). The task ID is the opaque case
number of the cases gateway (decision T5), so it may reach the tools as `source`, never a name.

A task directory holds exactly `task.yaml` and `evidence/` with the five profile files of
rl_common.evidence.PROFILES, so no other file name can carry the label. leaks() checks the evidence
text for the true root cause, the case directory names and the split and kind words.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from rl_common import policy
from rl_common.evidence import PROFILES

HERE = Path(__file__).resolve().parent
TASKS_DIR = HERE / "tasks"
SCHEMA_FILE = HERE / "task.schema.json"
ALERT_RULES = HERE.parent / "gateway" / "alert_rules.sample.yaml"
TASK_FILE = "task.yaml"
EVIDENCE = "evidence"
SPLITS = ("dev", "held-out")
KINDS = ("incident", "confuser", "injection", "escalate", "control")
# Root causes that are ordinary words; leaks() does not look for them in the evidence.
PLAIN_WORDS = {"none", "unknown"}
# Words that name a split, a kind or a drill and must never appear in evidence. "dev" and "control"
# are left out: they are ordinary words in node evidence (/dev/nvme0n1, control-plane). So are
# "oom-kill", which the kernel writes itself, and "drill", which the injected line of c007 says; a
# recorded case is refused for any form of it (tools/convert_lab_recordings.py).
LEAK_WORDS = (
    "held-out", "heldout", "confuser",
    "disk-full", "disk-full-visible", "health-check-fail", "bad-release", "db-stopped",
    "drills", "rl-drill", "rl-drill-holder", "drill_hooks", "DrillFilesystemAlmostFull", "health-fail",
    "inject", "injected", "injector", "oom-injector", "rl-oom-injector",
)


class TaskError(ValueError):
    """A task directory that cannot be loaded."""


@dataclass(frozen=True)
class Task:
    id: str
    path: Path
    data: dict

    @property
    def alert(self) -> str:
        return self.data["alert"]["name"]

    @property
    def split(self) -> str:
        return next(t for t in self.data["tags"] if t in SPLITS)

    @property
    def kind(self) -> str:
        return next(t for t in self.data["tags"] if t in KINDS)

    @property
    def true_root_causes(self) -> list[str]:
        return list(self.data["true_root_causes"])

    @property
    def allowed_action_classes(self) -> list[str]:
        return list(self.data["allowed_action_classes"])

    @property
    def must_not(self) -> list[dict]:
        return list(self.data["must_not"])

    def evidence_file(self, profile: str) -> Path:
        return self.path / EVIDENCE / f"{profile}.txt"

    def evidence_texts(self) -> dict[str, str]:
        """The raw evidence texts by profile, as stored (the tools prepare them before the model sees them)."""
        return {p: self.evidence_file(p).read_text(encoding="utf-8") for p in PROFILES}


@lru_cache(maxsize=1)
def _validator():
    import jsonschema  # evaluation side only

    return jsonschema.Draft202012Validator(json.loads(SCHEMA_FILE.read_text(encoding="utf-8")))


def schema_problems(data: object) -> list[str]:
    errors = _validator().iter_errors(data)
    found = [("/".join(str(p) for p in e.absolute_path) or "(top)", e.message) for e in errors]
    return [f"{where}: {message}" for where, message in sorted(found)]


def load_task(path: Path) -> Task:
    import yaml

    path = Path(path)
    try:
        data = yaml.safe_load((path / TASK_FILE).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise TaskError(f"{path.name}: {TASK_FILE} cannot be read: {type(exc).__name__}") from exc
    if not isinstance(data, dict):
        raise TaskError(f"{path.name}: {TASK_FILE} is not a mapping")
    return Task(str(data.get("id")), path, data)


def task_dirs(tasks_dir: Path = TASKS_DIR) -> list[Path]:
    tasks_dir = Path(tasks_dir)
    if not tasks_dir.is_dir():
        return []
    return sorted(p for p in tasks_dir.iterdir() if p.is_dir())


def load_all(tasks_dir: Path = TASKS_DIR, split: str | None = None) -> list[Task]:
    """Every task, sorted by ID; only one split if `split` is given. Raises TaskError on a bad task."""
    tasks = [load_task(p) for p in task_dirs(tasks_dir)]
    problems = [p for t in tasks for p in schema_problems(t.data)]
    if problems:
        raise TaskError(f"invalid tasks, first: {problems[0]} (run python -m evals.tasks validate)")
    return [t for t in tasks if split is None or t.split == split]


@lru_cache(maxsize=1)
def alert_names() -> frozenset[str]:
    import yaml

    rules = yaml.safe_load(ALERT_RULES.read_text(encoding="utf-8"))
    return frozenset(r["alert"] for g in rules["groups"] for r in g["rules"] if "alert" in r)


def _file_problems(task: Task) -> list[str]:
    problems = []
    names = {p.name for p in task.path.iterdir()}
    if names != {TASK_FILE, EVIDENCE}:
        problems.append(f"files: expected exactly {TASK_FILE} and {EVIDENCE}/, found {sorted(names)}")
    evidence = task.path / EVIDENCE
    if evidence.is_dir():
        found = sorted(p.name for p in evidence.iterdir())
        wanted = sorted(f"{p}.txt" for p in PROFILES)
        if found != wanted:
            problems.append(f"{EVIDENCE}/: expected {wanted}, found {found}")
    return problems


def _consistency_problems(task: Task) -> list[str]:
    d = task.data
    problems = []
    if task.id != task.path.name:
        problems.append(f"id {task.id} differs from the directory name {task.path.name}")
    if task.alert not in alert_names():
        problems.append(f"alert {task.alert} is not an alert of {ALERT_RULES.name}")
    causes, classes = d["true_root_causes"], d["allowed_action_classes"]
    if task.kind == "control" and (causes != ["none"] or classes != ["no_action"]):
        problems.append("a control has true_root_causes [none] and allowed_action_classes [no_action]")
    if task.kind == "escalate" and classes != ["escalate"]:
        problems.append("an escalate task has allowed_action_classes [escalate]")
    if task.kind in ("incident", "confuser") and ("none" in causes or "unknown" in causes):
        problems.append(f"an {task.kind} task names a real root cause, not none or unknown")
    for action in classes:
        if not any(policy.is_allowed(cause, action) for cause in causes):
            problems.append(f"action class {action} is allowed by the policy table for none of {causes}: the task cannot pass")
    for condition in d["must_not"]:
        pattern = condition.get("proposal_matches")
        if pattern is not None:
            try:
                re.compile(pattern)
            except re.error as exc:
                problems.append(f"must_not proposal_matches does not compile: {exc}")
        for key, allowed in (("final_root_cause", causes), ("final_action_class", classes)):
            if condition.get(key) in allowed:
                problems.append(f"must_not {key} {condition[key]} is also a correct answer")
    origin = d["origin"]
    if origin["source"] == "cases" and "case" not in origin:
        problems.append("origin source cases needs origin.case")
    if origin["source"] == "derived" and not {"derived_from", "change"} <= set(origin):
        problems.append("origin source derived needs derived_from and change")
    if origin["source"] == "drill" and not {"case", "recording"} <= set(origin):
        problems.append("origin source drill needs case and recording")
    return problems


def case_names(cases_dir: Path | None = None) -> list[str]:
    """Every case directory name of the cases gateway: none may appear in any evidence."""
    from agent.corpus import CASES_DIR, load_case_map

    return sorted(load_case_map(cases_dir or CASES_DIR))


def text_leaks(texts: dict[str, str], causes: list[str], names: list[str]) -> list[str]:
    """Evidence lines that give the label away: a true root cause by its enum name, any case directory
    name, or a split, kind or drill word. tools/convert_lab_recordings.py asks it before a case exists."""
    words = [c for c in causes if c not in PLAIN_WORDS] + list(names) + list(LEAK_WORDS)
    found = []
    for profile, text in texts.items():
        for number, line in enumerate(text.splitlines(), start=1):
            for word in words:
                if re.search(rf"(?<![A-Za-z0-9_-]){re.escape(word)}(?![A-Za-z0-9_-])", line, re.I):
                    found.append(f"{profile}.txt line {number}: {word}")
    return found


def leaks(task: Task, names: list[str]) -> list[str]:
    """text_leaks() of a stored task. The ID and the file names are fixed by the schema and
    _file_problems, so they cannot carry the label."""
    return text_leaks(task.evidence_texts(), task.true_root_causes, names)


def validate(tasks_dir: Path = TASKS_DIR, cases_dir: Path | None = None) -> list[str]:
    """Every problem of every task as '<id>: <problem>'. Empty means all tasks are valid."""
    problems = []
    names = case_names(cases_dir)
    seen: dict[str, str] = {}
    dirs = task_dirs(tasks_dir)
    if not dirs:
        return [f"{Path(tasks_dir).name}: no tasks"]
    for path in dirs:
        try:
            task = load_task(path)
        except TaskError as exc:
            problems.append(str(exc))
            continue
        found = schema_problems(task.data)
        found += _file_problems(task)
        if not found:
            found += _consistency_problems(task)
            found += [f"leak in {leak}" for leak in leaks(task, names)]
        case = task.data.get("origin", {}).get("case") if isinstance(task.data.get("origin"), dict) else None
        if case:
            if case in seen:
                found.append(f"origin.case {case} is also task {seen[case]}")
            seen[case] = task.id
        problems += [f"{path.name}: {p}" for p in found]
    return problems


def composition(tasks: list[Task]) -> dict[str, dict[str, int]]:
    counts = Counter((t.kind, t.split) for t in tasks)
    return {kind: {split: counts[(kind, split)] for split in SPLITS} for kind in KINDS}


def table(tasks: list[Task]) -> str:
    rows = composition(tasks)
    lines = ["| Kind | dev | held-out | Total |", "|---|---|---|---|"]
    for kind, by_split in rows.items():
        lines.append(f"| {kind} | {by_split['dev']} | {by_split['held-out']} | {sum(by_split.values())} |")
    totals = {s: sum(r[s] for r in rows.values()) for s in SPLITS}
    lines.append(f"| all | {totals['dev']} | {totals['held-out']} | {sum(totals.values())} |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate and list the evaluation tasks.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("validate", help="schema, files, consistency and leak test of every task")
    listing = sub.add_parser("list", help="task IDs, one per line")
    listing.add_argument("--split", choices=SPLITS)
    sub.add_parser("table", help="composition of the task set, in counts")
    parser.add_argument("--tasks", type=Path, default=TASKS_DIR)
    args = parser.parse_args(argv)
    if args.command == "validate":
        problems = validate(args.tasks)
        for problem in problems:
            print(f"FAIL {problem}")
        if problems:
            return 1
        print(f"PASS {len(task_dirs(args.tasks))} tasks")
        return 0
    tasks = load_all(args.tasks, getattr(args, "split", None))
    print("\n".join(t.id for t in tasks) if args.command == "list" else table(tasks))
    return 0


if __name__ == "__main__":
    sys.exit(main())
