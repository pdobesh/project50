"""rl-approval-validate: the workflow checks a proposal itself (PLAN.md, decisions P3, P4, P6, A1, W3).

Handler approval.validate.lambda_handler. Environment: EVIDENCE_BUCKET.

Input, from the state Validate: {"input": <execution input>, "proposal_id": <execution name>,
"execution_arn", "started_at"}. The execution input is {"origin", "proposal"}, as rl-proposal-dev and
rl-proposal-live start it. Anyone who may start an execution skips those functions, so every rule is
checked again here: schema 2, the change request rules, the execution name, and every evidence ID
against the evidence bucket.

Output: {"valid", "problems", "record"}. The record is what the rest of the workflow works on: $record
is assigned from it and never changed after (W3). For a valid proposal it holds the proposal's fields,
the SSM step, the evidence items {"id", "key"} and shown_sha256, the SHA-256 of
rl_common.render.render(record, texts): the bytes tools/approve.py prints. For an invalid one it holds
only the execution's identity, origin "unknown" unless the origin was valid, and action_class
"unknown". A problem is returned, never raised; an unexpected error raises and the workflow's Catch
ends the execution with "no action".
"""

from __future__ import annotations

import json
import os

from approval import aws
from rl_common import evidence_store, render, runbook
from rl_common import proposal as rules
from rl_common.sanitize import sanitize

MAX_PROBLEMS = 20
_INDEX: dict[str, str] | None = None


def lambda_handler(event: object, context: object) -> dict:
    record = base_record(event)
    origin, p, problems = rules.check_input(event.get("input") if isinstance(event, dict) else None, record["proposal_id"], record["started_at"])
    if origin is not None:
        record["origin"] = origin
    if p is not None and not problems:
        try:
            items = evidence_store.locate(origin, p["evidence_ids"], _index() if origin == "dev" else {})
            reader = aws.s3_reader(os.environ["EVIDENCE_BUCKET"], aws.account(context), evidence_store.MAX_BYTES)
            texts = evidence_store.read(origin, items, reader)
        except evidence_store.EvidenceError as exc:
            problems = [exc.reason]
        else:
            record = full_record(record, p, items)
            record["shown_sha256"] = render.sha256(render.render(record, texts))
    valid = not problems
    shown = [sanitize(problem)[:200] for problem in problems[:MAX_PROBLEMS]]
    log = {"function": "validate", "proposal_id": record["proposal_id"], "origin": record["origin"], "valid": valid, "problems": shown}
    print(json.dumps(log, sort_keys=True))
    return {"valid": valid, "problems": shown, "record": record}


def base_record(event: object) -> dict:
    event = event if isinstance(event, dict) else {}
    return {
        "proposal_id": str(event.get("proposal_id", "")),
        "execution_arn": str(event.get("execution_arn", "")),
        "started_at": str(event.get("started_at", "")),
        "origin": "unknown",
        "action_class": "unknown",
        "ssm_step": "",
    }


def full_record(base: dict, p: dict, items: list[dict]) -> dict:
    return {
        **base,
        "alert": p["alert"],
        "root_cause": p["root_cause"],
        "confidence": p["confidence"],
        "action_class": p["action_class"],
        "runbook_step": p["runbook_step"],
        "ssm_step": runbook.ssm_step(p["runbook_step"]) or "",
        "revert_commit": p["revert_commit"],
        "summary": p["summary"],
        "evidence": items,
    }


def _index() -> dict[str, str]:
    global _INDEX
    if _INDEX is None:
        _INDEX = evidence_store.load_index()
    return _INDEX
