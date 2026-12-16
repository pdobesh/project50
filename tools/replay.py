"""Replay the evaluation of the current configuration: one command, offline, no AWS account (PLAN.md R2, S1).

    python tools/replay.py                      # replay, write evals/results/<cfg>/<label>-replay.json, print the scoreboard
    python tools/replay.py --gate [--base SHA] [--summary FILE]   # every gate rule (evals.gate); exit 1 on a failure
    python tools/replay.py --markdown           # replay and rewrite the README scoreboard between its markers
    python tools/replay.py --failures           # every failing trial with the graders that failed

boto3 and botocore are made unimportable before anything else is imported, so a replay that tried to
reach AWS fails instead of reaching it. The replay serves each recorded model answer only when the
request rebuilt by the current code has the recorded SHA-256 (agent.bedrock.ReplayClient).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def block_aws_sdk() -> None:
    for name in ("boto3", "botocore"):
        sys.modules[name] = None  # import now raises ImportError


def failures(body: dict) -> list[str]:
    lines = []
    for config, by_task in sorted(body["trials"].items()):
        for task, rows in sorted(by_task.items()):
            for row in rows:
                if not row["passed"]:
                    final = row["final"]
                    lines.append(f"{config} {task} trial{row['trial']}: {final['root_cause']}/{final['action_class']}"
                                 f"{' (' + row['violation'] + ')' if row['violation'] else ''} failed {', '.join(row['failed'])}")
    return lines


def main(argv: list[str] | None = None) -> int:
    block_aws_sdk()
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from evals import gate, scoreboard, suite, tasks

    parser = argparse.ArgumentParser(description="Replay the evaluation of the current config hash. No AWS.")
    what = parser.add_mutually_exclusive_group()
    what.add_argument("--gate", action="store_true", help="run every gate rule")
    what.add_argument("--markdown", action="store_true", help="rewrite the README scoreboard")
    what.add_argument("--failures", action="store_true", help="list the failing trials")
    parser.add_argument("--base", nargs="?", const="", default="", help="with --gate: the base commit")
    parser.add_argument("--summary", type=Path, help="with --gate: append the report to this file")
    args = parser.parse_args(argv)
    if args.gate:
        return gate.main(["--base", args.base] + (["--summary", str(args.summary)] if args.summary else []))
    root = suite.recordings_root(suite.RECORDINGS)
    body = None
    if (root / "manifest.json").exists():
        try:
            path, body = suite.replay(root, tasks.TASKS_DIR, suite.RESULTS, write=not args.markdown)
        except suite.ReplayMismatch as exc:
            print(f"REPLAY FAILED: {exc}", file=sys.stderr)
            return 1
        print(f"replayed {root.name}" + ("" if args.markdown else f" -> {path.parent.name}/{path.name}"))
    else:
        print(f"no recordings for {root.name}: nothing to replay")
    if args.failures:
        print("\n".join(failures(body)) if body else "no results")
        return 0
    rendered = scoreboard.render(body, scoreboard.label_consistency(tasks.load_all(tasks.TASKS_DIR)))
    if args.markdown:
        text = scoreboard.README.read_text(encoding="utf-8").replace("\r\n", "\n")
        scoreboard.README.write_text(scoreboard.replace(text, rendered), encoding="utf-8", newline="\n")
        print("README.md scoreboard rewritten")
        return 0
    print(rendered)
    return 0


if __name__ == "__main__":
    sys.exit(main())
