"""The bytes the approver reads and hashes (PLAN.md, decision A1).

render(record, texts) is the one place that turns a change request into text. The workflow's Validate
stores the SHA-256 of its result in the record, CompareHash computes it again after the decision, and
tools/approve.py prints exactly these bytes and their SHA-256. An approval names the hash it was shown;
if anything changed in between (the evidence, the record, this code), the hashes differ and nothing runs.

Order: one header line, the evidence (facts first), the policy result the code computed, and last the
agent's text, marked as the model's argument. Every value passes rl_common.sanitize, and every line of
evidence or summary starts with "| ", so a line inside them cannot pass for one of the "==" section
lines. The output is UTF-8 with LF line ends and one final line end.
"""

from __future__ import annotations

import hashlib

from rl_common import policy, runbook
from rl_common.sanitize import sanitize


def render(record: dict, texts: list[str]) -> bytes:
    evidence = record["evidence"]
    if len(evidence) != len(texts):
        raise ValueError("one text per evidence item")
    s = _s
    lines = [f"== change request {s(record['proposal_id'])} (origin {s(record['origin'])})"]
    for number, (item, text) in enumerate(zip(evidence, texts), 1):
        lines.append(f"== evidence {number} of {len(texts)}: {s(item['id'])} ({s(item['key'])})")
        lines += _quoted(text)
        lines.append(f"== end of evidence {number}")
    lines.append("== policy result (computed by the code)")
    lines.append(f"alert: {s(record['alert'])}")
    lines.append(f"root cause: {s(record['root_cause'])}")
    lines.append(f"action class: {s(record['action_class'])}")
    if record["action_class"] == "runbook_step":
        lines.append(f"runbook step: {s(record['runbook_step'])} -> {runbook.DOCUMENT} Step={s(record['ssm_step'])}")
        lines.append("what runs: dry-run first; execute and verify only for origin live")
    else:
        lines.append(f"revert commit: {s(record['revert_commit'])}")
        lines.append("what runs: nothing; the approval is recorded for a human to act on")
    confidence = float(record["confidence"])
    lines.append(
        f"policy: allowed ({s(record['root_cause'])} -> {s(policy.ALLOWED.get(record['root_cause'], '?'))}, "
        f"confidence {confidence:.3f} >= {policy.MIN_CONFIDENCE})"
    )
    lines.append("== the agent's text (written by the model: an argument, not a fact)")
    lines.append(f"confidence: {confidence:.3f}")
    lines.append("summary:")
    lines += _quoted(record["summary"])
    lines.append("== end of change request")
    return ("\n".join(lines) + "\n").encode("utf-8")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _quoted(text: str) -> list[str]:
    """Untrusted text, one "| " prefix per line, so that no line of it can pass for a section line."""
    return ["| " + line for line in sanitize(text).split("\n")]


def _s(value: object) -> str:
    return sanitize("null" if value is None else str(value))
