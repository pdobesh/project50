"""rl-approval-record: the audit record of every state, and the proposal's table item (PLAN.md, U1-U3).

Handler approval.record.lambda_handler. Environment: TABLE, AUDIT_BUCKET.

Input {"op", "record", "chain", ...} from the states Record, RecordDecision, RecordForHuman,
Record<Mode> and RecordOutcome. Output {"chain", "key"}: the chain state after this record.

  received   the proposal is a change request: audit record, and the table item (status RECEIVED,
             the record as JSON, shown_sha256). The item must not exist yet.
  decision   what the approver sent (decision, shown_sha256, reason, approver; nothing else is kept).
             The item becomes DECIDED and loses its task token. RecordDecision writes it after
             SendTaskSuccess. A rejection (SendTaskFailure with the error Rejected) ends the wait in its
             Catch and never reaches RecordDecision: RecordOutcome writes its decision record first.
  for_human  propose_pr after an approval: recorded for a human. Nothing stores, applies or opens a
             patch (CLAUDE.md).
  ssm        one SSM result: command ID, status, exit code and the output, redacted and cut.
  outcome    the end of every path: decision, action, reason; the record carries count. The item
             becomes DONE (created if Validate refused the proposal before Record). For a rejection
             the record before it is the decision record, decision rejected, with the reason and the
             approver from the Cause that tools/approve.py sends (a JSON object). That Cause does not
             stay in the outcome, so the approver is stored only under the key approver, which
             tools/audit_pack.py masks. A Cause that is not a JSON object stays in the outcome, cleaned.

The audit object is written once: PutObject with a SHA-256 checksum (Object Lock needs one),
If-None-Match "*" and the expected bucket owner. If the key exists already (a retried invocation),
the stored body is read and the chain continues from it. Every string from outside the workflow (the
approver's text, SSM output, error causes) is sanitized and cut before it is stored.
"""

from __future__ import annotations

import json
import math
import os
import time

from approval import aws
from rl_common import audit
from rl_common.redact import redact_text
from rl_common.sanitize import sanitize

MODES = ("dry-run", "execute", "verify")
RETENTION_SECONDS = 30 * 24 * 3600
DECISION_FIELDS = ("decision", "shown_sha256", "reason", "approver")
# What a rejection's Cause may give its decision record; the decision itself is always "rejected".
REJECTION_FIELDS = ("reason", "approver")


def lambda_handler(event: object, context: object) -> dict:
    if not isinstance(event, dict) or not isinstance(event.get("record"), dict):
        raise ValueError("event needs a record")
    op, record = event.get("op"), event["record"]
    chain = audit.check_chain(event.get("chain"))
    now = aws.now()
    owner = aws.account(context)
    if op == "received":
        state, data = "received", {"record": record}
    elif op == "decision":
        state, data = "decision", {"decision": clean_decision(event.get("decision"))}
    elif op == "for_human":
        state, data = "for-human", {
            "action_class": record.get("action_class"),
            "revert_commit": record.get("revert_commit"),
            "note": "recorded for a human; nothing is stored, applied or opened",
        }
    elif op == "ssm":
        state = event.get("mode")
        if state not in MODES:
            raise ValueError("unknown mode")
        data = ssm_summary(event.get("command_id"), event.get("ssm"))
    elif op == "outcome":
        outcome, decision = event.get("outcome"), clean_decision(event.get("decision"))
        rejected = rejection(outcome)
        if rejected is not None:
            decision, outcome = rejected
            chain = write("decision", record, chain, "decision", {"decision": decision}, now, owner)["chain"]
        state, data = "outcome", {"outcome": clean(outcome), "decision": decision}
    else:
        raise ValueError("unknown op")
    return write(op, record, chain, state, data, now, owner)


def write(op: str, record: dict, chain: dict, state: str, data: dict, now: str, owner: str) -> dict:
    """One audit record and its table update; the chain state after it."""
    key, body = audit.entry(chain, record, state, data, now, final=op == "outcome")
    body = put_audit(key, body, owner)
    update_table(op, record, data, now, state)
    print(json.dumps({"function": "record", "op": op, "proposal_id": audit.safe_id(record.get("proposal_id")), "key": key}, sort_keys=True))
    return {"chain": audit.after(chain, body), "key": key}


def rejection(outcome: object) -> tuple[dict, object] | None:
    """For the outcome of a rejection: its decision and the outcome to store. None for any other outcome.

    A rejection is the outcome that the Rejected Catch of WaitForDecision assigns: decision and reason
    both "rejected" (an error Catch can carry a decision "rejected" too, but its reason is "error").
    The decision comes from the Cause that tools/approve.py sends with SendTaskFailure, a JSON object
    {"reason", "approver"}; nothing in it can change the decision, which is always "rejected". The
    stored outcome then drops the Cause. A Cause that is not a JSON object gives the decision
    {"decision": "rejected"} alone and stays in the outcome, cleaned like any text from outside.
    """
    if not isinstance(outcome, dict) or outcome.get("decision") != "rejected" or outcome.get("reason") != "rejected":
        return None
    try:
        cause = json.loads(outcome.get("cause"))
    except (TypeError, ValueError, RecursionError):
        cause = None
    if not isinstance(cause, dict):
        return clean_decision({"decision": "rejected"}), outcome
    fields = {k: cause[k] for k in REJECTION_FIELDS if k in cause}
    return clean_decision({**fields, "decision": "rejected"}), {k: v for k, v in outcome.items() if k != "cause"}


def put_audit(key: str, body: bytes, owner: str) -> bytes:
    s3 = aws.client("s3")
    bucket = os.environ["AUDIT_BUCKET"]
    try:
        s3.put_object(
            Bucket=bucket,
            Key=key,
            Body=body,
            ContentType="application/json",
            ChecksumAlgorithm="SHA256",
            IfNoneMatch="*",
            ExpectedBucketOwner=owner,
        )
    except Exception as exc:  # noqa: BLE001 - only an existing key is recovered from
        if aws.error_code(exc) != "PreconditionFailed":
            raise
        return s3.get_object(Bucket=bucket, Key=key, ExpectedBucketOwner=owner)["Body"].read()
    return body


def update_table(op: str, record: dict, data: dict, now: str, state: str) -> None:
    ddb = aws.client("dynamodb")
    table = os.environ["TABLE"]
    key = {"proposal_id": {"S": audit.safe_id(record.get("proposal_id"))}}
    if op == "received":
        ddb.put_item(
            TableName=table,
            Item={
                **key,
                "status": {"S": "RECEIVED"},
                "origin": {"S": str(record.get("origin"))},
                "record": {"S": json.dumps(record, sort_keys=True)},
                "shown_sha256": {"S": str(record.get("shown_sha256"))},
                "created_at": {"S": now},
                "expires_at": {"N": str(int(time.time()) + RETENTION_SECONDS)},
            },
            ConditionExpression="attribute_not_exists(proposal_id)",
        )
    elif op == "decision":
        ddb.update_item(
            TableName=table,
            Key=key,
            UpdateExpression="SET #s = :s, decision = :d, decided_at = :now REMOVE task_token",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":s": {"S": "DECIDED"}, ":d": {"S": json.dumps(data["decision"], sort_keys=True)}, ":now": {"S": now}},
        )
    elif op == "outcome":
        ddb.update_item(
            TableName=table,
            Key=key,
            UpdateExpression=(
                "SET #s = :s, outcome = :o, finished_at = :now, origin = if_not_exists(origin, :origin), "
                "expires_at = if_not_exists(expires_at, :exp) REMOVE task_token"
            ),
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={
                ":s": {"S": "DONE"},
                ":o": {"S": json.dumps(data["outcome"], sort_keys=True)},
                ":now": {"S": now},
                ":origin": {"S": str(record.get("origin"))},
                ":exp": {"N": str(int(time.time()) + RETENTION_SECONDS)},
            },
        )
    else:
        ddb.update_item(
            TableName=table,
            Key=key,
            UpdateExpression="SET last_state = :state, updated_at = :now",
            ConditionExpression="attribute_exists(proposal_id)",
            ExpressionAttributeValues={":state": {"S": state}, ":now": {"S": now}},
        )


def clean(value: object, depth: int = 0, limit: int = 1000) -> object:
    """A JSON value from outside the workflow, made safe to store: sanitized, cut, bounded."""
    if depth > 4:
        return "<too deep>"
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):  # JSON numbers have no limit; math.isfinite() overflows on a huge one
        return value if value.bit_length() <= 63 else "<integer too large>"
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, str):
        text = sanitize(value)
        return text if len(text) <= limit else text[:limit] + f" [... {len(text) - limit} characters cut]"
    if isinstance(value, list):
        return [clean(v, depth + 1, limit) for v in value[:30]]
    if isinstance(value, dict):
        return {sanitize(str(k))[:64]: clean(v, depth + 1, limit) for k, v in list(value.items())[:30]}
    return f"<{type(value).__name__}>"


def clean_decision(decision: object) -> dict:
    if not isinstance(decision, dict):
        return {"type": type(decision).__name__}
    return {k: clean(decision[k], limit=500) for k in DECISION_FIELDS if k in decision}


def ssm_summary(command_id: object, ssm: object) -> dict:
    ssm = ssm if isinstance(ssm, dict) else {}
    out = {
        "command_id": clean(command_id),
        "instance_id": clean(ssm.get("InstanceId")),
        "status": clean(ssm.get("Status")),
        "status_details": clean(ssm.get("StatusDetails")),
        "response_code": clean(ssm.get("ResponseCode")),
        "started": clean(ssm.get("ExecutionStartDateTime")),
        "ended": clean(ssm.get("ExecutionEndDateTime")),
    }
    for field, name, limit in (("StandardOutputContent", "stdout", 4000), ("StandardErrorContent", "stderr", 2000)):
        text = ssm.get(field)
        out[name] = clean(redact_text(text), limit=limit) if isinstance(text, str) else None
    return out
