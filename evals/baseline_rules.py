"""Baseline for the evaluation: ordered regex rules over the same prepared evidence the model reads.

Written after the cases, by reading them (Brief 5, Phase 3), to show what pattern rules can do on
this corpus. A rule answers when all its probes hit, each cause with its confirming signal (C2):
a bad release needs a new ReplicaSet, less than a day old, with no ready pod. When rules of two
causes hit, the answer is `unknown`: schema 2 names one cause, and two causes need a person (T3).
`none` only when no trouble probe hits, `unknown` otherwise; a collection error in backup_status
is trouble, because it hides the evidence, and so is an alert that is active in the evidence
(Watchdog always is). Every evidence result in which a rule matched a line becomes one of its
evidence IDs (schema 2; Brief 5 cited the line numbers).

    python -m evals.baseline_rules [--case ID] [--held-out]    # the dev cases without --held-out
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path

from agent.corpus import CASES_DIR, load_case
from evals.split import is_dev
from rl_common import policy

STALE_DAYS = 2  # a daily backup older than this is stale


def grep(profile: str, pattern: str):
    rx = re.compile(pattern)
    return lambda ev: (profile, [line for line in ev[profile].text.split("\n") if rx.search(line)])


def stale_backup(ev):
    """The newest object of the sorted S3 listing, if it is older than STALE_DAYS at collection time."""
    text = ev["backup_status"].text
    collected = re.search(r"collected_at=(\d{4}-\d\d-\d\d)", text)
    dumps = [line for line in text.split("\n") if re.match(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d +\d+ +\S+\.dump$", line)]
    if collected and dumps and (date.fromisoformat(collected[1]) - date.fromisoformat(dumps[-1][:10])).days > STALE_DAYS:
        return "backup_status", [dumps[-1]]
    return "backup_status", []


# `flux get kustomizations` of the generated cases; KIND,NAME,READY of the lab's recordings.
FLUX_NOT_READY = grep("k8s_release", r"main@sha1:[0-9a-f]{40}\s+False\s+False\s|^Kustomization\s+\S+\s+False\s*$")


def new_rs_not_ready(ev):
    """A ReplicaSet that wants pods, has none ready and is less than a day old. `kubectl get rs -o wide` of
    the generated cases shows the age (no days: s, m, h only); the recordings' columns are
    NAME,CREATED,DESIRED,READY,IMAGE (tools/convert_lab_recordings.py), READY <none> when it is zero."""
    text = ev["k8s_release"].text
    at = re.search(r"collected_at=(\S+Z)", text)
    lines = []
    for line in text.split("\n"):
        row = re.match(r"\S+\s+(\d{4}-\d\d-\d\dT[\d:]{8}Z)\s+[1-9]\d*\s+(?:0|<none>)\s+\S+\s*$", line)
        new = row and at and datetime.fromisoformat(at[1]) - datetime.fromisoformat(row[1]) < timedelta(days=1)
        if new or re.match(r"\S+\s+[1-9]\d*\s+\d+\s+0\s+[0-9hms]+\s", line):
            lines.append(line)
    return "k8s_release", lines


RULES = [
    ("disk_full_deleted_open", [grep("node_disk", r"\s(?:9[5-9]|100)%\s+/"), grep("node_disk", r"\s\d{10,}\s+0\s+\d+\s+/\S+ \(deleted\)")]),
    ("oom_kill", [grep("node_kernel", r"(?i)out of memory: Killed process")]),
    ("bad_release_config", [grep("k8s_workload", r"CreateContainerConfigError|CrashLoopBackOff"), FLUX_NOT_READY, new_rs_not_ready]),
    ("backup_stale", [stale_backup]),
]
TROUBLE = [
    grep("node_disk", r"\s(?:9\d|100)%\s+/"),
    grep("node_kernel", r"(?i)out of memory"),
    grep("k8s_workload", r"CrashLoopBackOff|CreateContainerConfigError|OOMKilled|Evicted|DiskPressure\s+True"),
    FLUX_NOT_READY,
    grep("backup_status", r"^(?:Error from server|An error occurred)"),
    grep("k8s_release", r'^\{"alert":"(?!Watchdog")[^"]+","state":"[a-z]+","since":'),
]


def _answer(cause: str, hits: list[tuple[str, list[str]]], ev) -> dict:
    """A raw report_triage input, as the model would send it: no schema_version, no alert."""
    ids: list[str] = []
    for tool, lines in hits:
        if lines and ev[tool].evidence_id not in ids:
            ids.append(ev[tool].evidence_id)
    return {"root_cause": cause, "confidence": 1.0, "evidence_ids": ids, "action_class": policy.ALLOWED[cause],
            "runbook_step": None, "revert_commit": None, "summary": f"baseline rule: {cause}"}


def triage(case_dir: Path) -> dict:
    ev = load_case(case_dir)
    matched = []
    for cause, probes in RULES:
        hits = [probe(ev) for probe in probes]
        if all(lines for _, lines in hits):
            matched.append((cause, hits))
    if len(matched) == 1:
        return _answer(*matched[0], ev)
    if matched:
        return _answer("unknown", [hit for _, hits in matched for hit in hits], ev)
    trouble = [probe(ev) for probe in TROUBLE]
    return _answer("unknown", trouble, ev) if any(lines for _, lines in trouble) else _answer("none", [], ev)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the baseline rules.")
    parser.add_argument("--case", help="one case ID (default: every dev case)")
    parser.add_argument("--held-out", action="store_true", help="the held-out cases too (CLAUDE.md, evaluation rules)")
    args = parser.parse_args(argv)
    cases = [CASES_DIR / args.case] if args.case else sorted(p for p in CASES_DIR.iterdir() if p.is_dir())
    if args.case and not args.held_out and not is_dev(cases[0]):
        parser.error(f"{args.case} is not a dev case: pass --held-out")
    cases = [c for c in cases if args.held_out or is_dev(c)]
    print(json.dumps({c.name: triage(c) for c in cases}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
