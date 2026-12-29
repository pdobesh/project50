"""The Cedar permits for submit_proposal on both gateways (PLAN.md, Phase 4, decision P8).

Templates: infra-approval/policies/{cases,live}_submit_proposal.cedar.tftpl, with the placeholders
account_id and gateway_arn only, like Brief 6's policies. The golden renders in approval/tests/rendered/
are compared with Terraform's own render by infra-approval/tests/approval.tftest.hcl, so the text that is
tested here is the text that is deployed. cedarpy then answers the decision table: who may call the tool
on which gateway, with which action_class. The tool is always called as proposal___submit_proposal
(target "proposal", MCP name <target>___<tool>), whichever gateway it sits on.

Rewrite the golden files with:  python -m approval.tests.test_proposal_policies --write
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import cedarpy
import pytest

from gateway.policies.render import TEST_ACCOUNT, TEST_GATEWAY_ARNS

ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = ROOT / "infra-approval" / "policies"
RENDERED = Path(__file__).resolve().parent / "rendered"
GOLDEN_ROLES = ROOT / "bootstrap" / "tests" / "golden"
SUFFIX = ".cedar.tftpl"

GATEWAYS = {"cases": TEST_GATEWAY_ARNS["cases"], "live": TEST_GATEWAY_ARNS["live"]}
NAMES = {"cases": "cases_submit_proposal", "live": "live_submit_proposal"}
PLACEHOLDER = re.compile(r"\$\{([a-z_]+)\}")
ACTION = "proposal___submit_proposal"
# P8: the roles that may submit on each gateway.
CALLERS = {"cases": {"rl-triage", "rl-agent"}, "live": {"rl-agent"}}


def template(name: str) -> str:
    return (TEMPLATES / f"{name}{SUFFIX}").read_text(encoding="utf-8")


def render(gateway: str) -> str:
    """The template as templatefile renders it: two placeholders, nothing else."""
    text = template(NAMES[gateway])
    assert "%{" not in text and "$" + "${" not in text
    assert set(PLACEHOLDER.findall(text)) == {"account_id", "gateway_arn"}
    values = {"account_id": TEST_ACCOUNT, "gateway_arn": GATEWAYS[gateway]}
    out = PLACEHOLDER.sub(lambda m: values[m.group(1)], text)
    assert "${" not in out
    return out


def golden(gateway: str) -> Path:
    return RENDERED / f"{NAMES[gateway]}.cedar"


def decide(
    gateway: str,
    role: str,
    action_class: object,
    *,
    session: str | None = "s1",
    action: str = ACTION,
    resource: str | None = None,
    account: str = TEST_ACCOUNT,
) -> bool:
    """True when the policy of this gateway allows the call. A policy error fails the test."""
    principal_id = f"arn:aws:sts::{account}:assumed-role/{role}" + (f"/{session}" if session else "")
    resource_id = resource or GATEWAYS[gateway]
    entities = [
        {"uid": {"type": "AgentCore::IamEntity", "id": principal_id}, "attrs": {"id": principal_id}, "parents": []},
        {"uid": {"type": "AgentCore::Gateway", "id": resource_id}, "attrs": {}, "parents": []},
    ]
    request = {
        "principal": f'AgentCore::IamEntity::"{principal_id}"',
        "action": f'AgentCore::Action::"{action}"',
        "resource": f'AgentCore::Gateway::"{resource_id}"',
        "context": {"input": {} if action_class is None else {"action_class": action_class}},
    }
    result = cedarpy.is_authorized(request, render(gateway), entities)
    assert not result.diagnostics.errors, result.diagnostics.errors
    return result.decision == cedarpy.Decision.Allow


@pytest.mark.parametrize("gateway", sorted(GATEWAYS))
def test_the_golden_file_is_the_render(gateway):
    assert golden(gateway).read_text(encoding="utf-8") == render(gateway)


def test_there_is_a_template_for_each_gateway_and_no_other():
    found = sorted(p.name[: -len(SUFFIX)] for p in TEMPLATES.glob(f"*submit_proposal{SUFFIX}"))
    assert found == sorted(NAMES.values())


@pytest.mark.parametrize("gateway", sorted(GATEWAYS))
def test_the_policy_is_one_permit_for_one_action_on_one_gateway(gateway):
    text = render(gateway)
    assert text.count("permit (") == 1 and "forbid" not in text and "unless" not in text
    assert f'action == AgentCore::Action::"{ACTION}"' in text
    assert f'resource == AgentCore::Gateway::"{GATEWAYS[gateway]}"' in text
    assert "principal is AgentCore::IamEntity" in text
    # The only input it reads is action_class, a required property of the tool.
    assert set(re.findall(r"context\.input\.([A-Za-z_]+)", text)) == {"action_class"}
    assert set(re.findall(r"context\.input has ([A-Za-z_]+)", text)) == {"action_class"}


def test_the_tool_has_the_input_the_policy_reads():
    tools = json.loads((ROOT / "gateway" / "functions" / "proposal" / "tool.json").read_text(encoding="utf-8"))["tools"]
    assert [t["name"] for t in tools] == ["submit_proposal"]
    assert "action_class" in tools[0]["inputSchema"]["properties"]
    assert "action_class" in tools[0]["inputSchema"]["required"]


@pytest.mark.parametrize("gateway", sorted(GATEWAYS))
@pytest.mark.parametrize("action_class", ["runbook_step", "propose_pr"])
def test_the_named_roles_may_submit_a_change_request(gateway, action_class):
    for role in CALLERS[gateway]:
        assert decide(gateway, role, action_class), (gateway, role)
        assert decide(gateway, role, action_class, session=None), (gateway, role)


@pytest.mark.parametrize("gateway", sorted(GATEWAYS))
@pytest.mark.parametrize("action_class", ["escalate", "no_action", "", "RUNBOOK_STEP", "runbook_step ", "*", 1, None, ["runbook_step"]])
def test_other_action_classes_are_denied(gateway, action_class):
    for role in CALLERS[gateway]:
        assert not decide(gateway, role, action_class), (gateway, role, action_class)


def test_rl_triage_may_not_submit_on_the_live_gateway():
    assert not decide("live", "rl-triage", "runbook_step")
    assert not decide("live", "rl-triage", "propose_pr")


@pytest.mark.parametrize("gateway", sorted(GATEWAYS))
@pytest.mark.parametrize(
    "role",
    [
        "rl-apply",
        "rl-plan",
        "rl-operator",
        "rl-approver",
        "rl-approval-flow",
        "rl-approval-fn",
        "rl-proposal-fn",
        "rl-tool-live",
        "rl-gateway-live",
        "rl-agentx",
        "xrl-agent",
        "rl-triage-evil",
    ],
)
def test_no_other_role_may_submit(gateway, role):
    assert not decide(gateway, role, "runbook_step"), (gateway, role)


@pytest.mark.parametrize("gateway", sorted(GATEWAYS))
def test_a_role_of_another_account_is_denied(gateway):
    assert not decide(gateway, "rl-agent", "runbook_step", account="444455556666")


def test_a_permit_holds_only_on_its_own_gateway():
    assert not decide("cases", "rl-agent", "runbook_step", resource=GATEWAYS["live"])
    assert not decide("live", "rl-agent", "runbook_step", resource=GATEWAYS["cases"])


@pytest.mark.parametrize("gateway", sorted(GATEWAYS))
@pytest.mark.parametrize("action", ["proposal___other", "live___get_evidence", "cases___get_runbook", "submit_proposal", "proposal___submit_proposal_x"])
def test_no_other_action_is_permitted(gateway, action):
    assert not decide(gateway, "rl-agent", "runbook_step", action=action)


@pytest.mark.parametrize("gateway", sorted(GATEWAYS))
def test_the_roles_of_the_permit_may_reach_the_gateway_through_iam(gateway):
    """No permit is dead and none goes past IAM: each named role holds InvokeGateway on this gateway family."""
    pattern = f"gateway/rl-tools-{gateway}-"
    for role in CALLERS[gateway]:
        golden_role = json.loads((GOLDEN_ROLES / f"{role}.json").read_text(encoding="utf-8"))
        policy = golden_role["inline_policies"][role]
        resources = []
        for statement in policy["Statement"]:
            actions = [statement["Action"]] if isinstance(statement["Action"], str) else statement["Action"]
            if statement["Effect"] == "Allow" and "bedrock-agentcore:InvokeGateway" in actions:
                resources += [statement["Resource"]] if isinstance(statement["Resource"], str) else statement["Resource"]
        assert any(pattern in r for r in resources), (role, gateway, resources)


def _write() -> None:
    RENDERED.mkdir(exist_ok=True)
    for gateway in GATEWAYS:
        golden(gateway).write_text(render(gateway), encoding="utf-8", newline="\n")
        print("wrote", golden(gateway).relative_to(ROOT).as_posix())


if __name__ == "__main__":
    if sys.argv[1:] == ["--write"]:
        _write()
    else:
        sys.exit("usage: python -m approval.tests.test_proposal_policies --write")
