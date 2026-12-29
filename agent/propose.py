"""One dev proposal through the cases gateway: the Phase 4 checkpoint of Brief 8 (PLAN.md, Phase 4).

    python -m agent.propose c001 [--profile rl-triage] [--endpoint URL]

It lists the tools of the cases gateway, which must be the gateway's own tools plus
proposal___submit_proposal (mcp_client.tool_list_problem), builds the dev proposal of the case with
tools/dev_proposal.py (the proposal of the hand-made run 6: the alert of the case map, the root cause,
its one runbook step, the evidence ID of the case file), and calls proposal___submit_proposal once.
Run it twice within ten minutes: the first answer is `submitted`, the second `duplicate`, both with
the same proposal ID, which starts with `dev-`.

Only the cases gateway: check_endpoint refuses any other URL, so the call always reaches
rl-proposal-dev, whose ORIGIN (set by Terraform) is dev. The call changes nothing on the node: it
starts rl-approval, which waits for a human. Without a decision it ends after 30 minutes as a timeout
with no action. Nothing here approves or rejects, and nothing here can (tools/approve.py, owner only).

The report is printed after mcp_client.mask(); nothing is saved. This module is Brief 8's own:
agent/mcp_client.py stays the same as in project47.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time

from agent import mcp_client

TOOL = "proposal___submit_proposal"
ACCEPTED = {"submitted", "duplicate"}


def arguments(proposal: dict) -> dict:
    """The tool input: the proposal without its null fields. The gateway refuses a null for a string
    field; the function puts the nullable fields back as null (rl_common.proposal.with_nulls)."""
    from rl_common.schema import NULLABLE_FIELDS

    return {k: v for k, v in proposal.items() if not (k in NULLABLE_FIELDS and v is None)}


async def submit(endpoint: str, profile: str, caller: str, case: str, epoch: float | None = None) -> dict:
    """Build the dev proposal of the case, check the tool list, call submit_proposal once, report."""
    from tools.dev_proposal import build

    name, body = build(case, time.time() if epoch is None else epoch)
    report = mcp_client._base("Brief 8 Phase 4: one dev proposal through the cases gateway", endpoint, profile, caller)
    report["case"] = case
    async with mcp_client.connect(endpoint, profile) as client:
        names = sorted(tool.name for tool in (await client.list_tools()).tools)
        report["tools"] = names
        problem = mcp_client.tool_list_problem(names)
        if problem or TOOL not in names:
            raise mcp_client.CheckFailed(problem or f"the gateway does not list {TOOL} for this caller")
        result = await client.call_tool(TOOL, arguments(body["proposal"]))
    answer = mcp_client.result_body(result)
    report["answer"] = json.loads(mcp_client.mask(json.dumps(answer)))
    proposal_id = answer.get("proposal_id")
    report["computed_proposal_id"] = name
    report["same_id_as_computed"] = proposal_id == name
    report["passed"] = answer.get("status") in ACCEPTED and isinstance(proposal_id, str) and proposal_id.startswith("dev-")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("case", help="a case number from cases/case_map.yaml: c001 (backup) or c011 (disk)")
    parser.add_argument("--profile", default="rl-triage", help="AWS profile that signs (default: %(default)s)")
    parser.add_argument("--endpoint", default=os.environ.get(mcp_client.ENDPOINT_ENV), help=f"cases gateway URL (default: ${mcp_client.ENDPOINT_ENV})")
    args = parser.parse_args(argv)

    from tools.dev_proposal import ProposalError, build

    try:
        endpoint = mcp_client.check_endpoint(args.endpoint)
        build(args.case, time.time())  # refuse a case without a runbook step before anything is signed
    except (ValueError, ProposalError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    try:
        report = asyncio.run(submit(endpoint, args.profile, mcp_client.caller_of(args.profile), args.case))
    except Exception as exc:  # noqa: BLE001 - a transport or AWS error may carry IDs: print it masked, never raw
        print(f"FAILED: {type(exc).__name__}: {mcp_client.mask(str(exc))}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
