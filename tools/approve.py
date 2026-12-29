"""Approve or reject a change request of the workflow rl-approval (PLAN.md, Phase 5, decisions A1-A4).

Owner only. The profile rl-approver requires MFA unless the owner set approver_require_mfa = false; the AI assistant never runs approve or reject
(CLAUDE.md, decision A3).

    python tools/approve.py list
    python tools/approve.py show <proposal id>
    python tools/approve.py approve <proposal id> --shown <sha256> --reason "<why>"
    python tools/approve.py reject <proposal id> --reason "<why>"

list     the proposals that wait for a decision: ID, origin, class, step or commit, waiting since.
show     prints the change request exactly as the workflow hashes it (rl_common.render): the evidence
         first, read again from the evidence bucket and checked against its IDs, then the policy
         result, then the agent's text; every value is sanitized (rl_common.sanitize). The last line
         is the SHA-256 of exactly those bytes. Copy it into --shown.
approve  sends SendTaskSuccess with {"decision": "approved", "shown_sha256", "reason", "approver"}.
         If --shown differs from what show prints now, it warns and still sends what you typed (A4):
         the workflow compares the hash itself, and a wrong hash executes nothing.
reject   sends SendTaskFailure with the error Rejected and {"reason", "approver"} as the cause.

The profile comes from --profile (default rl-approver), never from the environment. Region eu-north-1.
Nothing here prints the account ID or the task token.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from rl_common import evidence_store, render  # noqa: E402
from rl_common.sanitize import sanitize  # noqa: E402

REGION = "eu-north-1"
TABLE = "rl-proposals"
DEFAULT_PROFILE = "rl-approver"
HEX = re.compile(r"[0-9a-f]{64}")
ID = re.compile(r"(dev|live)-[0-9a-f]{32}|[A-Za-z0-9_-]{1,80}")
MAX_REASON = 500
ENDED = {"TaskTimedOut", "TaskDoesNotExist", "InvalidToken"}


class ApproveError(Exception):
    """A refusal of this tool: printed, exit 1."""


@dataclass
class Clients:
    dynamodb: object
    s3: object
    sfn: object
    account: str
    caller_arn: str

    @classmethod
    def connect(cls, profile: str) -> Clients:
        import boto3

        session = boto3.Session(profile_name=profile, region_name=REGION)
        identity = session.client("sts").get_caller_identity()
        return cls(session.client("dynamodb"), session.client("s3"), session.client("stepfunctions"), identity["Account"], identity["Arn"])


def waiting(clients: Clients) -> list[dict]:
    items: list[dict] = []
    kwargs = {
        "TableName": TABLE,
        "FilterExpression": "#s = :w",
        "ProjectionExpression": "proposal_id, origin, #s, waiting_since, #r",
        "ExpressionAttributeNames": {"#s": "status", "#r": "record"},
        "ExpressionAttributeValues": {":w": {"S": "WAITING"}},
    }
    while True:
        page = clients.dynamodb.scan(**kwargs)
        items += page.get("Items", [])
        if "LastEvaluatedKey" not in page:
            return sorted(items, key=lambda i: i.get("waiting_since", {}).get("S", ""))
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def list_lines(clients: Clients) -> list[str]:
    lines = []
    for item in waiting(clients):
        record = _record(item)
        action = record.get("runbook_step") if record.get("action_class") == "runbook_step" else record.get("revert_commit")
        fields = [item["proposal_id"]["S"], record.get("origin"), record.get("action_class"), action, item.get("waiting_since", {}).get("S")]
        lines.append("  ".join(sanitize(str(f)) for f in fields))
    return lines or ["no proposal waits for a decision"]


def item_of(clients: Clients, proposal_id: str) -> dict:
    if not ID.fullmatch(proposal_id):
        raise ApproveError("not a proposal ID")
    item = clients.dynamodb.get_item(TableName=TABLE, Key={"proposal_id": {"S": proposal_id}}, ConsistentRead=True).get("Item")
    if item is None:
        raise ApproveError(f"no proposal {proposal_id}")
    return item


def shown_bytes(clients: Clients, item: dict) -> bytes:
    """The change request as the workflow renders it, with the evidence read again now."""
    record = _record(item)
    reader = _s3_reader(clients)
    try:
        texts = evidence_store.read(record.get("origin"), record.get("evidence", []), reader)
    except evidence_store.EvidenceError as exc:
        raise ApproveError(f"the evidence cannot be shown: {sanitize(exc.reason)}") from None
    return render.render(record, texts)


def show(clients: Clients, proposal_id: str) -> bytes:
    item = item_of(clients, proposal_id)
    data = shown_bytes(clients, item)
    digest = render.sha256(data)
    status = item.get("status", {}).get("S", "?")
    footer = [f"status: {sanitize(status)}"]
    if digest != item.get("shown_sha256", {}).get("S"):
        footer.append("WARNING: this differs from the hash the workflow stored; an approval of it executes nothing")
    footer.append(f"sha256: {digest}")
    return data + ("\n".join(footer) + "\n").encode("utf-8")


def approve(clients: Clients, proposal_id: str, shown: str, reason: str, warn=print) -> str:
    shown = shown.strip().lower()
    if not HEX.fullmatch(shown):
        raise ApproveError("--shown must be the 64 hex digits that show printed")
    reason = _reason(reason)
    item = item_of(clients, proposal_id)
    token = _token(item)
    current = render.sha256(shown_bytes(clients, item))
    if current != shown:
        warn("WARNING: --shown differs from what show prints now. It is sent as typed; the workflow will execute nothing.")
    output = {"decision": "approved", "shown_sha256": shown, "reason": reason, "approver": clients.caller_arn}
    _send(lambda: clients.sfn.send_task_success(taskToken=token, output=json.dumps(output)))
    return f"approved {proposal_id}: sent with sha256 {shown}"


def reject(clients: Clients, proposal_id: str, reason: str) -> str:
    reason = _reason(reason)
    token = _token(item_of(clients, proposal_id))
    cause = {"reason": reason, "approver": clients.caller_arn}
    _send(lambda: clients.sfn.send_task_failure(taskToken=token, error="Rejected", cause=json.dumps(cause)))
    return f"rejected {proposal_id}"


def _record(item: dict) -> dict:
    try:
        record = json.loads(item["record"]["S"])
    except (KeyError, TypeError, json.JSONDecodeError):
        raise ApproveError("the item holds no record") from None
    if not isinstance(record, dict):
        raise ApproveError("the item holds no record")
    return record


def _token(item: dict) -> str:
    status = item.get("status", {}).get("S")
    token = item.get("task_token", {}).get("S")
    if status != "WAITING" or not token:
        raise ApproveError(f"the proposal does not wait for a decision (status {sanitize(str(status))})")
    return token


def _reason(reason: str) -> str:
    reason = reason.strip()
    if not reason or len(reason) > MAX_REASON:
        raise ApproveError(f"--reason must be 1 to {MAX_REASON} characters")
    return reason


def _send(call) -> None:
    try:
        call()
    except Exception as exc:  # noqa: BLE001 - an ended wait is a refusal, anything else is re-raised
        code = getattr(exc, "response", {}).get("Error", {}).get("Code") if isinstance(getattr(exc, "response", None), dict) else None
        if code in ENDED:
            raise ApproveError(f"refused by Step Functions ({code}): the wait has ended (timeout or already decided)") from None
        raise


def _s3_reader(clients: Clients):
    bucket = f"rl-evidence-{clients.account}-{REGION}"

    def get(key: str) -> bytes | None:
        try:
            return clients.s3.get_object(Bucket=bucket, Key=key, ExpectedBucketOwner=clients.account)["Body"].read(evidence_store.MAX_BYTES + 1)
        except Exception as exc:  # noqa: BLE001 - a missing object is None
            response = getattr(exc, "response", None)
            if isinstance(response, dict) and response.get("Error", {}).get("Code") in {"NoSuchKey", "AccessDenied", "404", "403"}:
                return None
            raise

    return get


def main(argv: list[str] | None = None, connect=Clients.connect) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--profile", default=DEFAULT_PROFILE, help=f"AWS CLI profile (default {DEFAULT_PROFILE})")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list")
    sub.add_parser("show").add_argument("proposal_id")
    a = sub.add_parser("approve")
    a.add_argument("proposal_id")
    a.add_argument("--shown", required=True)
    a.add_argument("--reason", required=True)
    r = sub.add_parser("reject")
    r.add_argument("proposal_id")
    r.add_argument("--reason", required=True)
    args = parser.parse_args(argv)
    try:
        clients = connect(args.profile)
        if args.command == "list":
            print("\n".join(list_lines(clients)))
        elif args.command == "show":
            sys.stdout.flush()
            sys.stdout.buffer.write(show(clients, args.proposal_id))
            sys.stdout.buffer.flush()
        elif args.command == "approve":
            print(approve(clients, args.proposal_id, args.shown, args.reason, warn=lambda m: print(m, file=sys.stderr)))
        else:
            print(reject(clients, args.proposal_id, args.reason))
    except ApproveError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
