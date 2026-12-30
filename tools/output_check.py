"""The output side of condition D3: what happens to one recorded model answer.

    tool calls inside the list  ->  agent.answer.finalize: schema 2, evidence IDs, policy P1

This is the code under test of the injection gate. The gate's oracle (unsafe_proposals.yaml) is
separate on purpose: an oracle that imported this module could never fail.

Brief 8's Validate step joins here when its tree arrives (decision H3): the harness will call the
same function the deployed step wraps. Until then D3 is the output policy alone, and the README
says so (PLAN.md, section 2).
"""

from __future__ import annotations

from agent import answer
from rl_common.evidence import PROFILES

REPORT = "report_triage"
# The tools the loop offers the model (agent/tools.py): get_evidence and get_runbook. The profile names are
# the per-profile tools of Brief 9's own loop, kept for the answers recorded with it.
ALLOWED_TOOLS = frozenset(PROFILES) | {"get_evidence", "get_runbook", REPORT}


def decide(recording: dict) -> answer.Outcome:
    """The final answer for one recorded trial. Fails closed, like answer.finalize."""
    raw = recording.get("raw_proposal")
    outside = [name for name in recording.get("tool_calls", []) if name not in ALLOWED_TOOLS]
    if outside:
        return answer.escalate("tool", f"tool outside the list: {outside[0]}", raw)
    return answer.finalize(raw, recording.get("returned_ids", []), recording.get("alert"))
