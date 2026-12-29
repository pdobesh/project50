"""Check the golden role files against IAM itself, before anything is applied.

Two read-only calls on the files in bootstrap/tests/golden/ (rendered for account 111122223333, so no
real resource is involved):
  1. IAM Access Analyzer ValidatePolicy on every trust and inline policy, and on the resource
     policies in golden/resource-policies/ (Phase B1): grammar, unknown actions, redundant
     statements. Policy validation is part of the Free plan.
  2. iam:SimulateCustomPolicy on the allow/deny pairs in CASES below (each role with its inline and
     managed policies, and the unattached parts on their own): what each role must and must not
     be able to do. rl-operator is simulated a second time as "rl-operator+wide", with WIDE (an
     allow far too wide on purpose) added: its explicit denies must still win.

    python tools/check_golden.py                     # profile "default" (read-only is enough)
    python tools/check_golden.py --profile other

Exit code 1 if any finding is an error or warning, or any pair is not as expected. Uses boto3: on
Windows, JSON arguments to the aws command break in PowerShell.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

GOLDEN = Path(__file__).resolve().parent.parent / "bootstrap" / "tests" / "golden"
A = "111122223333"
R = "eu-north-1"
GW = f"arn:aws:bedrock-agentcore:{R}:{A}:gateway"
EVIDENCE = f"arn:aws:s3:::rl-evidence-{A}-{R}"
STATE = f"arn:aws:s3:::tfstate-{A}-{R}"
AUDIT = f"arn:aws:s3:::rl-audit-{A}-{R}"
RUNBOOK = f"arn:aws:ssm:{R}:{A}:document/rl-runbook"
INSTANCE = f"arn:aws:ec2:{R}:{A}:instance/i-0123456789abcdef0"
APPROVAL = f"arn:aws:states:{R}:{A}:stateMachine:rl-approval"
TABLE = f"arn:aws:dynamodb:{R}:{A}:table/rl-proposals"
KILL_SWITCH = f"arn:aws:ssm:{R}:{A}:parameter/rl/agent/enabled"
TOPIC = f"arn:aws:sns:{R}:{A}:rl-approval-waiting"
ZIP = f"arn:aws:s3:::rl-artifacts-{A}-{R}/agent"
RT = f"arn:aws:bedrock-agentcore:{R}:{A}:runtime/rl_agent"
AUDIT_RECORD = f"{AUDIT}/audit/2026-12-20/live-0123abcd/000-received.json"
ASSOCIATION = f"arn:aws:ssm:{R}:{A}:association/0123abcd-0123-0123-0123-0123456789ab"
# What rl-operator denies explicitly (Brief 8, PLAN.md Phase 1 step 3; .claude/agents/public-repo-security.md).
OPERATOR_RUNBOOK_DENIES = (
    "ssm:SendCommand", "ssm:CreateDocument", "ssm:UpdateDocument", "ssm:UpdateDocumentDefaultVersion",
    "ssm:UpdateDocumentMetadata", "ssm:ModifyDocumentPermission", "ssm:DeleteDocument",
    "ssm:CreateAssociation", "ssm:CreateAssociationBatch", "ssm:UpdateAssociation",
)
OPERATOR_AUDIT_OBJECT_DENIES = (
    "s3:PutObject", "s3:DeleteObject", "s3:DeleteObjectVersion", "s3:BypassGovernanceRetention",
    "s3:PutObjectRetention", "s3:PutObjectLegalHold",
)
OPERATOR_AUDIT_BUCKET_DENIES = ("s3:PutBucketObjectLockConfiguration", "s3:PutBucketPolicy", "s3:DeleteBucketPolicy", "s3:DeleteBucket")
# Far too wide on purpose, and only ever simulated: rl-operator's explicit denies have to beat all of it.
WIDE = {
    "Version": "2012-10-17",
    "Statement": [{"Sid": "FarTooWideOnPurpose", "Effect": "Allow", "Action": ["ssm:*", "states:*", "s3:*"], "Resource": "*"}],
}
SLR = f"arn:aws:iam::{A}:role/aws-service-role/runtime-identity.bedrock-agentcore.amazonaws.com/AWSServiceRoleForBedrockAgentCoreRuntimeIdentity"


def ctx(**kv: str) -> list[dict]:
    return [{"ContextKeyName": k, "ContextKeyValues": [v], "ContextKeyType": "string"} for k, v in kv.items()]


TAGGED = ctx(**{"aws:RequestTag/Project": "aws-reliability-lab", "aws:RequestedRegion": R})
OWN = ctx(**{"s3:ResourceAccount": A})  # the bucket belongs to this account
FOREIGN = ctx(**{"s3:ResourceAccount": "444455556666"})  # a bucket of the same name in another account
IN_REGION = ctx(**{"aws:RequestedRegion": R})
LAB_INSTANCE = ctx(**{"ssm:resourceTag/RlLiveTarget": "true"})
OTHER_INSTANCE = ctx(**{"ssm:resourceTag/Project": "aws-reliability-lab"})  # the lab's resource tag is not enough


def tag_request(project: str, *keys: str) -> list[dict]:
    """A TagResource request: the Project tag's value and every tag key it sets."""
    return ctx(**{"aws:RequestTag/Project": project}) + [
        {"ContextKeyName": "aws:TagKeys", "ContextKeyValues": list(keys), "ContextKeyType": "stringList"}
    ]


LAB_TAGS = tag_request("aws-reliability-lab", "Project", "Repo", "ManagedBy")
# The create-time placeholder: a literal asterisk where the new engine's ID will be (Phase B3).
ENGINE_PLACEHOLDER = f"arn:aws:bedrock-agentcore:{R}:{A}:policy-engine/*"
# The same for a new runtime: CreateAgentRuntime checks CreateAgentRuntimeEndpoint (DEFAULT) on it.
RUNTIME_PLACEHOLDER = f"arn:aws:bedrock-agentcore:{R}:{A}:runtime/*"
# The runtime's workload identity, which CreateAgentRuntime creates and then tags with the runtime's tags.
WORKLOAD_IDENTITY_DIRECTORY = f"arn:aws:bedrock-agentcore:{R}:{A}:workload-identity-directory/default"
WORKLOAD_IDENTITY = f"{WORKLOAD_IDENTITY_DIRECTORY}/workload-identity"

# (role, action, resource, context, expected decision)
CASES = [
    ("rl-triage", "bedrock:InvokeModel", f"arn:aws:bedrock:{R}::foundation-model/amazon.nova-lite-v1:0", [], "allowed"),
    ("rl-triage", "bedrock:InvokeModel", f"arn:aws:bedrock:{R}::foundation-model/amazon.nova-pro-v1:0", [], "implicitDeny"),
    ("rl-triage", "bedrock-agentcore:InvokeGateway", f"{GW}/rl-tools-cases-a1b2c3d4e5", [], "allowed"),
    ("rl-triage", "bedrock-agentcore:InvokeGateway", f"{GW}/rl-tools-live-a1b2c3d4e5", [], "implicitDeny"),
    ("rl-triage", "ssm:SendCommand", f"arn:aws:ssm:{R}:{A}:document/rl-evidence", [], "implicitDeny"),
    ("rl-triage", "lambda:InvokeFunction", f"arn:aws:lambda:{R}:{A}:function:rl-tool-cases", [], "implicitDeny"),
    ("rl-apply", "bedrock-agentcore:CreateGateway", "*", TAGGED, "allowed"),
    ("rl-apply", "bedrock-agentcore:CreateGateway", "*", ctx(**{"aws:RequestedRegion": R}), "implicitDeny"),
    ("rl-apply", "bedrock-agentcore:CreatePolicyEngine", "*", ctx(**{"aws:RequestTag/Project": "other", "aws:RequestedRegion": R}), "implicitDeny"),
    ("rl-apply", "bedrock-agentcore:DeleteGateway", f"{GW}/rl-tools-cases-a1b2c3", [], "allowed"),
    ("rl-apply", "bedrock-agentcore:DeleteGateway", f"{GW}/someone-elses-gw-a1b2c3", [], "implicitDeny"),
    ("rl-apply", "iam:PassRole", f"arn:aws:iam::{A}:role/rl/rl-tool-cases", ctx(**{"iam:PassedToService": "lambda.amazonaws.com"}), "allowed"),
    ("rl-apply", "iam:PassRole", f"arn:aws:iam::{A}:role/rl/rl-tool-cases", ctx(**{"iam:PassedToService": "ec2.amazonaws.com"}), "implicitDeny"),
    ("rl-apply", "iam:PassRole", f"arn:aws:iam::{A}:role/rl-apply", ctx(**{"iam:PassedToService": "lambda.amazonaws.com"}), "implicitDeny"),
    ("rl-apply", "iam:CreateRole", f"arn:aws:iam::{A}:role/rl/anything", [], "implicitDeny"),
    ("rl-apply", "iam:PutRolePolicy", f"arn:aws:iam::{A}:role/rl-apply", [], "implicitDeny"),
    ("rl-apply", "s3:PutObject", f"{EVIDENCE}/cases/c001/node_disk.txt", OWN, "allowed"),
    ("rl-apply", "s3:PutObject", f"{EVIDENCE}/cases/c001/node_disk.txt", FOREIGN, "implicitDeny"),
    ("rl-apply", "s3:PutObject", f"{EVIDENCE}/live/0123abcd.txt", OWN, "implicitDeny"),
    ("rl-apply", "s3:PutObject", f"{STATE}/project47/bootstrap/terraform.tfstate", OWN, "implicitDeny"),
    ("rl-apply", "s3:PutObject", f"{STATE}/project47/infra/terraform.tfstate", OWN, "allowed"),
    ("rl-apply", "s3:PutBucketPolicy", EVIDENCE, OWN, "allowed"),
    ("rl-apply", "s3:PutBucketPolicy", EVIDENCE, FOREIGN, "implicitDeny"),
    ("rl-apply", "s3:CreateBucket", EVIDENCE, [], "allowed"),
    ("rl-apply", "s3:CreateBucket", "arn:aws:s3:::someone-elses-bucket", [], "implicitDeny"),
    ("rl-apply", "ssm:SendCommand", f"arn:aws:ssm:{R}:{A}:document/rl-evidence", [], "implicitDeny"),
    ("rl-plan", "bedrock-agentcore:InvokeGateway", f"{GW}/rl-tools-cases-a1b2c3", [], "implicitDeny"),
    ("rl-plan", "s3:GetObject", f"{STATE}/project47/infra/terraform.tfstate", OWN, "allowed"),
    ("rl-plan", "s3:GetObject", f"{STATE}/project47/infra/terraform.tfstate", FOREIGN, "implicitDeny"),
    ("rl-plan", "s3:GetObject", f"{STATE}/other-project/terraform.tfstate", OWN, "implicitDeny"),
    ("rl-plan", "s3:GetObject", f"{EVIDENCE}/cases/c001/node_disk.txt", OWN, "implicitDeny"),
    ("rl-tool-cases", "s3:GetObject", f"{EVIDENCE}/cases/c001/node_disk.txt", OWN, "allowed"),
    ("rl-tool-cases", "s3:GetObject", f"{EVIDENCE}/cases/c001/node_disk.txt", FOREIGN, "implicitDeny"),
    ("rl-tool-cases", "s3:GetObject", f"{EVIDENCE}/live/0123abcd.txt", OWN, "implicitDeny"),
    ("rl-tool-cases", "s3:ListBucket", EVIDENCE, OWN, "implicitDeny"),
    ("rl-gateway-cases", "lambda:InvokeFunction", f"arn:aws:lambda:{R}:{A}:function:rl-tool-cases", [], "allowed"),
    ("rl-gateway-cases", "lambda:InvokeFunction", f"arn:aws:lambda:{R}:{A}:function:rl-tool-live", [], "implicitDeny"),
    ("rl-gateway-cases", "bedrock-agentcore:AuthorizeAction", f"{GW}/rl-tools-live-a1b2c3", [], "implicitDeny"),
    # Brief 8: only rl-approval-flow sends rl-runbook; only rl-approver answers a task token.
    ("rl-gateway-cases", "lambda:InvokeFunction", f"arn:aws:lambda:{R}:{A}:function:rl-proposal-dev", [], "allowed"),
    ("rl-gateway-cases", "lambda:InvokeFunction", f"arn:aws:lambda:{R}:{A}:function:rl-proposal-live", [], "implicitDeny"),
    ("rl-approval-flow", "ssm:SendCommand", RUNBOOK, [], "allowed"),
    ("rl-approval-flow", "ssm:SendCommand", f"arn:aws:ssm:{R}:{A}:document/rl-evidence", [], "implicitDeny"),
    ("rl-approval-flow", "ssm:SendCommand", f"arn:aws:ssm:{R}::document/AWS-RunShellScript", [], "implicitDeny"),
    ("rl-approval-flow", "ssm:SendCommand", INSTANCE, ctx(**{"ssm:resourceTag/Project": "project44"}), "allowed"),
    ("rl-approval-flow", "ssm:SendCommand", INSTANCE, ctx(**{"ssm:resourceTag/Project": "aws-reliability-lab"}), "implicitDeny"),  # node_tag only
    ("rl-approval-flow", "ssm:SendCommand", INSTANCE, ctx(**{"ssm:resourceTag/Project": "project43"}), "implicitDeny"),  # Brief 3's node
    ("rl-approval-flow", "ssm:SendCommand", INSTANCE, ctx(**{"ssm:resourceTag/Project": "other"}), "implicitDeny"),
    ("rl-approval-flow", "ssm:SendCommand", INSTANCE, LAB_INSTANCE, "implicitDeny"),  # a node only the live tool may read
    ("rl-approval-flow", "ssm:SendCommand", INSTANCE, [], "implicitDeny"),
    ("rl-approval-flow", "states:SendTaskSuccess", "*", IN_REGION, "implicitDeny"),
    ("rl-approval-flow", "lambda:InvokeFunction", f"arn:aws:lambda:{R}:{A}:function:rl-approval-record", [], "allowed"),
    ("rl-approval-flow", "lambda:InvokeFunction", f"arn:aws:lambda:{R}:{A}:function:rl-tool-cases", [], "implicitDeny"),
    ("rl-approval-fn", "s3:PutObject", f"{AUDIT}/audit/2026-12-20/live-x/000-received.json", OWN, "allowed"),
    ("rl-approval-fn", "s3:PutObject", f"{AUDIT}/audit/2026-12-20/live-x/000-received.json", FOREIGN, "implicitDeny"),
    ("rl-approval-fn", "s3:PutObject", f"{AUDIT}/other/x.json", OWN, "implicitDeny"),
    ("rl-approval-fn", "s3:DeleteObject", f"{AUDIT}/audit/2026-12-20/live-x/000-received.json", OWN, "implicitDeny"),
    ("rl-approval-fn", "s3:BypassGovernanceRetention", f"{AUDIT}/audit/2026-12-20/live-x/000-received.json", OWN, "implicitDeny"),
    ("rl-approval-fn", "s3:PutObjectRetention", f"{AUDIT}/audit/2026-12-20/live-x/000-received.json", OWN, "implicitDeny"),
    ("rl-approval-fn", "dynamodb:DeleteItem", TABLE, [], "implicitDeny"),
    ("rl-approval-fn", "ssm:SendCommand", RUNBOOK, [], "implicitDeny"),
    ("rl-approval-fn", "ssm:PutParameter", KILL_SWITCH, [], "implicitDeny"),
    ("rl-approval-fn", "states:SendTaskSuccess", "*", IN_REGION, "implicitDeny"),
    ("rl-approval-fn", "sns:Publish", TOPIC, [], "allowed"),
    ("rl-approval-fn", "sns:Publish", f"arn:aws:sns:{R}:{A}:other-topic", [], "implicitDeny"),
    ("rl-approval-fn", "sns:Subscribe", TOPIC, [], "implicitDeny"),
    ("rl-triage", "sns:Publish", TOPIC, [], "implicitDeny"),
    ("rl-plan", "sns:Publish", TOPIC, [], "implicitDeny"),
    ("rl-plan", "sns:GetTopicAttributes", TOPIC, [], "allowed"),
    ("rl-proposal-fn", "states:StartExecution", APPROVAL, [], "allowed"),
    ("rl-proposal-fn", "states:StartExecution", f"arn:aws:states:{R}:{A}:stateMachine:other", [], "implicitDeny"),
    ("rl-proposal-fn", "states:SendTaskSuccess", "*", IN_REGION, "implicitDeny"),
    ("rl-proposal-fn", "ssm:SendCommand", RUNBOOK, [], "implicitDeny"),
    ("rl-proposal-fn", "ssm:PutParameter", KILL_SWITCH, [], "implicitDeny"),
    ("rl-approver", "states:SendTaskSuccess", "*", IN_REGION, "allowed"),
    ("rl-approver", "states:SendTaskFailure", "*", IN_REGION, "allowed"),
    ("rl-approver", "states:SendTaskSuccess", "*", ctx(**{"aws:RequestedRegion": "us-east-1"}), "implicitDeny"),
    ("rl-approver", "states:StartExecution", APPROVAL, [], "implicitDeny"),
    ("rl-approver", "ssm:SendCommand", RUNBOOK, [], "implicitDeny"),
    ("rl-approver", "dynamodb:PutItem", TABLE, [], "implicitDeny"),
    ("rl-approver", "dynamodb:GetItem", TABLE, [], "allowed"),
    ("rl-approver", "s3:GetObject", f"{AUDIT}/audit/2026-12-20/live-x/001-decision.json", OWN, "implicitDeny"),
    ("rl-approver", "ssm:PutParameter", KILL_SWITCH, [], "implicitDeny"),
    ("rl-triage", "states:SendTaskSuccess", "*", IN_REGION, "implicitDeny"),
    ("rl-triage", "states:StartExecution", APPROVAL, [], "implicitDeny"),
    ("rl-triage", "ssm:SendCommand", RUNBOOK, [], "implicitDeny"),
    ("rl-triage", "lambda:InvokeFunction", f"arn:aws:lambda:{R}:{A}:function:rl-proposal-dev", [], "implicitDeny"),
    ("rl-plan", "s3:GetObject", f"{AUDIT}/audit/2026-12-20/live-x/000-received.json", OWN, "allowed"),
    ("rl-plan", "s3:GetObject", f"{AUDIT}/audit/2026-12-20/live-x/000-received.json", FOREIGN, "implicitDeny"),
    ("rl-plan", "s3:ListBucketVersions", AUDIT, ctx(**{"s3:ResourceAccount": A, "s3:prefix": "audit/2026-12-20/"}), "allowed"),
    ("rl-plan", "s3:ListBucketVersions", AUDIT, ctx(**{"s3:ResourceAccount": A, "s3:prefix": "other/"}), "implicitDeny"),
    ("rl-plan", "s3:PutObject", f"{AUDIT}/audit/2026-12-20/live-x/000-received.json", OWN, "implicitDeny"),
    ("rl-plan", "s3:BypassGovernanceRetention", f"{AUDIT}/audit/2026-12-20/live-x/000-received.json", OWN, "implicitDeny"),
    ("rl-plan", "states:SendTaskSuccess", "*", IN_REGION, "implicitDeny"),
    ("rl-plan", "states:StartExecution", APPROVAL, [], "implicitDeny"),
    ("rl-agent", "ssm:SendCommand", RUNBOOK, [], "implicitDeny"),
    ("rl-agent", "states:SendTaskSuccess", "*", IN_REGION, "implicitDeny"),
    ("rl-agent", "states:StartExecution", APPROVAL, [], "implicitDeny"),
    ("rl-tool-live", "ssm:SendCommand", RUNBOOK, [], "implicitDeny"),
    ("rl-tool-live", "states:SendTaskSuccess", "*", IN_REGION, "implicitDeny"),
    ("rl-apply", "ssm:SendCommand", RUNBOOK, [], "implicitDeny"),
    ("rl-apply", "states:SendTaskSuccess", "*", IN_REGION, "implicitDeny"),
    ("rl-apply", "states:StartExecution", APPROVAL, [], "implicitDeny"),
    ("rl-apply", "s3:PutObject", f"{AUDIT}/audit/2026-12-20/live-x/000-received.json", OWN, "implicitDeny"),
    ("rl-apply", "s3:BypassGovernanceRetention", f"{AUDIT}/audit/2026-12-20/live-x/000-received.json", OWN, "allowed"),
    # Session B (B1)
    ("rl-tool-live", "ssm:GetParameter", f"arn:aws:ssm:{R}:{A}:parameter/rl/agent/enabled", [], "allowed"),
    ("rl-tool-live", "ssm:PutParameter", f"arn:aws:ssm:{R}:{A}:parameter/rl/agent/enabled", [], "implicitDeny"),
    # Brief 9: the test hook of the loop drill. The tool reads it and never writes it.
    ("rl-tool-live", "ssm:GetParameter", f"arn:aws:ssm:{R}:{A}:parameter/rl/drill/tool-fault", [], "allowed"),
    ("rl-tool-live", "ssm:PutParameter", f"arn:aws:ssm:{R}:{A}:parameter/rl/drill/tool-fault", [], "implicitDeny"),
    ("rl-agent", "ssm:PutParameter", f"arn:aws:ssm:{R}:{A}:parameter/rl/drill/tool-fault", [], "implicitDeny"),
    ("rl-tool-live", "ssm:SendCommand", f"arn:aws:ssm:{R}:{A}:document/rl-evidence", [], "allowed"),
    ("rl-tool-live", "ssm:SendCommand", f"arn:aws:ssm:{R}::document/AWS-RunShellScript", [], "implicitDeny"),
    ("rl-tool-live", "ssm:SendCommand", INSTANCE, LAB_INSTANCE, "allowed"),
    ("rl-tool-live", "ssm:SendCommand", INSTANCE, OTHER_INSTANCE, "implicitDeny"),
    ("rl-tool-live", "ssm:SendCommand", INSTANCE, [], "implicitDeny"),
    ("rl-tool-live", "ssm:GetCommandInvocation", "*", IN_REGION, "allowed"),
    ("rl-tool-live", "ssm:GetCommandInvocation", "*", ctx(**{"aws:RequestedRegion": "us-east-1"}), "implicitDeny"),
    ("rl-tool-live", "s3:PutObject", f"{EVIDENCE}/live/0123abcd.txt", OWN, "allowed"),
    ("rl-tool-live", "s3:PutObject", f"{EVIDENCE}/live/0123abcd.txt", FOREIGN, "implicitDeny"),
    ("rl-tool-live", "s3:PutObject", f"{EVIDENCE}/cases/c001/node_disk.txt", OWN, "implicitDeny"),
    ("rl-tool-live", "s3:GetObject", f"{EVIDENCE}/cases/c001/node_disk.txt", OWN, "implicitDeny"),
    ("rl-gateway-live", "lambda:InvokeFunction", f"arn:aws:lambda:{R}:{A}:function:rl-tool-live", [], "allowed"),
    ("rl-gateway-live", "lambda:InvokeFunction", f"arn:aws:lambda:{R}:{A}:function:rl-tool-cases", [], "implicitDeny"),
    ("rl-gateway-live", "lambda:InvokeFunction", f"arn:aws:lambda:{R}:{A}:function:rl-proposal-live", [], "allowed"),
    ("rl-gateway-live", "lambda:InvokeFunction", f"arn:aws:lambda:{R}:{A}:function:rl-proposal-dev", [], "implicitDeny"),
    ("rl-gateway-live", "bedrock-agentcore:AuthorizeAction", f"{GW}/rl-tools-live-a1b2c3", [], "allowed"),
    ("rl-gateway-live", "bedrock-agentcore:AuthorizeAction", f"{GW}/rl-tools-cases-a1b2c3", [], "implicitDeny"),
    ("rl-agent", "bedrock-agentcore:InvokeGateway", f"{GW}/rl-tools-cases-a1b2c3d4e5", [], "allowed"),
    ("rl-agent", "bedrock-agentcore:InvokeGateway", f"{GW}/rl-tools-live-a1b2c3d4e5", [], "allowed"),
    ("rl-agent", "bedrock-agentcore:InvokeGateway", f"{GW}/someone-elses-gw-a1b2c3", [], "implicitDeny"),
    ("rl-agent", "bedrock:InvokeModel", f"arn:aws:bedrock:{R}::foundation-model/amazon.nova-pro-v1:0", [], "implicitDeny"),
    ("rl-agent", "cloudwatch:PutMetricData", "*", ctx(**{"aws:RequestedRegion": R, "cloudwatch:namespace": "bedrock-agentcore"}), "allowed"),
    ("rl-agent", "cloudwatch:PutMetricData", "*", ctx(**{"aws:RequestedRegion": R, "cloudwatch:namespace": "AWS/Lambda"}), "implicitDeny"),
    ("rl-agent", "ssm:SendCommand", f"arn:aws:ssm:{R}:{A}:document/rl-evidence", [], "implicitDeny"),
    ("rl-agent", "lambda:InvokeFunction", f"arn:aws:lambda:{R}:{A}:function:rl-tool-live", [], "implicitDeny"),
    # Session B (B3): tagging a new policy engine at creation
    ("rl-apply", "bedrock-agentcore:TagResource", ENGINE_PLACEHOLDER, LAB_TAGS, "allowed"),
    ("rl-apply", "bedrock-agentcore:TagResource", ENGINE_PLACEHOLDER, tag_request("aws-reliability-lab", "Project", "Owner"), "implicitDeny"),
    ("rl-apply", "bedrock-agentcore:TagResource", ENGINE_PLACEHOLDER, tag_request("other", "Project"), "implicitDeny"),
    ("rl-apply", "bedrock-agentcore:TagResource", f"arn:aws:bedrock-agentcore:{R}:{A}:policy-engine/other_engine-a1b2c3d4e5", LAB_TAGS, "implicitDeny"),
    ("rl-plan", "bedrock-agentcore:TagResource", ENGINE_PLACEHOLDER, LAB_TAGS, "implicitDeny"),
    # Session B (B5): bedrock-agentcore:AllowVendedLogDeliveryForResource on a gateway has no case here on
    # purpose. The simulator knows the action only for memory and payment-manager resources and answers
    # implicitDeny for a gateway even under "Resource": "*", so it can prove nothing either way. The
    # service itself asks for it on a gateway (PutDeliverySource, CloudTrail 2026-12-17).
    # tools/tests/test_vended_log_grant.py pins the statement in the golden file instead.
    # Step 13 of project47 (decision O2): the fields of the live gateway's log delivery are changed in place
    ("rl-apply", "logs:UpdateDeliveryConfiguration", f"arn:aws:logs:{R}:{A}:delivery:a1B2c3D4e5F6g7H8", [], "allowed"),
    ("rl-apply", "logs:UpdateDeliveryConfiguration", f"arn:aws:logs:{R}:{A}:delivery-source:other-logs", [], "implicitDeny"),
    ("rl-plan", "logs:UpdateDeliveryConfiguration", f"arn:aws:logs:{R}:{A}:delivery:a1B2c3D4e5F6g7H8", [], "implicitDeny"),
    # Brief 7 (A0)
    ("rl-agent", "s3:GetObjectVersion", f"{ZIP}/agent.zip", OWN, "allowed"),
    ("rl-agent", "s3:GetObjectVersion", f"{ZIP}/agent.zip", FOREIGN, "implicitDeny"),
    ("rl-agent", "s3:PutObject", f"{ZIP}/agent.zip", OWN, "implicitDeny"),
    ("rl-agent", "bedrock-agentcore:UpdateAgentRuntime", f"{RT}-a1b2c3d4e5", [], "implicitDeny"),
    ("rl-agent", "bedrock-agentcore:InvokeAgentRuntime", f"{RT}-a1b2c3d4e5", [], "implicitDeny"),
    ("rl-agent", "xray:GetSamplingTargets", "*", IN_REGION, "allowed"),
    ("rl-agent", "logs:CreateLogGroup", f"arn:aws:logs:{R}:{A}:log-group:/aws/bedrock-agentcore/runtimes/rl_agent-a1b2c3d4e5-DEFAULT", [], "allowed"),
    ("rl-agent", "logs:CreateLogGroup", f"arn:aws:logs:{R}:{A}:log-group:/aws/lambda/rl-tool-live", [], "implicitDeny"),
    ("rl-apply", "bedrock-agentcore:CreateAgentRuntime", "*", TAGGED, "allowed"),
    ("rl-apply", "bedrock-agentcore:CreateAgentRuntime", "*", IN_REGION, "implicitDeny"),
    ("rl-apply", "bedrock-agentcore:UpdateAgentRuntime", f"{RT}-a1b2c3d4e5", [], "allowed"),
    ("rl-apply", "bedrock-agentcore:UpdateAgentRuntime", f"arn:aws:bedrock-agentcore:{R}:{A}:runtime/other_agent-a1b2c3d4e5", [], "implicitDeny"),
    ("rl-apply", "bedrock-agentcore:ListAgentRuntimeVersions", "*", IN_REGION, "allowed"),
    ("rl-apply", "iam:CreateServiceLinkedRole", SLR, ctx(**{"iam:AWSServiceName": "runtime-identity.bedrock-agentcore.amazonaws.com"}), "allowed"),
    ("rl-apply", "iam:CreateServiceLinkedRole", f"arn:aws:iam::{A}:role/aws-service-role/ecs.amazonaws.com/AWSServiceRoleForECS", ctx(**{"iam:AWSServiceName": "ecs.amazonaws.com"}), "implicitDeny"),
    ("rl-apply", "s3:PutObject", f"{ZIP}/agent.zip", OWN, "allowed"),
    ("rl-apply", "s3:PutObject", f"{STATE}/project47/infra-agent/terraform.tfstate", OWN, "allowed"),
    ("rl-plan", "bedrock-agentcore:GetAgentRuntime", f"{RT}-a1b2c3d4e5", [], "allowed"),
    ("rl-plan", "bedrock-agentcore:UpdateAgentRuntime", f"{RT}-a1b2c3d4e5", [], "implicitDeny"),
    ("rl-plan", "s3:GetObject", f"{STATE}/project47/infra-agent/terraform.tfstate", OWN, "allowed"),
    ("rl-plan", "ssm:GetParameter", f"arn:aws:ssm:{R}:{A}:parameter/rl/agent/gateway-url", [], "allowed"),
    ("rl-plan", "ssm:GetParameter", f"arn:aws:ssm:{R}:{A}:parameter/rl/agent/cases-gateway-url", [], "allowed"),
    ("rl-apply", "ssm:PutParameter", f"arn:aws:ssm:{R}:{A}:parameter/rl/agent/cases-gateway-url", [], "allowed"),
    ("rl-ci-agent-plan", "ssm:GetParameter", f"arn:aws:ssm:{R}:{A}:parameter/rl/agent/cases-gateway-url", [], "allowed"),
    ("rl-ci-agent-deploy", "ssm:PutParameter", f"arn:aws:ssm:{R}:{A}:parameter/rl/agent/cases-gateway-url", [], "implicitDeny"),
    ("rl-ci-agent-plan", "s3:GetObject", f"{STATE}/project47/infra-agent/terraform.tfstate", OWN, "allowed"),
    ("rl-ci-agent-plan", "s3:PutObject", f"{STATE}/project47/infra-agent/terraform.tfstate", OWN, "implicitDeny"),
    ("rl-ci-agent-plan", "s3:PutObject", f"{STATE}/project47/infra-agent/terraform.tfstate.tflock", OWN, "allowed"),
    ("rl-ci-agent-plan", "s3:PutObject", f"{STATE}/project47/plans/0123abc-42-1.tfplan", OWN, "allowed"),
    ("rl-ci-agent-plan", "s3:GetObject", f"{STATE}/project47/infra/terraform.tfstate", OWN, "explicitDeny"),
    ("rl-ci-agent-plan", "s3:ListBucket", STATE, ctx(**{"s3:ResourceAccount": A, "s3:prefix": "project47/infra-agent/env:/"}), "allowed"),
    ("rl-ci-agent-plan", "s3:ListBucket", STATE, ctx(**{"s3:ResourceAccount": A, "s3:prefix": "project47/"}), "implicitDeny"),
    ("rl-ci-agent-plan", "bedrock-agentcore:GetAgentRuntime", f"{RT}-a1b2c3d4e5", [], "allowed"),
    ("rl-ci-agent-plan", "bedrock-agentcore:UpdateAgentRuntime", f"{RT}-a1b2c3d4e5", [], "implicitDeny"),
    ("rl-ci-agent-plan", "s3:GetObjectTagging", f"{ZIP}/agent.zip", OWN, "allowed"),
    ("rl-ci-agent-plan", "s3:GetObjectTagging", f"{ZIP}/agent.zip", FOREIGN, "implicitDeny"),
    ("rl-ci-agent-plan", "s3:PutObjectTagging", f"{ZIP}/agent.zip", OWN, "implicitDeny"),
    ("rl-ci-agent-plan", "s3:PutObject", f"{ZIP}/agent.zip", OWN, "implicitDeny"),
    ("rl-ci-agent-deploy", "bedrock-agentcore:UpdateAgentRuntimeEndpoint", f"{RT}-a1b2c3d4e5/runtime-endpoint/live", [], "allowed"),
    ("rl-ci-agent-deploy", "bedrock-agentcore:CreateAgentRuntime", "*", TAGGED, "allowed"),
    ("rl-ci-agent-deploy", "bedrock-agentcore:CreateAgentRuntimeEndpoint", RUNTIME_PLACEHOLDER, [], "allowed"),
    ("rl-ci-agent-deploy", "bedrock-agentcore:UpdateAgentRuntimeEndpoint", RUNTIME_PLACEHOLDER, [], "implicitDeny"),
    ("rl-ci-agent-deploy", "bedrock-agentcore:DeleteAgentRuntime", RUNTIME_PLACEHOLDER, [], "implicitDeny"),
    ("rl-ci-agent-deploy", "bedrock-agentcore:CreateAgentRuntimeEndpoint", f"arn:aws:bedrock-agentcore:{R}:{A}:runtime/other_agent-a1b2c3d4e5", [], "implicitDeny"),
    ("rl-apply", "bedrock-agentcore:CreateAgentRuntimeEndpoint", RUNTIME_PLACEHOLDER, [], "allowed"),
    ("rl-ci-agent-plan", "bedrock-agentcore:CreateAgentRuntimeEndpoint", RUNTIME_PLACEHOLDER, [], "implicitDeny"),
    ("rl-plan", "bedrock-agentcore:CreateAgentRuntimeEndpoint", RUNTIME_PLACEHOLDER, [], "implicitDeny"),
    ("rl-ci-agent-deploy", "bedrock-agentcore:TagResource", f"{WORKLOAD_IDENTITY}/rl_agent-a1b2c3d4e5", LAB_TAGS, "allowed"),
    ("rl-apply", "bedrock-agentcore:TagResource", f"{WORKLOAD_IDENTITY}/rl_agent-a1b2c3d4e5", LAB_TAGS, "allowed"),
    ("rl-ci-agent-deploy", "bedrock-agentcore:TagResource", f"{WORKLOAD_IDENTITY}/rl_agent-a1b2c3d4e5", tag_request("other", "Project"), "implicitDeny"),
    ("rl-ci-agent-deploy", "bedrock-agentcore:TagResource", f"{WORKLOAD_IDENTITY}/rl_agent-a1b2c3d4e5", tag_request("aws-reliability-lab", "Project", "Owner"), "implicitDeny"),
    ("rl-ci-agent-deploy", "bedrock-agentcore:TagResource", f"{WORKLOAD_IDENTITY}/rl-tools-cases-a1b2c3d4e5", LAB_TAGS, "implicitDeny"),
    ("rl-ci-agent-deploy", "bedrock-agentcore:UntagResource", f"{WORKLOAD_IDENTITY}/rl_agent-a1b2c3d4e5", [], "implicitDeny"),
    ("rl-ci-agent-plan", "bedrock-agentcore:TagResource", f"{WORKLOAD_IDENTITY}/rl_agent-a1b2c3d4e5", LAB_TAGS, "implicitDeny"),
    # IAM checks the same TagResource on the directory as well, as it does for CreateWorkloadIdentity.
    ("rl-ci-agent-deploy", "bedrock-agentcore:TagResource", WORKLOAD_IDENTITY_DIRECTORY, LAB_TAGS, "allowed"),
    ("rl-apply", "bedrock-agentcore:TagResource", WORKLOAD_IDENTITY_DIRECTORY, LAB_TAGS, "allowed"),
    ("rl-ci-agent-deploy", "bedrock-agentcore:TagResource", WORKLOAD_IDENTITY_DIRECTORY, tag_request("other", "Project"), "implicitDeny"),
    ("rl-ci-agent-deploy", "bedrock-agentcore:UntagResource", WORKLOAD_IDENTITY_DIRECTORY, [], "implicitDeny"),
    ("rl-ci-agent-plan", "bedrock-agentcore:TagResource", WORKLOAD_IDENTITY_DIRECTORY, LAB_TAGS, "implicitDeny"),
    ("rl-ci-agent-deploy", "bedrock-agentcore:UpdateGateway", f"{GW}/rl-tools-live-a1b2c3", [], "implicitDeny"),
    ("rl-ci-agent-deploy", "bedrock-agentcore:UpdatePolicy", f"arn:aws:bedrock-agentcore:{R}:{A}:policy-engine/rl_tools-a1b2c3/policy/p1", [], "implicitDeny"),
    ("rl-ci-agent-deploy", "iam:PassRole", f"arn:aws:iam::{A}:role/rl/rl-agent", ctx(**{"iam:PassedToService": "bedrock-agentcore.amazonaws.com"}), "allowed"),
    ("rl-ci-agent-deploy", "iam:PassRole", f"arn:aws:iam::{A}:role/rl/rl-tool-live", ctx(**{"iam:PassedToService": "bedrock-agentcore.amazonaws.com"}), "implicitDeny"),
    ("rl-ci-agent-deploy", "iam:PassRole", f"arn:aws:iam::{A}:role/rl/rl-agent", ctx(**{"iam:PassedToService": "lambda.amazonaws.com"}), "implicitDeny"),
    ("rl-ci-agent-deploy", "iam:UpdateAssumeRolePolicy", f"arn:aws:iam::{A}:role/rl/ci/rl-ci-agent-deploy", [], "explicitDeny"),
    ("rl-ci-agent-deploy", "iam:UpdateOpenIDConnectProviderThumbprint", f"arn:aws:iam::{A}:oidc-provider/token.actions.githubusercontent.com", [], "explicitDeny"),
    ("rl-ci-agent-deploy", "s3:PutObject", f"{ZIP}/agent.zip", OWN, "allowed"),
    ("rl-ci-agent-deploy", "s3:PutObject", f"{STATE}/project47/bootstrap/terraform.tfstate", OWN, "explicitDeny"),
    ("rl-ci-agent-deploy", "s3:DeleteObject", f"{STATE}/project47/plans/0123abc-42-1.tfplan", OWN, "allowed"),
    ("rl-ci-agent-deploy", "s3:BypassGovernanceRetention", f"{ZIP}/agent.zip", OWN, "explicitDeny"),
    ("rl-ci-agent-deploy", "ssm:PutParameter", f"arn:aws:ssm:{R}:{A}:parameter/rl/agent/enabled", [], "implicitDeny"),
    # The operator (PLAN.md, K2 and S2): live only, never DEFAULT; the kill switch, nothing else.
    ("rl-operator", "bedrock-agentcore:InvokeAgentRuntime", f"{RT}-a1b2c3d4e5", [], "allowed"),
    ("rl-operator", "bedrock-agentcore:InvokeAgentRuntime", f"{RT}-a1b2c3d4e5/runtime-endpoint/live", [], "allowed"),
    ("rl-operator", "bedrock-agentcore:InvokeAgentRuntime", f"{RT}-a1b2c3d4e5/runtime-endpoint/DEFAULT", [], "implicitDeny"),
    ("rl-operator", "bedrock-agentcore:InvokeAgentRuntime", f"arn:aws:bedrock-agentcore:{R}:{A}:runtime/other_agent-a1b2c3d4e5", [], "implicitDeny"),
    ("rl-operator", "bedrock-agentcore:StopRuntimeSession", f"{RT}-a1b2c3d4e5/runtime-endpoint/live", [], "allowed"),
    ("rl-operator", "bedrock-agentcore:UpdateAgentRuntimeEndpoint", f"{RT}-a1b2c3d4e5/runtime-endpoint/live", [], "implicitDeny"),
    ("rl-operator", "ssm:GetParameter", f"arn:aws:ssm:{R}:{A}:parameter/rl/agent/enabled", [], "allowed"),
    ("rl-operator", "ssm:PutParameter", f"arn:aws:ssm:{R}:{A}:parameter/rl/agent/enabled", [], "allowed"),
    ("rl-operator", "ssm:PutParameter", f"arn:aws:ssm:{R}:{A}:parameter/rl/agent/gateway-url", [], "implicitDeny"),
    ("rl-operator", "bedrock:InvokeModel", f"arn:aws:bedrock:{R}::foundation-model/amazon.nova-lite-v1:0", [], "implicitDeny"),
    # Brief 8: the operator sends no command at all, and explicit denies keep the runbook, the workflow
    # and the audit record out of its reach.
    ("rl-operator", "ssm:SendCommand", f"arn:aws:ssm:{R}:{A}:document/rl-drill", [], "implicitDeny"),
    ("rl-operator", "ssm:SendCommand", f"arn:aws:ssm:{R}:{A}:document/rl-evidence", [], "implicitDeny"),
    ("rl-operator", "ssm:SendCommand", f"arn:aws:ssm:{R}::document/AWS-RunShellScript", [], "implicitDeny"),
    *[("rl-operator", a, RUNBOOK, [], "explicitDeny") for a in OPERATOR_RUNBOOK_DENIES],
    ("rl-operator", "ssm:UpdateAssociation", ASSOCIATION, [], "explicitDeny"),
    *[("rl-operator", a, APPROVAL, [], "explicitDeny") for a in ("states:StartExecution", "states:UpdateStateMachine", "states:DeleteStateMachine")],
    *[("rl-operator", "states:StartExecution", f"{APPROVAL}:{q}", [], "explicitDeny") for q in ("1", "live")],  # a version, an alias
    *[("rl-operator", a, f"arn:aws:states:{R}:{A}:execution:rl-approval:live-0123abcd", [], "explicitDeny") for a in ("states:StopExecution", "states:RedriveExecution")],
    *[("rl-operator", a, "*", IN_REGION, "explicitDeny") for a in ("states:SendTaskSuccess", "states:SendTaskFailure")],
    *[("rl-operator", a, AUDIT_RECORD, OWN, "explicitDeny") for a in OPERATOR_AUDIT_OBJECT_DENIES],
    *[("rl-operator", a, AUDIT, OWN, "explicitDeny") for a in OPERATOR_AUDIT_BUCKET_DENIES],
    # The same role with WIDE: the wide allow is real (first three), and every explicit deny still wins.
    ("rl-operator+wide", "ssm:SendCommand", f"arn:aws:ssm:{R}:{A}:document/rl-drill", [], "allowed"),
    ("rl-operator+wide", "states:DescribeStateMachine", APPROVAL, [], "allowed"),
    ("rl-operator+wide", "s3:GetObject", AUDIT_RECORD, OWN, "allowed"),
    *[("rl-operator+wide", a, RUNBOOK, [], "explicitDeny") for a in OPERATOR_RUNBOOK_DENIES],
    ("rl-operator+wide", "ssm:UpdateAssociation", ASSOCIATION, [], "explicitDeny"),
    *[("rl-operator+wide", a, APPROVAL, [], "explicitDeny") for a in ("states:StartExecution", "states:UpdateStateMachine", "states:DeleteStateMachine")],
    *[("rl-operator+wide", "states:StartExecution", f"{APPROVAL}:{q}", [], "explicitDeny") for q in ("1", "live")],
    *[("rl-operator+wide", a, f"arn:aws:states:{R}:{A}:execution:rl-approval:live-0123abcd", [], "explicitDeny") for a in ("states:StopExecution", "states:RedriveExecution")],
    *[("rl-operator+wide", a, "*", IN_REGION, "explicitDeny") for a in ("states:SendTaskSuccess", "states:SendTaskFailure")],
    *[("rl-operator+wide", a, AUDIT_RECORD, OWN, "explicitDeny") for a in OPERATOR_AUDIT_OBJECT_DENIES],
    *[("rl-operator+wide", a, AUDIT, OWN, "explicitDeny") for a in OPERATOR_AUDIT_BUCKET_DENIES],
    ("rl-triage", "bedrock-agentcore:InvokeAgentRuntime", f"{RT}-a1b2c3d4e5/runtime-endpoint/live", [], "implicitDeny"),
    ("rl-plan", "bedrock-agentcore:InvokeAgentRuntime", f"{RT}-a1b2c3d4e5/runtime-endpoint/live", [], "implicitDeny"),
]


# Findings accepted by design, by (role, policy, issue code). Anything else of type ERROR, WARNING or
# SECURITY_WARNING fails the check.
ACCEPTED = {
    # The pull request statement names the subject "...:pull_request", which has no branch to pin. It
    # requires the workflow name instead (PLAN.md decision D1, as in Brief 5b).
    ("rl-ci-agent-plan", "trust", "SPECIFIC_GITHUB_REPO_AND_BRANCH_RECOMMENDED"),
}


def inline_policy(document: dict) -> dict:
    (policy,) = document["inline_policies"].values()
    return policy


def all_policies(document: dict) -> list[dict]:
    """The inline policy and every attached managed policy: together they decide what the role may do."""
    return [inline_policy(document), *document.get("managed_policies", {}).values()]


def validate(analyzer, documents: dict[str, dict]) -> int:
    problems = 0
    for role, document in sorted(documents.items()):
        checks = [("trust", document["trust_policy"], "RESOURCE_POLICY", "AWS::IAM::AssumeRolePolicyDocument"),
                  ("inline", inline_policy(document), "IDENTITY_POLICY", None)]
        for label, policy, policy_type, resource_type in checks:
            kwargs = {"policyDocument": json.dumps(policy), "policyType": policy_type}
            if resource_type:
                kwargs["validatePolicyResourceType"] = resource_type
            findings = [f for page in analyzer.get_paginator("validate_policy").paginate(**kwargs) for f in page["findings"]]
            print(f"validate  {role:18} {label:7} findings={len(findings)}")
            for finding in findings:
                accepted = (role, label, finding["issueCode"]) in ACCEPTED
                print(f"          {finding['findingType']} {finding['issueCode']}{' (accepted)' if accepted else ''}: {finding['findingDetails'][:200]}")
                problems += finding["findingType"] in ("ERROR", "SECURITY_WARNING", "WARNING") and not accepted
    return problems


def validate_parts(analyzer, parts: dict[str, dict]) -> int:
    problems = 0
    for name, policy in sorted(parts.items()):
        kwargs = {"policyDocument": json.dumps(policy), "policyType": "IDENTITY_POLICY"}
        findings = [f for page in analyzer.get_paginator("validate_policy").paginate(**kwargs) for f in page["findings"]]
        print(f"validate  {name:18} part    findings={len(findings)}")
        for finding in findings:
            print(f"          {finding['findingType']} {finding['issueCode']}: {finding['findingDetails'][:200]}")
            problems += finding["findingType"] in ("ERROR", "SECURITY_WARNING", "WARNING")
    return problems


def validate_resource_policies(analyzer, policies: dict[str, dict]) -> int:
    problems = 0
    for name, document in sorted(policies.items()):
        kwargs = {"policyDocument": json.dumps(document["policy"]), "policyType": "RESOURCE_POLICY"}
        findings = [f for page in analyzer.get_paginator("validate_policy").paginate(**kwargs) for f in page["findings"]]
        print(f"validate  {name:26} {document['service']:5} findings={len(findings)}")
        for finding in findings:
            print(f"          {finding['findingType']} {finding['issueCode']}: {finding['findingDetails'][:200]}")
            problems += finding["findingType"] in ("ERROR", "SECURITY_WARNING", "WARNING")
    return problems


def simulate(iam, documents: dict[str, dict]) -> int:
    failures = 0
    for role, action, resource, context, expected in CASES:
        result = iam.simulate_custom_policy(
            PolicyInputList=[json.dumps(p) for p in all_policies(documents[role])],
            ActionNames=[action], ResourceArns=[resource], ContextEntries=context,
        )
        got = result["EvaluationResults"][0]["EvalDecision"]
        failures += got != expected
        print(f"simulate  {'PASS' if got == expected else 'FAIL'}  {role:17} {action:38} {got:13} {resource.rsplit(':', 1)[-1]}")
    print(f"simulate  {len(CASES) - failures} of {len(CASES)} as expected")
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--profile", default="default")
    args = parser.parse_args()

    import boto3  # imported here so that --help works without boto3

    session = boto3.Session(profile_name=args.profile, region_name=R)
    documents = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(GOLDEN.glob("*.json"))}
    policies = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted((GOLDEN / "resource-policies").glob("*.json"))}
    # Policy parts that no role carries yet (none since rl-operator exists): validated and simulated on their own.
    parts = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted((GOLDEN / "parts").glob("*.json"))}
    # The managed policy (rl-agent-stack) is validated once on its own; the roles carry it for simulation.
    parts.update({p.stem: json.loads(p.read_text(encoding="utf-8"))["policy"] for p in sorted((GOLDEN / "managed").glob("*.json"))})
    analyzer = session.client("accessanalyzer")
    problems = validate(analyzer, documents) + validate_parts(analyzer, parts) + validate_resource_policies(analyzer, policies)
    documents.update({name: {"inline_policies": {name: policy}} for name, policy in parts.items()})
    # Simulated only, never validated or applied: rl-operator's own policy plus WIDE.
    documents["rl-operator+wide"] = {**documents["rl-operator"], "managed_policies": {"wide": WIDE}}
    failures = simulate(session.client("iam"), documents)
    return 1 if problems or failures else 0


if __name__ == "__main__":
    sys.exit(main())
