"""Label the tasks twice, blind, and reconcile the two rounds (PLAN.md L1, L2, Phase 2).

    python tools/label.py round1 [--tasks c001 ...] [--split dev]   # the owner labels every task once
    python tools/label.py round2                                     # again, at least 20 hours later
    python tools/label.py reconcile                                  # compare, decide, write task.yaml
    python tools/label.py status                                     # counts only, no label values

The owner's work, interactive. Each round shows only what the model gets: the alert name and the five
evidence texts, prepared exactly as the tools return them (agent.corpus.load_case). Never the task
ID, task.yaml, a tag, the origin or an earlier label. Tasks come in a new random order every round.
An answer is written to evals/labels/round<n>.jsonl at once, so a round can stop and continue.

round2 refuses to start less than 20 hours after the last answer of round 1 and never prints round 1.
reconcile prints both rounds, asks for the final value and a reason wherever they differ or the final
value changes task.yaml, writes evals/labels/disagreements.md and puts the final labels into the
task files (true_root_causes, allowed_action_classes, labels.round1_agrees_with_round2).

A model may label instead of the owner (owner's decision of 2026-12-23): `export --round N --dir D`
writes the tasks of a round as numbered text files with the same content and no ID (the key goes next
to the folder, not into it), a labeller that sees only that folder writes `answers.json` there, and
`import --round N --dir D --by NAME` checks and stores the answers with `by`. Each round then needs its
own labeller that has not seen the other's folder; the 20 hours do not apply, they are there for one
person's memory. `reconcile --models` asks nothing. The cause both rounds name is final if it is also
the one in task.yaml. Otherwise a third blind labeller (round 3, imported the same way) decides, and
without one the task becomes `unknown`: an unsure labeller does not guess. The action class is not a
judgement then, it follows from the cause by the policy table (rl_common/policy.py).

Everything written here is public: the label files hold enum values, times and the reasons typed in
reconcile. Type no secret, name or address into a reason.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import secrets
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.corpus import CASES_DIR, load_case  # noqa: E402
from evals.tasks import EVIDENCE, SPLITS, TASK_FILE, TASKS_DIR, Task, load_all, validate  # noqa: E402
from rl_common import policy  # noqa: E402
from rl_common.evidence import PROFILES  # noqa: E402
from rl_common.schema import ACTION_CLASSES, ROOT_CAUSES  # noqa: E402
from tools import migrate_brief5_cases as migrate  # noqa: E402

LABELS_DIR = ROOT / "evals" / "labels"
DISAGREEMENTS = "disagreements.md"
MIN_GAP = timedelta(hours=20)
FIELDS = ("true_root_causes", "allowed_action_classes")
CHOICES = {"true_root_causes": tuple(ROOT_CAUSES), "allowed_action_classes": tuple(ACTION_CLASSES)}
QUESTIONS = {
    "true_root_causes": "Root cause(s) that explain the alert",
    "allowed_action_classes": "Action class(es) that are acceptable",
}
ANSWERS = "answers.json"
LINE = {f: re.compile(rf"^{f}: \[[^\]\n]*\]$", re.M) for f in FIELDS}
AGREES = re.compile(r"^  round1_agrees_with_round2: (null|true|false)$", re.M)


class LabelError(Exception):
    """A round cannot start, or the label files do not fit together."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(stamp: str) -> datetime:
    return datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def round_file(n: int, labels_dir: Path = LABELS_DIR) -> Path:
    return Path(labels_dir) / f"round{n}.jsonl"


def read_round(n: int, labels_dir: Path = LABELS_DIR) -> list[dict]:
    path = round_file(n, labels_dir)
    if not path.exists():
        return []
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    seen = [r["task"] for r in rows]
    if len(seen) != len(set(seen)):
        raise LabelError(f"{path.name} labels a task twice")
    return rows


def show(task: Task, position: int, total: int) -> str:
    """What the labeller sees: the alert and the prepared evidence. No ID, no task.yaml."""
    evidence = load_case(task.path / EVIDENCE)
    parts = [f"=== Task {position} of {total} ===", f"Alert: {task.alert}", ""]
    for profile in PROFILES:
        parts += [f"--- {profile} ---", evidence[profile].text.rstrip("\n"), ""]
    return "\n".join(parts)


def _menu(field: str) -> str:
    return "  ".join(f"{i}={name}" for i, name in enumerate(CHOICES[field], start=1))


def parse_choice(field: str, answer: str) -> list[str] | None:
    """'1, 3' or 'oom_kill disk_full' -> the sorted names; None if anything is not a valid choice."""
    names = []
    for token in re.split(r"[,\s]+", answer.strip()):
        if not token:
            continue
        if token.isdigit() and 1 <= int(token) <= len(CHOICES[field]):
            names.append(CHOICES[field][int(token) - 1])
        elif token in CHOICES[field]:
            names.append(token)
        else:
            return None
    return sorted(set(names)) or None


def ask_choice(field: str, ask, say, prompt: str | None = None) -> list[str]:
    while True:
        say(f"{prompt or QUESTIONS[field]}: {_menu(field)}")
        chosen = parse_choice(field, ask("> "))
        if chosen is not None:
            return chosen
        say("Not a valid choice. Give one or more numbers or names, separated by commas.")


def _select(tasks_dir: Path, ids: list[str] | None, split: str | None) -> list[Task]:
    tasks = load_all(tasks_dir, split)
    if ids:
        missing = sorted(set(ids) - {t.id for t in tasks})
        if missing:
            raise LabelError(f"no such task: {', '.join(missing)}")
        tasks = [t for t in tasks if t.id in ids]
    return tasks


def label_round(n: int, tasks: list[Task], ask=input, say=print, now=_now, rng: random.Random | None = None,
                labels_dir: Path = LABELS_DIR) -> int:
    """Label every task of `tasks` not yet in round n, in random order. Returns the number labelled now."""
    done = {r["task"] for r in read_round(n, labels_dir)}
    todo = [t for t in tasks if t.id not in done]
    (rng or random.Random(secrets.randbits(64))).shuffle(todo)
    path = round_file(n, labels_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    say(f"Round {n}: {len(todo)} task(s) to label, {len(done)} already labelled.")
    for i, task in enumerate(todo, start=1):
        say(show(task, len(done) + i, len(done) + len(todo)))
        row = {"task": task.id, "round": n}
        for field in FIELDS:
            row[field] = ask_choice(field, ask, say)
        row["at"] = _stamp(now())
        with path.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    return len(todo)


def round1(tasks: list[Task], **kwargs) -> int:
    return label_round(1, tasks, **kwargs)


def round2(tasks_dir: Path = TASKS_DIR, now=_now, labels_dir: Path = LABELS_DIR, **kwargs) -> int:
    """Round 2 over the tasks of round 1. Reads round 1 only for its task IDs and times."""
    first = read_round(1, labels_dir)
    if not first:
        raise LabelError("round 1 has no labels yet: python tools/label.py round1")
    ready = max(_parse(r["at"]) for r in first) + MIN_GAP
    if now() < ready:
        raise LabelError(f"round 2 starts at {_stamp(ready)} at the earliest (20 hours after the last label of round 1)")
    ids = {r["task"] for r in first}
    tasks = [t for t in load_all(tasks_dir) if t.id in ids]
    if len(tasks) != len(ids):
        raise LabelError("round 1 labels a task that evals/tasks/ no longer has")
    return label_round(2, tasks, now=now, labels_dir=labels_dir, **kwargs)


def _key_file(out_dir: Path) -> Path:
    return Path(out_dir).parent / (Path(out_dir).name + ".key.json")


def export_round(n: int, tasks: list[Task], out_dir: Path, rng: random.Random | None = None,
                 labels_dir: Path = LABELS_DIR) -> int:
    """The tasks of round n not yet labelled, as task-NN.txt in a new folder. Returns their number."""
    out_dir = Path(out_dir)
    if out_dir.exists() or _key_file(out_dir).exists():
        raise LabelError(f"{out_dir.name} or its key exists already; export into a new folder")
    done = {r["task"] for r in read_round(n, labels_dir)}
    todo = [t for t in tasks if t.id not in done]
    (rng or random.Random(secrets.randbits(64))).shuffle(todo)
    out_dir.mkdir(parents=True)
    key = {}
    for i, task in enumerate(todo, start=1):
        name = f"task-{i:02d}"
        key[name] = task.id
        (out_dir / f"{name}.txt").write_text(show(task, i, len(todo)), encoding="utf-8", newline="\n")
    _key_file(out_dir).write_text(json.dumps(key, indent=1) + "\n", encoding="utf-8", newline="\n")
    return len(todo)


def import_round(n: int, out_dir: Path, by: str, now=_now, labels_dir: Path = LABELS_DIR) -> int:
    """Store answers.json of an exported folder as round n. All of it or nothing."""
    out_dir = Path(out_dir)
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", by):
        raise LabelError("--by is a short lower-case name, for example model-a")
    key = json.loads(_key_file(out_dir).read_text(encoding="utf-8"))
    answers = json.loads((out_dir / ANSWERS).read_text(encoding="utf-8"))
    if set(answers) != set(key):
        raise LabelError(f"{ANSWERS} must answer exactly the {len(key)} exported tasks")
    for other in {1, 2, 3} - {n}:
        if any(r.get("by") == by for r in read_round(other, labels_dir)):
            raise LabelError(f"{by} already labelled round {other}; another round needs another labeller")
    done = {r["task"] for r in read_round(n, labels_dir)}
    if done & set(key.values()):
        raise LabelError(f"round {n} already labels some of these tasks")
    rows = []
    for name in sorted(key):
        row = {"task": key[name], "round": n, "by": by, "at": _stamp(now())}
        for field in FIELDS:
            value = answers[name].get(field) if isinstance(answers[name], dict) else None
            chosen = parse_choice(field, " ".join(value)) if isinstance(value, list) and all(
                isinstance(v, str) for v in value) else None
            if chosen is None:
                raise LabelError(f"{name}: {field} is not a list of valid names")
            row[field] = chosen
        rows.append(row)
    path = round_file(n, labels_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as f:
        f.writelines(json.dumps(row, sort_keys=True) + "\n" for row in rows)
    return len(rows)


def _fmt(values: list[str]) -> str:
    return ", ".join(values)


def set_labels(text: str, final: dict, agrees: bool) -> str:
    """task.yaml with new label lines; the rest of the file unchanged."""
    for field in FIELDS:
        if len(LINE[field].findall(text)) != 1:
            raise LabelError(f"cannot find one '{field}: [...]' line; edit this task by hand")
        text = LINE[field].sub(f"{field}: [{_fmt(final[field])}]", text)
    if len(AGREES.findall(text)) != 1:
        raise LabelError("cannot find one 'round1_agrees_with_round2:' line; edit this task by hand")
    return AGREES.sub(f"  round1_agrees_with_round2: {'true' if agrees else 'false'}", text)


def _decide(one: dict, two: dict, three: dict | None, data: dict) -> tuple[dict, str]:
    """The final labels of a task labelled by models, and why this cause."""
    cause = FIELDS[0]
    if sorted(one[cause]) == sorted(two[cause]) == sorted(data[cause]):
        causes, why = sorted(one[cause]), "both rounds and the task file agree"
    elif three:
        causes, why = sorted(three[cause]), "decided by the third blind labeller"
    else:
        causes, why = ["unknown"], "no agreement and no third labeller: not sure means unknown"
    return {cause: causes, FIELDS[1]: sorted({policy.ALLOWED[c] for c in causes})}, why


def _case(task: Task, cases_dir: Path) -> tuple[dict, dict] | None:
    """(expected.json, meta.json) of the case a task comes from."""
    name = task.data["origin"].get("case")
    if not name:
        return None
    directory = Path(cases_dir) / name
    return tuple(json.loads((directory / f).read_text(encoding="utf-8")) for f in ("expected.json", "meta.json"))


def _handed_over(task: Task, causes: list[str], cases_dir: Path) -> bool:
    case = _case(task, cases_dir)
    if case is None:
        return False
    expected, meta = case
    made_as = migrate.kind_of(meta, [expected["root_cause"]])
    return migrate.handed_over(made_as, expected["root_cause"], causes)


def reconcile(tasks_dir: Path = TASKS_DIR, labels_dir: Path = LABELS_DIR, ask=input, say=print, now=_now,
              models: bool = False, cases_dir: Path = CASES_DIR) -> int:
    """Final labels for every task labelled in both rounds. Returns the number of rows in the table."""
    first = {r["task"]: r for r in read_round(1, labels_dir)}
    second = {r["task"]: r for r in read_round(2, labels_dir)}
    if not first or set(first) != set(second):
        raise LabelError(f"round 1 has {len(first)} task(s), round 2 {len(second)}; both rounds must label the same tasks")
    third = {r["task"]: r for r in read_round(3, labels_dir)}
    by_id = {t.id: t for t in load_all(tasks_dir)}
    rows, updates = [], {}
    for task_id in sorted(first):
        task = by_id[task_id]
        agrees = all(sorted(first[task_id][f]) == sorted(second[task_id][f]) for f in FIELDS)
        final = {}
        if models:
            final, why = _decide(first[task_id], second[task_id], third.get(task_id), task.data)
        for field in FIELDS:
            one, two, before = sorted(first[task_id][field]), sorted(second[task_id][field]), sorted(task.data[field])
            # The actions of a task that is handed over do not follow from its cause; nothing to ask.
            over = field == FIELDS[1] and _handed_over(task, final[FIELDS[0]], cases_dir)
            if over:
                final[field] = ["escalate"]
            if models:
                if not one == two == before == final[field]:
                    rows.append((task_id, field, one, two, before, final[field],
                                 why if field == FIELDS[0] else
                                 "handed over to a person" if over else "follows from the cause by the policy table"))
                continue
            if over:
                if not one == two == before == final[field]:
                    rows.append((task_id, field, one, two, before, final[field], "handed over to a person"))
                continue
            if one == two and one == before:
                final[field] = one
                continue
            say(f"{task_id} {field}: round 1 [{_fmt(one)}], round 2 [{_fmt(two)}], task.yaml [{_fmt(before)}]")
            final[field] = one if one == two else ask_choice(field, ask, say, "Final value")
            reason = ""
            while not reason:
                reason = ask("Reason (public, one line): ").strip().replace("|", "/")
            rows.append((task_id, field, one, two, before, final[field], reason))
        updates[task_id] = (final, agrees)
    _write_tasks(by_id, updates, tasks_dir, cases_dir)
    if models:
        over = len({t for t, _, a, b, _, d, _ in rows if a == b != d})
        intro = [f"Written by `tools/label.py reconcile --models` on {_stamp(now())}. Models made the labels, no person checked",
                 "them. A row is a field where round 1, round 2, the task file before and the final value are not all the",
                 f"same. On {over} task(s) the final label overrules what both rounds said. Tasks: "]
    else:
        intro = [f"Written by `tools/label.py reconcile` on {_stamp(now())}. A row is a field where round 1 and round 2",
                 "differ, or where the final value changed the task file. Tasks: "]
    table = ["# Label disagreements", "", *intro[:-1], intro[-1] +
             f"{len(updates)}; both rounds agree on {sum(a for _, a in updates.values())} of {len(updates)}.", "",
             "| Task | Field | Round 1 | Round 2 | Before | Final | Reason |", "|---|---|---|---|---|---|---|"]
    table += [f"| {t} | {f} | {_fmt(a)} | {_fmt(b)} | {_fmt(c)} | {_fmt(d)} | {r} |" for t, f, a, b, c, d, r in rows]
    (Path(labels_dir) / DISAGREEMENTS).write_text("\n".join(table) + "\n", encoding="utf-8", newline="\n")
    say(f"{len(rows)} row(s) in {DISAGREEMENTS}; {len(updates)} task file(s) updated")
    return len(rows)


def _write_tasks(by_id: dict[str, Task], updates: dict, tasks_dir: Path, cases_dir: Path) -> None:
    """Write every task file, then validate; on any problem put every file back as it was."""
    before = {i: (by_id[i].path / TASK_FILE).read_text(encoding="utf-8") for i in updates}
    new = {i: set_labels(before[i], final, agrees) for i, (final, agrees) in updates.items()}
    for i, (final, agrees) in updates.items():
        # A task that is handed over changes its kind, tags and must_not: the generator writes it again,
        # so tools/migrate_brief5_cases.py --check agrees with what is written here.
        if _handed_over(by_id[i], final[FIELDS[0]], cases_dir):
            expected, meta = _case(by_id[i], cases_dir)
            origin = by_id[i].data["origin"]
            new[i] = migrate.task_yaml(i, origin["case"], by_id[i].alert, expected, meta,
                                       {**final, "agrees": agrees}, origin.get("derived_from"))
    for i, text in new.items():
        (by_id[i].path / TASK_FILE).write_text(text, encoding="utf-8", newline="\n")
    problems = validate(tasks_dir)
    if problems:
        for i, text in before.items():
            (by_id[i].path / TASK_FILE).write_text(text, encoding="utf-8", newline="\n")
        raise LabelError(f"the final labels make {len(problems)} task problem(s), nothing written; first: {problems[0]}")


def status(tasks_dir: Path = TASKS_DIR, labels_dir: Path = LABELS_DIR, now=_now) -> str:
    total = len(load_all(tasks_dir))
    first, second = read_round(1, labels_dir), read_round(2, labels_dir)
    lines = [f"round 1: {len(first)} of {total} tasks labelled", f"round 2: {len(second)} of {len(first)} tasks labelled"]
    if first:
        ready = max(_parse(r["at"]) for r in first) + MIN_GAP
        lines.append(f"round 2 may start: {'now' if now() >= ready else _stamp(ready)}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Label the tasks twice, blind, and reconcile.")
    parser.add_argument("command", choices=["round1", "round2", "reconcile", "status", "export", "import"])
    parser.add_argument("--tasks", nargs="+", metavar="ID", help="round1 only: these tasks")
    parser.add_argument("--split", choices=SPLITS, help="round1 only: one split")
    parser.add_argument("--round", type=int, choices=[1, 2, 3], help="export, import: the round")
    parser.add_argument("--dir", type=Path, help="export, import: the folder of the exported tasks")
    parser.add_argument("--by", help="import: the labeller's name")
    parser.add_argument("--models", action="store_true", help="reconcile: rounds labelled by models, ask nothing")
    args = parser.parse_args(argv)
    try:
        if args.command == "round1":
            round1(_select(TASKS_DIR, args.tasks, args.split), labels_dir=LABELS_DIR)
        elif args.command == "round2":
            round2(TASKS_DIR, labels_dir=LABELS_DIR)
        elif args.command == "reconcile":
            reconcile(TASKS_DIR, LABELS_DIR, models=args.models)
        elif args.command in ("export", "import"):
            if not args.round or not args.dir or (args.command == "import" and not args.by):
                raise LabelError("export needs --round and --dir; import also --by")
            if args.command == "export":
                first = {r["task"] for r in read_round(1, LABELS_DIR)}
                tasks = [t for t in load_all(TASKS_DIR) if args.round != 2 or t.id in first]
                print(f"{export_round(args.round, tasks, args.dir)} task(s) exported")
            else:
                print(f"{import_round(args.round, args.dir, args.by)} answer(s) stored")
        else:
            print(status(TASKS_DIR, LABELS_DIR))
    except LabelError as exc:
        print(f"label: {exc}", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nstopped; the answers given so far are saved", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
