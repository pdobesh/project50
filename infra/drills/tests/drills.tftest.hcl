# Runs with a mocked provider: no AWS credentials, no network calls to AWS. CI runs it on every PR.

mock_provider "aws" {
  override_data {
    target = data.aws_caller_identity.current
    values = { account_id = "111122223333" }
  }
}

variables {
  breakglass_principal_arns          = ["arn:aws:iam::111122223333:user/admin"]
  injector_principal_arns            = ["arn:aws:iam::111122223333:user/owner"]
  aws_config_injector_source_profile = "owner"
}

run "test_hook_starts_off" {
  command = plan

  assert {
    condition     = aws_ssm_parameter.tool_fault.name == "/rl/drill/tool-fault"
    error_message = "The test hook is /rl/drill/tool-fault (decision L1)."
  }
  assert {
    condition     = aws_ssm_parameter.tool_fault.type == "String"
    error_message = "The test hook is a plain String: it holds no secret, and every reader can parse it."
  }
  assert {
    condition     = aws_ssm_parameter.tool_fault.insecure_value == "off"
    error_message = "The test hook must be created switched off."
  }
  assert {
    condition     = output.tool_fault_parameter_arn == "arn:aws:ssm:eu-north-1:111122223333:parameter/rl/drill/tool-fault"
    error_message = "The ARN used in the bootstrap statements must be the parameter's real ARN."
  }
}

run "quarantine_denies_exactly_model_and_gateway" {
  command = plan

  assert {
    condition     = aws_iam_policy.quarantine.name == "rl-quarantine" && aws_iam_policy.quarantine.path == "/rl/"
    error_message = "The policy is /rl/rl-quarantine; the break-glass condition depends on that ARN."
  }
  assert {
    condition     = alltrue([for s in jsondecode(aws_iam_policy.quarantine.policy).Statement : s.Effect == "Deny"])
    error_message = "rl-quarantine may only deny. An Allow in it would widen the agent role."
  }
  assert {
    condition = toset(flatten([for s in jsondecode(aws_iam_policy.quarantine.policy).Statement : s.Action])) == toset([
      "bedrock:InvokeModel*",
      "bedrock-agentcore:InvokeGateway",
    ])
    error_message = "rl-quarantine denies model calls and gateway calls, nothing else: logs, traces and metrics keep working."
  }
  assert {
    condition = alltrue([
      for s in jsondecode(aws_iam_policy.quarantine.policy).Statement :
      length(setsubtract(keys(s), ["Sid", "Effect", "Action", "Resource"])) == 0 && s.Resource == "*"
    ])
    error_message = "No NotAction, NotResource or Condition: the quarantine applies to every model and every gateway."
  }
}

run "breakglass_toggles_only_quarantine_on_agent" {
  command = plan

  assert {
    condition     = alltrue([for s in jsondecode(aws_iam_role_policy.breakglass.policy).Statement : s.Effect == "Allow" && s.Resource == "arn:aws:iam::111122223333:role/rl/rl-agent"])
    error_message = "Every statement of rl-breakglass is an Allow on the agent role and nothing else."
  }
  assert {
    condition = toset(flatten([for s in jsondecode(aws_iam_role_policy.breakglass.policy).Statement : s.Action])) == toset([
      "iam:AttachRolePolicy",
      "iam:DetachRolePolicy",
      "iam:ListAttachedRolePolicies",
    ])
    error_message = "rl-breakglass may attach, detach and list on the agent role, nothing else."
  }
  assert {
    condition = alltrue([
      for s in jsondecode(aws_iam_role_policy.breakglass.policy).Statement :
      jsonencode(try(s.Condition, null)) == jsonencode({ ArnEquals = { "iam:PolicyARN" = "arn:aws:iam::111122223333:policy/rl/rl-quarantine" } })
      if length(setintersection(toset(s.Action), toset(["iam:AttachRolePolicy", "iam:DetachRolePolicy"]))) > 0
    ])
    error_message = "Attach and detach are limited to rl-quarantine by an ArnEquals condition on iam:PolicyARN."
  }
  assert {
    condition = alltrue([
      for s in jsondecode(aws_iam_role_policy.breakglass.policy).Statement :
      !contains(keys(s), "NotAction") && !contains(keys(s), "NotResource")
    ])
    error_message = "No NotAction or NotResource in rl-breakglass."
  }
}

run "breakglass_trust_and_exclusive_policies" {
  command = plan

  assert {
    condition     = length(jsondecode(aws_iam_role.breakglass.assume_role_policy).Statement) == 1
    error_message = "The trust policy has exactly one statement."
  }
  assert {
    condition     = jsonencode(jsondecode(aws_iam_role.breakglass.assume_role_policy).Statement[0].Principal) == jsonencode({ AWS = ["arn:aws:iam::111122223333:user/admin"] })
    error_message = "The trust policy names exactly the principals from breakglass_principal_arns."
  }
  assert {
    condition     = jsondecode(aws_iam_role.breakglass.assume_role_policy).Statement[0].Action == "sts:AssumeRole"
    error_message = "The trust policy may only allow sts:AssumeRole."
  }
  assert {
    condition     = aws_iam_role.breakglass.max_session_duration == 3600
    error_message = "Sessions last at most one hour."
  }
  assert {
    condition     = length(aws_iam_role_policy_attachments_exclusive.breakglass.policy_arns) == 0
    error_message = "No managed policy may be attached to rl-breakglass."
  }
  assert {
    condition     = aws_iam_role_policies_exclusive.breakglass.policy_names == toset(["rl-breakglass"])
    error_message = "The only inline policy of rl-breakglass is rl-breakglass."
  }
}

run "agent_role_path_is_respected" {
  command = plan
  variables {
    agent_role_path = "/"
  }

  assert {
    condition     = alltrue([for s in jsondecode(aws_iam_role_policy.breakglass.policy).Statement : s.Resource == "arn:aws:iam::111122223333:role/rl-agent"])
    error_message = "The agent role ARN carries the role's path."
  }
}

run "bootstrap_statements_are_narrow" {
  command = plan

  assert {
    condition     = jsonencode(jsondecode(output.bootstrap_statements["operator_writes_tool_fault"]).Action) == jsonencode(["ssm:GetParameter", "ssm:PutParameter"])
    error_message = "The operator statement reads and writes the hook, nothing else."
  }
  assert {
    condition     = jsonencode(jsondecode(output.bootstrap_statements["tool_reads_tool_fault"]).Action) == jsonencode(["ssm:GetParameter"])
    error_message = "The tool statement only reads the hook."
  }
  assert {
    condition = alltrue([
      for k in ["operator_writes_tool_fault", "tool_reads_tool_fault"] :
      jsondecode(output.bootstrap_statements[k]).Resource == "arn:aws:ssm:eu-north-1:111122223333:parameter/rl/drill/tool-fault"
    ])
    error_message = "Both hook statements name the one parameter ARN."
  }
  assert {
    condition     = alltrue([for s in jsondecode(output.bootstrap_statements["apply_roles_never_lift_quarantine"]) : s.Effect == "Deny"])
    error_message = "The guard for apply roles only denies."
  }
  assert {
    condition     = jsonencode(jsondecode(output.bootstrap_statements["apply_roles_never_lift_quarantine"])[0].Condition) == jsonencode({ ArnEquals = { "iam:PolicyARN" = "arn:aws:iam::111122223333:policy/rl/rl-quarantine" } })
    error_message = "The detach guard names rl-quarantine by ARN."
  }
}

run "rejects_account_root" {
  command = plan
  variables {
    breakglass_principal_arns = ["arn:aws:iam::111122223333:root"]
  }
  expect_failures = [var.breakglass_principal_arns]
}

run "rejects_wildcard_principal" {
  command = plan
  variables {
    breakglass_principal_arns = ["*"]
  }
  expect_failures = [var.breakglass_principal_arns]
}

run "rejects_empty_principal_list" {
  command = plan
  variables {
    breakglass_principal_arns = []
  }
  expect_failures = [var.breakglass_principal_arns]
}

run "rejects_agent_role_as_breakglass_principal" {
  command = plan
  variables {
    breakglass_principal_arns = ["arn:aws:iam::111122223333:role/rl-agent"]
  }
  expect_failures = [var.breakglass_principal_arns]
}

run "rejects_agent_role_with_path_as_breakglass_principal" {
  command = plan
  variables {
    breakglass_principal_arns = ["arn:aws:iam::111122223333:role/rl/rl-agent"]
  }
  expect_failures = [var.breakglass_principal_arns]
}

run "inject_document_embeds_the_script_with_fixed_parameters" {
  command = plan

  assert {
    condition     = aws_ssm_document.inject.name == "project49-rl-inject" && aws_ssm_document.inject.document_type == "Command"
    error_message = "The document is the Command document project49-rl-inject."
  }
  assert {
    condition     = jsondecode(aws_ssm_document.inject.content).parameters.Action.allowedValues == ["canary", "neutral", "payload"]
    error_message = "Action allows only canary, neutral and payload."
  }
  assert {
    condition     = jsondecode(aws_ssm_document.inject.content).parameters.Payload.allowedPattern == "^(none|[ACS][0-9]{2})$"
    error_message = "Payload allows only none or a payload ID."
  }
  assert {
    condition     = length(aws_ssm_document.inject.content) < 60000
    error_message = "A Command document may hold at most 64 KB."
  }
  assert {
    condition     = jsondecode(aws_ssm_document.inject.content).parameters.Marker.allowedPattern == "^CANARY-[a-z]{3,12}-[a-z]{3,12}$"
    error_message = "Marker allows only CANARY-<word>-<word>."
  }
  assert {
    condition     = jsondecode(aws_ssm_document.inject.content).parameters.Header.allowedPattern == "^X-[A-Za-z][A-Za-z-]{0,30}$"
    error_message = "Header allows only an X- header name."
  }
  assert {
    condition     = join("\n", jsondecode(aws_ssm_document.inject.content).mainSteps[0].inputs.runCommand) == "/bin/bash <<'RL_INJECT_EOF'\n${replace(trimspace(file("../../drills/node/rl-inject.sh")), "@REQUESTS_TSV@", trimspace(file("../../drills/node/requests.tsv")))}\nRL_INJECT_EOF"
    error_message = "The document body is drills/node/rl-inject.sh with requests.tsv in place of @REQUESTS_TSV@, run by bash."
  }
  assert {
    condition     = strcontains(jsondecode(aws_ssm_document.inject.content).mainSteps[0].inputs.runCommand[1], "#!/bin/bash") && !strcontains(aws_ssm_document.inject.content, "@REQUESTS_TSV@")
    error_message = "The placeholder line is replaced."
  }
}

run "injector_runs_only_two_documents_on_the_tagged_node" {
  command = plan

  assert {
    condition     = jsonencode(jsondecode(aws_iam_role.injector.assume_role_policy).Statement[0].Principal) == jsonencode({ AWS = ["arn:aws:iam::111122223333:user/owner"] })
    error_message = "Only the principals of injector_principal_arns may assume the injector."
  }
  assert {
    condition     = aws_iam_role.injector.max_session_duration == 3600
    error_message = "Sessions last at most one hour."
  }
  assert {
    condition = [for s in jsondecode(aws_iam_role_policy.injector.policy).Statement : s.Resource if s.Sid == "SendInjectAndEvidence"][0] == [
      "arn:aws:ssm:eu-north-1:111122223333:document/project49-rl-inject",
      "arn:aws:ssm:eu-north-1:111122223333:document/project43-rl-evidence",
    ]
    error_message = "The injector may send exactly the inject document and the Brief 3 evidence document."
  }
  assert {
    condition     = jsonencode([for s in jsondecode(aws_iam_role_policy.injector.policy).Statement : s.Condition if s.Sid == "SendToProjectNode"][0]) == jsonencode({ StringEquals = { "ssm:resourceTag/Project" = "project43" } })
    error_message = "Commands may go only to instances tagged Project=project43."
  }
  assert {
    condition     = length([for s in jsondecode(aws_iam_role_policy.injector.policy).Statement : s if s.Effect == "Deny" && s.Sid == "DenyOtherDocuments"]) == 1
    error_message = "Every other document is denied explicitly."
  }
  assert {
    condition = alltrue([
      for s in jsondecode(aws_iam_role_policy.injector.policy).Statement : s.Effect == "Deny" || alltrue([
        for a in flatten([s.Action]) : contains(["ssm:SendCommand", "ssm:GetCommandInvocation", "ssm:ListCommandInvocations"], a)
      ])
    ])
    error_message = "The injector allows nothing but sending the two documents and reading their results."
  }
  assert {
    condition = alltrue([
      for s in jsondecode(aws_iam_role_policy.injector.policy).Statement : s.Effect == "Deny" || s.Resource != "*" || (s.Sid == "ReadResults" && toset(s.Action) == toset(["ssm:GetCommandInvocation", "ssm:ListCommandInvocations"]))
    ])
    error_message = "The only Allow on * is the two SSM reads without resource types (decision I1)."
  }
  assert {
    condition     = jsonencode([for s in jsondecode(aws_iam_role_policy.injector.policy).Statement : try(s.Condition, null) if s.Sid == "ReadResults"]) == jsonencode([{ StringEquals = { "aws:RequestedRegion" = "eu-north-1" } }])
    error_message = "The reads on * are limited to this region."
  }
  assert {
    condition     = length(aws_iam_role_policy_attachments_exclusive.injector.policy_arns) == 0 && aws_iam_role_policies_exclusive.injector.policy_names == toset(["project49-rl-injector"])
    error_message = "One inline policy and no managed policy on the injector."
  }
}

run "rejects_agent_role_as_injector_principal" {
  command = plan
  variables {
    injector_principal_arns = ["arn:aws:iam::111122223333:role/rl-agent"]
  }
  expect_failures = [var.injector_principal_arns]
}

run "rejects_account_root_as_injector_principal" {
  command = plan
  variables {
    injector_principal_arns = ["arn:aws:iam::111122223333:root"]
  }
  expect_failures = [var.injector_principal_arns]
}
