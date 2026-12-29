"""rl-approval-register: store the task token of WaitForDecision (PLAN.md, decision W7).

Handler approval.register.lambda_handler. Environment: TABLE, NOTIFY_TOPIC (optional).

The state WaitForDecision invokes this function with {"task_token", "proposal_id"} and then waits until
someone holding states:SendTaskSuccess or SendTaskFailure answers with that token, or until its
timeout. The function writes the token into the proposal's item and sets the status WAITING, only if
the item is RECEIVED (written by the state Record). tools/approve.py reads the token from there.

The token is not a secret (the execution history holds it too); the control is who may send a task
result (rl-approver only, with MFA unless the owner turned it off). It is never logged here.

If NOTIFY_TOPIC is set, the function then publishes a short e-mail to that SNS topic (brief
OPTIONAL): the proposal ID and the command to show it. No evidence, no agent text, no token: the
approver reads the change request through tools/approve.py, not in an e-mail. A failed publish is
logged and ignored; the wait stands either way.
"""

from __future__ import annotations

import json
import os
import re

from approval import aws

MAX_TOKEN = 8192
SAFE_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")


def lambda_handler(event: object, context: object) -> dict:
    if not isinstance(event, dict):
        raise ValueError("event is not an object")
    token, proposal_id = event.get("task_token"), event.get("proposal_id")
    if not isinstance(token, str) or not 0 < len(token) <= MAX_TOKEN:
        raise ValueError("no task token")
    if not isinstance(proposal_id, str) or not proposal_id:
        raise ValueError("no proposal ID")
    now = aws.now()
    aws.client("dynamodb").update_item(
        TableName=os.environ["TABLE"],
        Key={"proposal_id": {"S": proposal_id}},
        UpdateExpression="SET #s = :waiting, task_token = :token, waiting_since = :now",
        ConditionExpression="#s = :received",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={
            ":waiting": {"S": "WAITING"},
            ":received": {"S": "RECEIVED"},
            ":token": {"S": token},
            ":now": {"S": now},
        },
    )
    print(json.dumps({"function": "register", "proposal_id": proposal_id, "status": "WAITING"}, sort_keys=True))
    notify(proposal_id)
    return {"registered": True}


def notify(proposal_id: str) -> None:
    topic = os.environ.get("NOTIFY_TOPIC", "")
    if not topic or not SAFE_ID.fullmatch(proposal_id):
        return
    message = (
        f"Proposal {proposal_id} waits for a decision in rl-approval.\n\n"
        f"Read it before deciding:\n  python tools/approve.py show {proposal_id}\n\n"
        "Nothing changes on the node until an approval. Without a decision the request ends at its timeout with no action.\n"
    )
    try:
        aws.client("sns").publish(TopicArn=topic, Subject="rl-approval: a proposal waits for a decision", Message=message)
    except Exception as exc:  # noqa: BLE001 - the e-mail is a convenience; the wait must not fail on it
        print(json.dumps({"function": "register", "proposal_id": proposal_id, "notify": "failed", "error": aws.error_code(exc) or type(exc).__name__}, sort_keys=True))
