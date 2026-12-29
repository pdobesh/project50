"""rl-approval-check: the gates after the decision (PLAN.md, decisions A1, P5, R5, W7).

Handler approval.check.lambda_handler. Environment: EVIDENCE_BUCKET, KILL_SWITCH (the parameter name,
/rl/agent/enabled), NODE_TAG (the Project tag of the node, project44 from Terraform).

  {"op": "compare_hash", "record", "shown_sha256"}
      Reads the evidence of the record again, renders the change request again and compares three
      hashes: the one computed now, the one Validate stored, and the one the approver was shown.
      -> {"match": bool, "reason"}. Anything else than three equal hashes is no match.
  {"op": "kill_switch"}
      -> {"enabled": bool}. Only the exact value "true" is enabled; a missing parameter or any read
      error is disabled (P5, fail closed).
  {"op": "resolve_target"}
      -> {"found": bool, "instance_id" | "count"}. Exactly one running instance with the tag
      Project = NODE_TAG; none or several is not found (R5), and so is a missing NODE_TAG.

Every answer is a result. An unknown op raises, and the workflow's Catch ends with "no action".
"""

from __future__ import annotations

import hmac
import json
import os
import re

from approval import aws
from rl_common import evidence_store, render

HEX = re.compile(r"[0-9a-f]{64}")


def lambda_handler(event: object, context: object) -> dict:
    op = event.get("op") if isinstance(event, dict) else None
    if op == "compare_hash":
        result = compare_hash(event.get("record"), event.get("shown_sha256"), context)
    elif op == "kill_switch":
        result = kill_switch()
    elif op == "resolve_target":
        result = resolve_target()
    else:
        raise ValueError("unknown op")
    print(json.dumps({"function": "check", "op": op, **result}, sort_keys=True))
    return result


def compare_hash(record: object, shown: object, context: object) -> dict:
    if not isinstance(shown, str) or not HEX.fullmatch(shown):
        return {"match": False, "reason": "no_valid_shown_hash"}
    if not isinstance(record, dict) or not isinstance(record.get("shown_sha256"), str) or not isinstance(record.get("evidence"), list):
        return {"match": False, "reason": "no_valid_record"}
    try:
        reader = aws.s3_reader(os.environ["EVIDENCE_BUCKET"], aws.account(context), evidence_store.MAX_BYTES)
        texts = evidence_store.read(record.get("origin"), record["evidence"], reader)
        computed = render.sha256(render.render(record, texts))
    except evidence_store.EvidenceError:
        return {"match": False, "reason": "evidence_changed"}
    if not hmac.compare_digest(computed, record["shown_sha256"]):
        return {"match": False, "reason": "record_changed"}
    if not hmac.compare_digest(computed, shown):
        return {"match": False, "reason": "shown_differs"}
    return {"match": True, "reason": "match"}


def kill_switch() -> dict:
    try:
        value = aws.client("ssm").get_parameter(Name=os.environ.get("KILL_SWITCH", "/rl/agent/enabled"))["Parameter"]["Value"]
    except Exception as exc:  # noqa: BLE001 - every failure reads as disabled (P5)
        return {"enabled": False, "reason": aws.error_code(exc) or "error"}
    return {"enabled": value == "true", "reason": "read"}


def resolve_target() -> dict:
    node_tag = os.environ.get("NODE_TAG", "")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", node_tag):
        return {"found": False, "count": 0, "reason": "no_node_tag"}
    filters = [
        {"Name": "tag:Project", "Values": [node_tag]},
        {"Name": "instance-state-name", "Values": ["running"]},
    ]
    ids: list[str] = []
    try:
        for page in aws.client("ec2").get_paginator("describe_instances").paginate(Filters=filters):
            for reservation in page.get("Reservations", []):
                ids += [i["InstanceId"] for i in reservation.get("Instances", [])]
    except Exception as exc:  # noqa: BLE001 - no target is no action
        return {"found": False, "count": 0, "reason": aws.error_code(exc) or "error"}
    if len(ids) != 1 or not re.fullmatch(r"i-[0-9a-f]{8,17}", ids[0]):
        return {"found": False, "count": len(ids), "reason": "not_exactly_one"}
    return {"found": True, "instance_id": ids[0], "reason": "one"}
