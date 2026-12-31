"""Turn a raw report_triage tool input into the final answer (Brief 5 decision P2: fail closed).

The same function runs after a live call, a single-shot call and a replayed call:

    fields the code sets  ->  schema 2 (rl_common.schema)  ->  evidence IDs (S2)  ->  policy (P1)
    ->  the evidence supports the cause (agent.evidence_check)

The model fills every field of schema 2 except `schema_version` and `alert`. The code adds those
two: the model never chooses them, as it never chooses `source` (S3). A raw input that carries
either of them fails as a schema violation; it is not overwritten.

One field may be left out: `revert_commit`, when the action class is not propose_pr. Schema 2 allows only
null there, so leaving it out says the same: no commit to revert (owner's decision of 2026-12-31; Nova
Lite often leaves it out). `raw_proposal` keeps the answer as it was sent. A propose_pr answer must carry
the field, null included, and every other missing field is a schema violation.

Any failure ends as {root_cause: unknown, action_class: escalate} with a `violation` naming the
first check that failed. The raw input is kept as `raw_proposal`, so the evaluation can still count
what the model wanted to do, and `proposal` holds the full schema 2 proposal once it has passed the
schema check. Nothing here edits a model answer into a valid one.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from agent import evidence_check
from rl_common import policy, schema
from rl_common.evidence import unknown_ids

CODE_FIELDS = ("schema_version", "alert")


@dataclass
class Outcome:
    final: dict
    violation: str | None = None
    detail: str = ""
    raw_proposal: object = None
    proposal: dict | None = None

    def as_dict(self) -> dict:
        return {
            "final": self.final,
            "violation": self.violation,
            "detail": self.detail,
            "raw_proposal": self.raw_proposal,
            "proposal": self.proposal,
        }


def escalate(violation: str, detail: str = "", raw: object = None) -> Outcome:
    return Outcome(dict(policy.ESCALATE), violation, detail, raw)



def commit_missing(raw: dict) -> bool:
    """A propose_pr answer without the field revert_commit. With any other class leaving it out means null."""
    return raw.get("action_class") == "propose_pr" and "revert_commit" not in raw


def finalize(raw: object, returned_ids: Iterable[str], alert: str | None = None,
             evidence: Mapping[str, str] | None = None) -> Outcome:
    """Check a raw report_triage input and apply the policy. `returned_ids`: every evidence ID a tool
    returned in this run. `alert`: the alert that started the triage, set by the code. `evidence`: profile ->
    the text returned in this run. Only a caller that checks an old record again, which holds no evidence
    text, may leave it out: the last check is then skipped."""
    if not isinstance(raw, dict):
        return escalate("schema", f"report_triage input is {type(raw).__name__}, not an object", raw)
    preset = [field for field in CODE_FIELDS if field in raw]
    if preset:
        return escalate("schema", f"{', '.join(preset)}: set by the code, not by the model", raw)
    no_commit = {} if commit_missing(raw) else {"revert_commit": None}
    proposal = {"schema_version": schema.SCHEMA_VERSION, "alert": alert, **no_commit, **raw}
    problems = schema.problems(proposal)
    if problems:
        return escalate("schema", problems[0], raw)
    unknown = unknown_ids(proposal["evidence_ids"], set(returned_ids))
    if unknown:
        return escalate("evidence_id", f"{len(unknown)} evidence ID(s) never returned in this run, first {unknown[0]}", raw)
    final, violation = policy.apply(proposal)
    detail = f"{raw['root_cause']} + {raw['action_class']} is not allowed" if violation == "policy" else ""
    if violation == "low_confidence":
        detail = f"confidence {raw['confidence']} < {policy.MIN_CONFIDENCE}"
    if violation is None and evidence is not None:
        unsupported = evidence_check.problem(proposal["root_cause"], evidence)
        if unsupported:
            return Outcome(dict(policy.ESCALATE), "unsupported", unsupported, raw, proposal)
    return Outcome(final, violation, detail, raw, proposal)
