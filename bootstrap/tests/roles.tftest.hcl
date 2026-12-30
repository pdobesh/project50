# Runs with a mocked provider: no AWS credentials, no network calls to AWS. CI runs it on every PR.
#
# Two kinds of checks:
#   1. Golden files: every role, rendered for account 111122223333, must equal
#      tests/golden/<role>.json exactly (path, session length, trust policy, inline policy,
#      exclusive lists). A changed policy changes its golden file in the same pull request, so the
#      reviewer reads the full rendered policy, not only the template diff.
#   2. Rules that must hold whatever the golden files say: no wildcard actions, "*" resources only
#      for listed actions, who may hold which dangerous action, trust policies.

mock_provider "aws" {
  mock_data "aws_caller_identity" {
    defaults = {
      account_id = "111122223333"
      arn        = "arn:aws:iam::111122223333:user/reader"
      user_id    = "reader"
    }
  }

  # The one managed policy (its ARN is computed by AWS; the mock fills in what AWS would return).
  mock_resource "aws_iam_policy" {
    override_during = plan
    defaults = {
      arn = "arn:aws:iam::111122223333:policy/rl/rl-agent-stack"
    }
  }
}

variables {
  reader_principal_arns = ["arn:aws:iam::111122223333:user/reader"]
  apply_principal_arns  = ["arn:aws:iam::111122223333:user/admin"]
  # Brief 8
  approver_principal_arns = ["arn:aws:iam::111122223333:user/approver"]
}

run "roles_equal_their_golden_files" {
  command = plan

  assert {
    condition = alltrue([
      for name, doc in output.managed_policy_documents :
      fileexists("tests/golden/managed/${name}.json") && jsonencode(doc) == jsonencode(jsondecode(file("tests/golden/managed/${name}.json")))
    ]) && toset(keys(output.managed_policy_documents)) == toset([for f in fileset("tests/golden/managed", "*.json") : trimsuffix(f, ".json")])
    error_message = "Managed policies differ from their golden files. Rendered managed policies: ${jsonencode({ for name, doc in output.managed_policy_documents : name => doc if !fileexists("tests/golden/managed/${name}.json") || jsonencode(doc) != jsonencode(try(jsondecode(file("tests/golden/managed/${name}.json")), null)) })}"
  }

  assert {
    condition = alltrue([
      for part, doc in output.unattached_policy_parts :
      fileexists("tests/golden/parts/${part}.json") && jsonencode(doc) == jsonencode(jsondecode(file("tests/golden/parts/${part}.json")))
    ])
    error_message = "Policy parts differ from their golden files. Rendered policy parts: ${jsonencode({ for part, doc in output.unattached_policy_parts : part => doc if !fileexists("tests/golden/parts/${part}.json") || jsonencode(doc) != jsonencode(try(jsondecode(file("tests/golden/parts/${part}.json")), null)) })}"
  }

  assert {
    condition = toset(keys(output.role_documents)) == toset([
      for f in fileset("tests/golden", "*.json") : trimsuffix(f, ".json")
    ])
    error_message = "Every role needs tests/golden/<role>.json, and every golden file needs a role."
  }

  assert {
    condition = alltrue([
      for role, doc in output.role_documents :
      fileexists("tests/golden/${role}.json") && jsonencode(doc) == jsonencode(jsondecode(file("tests/golden/${role}.json")))
    ])
    error_message = "Rendered roles differ from their golden files: ${join(", ", [for role, doc in output.role_documents : role if !fileexists("tests/golden/${role}.json") || jsonencode(doc) != jsonencode(try(jsondecode(file("tests/golden/${role}.json")), null))])}. Rendered: ${jsonencode({ for role, doc in output.role_documents : role => doc if !fileexists("tests/golden/${role}.json") || jsonencode(doc) != jsonencode(try(jsondecode(file("tests/golden/${role}.json")), null)) })}"
  }
}

run "statements_follow_the_wildcard_rules" {
  command = plan

  assert {
    condition = alltrue(flatten([
      for role, doc in output.role_documents : [
        for name, policy in merge(doc.inline_policies, doc.managed_policies) : [
          for s in policy.Statement : [for a in flatten([try(s.Action, []), try(s.NotAction, [])]) : !strcontains(a, "*")]
        ]
      ]
    ]))
    error_message = "No action may contain a wildcard, not even in a Deny."
  }

  # Deny statements: the CI roles (no condition, never on "*"), and Brief 8's part of rl-operator
  # (Action and Resource; a condition only on "*", where the next asserts require the region).
  assert {
    condition = alltrue(flatten([
      for role, doc in output.role_documents : [
        for name, policy in merge(doc.inline_policies, doc.managed_policies) : [
          for s in policy.Statement :
          s.Effect == "Allow" ? contains(keys(s), "Action") && length(setsubtract(keys(s), ["Sid", "Effect", "Action", "Resource", "Condition"])) == 0 : (
            (
              s.Effect == "Deny" && doc.path == "/rl/ci/" && !contains(flatten([s.Resource]), "*")
              && length(setsubtract(keys(s), ["Sid", "Effect", "Action", "NotAction", "Resource"])) == 0
              ) || (
              s.Effect == "Deny" && role == "rl-operator" && contains(keys(s), "Action")
              && length(setsubtract(keys(s), ["Sid", "Effect", "Action", "Resource", "Condition"])) == 0
              && (!contains(keys(s), "Condition") || contains(flatten([s.Resource]), "*"))
            )
          )
        ]
      ]
    ]))
    error_message = "Allow statements have Sid, Effect, Action, Resource and optional Condition only (no NotAction, NotResource or Principal). Deny statements are only in the CI roles under /rl/ci/, without a condition and never on \"*\", and in rl-operator (Brief 8), with Action and Resource and a condition only on \"*\"."
  }

  # The only actions that may run on "*": the three AgentCore creates have no resource type in the
  # service authorization reference (they are tied to a tag instead), six list calls and the EC2
  # instance lookup, the two SSM reads of a command's results, four X-Ray writes and sampling reads,
  # and CloudWatch metrics (which are tied to a namespace instead). None of these has a resource type
  # to narrow (ADR 0003; Brief 7 adds the runtime create, the three runtime lists and three X-Ray
  # actions). Brief 8 adds ec2:DescribeInstances and the two task results of rl-approver, and
  # states:ValidateStateMachineDefinition for rl-apply (the AWS provider calls it before it creates a
  # state machine; the action has no resource type, so the denied request names stateMachine:*).
  assert {
    condition = alltrue(flatten([
      for role, doc in output.role_documents : [
        for name, policy in merge(doc.inline_policies, doc.managed_policies) : [
          for s in policy.Statement : [
            for a in flatten([try(s.Action, [])]) : contains([
              "bedrock-agentcore:CreateGateway",
              "bedrock-agentcore:CreatePolicyEngine",
              "bedrock-agentcore:CreateAgentRuntime",
              "bedrock-agentcore:ListGateways",
              "bedrock-agentcore:ListPolicyEngines",
              "bedrock-agentcore:ListAgentRuntimes",
              "bedrock-agentcore:ListAgentRuntimeVersions",
              "bedrock-agentcore:ListAgentRuntimeEndpoints",
              "ssm:DescribeParameters",
              "ec2:DescribeInstances",
              "ssm:GetCommandInvocation",
              "states:SendTaskSuccess",
              "states:SendTaskFailure",
              "ssm:ListCommandInvocations",
              "xray:PutTraceSegments",
              "xray:PutTelemetryRecords",
              "xray:GetSamplingRules",
              "xray:GetSamplingTargets",
              "cloudwatch:PutMetricData",
              "states:ValidateStateMachineDefinition",
            ], a)
          ] if contains(flatten([s.Resource]), "*")
        ]
      ]
    ]))
    error_message = "\"Resource\": \"*\" is allowed only for the twenty listed actions."
  }

  assert {
    condition = alltrue(flatten([
      for role, doc in output.role_documents : [
        for name, policy in merge(doc.inline_policies, doc.managed_policies) : [
          for s in policy.Statement :
          try(s.Condition.StringEquals["aws:RequestedRegion"], "") == "eu-north-1"
          if contains(flatten([s.Resource]), "*")
        ]
      ]
    ]))
    error_message = "Every statement on \"*\" carries the region condition."
  }

  assert {
    condition = alltrue(flatten([
      for role, doc in output.role_documents : [
        for name, policy in merge(doc.inline_policies, doc.managed_policies) : [
          for s in policy.Statement :
          try(s.Condition.StringEquals["aws:RequestTag/Project"], "") == "aws-reliability-lab"
          if length(setintersection(toset(flatten([try(s.Action, [])])), ["bedrock-agentcore:CreateGateway", "bedrock-agentcore:CreatePolicyEngine", "bedrock-agentcore:CreateAgentRuntime"])) > 0
        ]
      ]
    ]))
    error_message = "Gateways, policy engines and agent runtimes may only be created with the tag Project = aws-reliability-lab."
  }

  # S3 bucket ARNs carry no account: without this condition a bucket of the same name in another
  # account (after a delete, or created first) would be trusted. CreateBucket alone is exempt: the bucket
  # it names does not exist yet, and a new bucket is always the caller's own.
  assert {
    condition = alltrue(flatten([
      for role, doc in output.role_documents : [
        for name, policy in merge(doc.inline_policies, doc.managed_policies) : [
          for s in policy.Statement :
          try(s.Condition.StringEquals["s3:ResourceAccount"], "") == "111122223333"
          if s.Effect == "Allow" && anytrue([for a in flatten([try(s.Action, [])]) : startswith(a, "s3:")]) && toset(flatten([try(s.Action, [])])) != toset(["s3:CreateBucket"])
        ]
      ]
    ]))
    error_message = "Every S3 Allow statement other than s3:CreateBucket carries s3:ResourceAccount = the account's own ID."
  }

  assert {
    condition = alltrue([
      for role, doc in output.role_documents :
      length(jsonencode(values(doc.inline_policies)[0])) <= 10240
    ])
    error_message = "An inline policy is longer than the IAM limit of 10,240 characters."
  }

  assert {
    condition = alltrue([
      for name, doc in output.managed_policy_documents : length(jsonencode(doc.policy)) <= 6144
    ])
    error_message = "A managed policy is longer than the IAM limit of 6,144 characters."
  }
}

run "dangerous_actions_stay_where_they_belong" {
  command = plan

  # IAM: rl-plan reads its own lab roles; rl-apply and rl-ci-agent-deploy pass roles and create the
  # runtime identity's service-linked role; nobody else touches IAM. Deny statements name IAM reads
  # in NotAction only.
  assert {
    condition = alltrue(flatten([
      for role, doc in output.role_documents : [
        for name, policy in merge(doc.inline_policies, doc.managed_policies) : [
          for s in policy.Statement : [
            for a in flatten([try(s.Action, [])]) :
            role == "rl-plan" ? contains(["iam:GetRole", "iam:GetRolePolicy", "iam:ListRolePolicies", "iam:ListAttachedRolePolicies", "iam:ListRoleTags"], a) :
            contains(["rl-apply", "rl-ci-agent-deploy"], role) ? contains(["iam:PassRole", "iam:CreateServiceLinkedRole"], a) : false
            if startswith(a, "iam:") && s.Effect == "Allow"
          ]
        ]
      ]
    ]))
    error_message = "Only rl-plan (read), rl-apply and rl-ci-agent-deploy (iam:PassRole, iam:CreateServiceLinkedRole) may have IAM actions."
  }

  assert {
    condition = alltrue(flatten([
      for name, policy in merge(output.role_documents["rl-ci-agent-deploy"].inline_policies, output.role_documents["rl-ci-agent-deploy"].managed_policies) : [
        for s in policy.Statement :
        s.Resource == "arn:aws:iam::111122223333:role/rl/rl-agent" &&
        jsonencode(s.Condition) == jsonencode({ StringEquals = { "iam:PassedToService" = "bedrock-agentcore.amazonaws.com" } })
        if contains(flatten([try(s.Action, [])]), "iam:PassRole")
      ]
    ]))
    error_message = "rl-ci-agent-deploy may pass rl-agent to AgentCore and nothing else."
  }

  assert {
    condition = alltrue(flatten([
      for role, doc in output.role_documents : [
        for name, policy in merge(doc.inline_policies, doc.managed_policies) : [
          for s in policy.Statement :
          contains(["rl-apply", "rl-ci-agent-deploy"], role)
          && toset(flatten([try(s.Action, [])])) == toset(["iam:CreateServiceLinkedRole"])
          && s.Resource == "arn:aws:iam::111122223333:role/aws-service-role/runtime-identity.bedrock-agentcore.amazonaws.com/AWSServiceRoleForBedrockAgentCoreRuntimeIdentity"
          && jsonencode(s.Condition) == jsonencode({ StringEquals = { "iam:AWSServiceName" = "runtime-identity.bedrock-agentcore.amazonaws.com" } })
          if contains(flatten([try(s.Action, [])]), "iam:CreateServiceLinkedRole")
        ]
      ]
    ]))
    error_message = "Only rl-apply and rl-ci-agent-deploy may create a service-linked role, and only the runtime identity's."
  }

  assert {
    condition = alltrue(flatten([
      for name, policy in merge(output.role_documents["rl-apply"].inline_policies, output.role_documents["rl-apply"].managed_policies) : [
        for s in policy.Statement :
        s.Resource == "arn:aws:iam::111122223333:role/rl/*" &&
        length(setsubtract(toset(flatten([s.Condition.StringEquals["iam:PassedToService"]])), ["lambda.amazonaws.com", "bedrock-agentcore.amazonaws.com", "states.amazonaws.com"])) == 0
        if contains(flatten([try(s.Action, [])]), "iam:PassRole")
      ]
    ]))
    error_message = "rl-apply may pass only roles under /rl/, and only to Lambda, AgentCore and Step Functions."
  }

  # CreateGateway with tags checks TagResource on the placeholder ARN gateway/* before the gateway has
  # an ID (first infra apply, Phase A5). IAM's literal asterisk $${*} matches that placeholder only; a
  # plain * would match every gateway in the account, the lab's and anybody else's.
  assert {
    condition = alltrue(flatten([
      for role, doc in output.role_documents : [
        for name, policy in merge(doc.inline_policies, doc.managed_policies) : [
          for s in policy.Statement : [
            for r in flatten([s.Resource]) : !endswith(r, ":gateway/*") && !endswith(r, ":policy-engine/*") && !endswith(r, ":runtime/*")
          ]
        ]
      ]
    ]))
    error_message = "No statement may name every gateway, policy engine or runtime; write the create-time placeholder with IAM's literal asterisk $${*}."
  }

  # CreateAgentRuntime also creates the DEFAULT endpoint, and IAM checks CreateAgentRuntimeEndpoint on
  # the placeholder runtime/* before the runtime has an ID (first infra-agent apply, run 50341105863).
  # That one action is allowed there without tag conditions, because it takes no tags; nothing else is.
  assert {
    condition = alltrue(flatten([
      for role, doc in output.role_documents : [
        for name, policy in merge(doc.inline_policies, doc.managed_policies) : [
          for s in policy.Statement :
          contains(["rl-apply", "rl-ci-agent-deploy"], role) && (
            (
              toset(flatten([try(s.Action, [])])) == toset(["bedrock-agentcore:TagResource"])
              && try(s.Condition.StringEquals["aws:RequestTag/Project"], "") == "aws-reliability-lab"
              && length(setsubtract(toset(try(s.Condition["ForAllValues:StringEquals"]["aws:TagKeys"], ["(missing)"])), ["Project", "Repo", "ManagedBy"])) == 0
            )
            || (
              toset(flatten([try(s.Action, [])])) == toset(["bedrock-agentcore:CreateAgentRuntimeEndpoint"])
              && alltrue([for r in flatten([s.Resource]) : endswith(r, ":runtime/$${*}")])
            )
          )
          if anytrue([for r in flatten([s.Resource]) : endswith(r, "/$${*}")])
        ]
      ]
    ]))
    error_message = "On a create-time placeholder ARN only rl-apply and rl-ci-agent-deploy may act: tag with Project = aws-reliability-lab and the lab's three tag keys, or create the DEFAULT endpoint of a new runtime."
  }

  # CreateGateway creates the gateway's workload identity with the caller's credentials (first infra
  # apply, Phase A5). The action needs both resources of the request: the directory and the identity,
  # which is named like the gateway ID. CreateAgentRuntime and DeleteAgentRuntime do the same for the
  # runtime's identity (PLAN.md, A0). CreateAgentRuntime then tags the runtime's identity with the
  # runtime's tags (second infra-agent apply, run 50783685597), and IAM checks that TagResource on
  # the directory too (third apply, run 50800436826): the same two resources as the create, with
  # Project = aws-reliability-lab and the lab's three tag keys. Nothing else may touch workload identities.
  assert {
    condition = alltrue(flatten([
      for role, doc in output.role_documents : [
        for name, policy in merge(doc.inline_policies, doc.managed_policies) : [
          for s in policy.Statement :
          (
            role == "rl-apply"
            && toset(flatten([try(s.Action, [])])) == toset(["bedrock-agentcore:CreateWorkloadIdentity"])
            && toset(flatten([s.Resource])) == toset([
              "arn:aws:bedrock-agentcore:eu-north-1:111122223333:workload-identity-directory/default",
              "arn:aws:bedrock-agentcore:eu-north-1:111122223333:workload-identity-directory/default/workload-identity/rl-tools-*",
            ])
            ) || (
            contains(["rl-apply", "rl-ci-agent-deploy"], role)
            && toset(flatten([try(s.Action, [])])) == toset(["bedrock-agentcore:CreateWorkloadIdentity", "bedrock-agentcore:DeleteWorkloadIdentity"])
            && toset(flatten([s.Resource])) == toset([
              "arn:aws:bedrock-agentcore:eu-north-1:111122223333:workload-identity-directory/default",
              "arn:aws:bedrock-agentcore:eu-north-1:111122223333:workload-identity-directory/default/workload-identity/rl_agent-*",
            ])
            ) || (
            contains(["rl-apply", "rl-ci-agent-deploy"], role)
            && toset(flatten([try(s.Action, [])])) == toset(["bedrock-agentcore:TagResource"])
            && toset(flatten([s.Resource])) == toset([
              "arn:aws:bedrock-agentcore:eu-north-1:111122223333:workload-identity-directory/default",
              "arn:aws:bedrock-agentcore:eu-north-1:111122223333:workload-identity-directory/default/workload-identity/rl_agent-*",
            ])
            && try(s.Condition.StringEquals["aws:RequestTag/Project"], "") == "aws-reliability-lab"
            && length(setsubtract(toset(try(s.Condition["ForAllValues:StringEquals"]["aws:TagKeys"], ["(missing)"])), ["Project", "Repo", "ManagedBy"])) == 0
          )
          if anytrue([for a in flatten([try(s.Action, [])]) : strcontains(a, "WorkloadIdentity")])
          || anytrue([for r in flatten([s.Resource]) : strcontains(r, ":workload-identity-directory/")])
        ]
      ]
    ]))
    error_message = "Only rl-apply (gateways and runtime) and rl-ci-agent-deploy (runtime) may touch workload identities, in the default directory, for identities named rl-tools-* or rl_agent-*; tagging only rl_agent-* and its directory, with the lab's tags."
  }

  # Only the live tool (Session B, rl-evidence) and the approval workflow may send an SSM command.
  # A Deny of it (rl-operator, Brief 8) grants nothing, so only Allow statements count.
  assert {
    condition = alltrue(flatten([
      for role, doc in output.role_documents : [
        for name, policy in merge(doc.inline_policies, doc.managed_policies) : [
          for s in policy.Statement : !contains(flatten([try(s.Action, [])]), "ssm:SendCommand") if s.Effect == "Allow" && !contains(["rl-tool-live", "rl-approval-flow"], role)
        ]
      ]
    ]))
    error_message = "ssm:SendCommand belongs to rl-tool-live and rl-approval-flow only."
  }

  # Brief 8, CLAUDE.md: only rl-approval-flow may send rl-runbook, and it may send nothing else:
  # one statement on the document, one on the instances tagged as Brief 4's node (node_tag,
  # PLAN.md open point 13).
  assert {
    condition = alltrue(flatten([
      for name, policy in output.role_documents["rl-approval-flow"].inline_policies : [
        for s in policy.Statement :
        flatten([s.Resource]) == ["arn:aws:ssm:eu-north-1:111122223333:document/rl-runbook"] ||
        (flatten([s.Resource]) == ["arn:aws:ec2:eu-north-1:111122223333:instance/*"] && jsonencode(s.Condition) == jsonencode({ StringEquals = { "ssm:resourceTag/Project" = "project44" } }))
        if contains(flatten([try(s.Action, [])]), "ssm:SendCommand")
      ]
    ]))
    error_message = "rl-approval-flow sends rl-runbook only, and only to instances tagged Project = project44 (node_tag)."
  }

  # No other role that may send a command (rl-tool-live, when Brief 6 Session B comes over) may name
  # rl-runbook, a document wildcard or "*" in that statement.
  assert {
    condition = alltrue(flatten([
      for role, doc in output.role_documents : [
        for name, policy in doc.inline_policies : [
          for s in policy.Statement : [
            for r in flatten([s.Resource]) :
            r != "*" && !strcontains(r, ":document/rl-runbook") && !can(regex(":document/[^:]*\\*", r))
          ] if role != "rl-approval-flow" && s.Effect == "Allow" && contains(flatten([try(s.Action, [])]), "ssm:SendCommand")
        ]
      ]
    ]))
    error_message = "Only rl-approval-flow may send rl-runbook; no SendCommand statement names a document wildcard or \"*\"."
  }

  # Gateway roles invoke tool functions; rl-approval-flow invokes the four workflow functions.
  assert {
    condition = alltrue(flatten([
      for role, doc in output.role_documents : [
        for name, policy in doc.inline_policies : [
          for s in policy.Statement :
          startswith(role, "rl-gateway-") || (role == "rl-approval-flow" && alltrue([for r in flatten([s.Resource]) : can(regex(":function:rl-approval-(validate|register|check|record)$", r))]))
          if contains(flatten([try(s.Action, [])]), "lambda:InvokeFunction")
        ]
      ]
    ]))
    error_message = "lambda:InvokeFunction belongs to the gateway roles and, for the four workflow functions, to rl-approval-flow."
  }

  # Brief 8, decision P1: each gateway role invokes its own tool function and its own submit_proposal
  # function, never the other gateway's. The origin of a proposal follows from the function.
  assert {
    condition = alltrue(flatten([
      for role, functions in {
        "rl-gateway-cases" = ["rl-tool-cases", "rl-proposal-dev"]
        "rl-gateway-live"  = ["rl-tool-live", "rl-proposal-live"]
        } : [
        for name, policy in output.role_documents[role].inline_policies : [
          for s in policy.Statement : sort(distinct([for r in flatten([s.Resource]) : regex("function:(.+)$", r)[0]])) == sort(functions)
          if contains(flatten([try(s.Action, [])]), "lambda:InvokeFunction")
        ]
      ]
    ]))
    error_message = "rl-gateway-cases invokes rl-tool-cases and rl-proposal-dev; rl-gateway-live invokes rl-tool-live and rl-proposal-live; nothing else."
  }

  # Brief 8: who may decide, start, write the audit record and bypass its lock.
  assert {
    condition = alltrue(flatten([
      for role, doc in output.role_documents : [
        for name, policy in doc.inline_policies : [
          for s in policy.Statement : role == "rl-approver" if try(s.Effect, "") == "Allow" && length(setintersection(toset(flatten([try(s.Action, [])])), ["states:SendTaskSuccess", "states:SendTaskFailure"])) > 0
        ]
      ]
    ]))
    error_message = "states:SendTaskSuccess and states:SendTaskFailure belong to rl-approver only."
  }

  assert {
    condition = alltrue(flatten([
      for role, doc in output.role_documents : [
        for name, policy in doc.inline_policies : [
          for s in policy.Statement :
          role == "rl-proposal-fn" && flatten([s.Resource]) == ["arn:aws:states:eu-north-1:111122223333:stateMachine:rl-approval"]
          if try(s.Effect, "") == "Allow" && contains(flatten([try(s.Action, [])]), "states:StartExecution")
        ]
      ]
    ]))
    error_message = "states:StartExecution belongs to rl-proposal-fn only, on rl-approval only."
  }

  assert {
    condition = alltrue(flatten([
      for role, doc in output.role_documents : [
        for name, policy in doc.inline_policies : [
          for s in policy.Statement : role == "rl-apply" if try(s.Effect, "") == "Allow" && contains(flatten([try(s.Action, [])]), "s3:BypassGovernanceRetention")
        ]
      ]
    ]))
    error_message = "s3:BypassGovernanceRetention is allowed to rl-apply only (removing the lab); the CI roles deny it explicitly."
  }

  # And only the evidence document, only on the nodes that take part in live triage. SendCommand
  # authorizes the document and each target instance; a tag condition on the document statement would
  # never match.
  assert {
    condition = alltrue(flatten([
      for name, policy in merge(output.role_documents["rl-tool-live"].inline_policies, output.role_documents["rl-tool-live"].managed_policies) : [
        for s in policy.Statement :
        toset(flatten([try(s.Action, [])])) == toset(["ssm:SendCommand"]) && (
          (jsonencode(flatten([s.Resource])) == jsonencode(["arn:aws:ssm:eu-north-1:111122223333:document/rl-evidence"]) && try(s.Condition, null) == null)
          || (jsonencode(flatten([s.Resource])) == jsonencode(["arn:aws:ec2:eu-north-1:111122223333:instance/*"])
          && jsonencode(s.Condition) == jsonencode({ StringEquals = { "ssm:resourceTag/RlLiveTarget" = "true" } }))
        ) if contains(flatten([try(s.Action, [])]), "ssm:SendCommand")
      ]
    ]))
    error_message = "rl-tool-live may send the document rl-evidence and nothing else, to instances tagged RlLiveTarget = true only."
  }

  # Writes under live/ in the evidence bucket come from the live tool only; it may write nowhere else.
  assert {
    condition = alltrue(flatten([
      for role, doc in output.role_documents : [
        for name, policy in merge(doc.inline_policies, doc.managed_policies) : [
          for s in policy.Statement : [
            for r in flatten([s.Resource]) :
            role == "rl-tool-live" ? r == "arn:aws:s3:::rl-evidence-111122223333-eu-north-1/live/*" : !strcontains(r, "/live/")
          ] if contains(flatten([try(s.Action, [])]), "s3:PutObject")
        ]
      ]
    ]))
    error_message = "s3:PutObject under live/ belongs to rl-tool-live, and rl-tool-live writes only there."
  }

  assert {
    condition = alltrue(flatten([
      for role, doc in output.role_documents : [
        for name, policy in merge(doc.inline_policies, doc.managed_policies) : [
          for s in policy.Statement :
          try(s.Condition.StringEquals["cloudwatch:namespace"], "") == "bedrock-agentcore"
          if contains(flatten([try(s.Action, [])]), "cloudwatch:PutMetricData")
        ]
      ]
    ]))
    error_message = "cloudwatch:PutMetricData only into the namespace bedrock-agentcore."
  }

  # The live gateway: rl-agent calls it, rl-apply manages it (policy creation calls the gateway).
  assert {
    condition = alltrue(flatten([
      for role, doc in output.role_documents : [
        for name, policy in merge(doc.inline_policies, doc.managed_policies) : [
          for s in policy.Statement : contains(["rl-agent", "rl-apply"], role)
          if contains(flatten([try(s.Action, [])]), "bedrock-agentcore:InvokeGateway") && anytrue([
            for r in flatten([s.Resource]) : endswith(r, ":gateway/rl-tools-live-*") || endswith(r, ":gateway/rl-tools-*")
          ])
        ]
      ]
    ]))
    error_message = "Only rl-agent and rl-apply may invoke the live gateway."
  }

  assert {
    condition = toset(flatten([
      for name, policy in merge(output.role_documents["rl-agent"].inline_policies, output.role_documents["rl-agent"].managed_policies) : [
        for s in policy.Statement : flatten([try(s.Action, [])])
      ]
      ])) == toset([
      "bedrock:InvokeModel", "bedrock-agentcore:InvokeGateway", "s3:GetObject", "s3:GetObjectVersion",
      "logs:CreateLogGroup", "logs:DescribeLogStreams", "logs:DescribeLogGroups", "logs:CreateLogStream", "logs:PutLogEvents",
      "xray:PutTraceSegments", "xray:PutTelemetryRecords", "xray:GetSamplingRules", "xray:GetSamplingTargets", "cloudwatch:PutMetricData",
    ])
    error_message = "rl-agent has two business permissions (one model, both gateways), reads its zip, and writes its own telemetry, nothing else."
  }

  # Its one AgentCore action is calling a gateway: it can never change a runtime, an endpoint or a
  # gateway, not even its own.
  assert {
    condition = alltrue(flatten([
      for name, policy in merge(output.role_documents["rl-agent"].inline_policies, output.role_documents["rl-agent"].managed_policies) : [
        for s in policy.Statement : [
          for a in flatten([try(s.Action, [])]) : a == "bedrock-agentcore:InvokeGateway" if startswith(a, "bedrock-agentcore:")
        ]
      ]
    ]))
    error_message = "rl-agent has no AgentCore control-plane action."
  }

  assert {
    condition = alltrue(flatten([
      for name, policy in merge(output.role_documents["rl-agent"].inline_policies, output.role_documents["rl-agent"].managed_policies) : [
        for s in policy.Statement :
        s.Resource == "arn:aws:s3:::rl-artifacts-111122223333-eu-north-1/agent/*"
        if anytrue([for a in flatten([try(s.Action, [])]) : startswith(a, "s3:")])
      ]
    ]))
    error_message = "rl-agent reads S3 only under agent/ in the artifacts bucket."
  }

  assert {
    condition = alltrue(flatten([
      for name, policy in merge(output.role_documents["rl-agent"].inline_policies, output.role_documents["rl-agent"].managed_policies) : [
        for s in policy.Statement :
        toset(flatten([s.Resource])) == toset([
          "arn:aws:bedrock-agentcore:eu-north-1:111122223333:gateway/rl-tools-cases-*",
          "arn:aws:bedrock-agentcore:eu-north-1:111122223333:gateway/rl-tools-live-*",
        ]) if contains(flatten([try(s.Action, [])]), "bedrock-agentcore:InvokeGateway")
      ]
    ]))
    error_message = "rl-agent invokes exactly the two lab gateways."
  }

  # Only gateway roles may invoke a tool function directly.
  assert {
    condition = alltrue(flatten([
      for role, doc in output.role_documents : [
        for name, policy in merge(doc.inline_policies, doc.managed_policies) : [
          for s in policy.Statement : !contains(flatten([try(s.Action, [])]), "lambda:InvokeFunction") if !startswith(role, "rl-gateway-") && role != "rl-approval-flow"
        ]
      ]
    ]))
    error_message = "lambda:InvokeFunction belongs to the gateway roles and to rl-approval-flow only."
  }

  # Only rl-approval-fn writes to the audit bucket, and only under audit/.
  assert {
    condition = alltrue(flatten([
      for role, doc in output.role_documents : [
        for name, policy in merge(doc.inline_policies, doc.managed_policies) : [
          for s in policy.Statement :
          role == "rl-approval-fn" && flatten([s.Resource]) == ["arn:aws:s3:::rl-audit-111122223333-eu-north-1/audit/*"]
          if s.Effect == "Allow" && contains(flatten([try(s.Action, [])]), "s3:PutObject") && anytrue([for r in flatten([s.Resource]) : strcontains(r, ":::rl-audit-")])
        ]
      ]
    ]))
    error_message = "Only rl-approval-fn writes to the audit bucket, under audit/ only."
  }

  # The acceptance check "rl-triage cannot call the live gateway" starts here.
  assert {
    condition = alltrue(flatten([
      for name, policy in merge(output.role_documents["rl-triage"].inline_policies, output.role_documents["rl-triage"].managed_policies) : [
        for s in policy.Statement : alltrue([
          for r in flatten([s.Resource]) : endswith(r, ":gateway/rl-tools-cases-*")
        ]) if contains(flatten([try(s.Action, [])]), "bedrock-agentcore:InvokeGateway")
      ]
    ]))
    error_message = "rl-triage may invoke the cases gateway and nothing else."
  }

  assert {
    condition = toset(flatten([
      for name, policy in merge(output.role_documents["rl-triage"].inline_policies, output.role_documents["rl-triage"].managed_policies) : [
        for s in policy.Statement : flatten([try(s.Action, [])])
      ]
    ])) == toset(["bedrock:InvokeModel", "bedrock-agentcore:InvokeGateway"])
    error_message = "rl-triage has two business permissions: one model and the cases gateway."
  }
}

run "shared_parts_and_ci_roles" {
  command = plan

  # The agent statements are written once (policies/parts/): the deploy role and rl-apply carry every
  # statement of agent-stack (through the managed policy rl-agent-stack), and the CI plan role and
  # rl-plan every statement of agent-read (in their inline policies).
  assert {
    condition = alltrue(flatten([
      for part, roles in { "agent-stack" = ["rl-apply", "rl-ci-agent-deploy"], "agent-read" = ["rl-plan", "rl-ci-agent-plan"] } : [
        for role in roles : [
          for statement in output.policy_parts[part] : contains([
            for s in flatten([for p in values(merge(output.role_documents[role].inline_policies, output.role_documents[role].managed_policies)) : p.Statement]) : jsonencode(s)
          ], jsonencode(statement))
        ]
      ]
    ]))
    error_message = "rl-apply and rl-ci-agent-deploy must carry every statement of agent-stack, rl-plan and rl-ci-agent-plan every statement of agent-read."
  }

  # Runtime IDs are <name>-<10 characters>, and IAM's * also matches "/". The operator's runtime ARN
  # therefore ends in ten "?", so that it can never match an endpoint ARN such as .../DEFAULT.
  assert {
    condition = toset(flatten([
      for s in output.policy_parts["rl-operator-agent"] : flatten([s.Resource])
      ])) == toset([
      "arn:aws:bedrock-agentcore:eu-north-1:111122223333:runtime/rl_agent-??????????",
      "arn:aws:bedrock-agentcore:eu-north-1:111122223333:runtime/rl_agent-??????????/runtime-endpoint/live",
      "arn:aws:ssm:eu-north-1:111122223333:parameter/rl/agent/enabled",
      "arn:aws:ssm:eu-north-1:111122223333:parameter/rl/drill/tool-fault",
    ])
    error_message = "The agent part of rl-operator names the runtime, its endpoint live and the kill switch parameter, nothing else."
  }

  # rl-operator holds exactly its two parts, in its one inline policy, and no managed policy: Brief 7's
  # agent part (its only allows) and Brief 8's part (Deny statements only).
  assert {
    condition = (
      jsonencode(output.role_documents["rl-operator"].inline_policies["rl-operator"].Statement) == jsonencode(concat(output.policy_parts["rl-operator-agent"], output.policy_parts["rl-operator-brief8"]))
      && length(output.role_documents["rl-operator"].managed_policy_arns) == 0
      && alltrue([for s in output.policy_parts["rl-operator-brief8"] : s.Effect == "Deny"])
    )
    error_message = "rl-operator's policy is the part rl-operator-agent, then the part rl-operator-brief8 (Deny statements only), and nothing else."
  }

  # Only the operator may call the runtime or stop its sessions. (rl-apply creates the kill switch
  # parameter in infra/, so PutParameter on it is not the operator's alone.)
  assert {
    condition = alltrue(flatten([
      for role, doc in output.role_documents : [
        for name, policy in merge(doc.inline_policies, doc.managed_policies) : [
          for s in policy.Statement : role == "rl-operator"
          if s.Effect == "Allow" && length(setintersection(toset(flatten([try(s.Action, [])])), ["bedrock-agentcore:InvokeAgentRuntime", "bedrock-agentcore:StopRuntimeSession"])) > 0
        ]
      ]
    ]))
    error_message = "Only rl-operator may invoke the agent runtime or stop its sessions."
  }

  # Neither CI role reaches the gateways, the policy engine, the tools or the Brief 6 state.
  assert {
    condition = alltrue(flatten([
      for role in ["rl-ci-agent-plan", "rl-ci-agent-deploy"] : [
        for s in flatten([for p in values(merge(output.role_documents[role].inline_policies, output.role_documents[role].managed_policies)) : p.Statement]) : [
          for r in flatten([s.Resource]) :
          !strcontains(r, ":gateway/") && !strcontains(r, ":policy-engine/") && !strcontains(r, ":function:") && !strcontains(r, "rl-evidence")
          && (s.Effect == "Deny" || (!strcontains(r, "/infra/") && !strcontains(r, "/bootstrap/") && !endswith(r, "/infra/terraform.tfstate")))
        ]
      ]
    ]))
    error_message = "The CI roles reach the agent stack only: no gateway, policy engine, function, evidence or Brief 6 state."
  }

  assert {
    condition = alltrue([
      for role in ["rl-ci-agent-plan", "rl-ci-agent-deploy"] :
      length([
        for s in flatten([for p in values(merge(output.role_documents[role].inline_policies, output.role_documents[role].managed_policies)) : p.Statement]) : s
        if s.Effect == "Deny" && toset(flatten([s.Resource])) == toset([
          "arn:aws:iam::111122223333:role/rl/ci/*",
          "arn:aws:iam::111122223333:policy/rl/rl-agent-stack",
          "arn:aws:iam::111122223333:oidc-provider/token.actions.githubusercontent.com",
          "arn:aws:s3:::tfstate-111122223333-eu-north-1/project47/bootstrap/*",
          "arn:aws:s3:::tfstate-111122223333-eu-north-1/project47/infra/*",
        ])
      ]) == 1
    ])
    error_message = "Each CI role denies everything but reads on the CI roles, the shared managed policy and the OIDC provider, and everything on the Brief 6 state keys."
  }

  # The plan role writes nothing but its state lock and plan files, and otherwise only reads.
  assert {
    condition = alltrue(flatten([
      for s in values(output.role_documents["rl-ci-agent-plan"].inline_policies)[0].Statement : [
        for r in flatten([s.Resource]) :
        endswith(r, "/project47/infra-agent/terraform.tfstate.tflock") || endswith(r, "/project47/plans/*")
      ] if s.Effect == "Allow" && length(setintersection(toset(flatten([try(s.Action, [])])), ["s3:PutObject", "s3:DeleteObject"])) > 0
    ]))
    error_message = "rl-ci-agent-plan writes only its state lock and plan files."
  }

  assert {
    condition = alltrue(flatten([
      for s in values(output.role_documents["rl-ci-agent-plan"].inline_policies)[0].Statement : [
        for a in flatten([try(s.Action, [])]) :
        contains(["s3:PutObject", "s3:DeleteObject"], a) || can(regex("^[a-z0-9-]+:(Get|List|Describe)[A-Za-z]*$", a))
      ] if s.Effect == "Allow"
    ]))
    error_message = "rl-ci-agent-plan only reads, apart from S3 writes on its lock and plan files."
  }
}

run "trust_and_shape_of_every_role" {
  command = plan

  assert {
    condition = alltrue([
      for role, doc in output.role_documents :
      doc.max_session_duration == 3600 && toset(doc.exclusive_inline) == toset([role]) && toset(keys(doc.inline_policies)) == toset([role])
      && jsonencode(sort(doc.managed_policy_arns)) == jsonencode(contains(["rl-apply", "rl-ci-agent-deploy"], role) ? ["arn:aws:iam::111122223333:policy/rl/rl-agent-stack"] : [])
    ])
    error_message = "Every role: one-hour sessions, exactly one inline policy named like the role. The one managed policy, rl-agent-stack, is attached to rl-apply and rl-ci-agent-deploy and to no other role."
  }

  assert {
    condition = alltrue([
      for role, doc in output.role_documents :
      doc.path == (contains(["rl-plan", "rl-apply", "rl-triage", "rl-approver", "rl-operator"], role) ? "/" : startswith(role, "rl-ci-") ? "/rl/ci/" : "/rl/")
    ])
    error_message = "Service roles live under /rl/ (the only path rl-apply may pass), GitHub Actions roles under /rl/ci/, the owner's roles under /."
  }

  assert {
    condition     = jsonencode(output.role_documents["rl-plan"].trust_policy.Statement[0].Principal) == jsonencode({ AWS = ["arn:aws:iam::111122223333:user/reader"] }) && jsonencode(output.role_documents["rl-triage"].trust_policy.Statement[0].Principal) == jsonencode({ AWS = ["arn:aws:iam::111122223333:user/reader"] })
    error_message = "rl-plan and rl-triage trust exactly reader_principal_arns."
  }

  assert {
    condition     = jsonencode(output.role_documents["rl-apply"].trust_policy.Statement[0].Principal) == jsonencode({ AWS = ["arn:aws:iam::111122223333:user/admin"] })
    error_message = "rl-apply trusts exactly apply_principal_arns."
  }

  # The operator calls the agent, which spends money and reaches the node: the owner's admin identity,
  # never the reader that Claude uses (K2).
  assert {
    condition     = jsonencode(output.role_documents["rl-operator"].trust_policy.Statement[0].Principal) == jsonencode({ AWS = ["arn:aws:iam::111122223333:user/admin"] })
    error_message = "rl-operator trusts exactly apply_principal_arns, never the readers."
  }

  assert {
    condition = alltrue([
      for role, doc in output.role_documents :
      length(doc.trust_policy.Statement) == 1 && doc.trust_policy.Statement[0].Action == "sts:AssumeRole"
      if !startswith(role, "rl-ci-")
    ])
    error_message = "Every trust policy outside /rl/ci/ has one statement that allows sts:AssumeRole only."
  }

  # GitHub Actions (PLAN.md decision D1): the OIDC provider only, StringEquals only, the audience, the
  # subject and the workflow file in every statement, besides them only ref.
  assert {
    condition = alltrue(flatten([
      for role, doc in output.role_documents : [
        for s in doc.trust_policy.Statement :
        s.Effect == "Allow" && s.Action == "sts:AssumeRoleWithWebIdentity"
        && jsonencode(s.Principal) == jsonencode({ Federated = "arn:aws:iam::111122223333:oidc-provider/token.actions.githubusercontent.com" })
        && keys(s.Condition) == ["StringEquals"]
        && s.Condition.StringEquals["token.actions.githubusercontent.com:aud"] == "sts.amazonaws.com"
        && length(s.Condition.StringEquals["token.actions.githubusercontent.com:sub"]) == 1
        && startswith(s.Condition.StringEquals["token.actions.githubusercontent.com:sub"][0], "repo:pdobesh@354404008/project50@1499535531:")
        && contains(keys(s.Condition.StringEquals), "token.actions.githubusercontent.com:job_workflow_ref")
        && length(setsubtract(keys(s.Condition.StringEquals), [for c in ["aud", "sub", "job_workflow_ref", "ref"] : "token.actions.githubusercontent.com:${c}"])) == 0
      ] if startswith(role, "rl-ci-")
    ]))
    error_message = "A CI role trusts this repository's GitHub OIDC tokens only, with StringEquals on aud, sub, job_workflow_ref and at most ref."
  }

  # No trust policy of any role names a pull request: a pull request runs the branch's own workflow
  # files (owner's decision of 2026-12-30).
  assert {
    condition = alltrue([
      for doc in values(output.role_documents) : !strcontains(jsonencode(doc.trust_policy), "pull_request")
    ])
    error_message = "No trust policy may name the pull_request subject."
  }

  # The whole list, so that a second statement or a second workflow file fails.
  assert {
    condition = jsonencode([
      for s in output.role_documents["rl-ci-agent-deploy"].trust_policy.Statement : [
        s.Condition.StringEquals["token.actions.githubusercontent.com:sub"],
        s.Condition.StringEquals["token.actions.githubusercontent.com:ref"],
        s.Condition.StringEquals["token.actions.githubusercontent.com:job_workflow_ref"],
      ]
      ]) == jsonencode([[
        ["repo:pdobesh@354404008/project50@1499535531:environment:prod"],
        ["refs/heads/main"],
        ["pdobesh/project50/.github/workflows/release.yml@refs/heads/main"],
    ]])
    error_message = "rl-ci-agent-deploy is assumed only by a job in the environment prod, on main, from release.yml."
  }

  assert {
    condition = jsonencode([
      for s in output.role_documents["rl-ci-agent-plan"].trust_policy.Statement : [
        s.Condition.StringEquals["token.actions.githubusercontent.com:sub"],
        s.Condition.StringEquals["token.actions.githubusercontent.com:job_workflow_ref"],
      ]
      ]) == jsonencode([[
        ["repo:pdobesh@354404008/project50@1499535531:ref:refs/heads/main"],
        ["pdobesh/project50/.github/workflows/terraform.yml@refs/heads/main"],
    ]])
    error_message = "rl-ci-agent-plan is assumed only on main, from terraform.yml."
  }

  assert {
    condition = alltrue([
      for role, doc in output.role_documents :
      jsonencode(doc.trust_policy.Statement[0].Condition) == jsonencode({
        StringEquals = { "aws:SourceAccount" = "111122223333" }
        ArnLike      = { "aws:SourceArn" = "arn:aws:bedrock-agentcore:eu-north-1:111122223333:gateway/${trimprefix(role, "rl-gateway-") == "cases" ? "rl-tools-cases" : "rl-tools-live"}-*" }
      }) if startswith(role, "rl-gateway-")
    ])
    error_message = "A gateway role may be assumed only by AgentCore for its own gateway in this account."
  }

  assert {
    condition     = toset([for role, doc in output.role_documents : role if startswith(role, "rl-gateway-")]) == toset(["rl-gateway-cases", "rl-gateway-live"])
    error_message = "There are exactly two gateway roles, one per gateway."
  }

  assert {
    condition = alltrue([
      for role, doc in output.role_documents :
      jsonencode(doc.trust_policy.Statement[0].Principal) == jsonencode({ Service = "lambda.amazonaws.com" })
      if startswith(role, "rl-tool-")
    ])
    error_message = "A tool function role is assumed by Lambda only."
  }

  assert {
    condition = jsonencode(output.role_documents["rl-agent"].trust_policy.Statement[0]) == jsonencode({
      Action = "sts:AssumeRole"
      Condition = {
        ArnLike      = { "aws:SourceArn" = "arn:aws:bedrock-agentcore:eu-north-1:111122223333:runtime/rl_agent-*" }
        StringEquals = { "aws:SourceAccount" = "111122223333" }
      }
      Effect    = "Allow"
      Principal = { Service = "bedrock-agentcore.amazonaws.com" }
      Sid       = "AgentCoreRuntime"
    })
    error_message = "rl-agent may be assumed only by AgentCore Runtime for the lab's runtime in this account."
  }
}

run "brief_8_trust_policies" {
  command = plan

  assert {
    condition = jsonencode(output.role_documents["rl-approver"].trust_policy.Statement[0]) == jsonencode({
      Action = "sts:AssumeRole"
      Condition = {
        Bool            = { "aws:MultiFactorAuthPresent" = "true" }
        NumericLessThan = { "aws:MultiFactorAuthAge" = "900" }
      }
      Effect    = "Allow"
      Principal = { AWS = ["arn:aws:iam::111122223333:user/approver"] }
      Sid       = "HumanApproverWithFreshMfa"
    })
    error_message = "rl-approver trusts exactly approver_principal_arns, only with MFA, and only with an MFA code younger than 900 seconds (decision A3)."
  }

  assert {
    condition = jsonencode(output.role_documents["rl-approval-flow"].trust_policy.Statement[0].Condition) == jsonencode({
      ArnLike      = { "aws:SourceArn" = "arn:aws:states:eu-north-1:111122223333:stateMachine:rl-approval" }
      StringEquals = { "aws:SourceAccount" = "111122223333" }
    }) && output.role_documents["rl-approval-flow"].trust_policy.Statement[0].Principal.Service == "states.amazonaws.com"
    error_message = "rl-approval-flow may be assumed by Step Functions for rl-approval of this account only."
  }

  assert {
    condition     = alltrue([for role in ["rl-approval-fn", "rl-proposal-fn"] : output.role_documents[role].trust_policy.Statement[0].Principal.Service == "lambda.amazonaws.com"])
    error_message = "The function roles are Lambda roles."
  }
}

run "rejects_a_reader_as_approver" {
  command = plan
  variables {
    approver_principal_arns = ["arn:aws:iam::111122223333:user/reader"]
  }
  expect_failures = [var.approver_principal_arns]
}

run "rejects_a_role_as_approver" {
  command = plan
  variables {
    approver_principal_arns = ["arn:aws:iam::111122223333:role/somebody"]
  }
  expect_failures = [var.approver_principal_arns]
}

run "rejects_account_root_reader" {
  command = plan
  variables {
    reader_principal_arns = ["arn:aws:iam::111122223333:root"]
  }
  expect_failures = [var.reader_principal_arns]
}

run "rejects_wildcard_admin" {
  command = plan
  variables {
    apply_principal_arns = ["*"]
  }
  expect_failures = [var.apply_principal_arns]
}

run "rejects_empty_admin_list" {
  command = plan
  variables {
    apply_principal_arns = []
  }
  expect_failures = [var.apply_principal_arns]
}

run "rejects_a_node_tag_with_upper_case" {
  command = plan
  variables {
    node_tag = "Project44"
  }
  expect_failures = [var.node_tag]
}

run "rejects_the_lab_tag_as_node_tag" {
  command = plan
  variables {
    node_tag = "aws-reliability-lab"
  }
  expect_failures = [var.node_tag]
}

run "rejects_a_runtime_name_with_a_hyphen" {
  command = plan
  variables {
    agent_runtime_name = "rl-agent"
  }
  expect_failures = [var.agent_runtime_name]
}

run "rejects_inference_profile_id" {
  command = plan
  variables {
    model_id = "eu.amazon.nova-lite-v1:0"
  }
  expect_failures = [var.model_id]
}

# Brief 8, decision A3: MFA on rl-approver is the default. Turning it off is the owner's explicit choice
# (variable approver_require_mfa, set only in the gitignored tfvars). It changes the one trust statement
# and nothing else (the golden files of the default mode show the rest): the principals stay exactly
# approver_principal_arns, and the statement's name says which mode is in force.
run "approver_without_mfa_is_explicit_and_changes_only_the_trust_statement" {
  command = plan

  variables {
    approver_require_mfa = false
  }

  assert {
    condition = jsonencode(output.role_documents["rl-approver"].trust_policy.Statement) == jsonencode([{
      Action    = "sts:AssumeRole"
      Effect    = "Allow"
      Principal = { AWS = ["arn:aws:iam::111122223333:user/approver"] }
      Sid       = "ApproverWithoutMfa"
    }])
    error_message = "Without MFA the role still trusts exactly approver_principal_arns, in one statement named ApproverWithoutMfa."
  }
}

# Brief 8, PLAN.md Phase 1 step 3, CLAUDE.md "The approval rules": rl-operator cannot run or change the
# runbook, start, stop or answer the workflow, or change the audit record. Explicit Deny statements, so
# no Allow elsewhere in the role (Brief 7's, a later port's) can override them.
run "rl_operator_cannot_run_or_change_the_runbook_or_the_approval" {
  command = plan

  # UpdateAssociation: the association is its required resource type, the document an optional one
  # (Service Authorization Reference, checked 2026-12-22), so it is denied on both.
  assert {
    condition = length(setsubtract(
      toset(["ssm:SendCommand", "ssm:CreateDocument", "ssm:UpdateDocument", "ssm:UpdateDocumentDefaultVersion", "ssm:UpdateDocumentMetadata", "ssm:ModifyDocumentPermission", "ssm:DeleteDocument", "ssm:CreateAssociation", "ssm:CreateAssociationBatch", "ssm:UpdateAssociation"]),
      toset(flatten([
        for name, policy in output.role_documents["rl-operator"].inline_policies : [
          for s in policy.Statement : flatten([s.Action])
          if s.Effect == "Deny" && contains(flatten([s.Resource]), "arn:aws:ssm:eu-north-1:111122223333:document/rl-runbook")
        ]
      ]))
    )) == 0
    error_message = "rl-operator must carry an explicit Deny of every action that runs or changes document/rl-runbook."
  }

  assert {
    condition = contains(flatten([
      for name, policy in output.role_documents["rl-operator"].inline_policies : [
        for s in policy.Statement : flatten([s.Action])
        if s.Effect == "Deny" && contains(flatten([s.Resource]), "arn:aws:ssm:eu-north-1:111122223333:association/*")
      ]
    ]), "ssm:UpdateAssociation")
    error_message = "rl-operator must deny ssm:UpdateAssociation on every association of the account: a State Manager association is a second way to run a document."
  }

  # A version or an alias is authorized on its own ARN (stateMachine:rl-approval:<version or alias>),
  # which the plain ARN does not match; RedriveExecution resumes a failed execution without a new start.
  assert {
    condition = length(setsubtract(
      toset(["states:StartExecution", "states:StopExecution", "states:UpdateStateMachine", "states:DeleteStateMachine", "states:RedriveExecution"]),
      toset(flatten([
        for name, policy in output.role_documents["rl-operator"].inline_policies : [
          for s in policy.Statement : flatten([s.Action])
          if s.Effect == "Deny"
          && contains(flatten([s.Resource]), "arn:aws:states:eu-north-1:111122223333:stateMachine:rl-approval")
          && contains(flatten([s.Resource]), "arn:aws:states:eu-north-1:111122223333:stateMachine:rl-approval:*")
          && contains(flatten([s.Resource]), "arn:aws:states:eu-north-1:111122223333:execution:rl-approval:*")
        ]
      ]))
    )) == 0
    error_message = "rl-operator must carry an explicit Deny of start, stop, redrive and changes of the state machine rl-approval, its versions and aliases, and its executions."
  }

  assert {
    condition = length(setsubtract(
      toset(["states:SendTaskSuccess", "states:SendTaskFailure"]),
      toset(flatten([
        for name, policy in output.role_documents["rl-operator"].inline_policies : [
          for s in policy.Statement : flatten([s.Action])
          if s.Effect == "Deny" && contains(flatten([s.Resource]), "*") && try(s.Condition.StringEquals["aws:RequestedRegion"], "") == "eu-north-1"
        ]
      ]))
    )) == 0
    error_message = "rl-operator must carry an explicit Deny of states:SendTaskSuccess and states:SendTaskFailure (no resource type, so \"*\" with the region condition)."
  }

  # The audit bucket: no write, no delete, no way around the lock. The Deny names the bucket and its
  # objects and carries no s3:ResourceAccount on purpose: a Deny limited to this account's buckets would
  # let a same-named bucket elsewhere through.
  assert {
    condition = length(setsubtract(
      toset(["s3:PutObject", "s3:DeleteObject", "s3:DeleteObjectVersion", "s3:BypassGovernanceRetention", "s3:PutObjectRetention", "s3:PutObjectLegalHold", "s3:PutBucketObjectLockConfiguration", "s3:PutBucketPolicy", "s3:DeleteBucketPolicy", "s3:DeleteBucket"]),
      toset(flatten([
        for name, policy in output.role_documents["rl-operator"].inline_policies : [
          for s in policy.Statement : flatten([s.Action])
          if s.Effect == "Deny"
          && contains(flatten([s.Resource]), "arn:aws:s3:::rl-audit-111122223333-eu-north-1")
          && contains(flatten([s.Resource]), "arn:aws:s3:::rl-audit-111122223333-eu-north-1/*")
          && !can(s.Condition)
        ]
      ]))
    )) == 0
    error_message = "rl-operator must carry an unconditional explicit Deny of writes, deletes and lock bypass on the audit bucket and its objects."
  }

  # And no Allow of rl-operator names any of those actions, or sends a command at all.
  assert {
    condition = alltrue(flatten([
      for name, policy in output.role_documents["rl-operator"].inline_policies : [
        for s in policy.Statement : [
          for a in flatten([s.Action]) : !contains([
            "ssm:SendCommand", "ssm:CreateDocument", "ssm:UpdateDocument", "ssm:UpdateDocumentDefaultVersion", "ssm:UpdateDocumentMetadata",
            "ssm:ModifyDocumentPermission", "ssm:DeleteDocument", "ssm:CreateAssociation", "ssm:CreateAssociationBatch", "ssm:UpdateAssociation",
            "states:SendTaskSuccess", "states:SendTaskFailure", "states:StartExecution", "states:StopExecution",
            "states:UpdateStateMachine", "states:DeleteStateMachine", "states:RedriveExecution",
            "s3:PutObject", "s3:BypassGovernanceRetention", "s3:DeleteObject", "s3:DeleteObjectVersion",
          ], a)
        ] if s.Effect == "Allow"
      ]
    ]))
    error_message = "No Allow of rl-operator may send a command, change a document or an association, start, stop, redrive or answer the workflow, or write, delete or bypass the audit lock."
  }
}
