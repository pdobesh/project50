"""Put the agent into quarantine and take it out again (Phase 8, SHOULD, decision Q1).

    python -m tools.agent_quarantine on  --profile rl-breakglass [--record]
    python -m tools.agent_quarantine off --profile rl-breakglass [--record]
    python -m tools.agent_quarantine status --profile rl-breakglass

Owner only (decision SF2). The profile must be named on the command line, so the deny rule on that
name in .claude/settings.json always applies, and it must be the role session of `rl-breakglass`:
the tool checks the caller's identity before any change. `on` attaches the managed policy
`/rl/rl-quarantine` (a Deny on model and gateway calls, nothing about logs, traces or metrics) to
the agent role `rl-agent` (a constant, there is no option for another role); `off` detaches it.
Besides the tool, IAM is the boundary: rl-breakglass is allowed nothing else (infra/drills/breakglass.tf).

After each change the tool reads the attachments back and fails unless they are what it set. IAM
changes take a few seconds to reach every service, so "attached" is not "the agent already fails":
for the record, read the times of the first failed calls from the agent's log afterwards and add them:
`python -m tools.agent_quarantine times --record-file <record> --first-model-failure-at <ISO UTC>
--first-gateway-failure-at <ISO UTC>`. The record then holds the seconds from `on`. (`on --record`
accepts the same two options for a case where the times are already known.) `times` needs no AWS.

    results/quarantine/<UTC>.json   (--record)
    {"action": "on", "at": "...", "quarantine_attached_after": true,
     "seconds_to_first_model_failure": 6.2, "seconds_to_first_gateway_failure": 7.9, "note": "..."}

The record holds no account ID and no ARN of its own; the free-text note is scrubbed, but write no ARN in it. After `off`, run the identity check of Brief 6: the agent
must work again.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from tools import canary_sweep as cs

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results" / "quarantine"
PROFILE = "rl-breakglass"
POLICY_NAME = "rl-quarantine"
POLICY_PATH = "/rl/"
AGENT_ROLE = "rl-agent"
ROLE_NAME = re.compile(r"[A-Za-z0-9+=,.@_-]+")


class QuarantineError(Exception):
    pass


def utc(text: str) -> datetime:
    value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if value.tzinfo is None:
        raise QuarantineError(f"{text!r} has no time zone: give a UTC time such as 2026-12-17T10:00:00Z")
    return value.astimezone(timezone.utc)


def stamp(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Quarantine:
    def __init__(self, aws: cs.Aws, env: dict, role: str = AGENT_ROLE, now=lambda: datetime.now(timezone.utc)):
        if not ROLE_NAME.fullmatch(role):
            raise QuarantineError("the role name must be a plain IAM role name (no path, no wildcard)")
        self.aws, self.env, self.role, self.now = aws, env, role, now
        self.policy_arn = f"arn:aws:iam::{env['RL_ACCOUNT_ID']}:policy{POLICY_PATH}{POLICY_NAME}"

    def check_identity(self) -> None:
        who = self.aws.call("sts", "get-caller-identity")
        if who.get("Account") != self.env["RL_ACCOUNT_ID"]:
            raise QuarantineError("the profile's account is not RL_ACCOUNT_ID of drills/local.env: nothing changed (SF1)")
        if not re.fullmatch(r"arn:aws:sts::[0-9]{12}:assumed-role/rl-breakglass/[A-Za-z0-9+=,.@_-]+", who.get("Arn", "")):
            raise QuarantineError("the caller is not a session of the role rl-breakglass: nothing changed")

    def attached(self) -> list[str]:
        data = self.aws.call("iam", "list-attached-role-policies", "--role-name", self.role)
        return [p["PolicyArn"] for p in data.get("AttachedPolicies", [])]

    def quarantined(self) -> bool:
        return self.policy_arn in self.attached()

    def change(self, action: str) -> dict:
        self.check_identity()
        before = self.quarantined()
        wanted = action == "on"
        at = self.now()
        if before != wanted:
            verb = "attach-role-policy" if wanted else "detach-role-policy"
            self.aws.call("iam", verb, "--role-name", self.role, "--policy-arn", self.policy_arn)
        after = self.quarantined()
        if after != wanted:
            raise QuarantineError(f"after {action} the quarantine is {'attached' if after else 'not attached'}")
        return {"action": action, "at": stamp(at), "was_already": before == wanted, "quarantine_attached_after": after,
                "other_policies_on_role": len(self.attached()) - (1 if after else 0)}


def record(result: dict, args: argparse.Namespace) -> dict:
    out = dict(result)
    on_at = utc(result["at"])
    for field, given in (("seconds_to_first_model_failure", args.first_model_failure_at),
                         ("seconds_to_first_gateway_failure", args.first_gateway_failure_at)):
        if given:
            seconds = (utc(given) - on_at).total_seconds()
            if seconds < 0:
                raise QuarantineError(f"{field}: the failure is before the change")
            out[field] = round(seconds, 1)
    if args.note:
        out["note"] = cs.scrub(args.note)
    return out


def main(argv: list[str] | None = None, aws: cs.Aws | None = None, now=lambda: datetime.now(timezone.utc)) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("action", choices=["on", "off", "status", "times"])
    parser.add_argument("--record-file", type=Path, help="times: the record written by `on --record` to add the failure times to")
    parser.add_argument("--profile", help=f"required for on, off and status: {PROFILE}")
    parser.add_argument("--record", action="store_true", help="write results/quarantine/<UTC>.json")
    parser.add_argument("--first-model-failure-at", help="ISO 8601 UTC time of the first failed model call")
    parser.add_argument("--first-gateway-failure-at", help="ISO 8601 UTC time of the first failed gateway call")
    parser.add_argument("--note")
    parser.add_argument("--local-env", type=Path, default=cs.LOCAL_ENV)
    parser.add_argument("--results", type=Path, default=RESULTS)
    args = parser.parse_args(argv)
    try:
        if args.action == "times":
            # The failure times are read from the agent's log after the change, so they are added afterwards.
            if not args.record_file or not args.record_file.is_file():
                raise QuarantineError("times needs --record-file with a record written by `on --record`")
            doc = json.loads(args.record_file.read_text(encoding="utf-8"))
            if doc.get("action") != "on":
                raise QuarantineError("failure times belong to the record of `on`")
            args.record_file.write_text(json.dumps(record(doc, args), indent=2, sort_keys=True) + "\n", encoding="utf-8",
                                        newline="\n")
            print(f"updated {args.record_file.name}")
            return 0
        if args.profile != PROFILE:
            raise QuarantineError(f"needs --profile {PROFILE}")
        env = cs.read_local_env(args.local_env)
        q = Quarantine(aws or cs.Aws(PROFILE, env["RL_REGION"]), env, AGENT_ROLE, now)
        if args.action == "status":
            q.check_identity()
            print("quarantined" if q.quarantined() else "not quarantined")
            return 0
        result = q.change(args.action)
        print(f"{args.action}: {result['at']}" + (" (already so)" if result["was_already"] else ""))
        if args.action == "off":
            print("next: run the identity check of Brief 6; the agent must work again")
        if args.record:
            args.results.mkdir(parents=True, exist_ok=True)
            path = args.results / f"{result['at'].replace(':', '-')}-{args.action}.json"
            path.write_text(json.dumps(record(result, args), indent=2, sort_keys=True) + "\n", encoding="utf-8",
                            newline="\n")
            print(f"wrote {path.name}")
        return 0
    except (QuarantineError, cs.SweepError) as exc:
        print(f"agent_quarantine: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
