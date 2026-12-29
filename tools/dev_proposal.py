"""Print the name and the input of a hand-made dev execution of rl-approval (PLAN.md, Phase 6 run 6; docs/runs.md).

    python tools/dev_proposal.py c001 --input-file dev-input.json     # prints the execution name
    python tools/dev_proposal.py c011 --input-file dev-input.json --epoch 1766224800

No AWS is used. The owner starts the execution with the name and the file this prints
(`aws stepfunctions start-execution --name <name> --input file://dev-input.json`). It is the way
to a dev proposal when the agent of Brief 7 cannot call submit_proposal on the cases gateway.
A hand-made start skips the function rl-proposal-dev, so the workflow's Validate checks everything
itself: schema 2, the change request rules, the evidence IDs against the case index, and that the
name matches the proposal and the start time (the 10-minute bucket of rl_common.proposal).

The proposal is built from one case (cases/case_map.yaml, cases/<case>/expected.json): the alert of
the map, the root cause and its one allowed runbook step, the evidence ID of the case file that
shows the cause (backup_status for backup_stale, node_disk for disk_full_deleted_open), confidence
0.9 and a fixed summary. The origin in the input is dev. Validate takes the origin from the
execution input, because it cannot see which function started the execution; the control is that
only the owner and rl-proposal-fn may start executions (IAM).

Start the execution within the same 10-minute bucket, or the next one: the name is then still valid.
Run it again if more time has passed.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from rl_common import evidence, runbook  # noqa: E402
from rl_common import proposal as rules  # noqa: E402

CASES_DIR = REPO / "cases"
PROFILE_FOR_CAUSE = {"backup_stale": "backup_status", "disk_full_deleted_open": "node_disk"}
CONFIDENCE = 0.9


class ProposalError(Exception):
    """The case cannot make a runbook change request."""


def build(number: str, epoch: float, cases_dir: Path = CASES_DIR, case_map: Path | None = None) -> tuple[str, dict]:
    """(execution name, execution input) for a case number such as c001."""
    from agent.corpus import CaseMapError, load_case_map  # PyYAML is imported inside

    try:
        entries = load_case_map(cases_dir, case_map)
    except CaseMapError as exc:
        raise ProposalError(str(exc)) from None
    entry = next((e for e in entries.values() if e.number == number), None)
    if entry is None:
        raise ProposalError(f"no case {number} in the case map")
    expected = json.loads((Path(cases_dir) / entry.case / "expected.json").read_text(encoding="utf-8"))
    cause = expected.get("root_cause")
    step = runbook.allowed_step(cause)
    profile = PROFILE_FOR_CAUSE.get(cause)
    if expected.get("action_class") != "runbook_step" or step is None or profile is None:
        raise ProposalError(f"case {number} ({cause}) does not lead to a runbook step")
    text = (Path(cases_dir) / entry.case / f"{profile}.txt").read_bytes().decode("utf-8")
    p = {
        "schema_version": 2,
        "alert": entry.alert,
        "root_cause": cause,
        "confidence": CONFIDENCE,
        "evidence_ids": [evidence.prepare(text).evidence_id],
        "action_class": "runbook_step",
        "runbook_step": step,
        "revert_commit": None,
        "summary": f"Hand-made dev proposal for the approval runs (no agent): case {number}, evidence {profile}.",
    }
    problems = rules.schema_problems(p) or rules.change_request_problems(p)
    if problems:
        raise ProposalError("; ".join(problems))
    return rules.execution_name("dev", p, epoch), {"origin": "dev", "proposal": p}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("case", help="a case number from cases/case_map.yaml, e.g. c001 (backup) or c011 (disk)")
    parser.add_argument("--input-file", type=Path, required=True, help="where to write the execution input (JSON)")
    parser.add_argument("--epoch", type=float, default=None, help="the start time, for tests (default: now)")
    args = parser.parse_args(argv)
    try:
        name, body = build(args.case, time.time() if args.epoch is None else args.epoch)
    except ProposalError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    args.input_file.write_text(json.dumps(body, sort_keys=True, separators=(",", ":")), encoding="utf-8", newline="\n")
    print(name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
