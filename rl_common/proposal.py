"""A proposal as a change request (PLAN.md, decisions P3, P4, P6).

The Lambda functions may import only the standard library (decision T5), so schema_problems() checks
schema 2 without jsonschema. rl_common/tests/test_proposal.py runs it and rl_common.schema.problems()
on the same inputs and expects the same verdict.

change_request_problems() adds the rules a change request needs on top of schema 2 (P3): an alert, a
class that can change something, a named step or commit, the policy table's approval, the step the
runbook allows for the cause, and at most MAX_EVIDENCE distinct evidence IDs.

execution_name() is the dedup key of P6: the same alert, cause and step within one 10-minute bucket
gives the same Step Functions execution name, and so at most one execution.

check_input() is the workflow's own check of an execution input {"origin", "proposal"}: the origin is
one of ORIGINS and the execution name is the one execution_name() gives for the start time (this
bucket or the one before, as the function computes the name just before it starts the execution).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime

from rl_common import policy, runbook, schema

ORIGINS = ("dev", "live")
MAX_EVIDENCE = 10
MAX_EVIDENCE_BYTES = 64 * 1024
BUCKET_SECONDS = 600
CLASSES = ("runbook_step", "propose_pr")
NAME = re.compile(r"(dev|live)-[0-9a-f]{32}")

_ALERT = re.compile(schema.ALERT_PATTERN)
_EVIDENCE_ID = re.compile(schema.EVIDENCE_ID_PATTERN)
_COMMIT = re.compile(schema.COMMIT_PATTERN)


def with_nulls(p: object) -> object:
    """p with every absent nullable field of schema 2 (schema.NULLABLE_FIELDS) set to null.

    The tool submit_proposal cannot carry a null (an AgentCore tool schema has no "string or null"),
    so a caller leaves such a field out. The tool's function calls this before schema_problems(), so
    the rest of the workflow sees a complete schema 2 proposal. A field that is present, and every
    other field, stays as it is; a missing field that may not be null is still "required".
    """
    if not isinstance(p, dict):
        return p
    return {**{f: None for f in schema.NULLABLE_FIELDS if f not in p}, **p}


def schema_problems(p: object) -> list[str]:
    """Schema 2 without jsonschema. Empty means valid."""
    if not isinstance(p, dict):
        return ["(top): not an object"]
    found = []
    missing = [f for f in schema.FIELDS if f not in p]
    extra = sorted(k for k in p if k not in schema.FIELDS)
    found += [f"{f}: required" for f in missing]
    found += [f"{k}: not allowed" for k in extra]
    if "schema_version" in p and not (_number(p["schema_version"]) and p["schema_version"] == schema.SCHEMA_VERSION):
        found.append("schema_version: must be 2")
    if "alert" in p and not (p["alert"] is None or _matches(_ALERT, p["alert"])):
        found.append("alert: not a valid alert name")
    if "root_cause" in p and p["root_cause"] not in schema.ROOT_CAUSES:
        found.append("root_cause: not a root cause")
    if "confidence" in p and not (_number(p["confidence"]) and 0 <= p["confidence"] <= 1):
        found.append("confidence: not a number from 0 to 1")
    if "evidence_ids" in p:
        ids = p["evidence_ids"]
        if not isinstance(ids, list) or not all(_matches(_EVIDENCE_ID, i) for i in ids):
            found.append("evidence_ids: not a list of evidence IDs")
        elif not ids and p.get("root_cause") != "none":
            found.append("evidence_ids: at least one unless root_cause is none")
    if "action_class" in p and p["action_class"] not in schema.ACTION_CLASSES:
        found.append("action_class: not an action class")
    if "runbook_step" in p:
        if p["runbook_step"] is not None and p["runbook_step"] not in schema.RUNBOOK_STEPS:
            found.append("runbook_step: not a runbook step")
        elif p["runbook_step"] is not None and p.get("action_class") != "runbook_step":
            found.append("runbook_step: must be null unless action_class is runbook_step")
    if "revert_commit" in p:
        if p["revert_commit"] is not None and not _matches(_COMMIT, p["revert_commit"]):
            found.append("revert_commit: not a full commit SHA")
        elif p["revert_commit"] is not None and p.get("action_class") != "propose_pr":
            found.append("revert_commit: must be null unless action_class is propose_pr")
    if "summary" in p and not (isinstance(p["summary"], str) and len(p["summary"]) <= schema.SUMMARY_MAX_CHARS):
        found.append(f"summary: not a text of at most {schema.SUMMARY_MAX_CHARS} characters")
    return found


def change_request_problems(p: dict) -> list[str]:
    """P3, for a proposal that passed schema_problems()."""
    found = []
    if p["alert"] is None:
        found.append("alert: a change request names its alert")
    if p["action_class"] not in CLASSES:
        found.append(f"action_class: {p['action_class']} needs no change request")
        return found
    if p["action_class"] == "runbook_step":
        if p["runbook_step"] is None:
            found.append("runbook_step: a runbook change request names its step")
        elif p["runbook_step"] != runbook.allowed_step(p["root_cause"]):
            found.append(f"runbook_step: {p['runbook_step']} is not the step for {p['root_cause']}")
    if p["action_class"] == "propose_pr" and p["revert_commit"] is None:
        found.append("revert_commit: a pull request proposal names its commit")
    _, violation = policy.apply(p)
    if violation is not None:
        found.append(f"policy: {violation}")
    if len(p["evidence_ids"]) > MAX_EVIDENCE:
        found.append(f"evidence_ids: at most {MAX_EVIDENCE}")
    if len(set(p["evidence_ids"])) != len(p["evidence_ids"]):
        found.append("evidence_ids: listed twice")
    return found


def execution_name(origin: str, p: dict, epoch_seconds: float) -> str:
    """<origin>-<32 hex>: the dedup key of alert, cause, step or commit, and the 10-minute bucket."""
    if origin not in ORIGINS:
        raise ValueError(f"unknown origin {origin!r}")
    action = p["runbook_step"] if p["action_class"] == "runbook_step" else p["revert_commit"]
    key = json.dumps([p["alert"], p["root_cause"], action, int(epoch_seconds // BUCKET_SECONDS)], separators=(",", ":"))
    return f"{origin}-{hashlib.sha256(key.encode('utf-8')).hexdigest()[:32]}"


def check_input(event_input: object, name: str, started_at: str) -> tuple[str | None, dict | None, list[str]]:
    """(origin, proposal, problems) of an execution input. origin and proposal are None if unusable."""
    if not isinstance(event_input, dict) or set(event_input) != {"origin", "proposal"}:
        return None, None, ["input: must be exactly {origin, proposal}"]
    origin = event_input["origin"] if event_input["origin"] in ORIGINS else None
    if origin is None:
        return None, None, ["origin: not dev or live"]
    p = event_input["proposal"]
    found = schema_problems(p)
    if found:
        return origin, None, found
    found = change_request_problems(p)
    started = _epoch(started_at)
    if started is None:
        found.append("started_at: not a time")
    elif name not in {execution_name(origin, p, started), execution_name(origin, p, started - BUCKET_SECONDS)}:
        found.append("name: the execution name does not match the proposal")
    return origin, p, found


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _matches(pattern: re.Pattern, value: object) -> bool:
    return isinstance(value, str) and pattern.search(value) is not None


def _epoch(text: object) -> float | None:
    if not isinstance(text, str):
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None
