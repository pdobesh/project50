"""Tool function submit_proposal of both gateways (PLAN.md, Phase 4, decisions P1, P4 to P8).

Handler gateway.functions.proposal.handler.lambda_handler, deployed twice from one zip:
rl-proposal-dev (ORIGIN=dev, target "proposal" on rl-tools-cases-*) and rl-proposal-live (ORIGIN=live,
on rl-tools-live-*). Environment: ORIGIN, EVIDENCE_BUCKET, STATE_MACHINE_ARN, KILL_SWITCH.

The tool input is a schema 2 proposal and nothing else. AgentCore tool schemas cannot carry
additionalProperties (tool.json, $comment), so this function refuses any field schema 2 does not
name, an origin field included (rl_common.proposal.schema_problems, tested): the caller cannot choose
where a proposal counts (P1). The origin comes from ORIGIN, which Terraform sets. In this order the
function:

  0. puts back as null the nullable fields the caller left out (the tool schema cannot carry a null:
     rl_common.schema.NULLABLE_FIELDS, rl_common.proposal.with_nulls),
  1. checks schema 2 (rl_common.proposal, standard library only) and the change request rules (P3),
  2. reads the kill switch, without a cache; only "true" is enabled (P5),
  3. finds every evidence ID and checks it against its text (P4),
  4. counts the running executions; MAX_OPEN or more refuse (P7, best effort),
  5. starts rl-approval with the name <origin>-<dedup hash> (P6) and the input {origin, proposal},
     built without a timestamp, so the same proposal twice gives the same request.

Every answer is a result, never an exception (CLAUDE.md):
  {"status": "submitted", "proposal_id"}         a new change request waits for a human
  {"status": "duplicate", "proposal_id"}         the same request exists (ExecutionAlreadyExists, or
                                                 StartExecution returned a start older than 5 s)
  {"status": "refused", "reason", "details"}     reason: schema, not_a_change_request, agent_disabled,
                                                 evidence, too_many_open, unavailable
A call for another tool or target is the Brief 6 error body unknown_tool. The function raises only on
a bug: ORIGIN or another variable missing or wrong.

One JSON log line per call: origin, status, reason, and the proposal ID; never the summary.
"""

from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime, timezone

from gateway.functions import tool_input
from rl_common import evidence_store
from rl_common import proposal as rules
from rl_common.errors import ToolError

TARGET = "proposal"
TOOL = "submit_proposal"
MAX_OPEN = 3
DUPLICATE_AGE_SECONDS = 5
ACCOUNT = re.compile(r"[0-9]{12}")
MISSING = {"NoSuchKey", "AccessDenied", "404", "403"}

_CLIENTS: dict[str, object] = {}
_INDEX: dict[str, str] | None = None


def lambda_handler(event: object, context: object) -> dict:
    origin = os.environ["ORIGIN"]
    if origin not in rules.ORIGINS:
        raise ValueError("ORIGIN must be dev or live")
    log: dict = {"target": TARGET, "origin": origin}
    try:
        tool_input.tool_name(context, TARGET, [TOOL])
        result = submit(event, context, origin)
    except ToolError as err:
        log["status"] = err.code
        print(json.dumps(log, sort_keys=True))
        return err.body()
    log.update({k: result[k] for k in ("status", "reason", "proposal_id") if k in result})
    print(json.dumps(log, sort_keys=True))
    return result


def submit(p: object, context: object, origin: str) -> dict:
    p = rules.with_nulls(p)
    found = rules.schema_problems(p)
    if found:
        return refused("schema", found)
    found = rules.change_request_problems(p)
    if found:
        return refused("not_a_change_request", found)
    if not agent_enabled():
        return refused("agent_disabled")
    owner = _account(context)
    try:
        items = evidence_store.locate(origin, p["evidence_ids"], _index() if origin == "dev" else {})
        evidence_store.read(origin, items, _reader(os.environ["EVIDENCE_BUCKET"], owner))
    except evidence_store.EvidenceError as exc:
        return refused("evidence", [exc.reason])
    except _AwsError as exc:
        return refused("unavailable", [exc.code])
    sfn = _client("stepfunctions")
    machine = os.environ["STATE_MACHINE_ARN"]
    try:
        running = sfn.list_executions(stateMachineArn=machine, statusFilter="RUNNING", maxResults=MAX_OPEN)
    except Exception as exc:  # noqa: BLE001 - an AWS error is a refusal, anything else a bug
        return refused("unavailable", [_code(exc)])
    if len(running.get("executions", [])) >= MAX_OPEN:
        return refused("too_many_open", [f"{MAX_OPEN} change requests wait already"])
    name = rules.execution_name(origin, p, time.time())
    body = json.dumps({"origin": origin, "proposal": p}, sort_keys=True, separators=(",", ":"))
    try:
        started = sfn.start_execution(stateMachineArn=machine, name=name, input=body)
    except Exception as exc:  # noqa: BLE001
        code = _code(exc)
        if code == "ExecutionAlreadyExists":
            return {"status": "duplicate", "proposal_id": name}
        return refused("unavailable", [code])
    start = started.get("startDate")
    if isinstance(start, datetime) and (datetime.now(timezone.utc) - start).total_seconds() > DUPLICATE_AGE_SECONDS:
        return {"status": "duplicate", "proposal_id": name}
    return {"status": "submitted", "proposal_id": name}


def refused(reason: str, details: list[str] | None = None) -> dict:
    return {"status": "refused", "reason": reason, "details": [d[:200] for d in (details or [])[:20]]}


def agent_enabled() -> bool:
    try:
        value = _client("ssm").get_parameter(Name=os.environ.get("KILL_SWITCH", "/rl/agent/enabled"))["Parameter"]["Value"]
    except Exception:  # noqa: BLE001 - every failure reads as disabled (P5)
        return False
    return value == "true"


class _AwsError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _reader(bucket: str, owner: str):
    def get(key: str) -> bytes | None:
        try:
            response = _client("s3").get_object(Bucket=bucket, Key=key, ExpectedBucketOwner=owner)
            return response["Body"].read(evidence_store.MAX_BYTES + 1)
        except Exception as exc:  # noqa: BLE001
            code = _code(exc)
            if code in MISSING:
                return None
            raise _AwsError(code) from None

    return get


def _code(exc: Exception) -> str:
    response = getattr(exc, "response", None)
    if isinstance(response, dict) and isinstance(response.get("Error"), dict):
        return str(response["Error"].get("Code") or "unknown")
    if type(exc).__module__.split(".")[0] in {"botocore", "urllib3"}:
        return type(exc).__name__
    raise exc


def _account(context: object) -> str:
    parts = str(getattr(context, "invoked_function_arn", "")).split(":")
    if len(parts) < 5 or not ACCOUNT.fullmatch(parts[4]):
        raise ValueError("the function ARN names no account")
    return parts[4]


def _index() -> dict[str, str]:
    global _INDEX
    if _INDEX is None:
        _INDEX = evidence_store.load_index()
    return _INDEX


def _client(service: str):
    if service not in _CLIENTS:
        import boto3
        from botocore.config import Config

        config = Config(connect_timeout=3, read_timeout=5, retries={"mode": "standard", "max_attempts": 3})
        _CLIENTS[service] = boto3.client(service, config=config)
    return _CLIENTS[service]
