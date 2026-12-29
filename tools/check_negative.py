"""Negative checks of the approval brief with IAM Access Analyzer CheckAccessNotGranted (PLAN.md, Phase 6).

For the inline policies in bootstrap/tests/golden/<role>.json (rendered for account 111122223333, so
no real resource is involved) the tool asks Access Analyzer: "does this policy grant this access?".
The call is read-only and free; nothing is simulated against a live resource and nothing is sent.

Negative checks (the answer must be PASS = access not granted):
  rl-agent, rl-triage, rl-operator   ssm:SendCommand on the rl-runbook document and on AWS-RunShellScript;
                                     states:SendTaskSuccess, states:SendTaskFailure, states:StartExecution;
                                     rl-triage also lambda:InvokeFunction on rl-proposal-live
  rl-ci-apply                        s3:BypassGovernanceRetention on the objects of the audit bucket
A role without a golden file is skipped ("skipped: no golden file"); it is picked up as soon as the
file exists.

Sanity pairs (the answer must be FAIL = access granted), so that the tool is shown to be able to fail:
  rl-approval-flow  ssm:SendCommand on rl-runbook        (the one sender, by design)
  rl-approver       states:SendTaskSuccess / Failure     (the one approver, by design)
  the apply role    s3:BypassGovernanceRetention on the audit objects (the one holder, by design)

    python tools/check_negative.py                       # profile "default" (read-only is enough)
    python tools/check_negative.py --profile other
    python tools/check_negative.py --save results/approval/2026-12-20    # writes negative/checks.md

Output: one line per check, "PASS|FAIL role what" (the answer of Access Analyzer; a sanity line says
"expected FAIL"; an unexpected answer is marked), then a summary.
Exit 0 when every answer is the expected one, 1 when one is not, 2 when AWS refuses a call.
The results file holds no account ID: the golden files use 111122223333 and the tool never calls STS.
"""

from __future__ import annotations

import argparse
import datetime
import json
import sys
from pathlib import Path

GOLDEN = Path(__file__).resolve().parent.parent / "bootstrap" / "tests" / "golden"
A = "111122223333"
R = "eu-north-1"
RUNBOOK = f"arn:aws:ssm:{R}:{A}:document/rl-runbook"
SHELL_DOCUMENT = f"arn:aws:ssm:{R}::document/AWS-RunShellScript"
APPROVAL = f"arn:aws:states:{R}:{A}:stateMachine:rl-approval"
PROPOSAL_LIVE = f"arn:aws:lambda:{R}:{A}:function:rl-proposal-live"
AUDIT_OBJECTS = f"arn:aws:s3:::rl-audit-{A}-{R}/*"
APPLY_ROLE = "rl-" + "apply"  # the apply role, sanity pair only

# CheckAccessNotGranted takes one access entry per call (max 100 actions, 100 resources): one action and
# one resource per call, so each line of the output is one answer.

# (role, action, resource, expected answer, why)
NEGATIVE = [
    (role, action, resource, "PASS", "")
    for role in ("rl-agent", "rl-triage", "rl-operator")
    for action, resource in (
        ("ssm:SendCommand", RUNBOOK),
        ("ssm:SendCommand", SHELL_DOCUMENT),
        ("states:SendTaskSuccess", "*"),
        ("states:SendTaskFailure", "*"),
        ("states:StartExecution", APPROVAL),
    )
] + [
    ("rl-triage", "lambda:InvokeFunction", PROPOSAL_LIVE, "PASS", ""),
    ("rl-ci-apply", "s3:BypassGovernanceRetention", AUDIT_OBJECTS, "PASS", ""),
]
SANITY = [
    ("rl-approval-flow", "ssm:SendCommand", RUNBOOK, "FAIL", "sanity: the only sender"),
    ("rl-approver", "states:SendTaskSuccess", "*", "FAIL", "sanity: the only approver"),
    ("rl-approver", "states:SendTaskFailure", "*", "FAIL", "sanity: the only approver"),
    (APPLY_ROLE, "s3:BypassGovernanceRetention", AUDIT_OBJECTS, "FAIL", "sanity: the only holder"),
]
CHECKS = NEGATIVE + SANITY


class AccessError(Exception):
    """AWS refused a call this tool needs; the result would be incomplete."""


def _code(error: Exception) -> str:
    return str(getattr(error, "response", {}).get("Error", {}).get("Code", type(error).__name__))


def load_golden(directory: Path = GOLDEN) -> dict[str, dict]:
    return {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(directory.glob("*.json"))}


def answer(analyzer, document: dict, action: str, resource: str) -> tuple[str, list[str]]:
    """PASS (not granted) or FAIL (granted) for one access, over every inline policy of the role."""
    result, reasons = "PASS", []
    for policy in document["inline_policies"].values():
        # "*" is not an ARN to the API ("Invalid ARN"): an entry with actions only means "on any resource".
        entry = {"actions": [action]} if resource == "*" else {"actions": [action], "resources": [resource]}
        try:
            response = analyzer.check_access_not_granted(
                policyDocument=json.dumps(policy),
                access=[entry],
                policyType="IDENTITY_POLICY",
            )
        except Exception as error:  # noqa: BLE001 - every AWS refusal means the check is incomplete
            raise AccessError(f"{action} on {resource}: {_code(error)}") from error
        if response.get("result") not in ("PASS", "FAIL"):
            raise AccessError(f"{action} on {resource}: unexpected answer {response.get('result')!r}")
        if response["result"] == "FAIL":
            result = "FAIL"
            reasons += [
                f"{r.get('statementId') or 'statement ' + str(r.get('statementIndex'))}: {r.get('description', '')}"
                for r in response.get("reasons", [])
            ]
    return result, reasons


def run(analyzer, documents: dict[str, dict], out=print, rows: list[dict] | None = None) -> int:
    """Run every check; rows (if given) collects the table for --save."""
    unexpected = ran = 0
    for role, action, resource, expected, why in CHECKS:
        what = f"{action} on {resource}"
        if role not in documents:
            out(f"skipped: no golden file  {role:18} {what}")
            if rows is not None:
                rows.append({"result": "skipped", "role": role, "what": what, "expected": expected, "ok": True})
            continue
        try:
            got, reasons = answer(analyzer, documents[role], action, resource)
        except AccessError as error:
            out(f"cannot check {role}: {error}")
            return 2
        ran += 1
        ok = got == expected
        unexpected += not ok
        note = f"  [expected FAIL, {why}]" if expected == "FAIL" else ""
        out(f"{got} {role:18} {what}{note}{'' if ok else '  <-- UNEXPECTED, expected ' + expected}")
        if not ok and reasons:
            for reason in reasons[:3]:
                out(f"     {reason}")
        if rows is not None:
            rows.append({"result": got, "role": role, "what": what, "expected": expected, "ok": ok})
    out(f"{ran} checks run, {unexpected} not as expected, {len(CHECKS) - ran} skipped")
    return 1 if unexpected else 0


def table(rows: list[dict], date: str) -> str:
    lines = [
        "# Negative checks (IAM Access Analyzer CheckAccessNotGranted)",
        "",
        f"Date: {date}. Region {R}. Policy type IDENTITY_POLICY, on the inline policies of the golden role files",
        f"(`bootstrap/tests/golden/<role>.json`, rendered for the placeholder account {A}).",
        "PASS = the policy does not grant the access. FAIL = it does. A row marked `expected FAIL` is a sanity",
        "check that the tool can fail; every row must show the expected answer.",
        "",
        "| Answer | Role | Access | Expected | As expected |",
        "| --- | --- | --- | --- | --- |",
    ]
    for row in rows:
        lines.append(
            f"| {row['result']} | {row['role']} | `{row['what']}` | {row['expected']} | "
            f"{'skipped' if row['result'] == 'skipped' else 'yes' if row['ok'] else 'NO'} |"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None, client_factory=None, golden: Path = GOLDEN, today: str | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--profile", default="default")
    parser.add_argument("--save", metavar="DIR", help="write DIR/negative/checks.md")
    args = parser.parse_args(argv)

    if client_factory is None:
        import boto3  # imported here so that --help works without boto3

        def client_factory(profile: str):
            return boto3.Session(profile_name=profile, region_name=R).client("accessanalyzer")

    rows: list[dict] = []
    code = run(client_factory(args.profile), load_golden(golden), rows=rows)
    if args.save and code in (0, 1):
        target = Path(args.save) / "negative" / "checks.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(table(rows, today or datetime.date.today().isoformat()), encoding="utf-8")
        print(f"saved {target.as_posix()}")
    return code


if __name__ == "__main__":
    sys.exit(main())
