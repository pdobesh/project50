# Runs with a mocked provider: no AWS credentials, no network calls to AWS. CI runs it on every PR
# (checks.yml). "apply" here applies to the mock only; it gives computed values such as ARNs.

mock_provider "aws" {
  mock_data "aws_caller_identity" {
    defaults = {
      account_id = "111122223333"
      arn        = "arn:aws:iam::111122223333:user/reader"
      user_id    = "reader"
    }
  }

  override_resource {
    target = aws_sns_topic.waiting
    values = {
      arn = "arn:aws:sns:eu-north-1:111122223333:rl-approval-waiting"
    }
  }

  override_resource {
    target = aws_lambda_function.proposal["dev"]
    values = {
      arn = "arn:aws:lambda:eu-north-1:111122223333:function:rl-proposal-dev"
    }
  }

  override_resource {
    target = aws_lambda_function.proposal["live"]
    values = {
      arn = "arn:aws:lambda:eu-north-1:111122223333:function:rl-proposal-live"
    }
  }

  override_resource {
    target = aws_ssm_document.runbook
    values = {
      hash = "abababababababababababababababababababababababababababababababab"
    }
  }
}

# The zip is built only before a real plan (python tools/package_lambda.py approval).
variables {
  approval_package = "tests/fixtures/package.placeholder"
  proposal_package = "tests/fixtures/package.placeholder"
}

run "state_machine_is_standard_and_pinned" {
  command = apply

  assert {
    condition     = output.approval_documents.state_machine.type == "STANDARD"
    error_message = "Express has no task token: the type must be STANDARD (decision W1)."
  }

  assert {
    condition     = output.approval_documents.state_machine.role_arn == "arn:aws:iam::111122223333:role/rl/rl-approval-flow"
    error_message = "The state machine runs as rl-approval-flow, the only role that may send rl-runbook."
  }

  assert {
    condition     = output.approval_documents.state_machine.definition.QueryLanguage == "JSONata" && output.approval_documents.state_machine.definition.StartAt == "Init"
    error_message = "The rendered definition is the JSONata graph that starts at Init."
  }

  assert {
    condition     = output.approval_documents.state_machine.definition.States.WaitForDecision.TimeoutSeconds == 1800
    error_message = "The default approval timeout is 1800 seconds (decision W2); run 5 must not leave 120 behind."
  }

  assert {
    condition = alltrue([
      for name in ["SendDryRun", "SendExecute", "SendVerify"] :
      output.approval_documents.state_machine.definition.States[name].Arguments.DocumentName == "rl-runbook" &&
      output.approval_documents.state_machine.definition.States[name].Arguments.DocumentHash == "abababababababababababababababababababababababababababababababab" &&
      output.approval_documents.state_machine.definition.States[name].Arguments.DocumentHashType == "Sha256"
    ])
    error_message = "Every SendCommand names rl-runbook and is pinned to the hash of the deployed version (decision R4)."
  }

  assert {
    condition = alltrue([
      for state in values(output.approval_documents.state_machine.definition.States) :
      contains(values(output.approval_documents.functions)[*].arn, state.Arguments.FunctionName)
      if try(state.Arguments.FunctionName, null) != null
    ])
    error_message = "Every Lambda state calls one of the four rl-approval functions."
  }
}

run "runbook_is_loaded_from_its_file" {
  command = plan

  assert {
    condition     = output.approval_documents.runbook.content == file("ssm/rl-runbook.yaml")
    error_message = "The document content is file(ssm/rl-runbook.yaml), the file the SSM tests check."
  }

  assert {
    condition     = output.approval_documents.runbook.type == "Command" && output.approval_documents.runbook.format == "YAML" && output.approval_documents.runbook.name == "rl-runbook"
    error_message = "rl-runbook is a YAML Command document."
  }
}

run "audit_bucket_is_locked_private_and_tls_only" {
  command = plan

  assert {
    condition     = output.approval_documents.audit.object_lock_enabled == true && output.approval_documents.audit.force_destroy == false
    error_message = "Object Lock is set at creation, and force_destroy stays off unless the lab is being removed."
  }

  assert {
    condition     = output.approval_documents.audit.versioning == "Enabled"
    error_message = "Object Lock needs versioning."
  }

  assert {
    condition     = output.approval_documents.audit.retention.mode == "GOVERNANCE" && output.approval_documents.audit.retention.days == 7
    error_message = "Default retention: governance mode, audit_retention_days (7)."
  }

  assert {
    condition     = alltrue(values(output.approval_documents.audit.public_access_block))
    error_message = "All four public access block settings are true."
  }

  assert {
    condition = anytrue([
      for s in output.approval_documents.audit.policy.Statement :
      s.Effect == "Deny" && s.Principal == "*" && contains(flatten([s.Action]), "s3:BypassGovernanceRetention") &&
      contains(flatten([s.Action]), "s3:DeleteObjectVersion") && contains(flatten([s.Action]), "s3:DeleteObject") &&
      s.Condition.ArnNotEquals["aws:PrincipalArn"] == "arn:aws:iam::111122223333:role/rl-apply"
    ])
    error_message = "Only rl-apply may bypass the retention or delete (decision U1)."
  }

  assert {
    condition = anytrue([
      for s in output.approval_documents.audit.policy.Statement :
      s.Effect == "Deny" && s.Principal == "*" && flatten([s.Action]) == ["s3:PutObject"] &&
      try(s.Condition.ArnNotEquals["aws:PrincipalArn"], "") == "arn:aws:iam::111122223333:role/rl/rl-approval-fn"
    ])
    error_message = "Only rl-approval-fn may write audit records (decision U2)."
  }

  assert {
    condition = anytrue([
      for s in output.approval_documents.audit.policy.Statement :
      s.Effect == "Deny" && try(s.Condition.Bool["aws:SecureTransport"], "") == "false"
    ])
    error_message = "The audit bucket refuses requests without TLS."
  }

  assert {
    condition     = alltrue([for s in output.approval_documents.audit.policy.Statement : s.Effect == "Deny"])
    error_message = "The bucket policy only denies; access comes from the role policies in bootstrap/."
  }
}

run "functions_follow_the_zip_layout" {
  command = plan

  assert {
    condition = alltrue([
      for key, f in output.approval_documents.functions :
      f.name == "rl-approval-${key}" && f.handler == "approval.${key}.lambda_handler" && f.runtime == "python3.12" &&
      f.role == "arn:aws:iam::111122223333:role/rl/rl-approval-fn"
    ])
    error_message = "Four functions rl-approval-<op>, handler approval.<op>.lambda_handler, Python 3.12, role rl-approval-fn."
  }

  assert {
    condition     = toset(keys(output.approval_documents.functions)) == toset(["validate", "register", "check", "record"])
    error_message = "Exactly the four functions of decision W7."
  }

  assert {
    condition     = output.approval_documents.functions["check"].environment.KILL_SWITCH == "/rl/agent/enabled" && output.approval_documents.functions["record"].environment.AUDIT_BUCKET == "rl-audit-111122223333-eu-north-1"
    error_message = "check reads the Brief 6 kill switch; record writes to the audit bucket."
  }

  # PLAN.md open point 13: the target is Brief 4's node, by node_tag, never the Project tag of this root.
  assert {
    condition     = output.approval_documents.functions["check"].environment.NODE_TAG == "project44" && !contains(keys(output.approval_documents.functions["check"].environment), "PROJECT_TAG")
    error_message = "check looks for the node by NODE_TAG = node_tag (project44), and has no PROJECT_TAG."
  }

  assert {
    condition     = output.approval_documents.table.name == "rl-proposals" && output.approval_documents.table.hash_key == "proposal_id" && output.approval_documents.table.billing == "PAY_PER_REQUEST"
    error_message = "The proposal table: rl-proposals, key proposal_id, on demand."
  }
}

run "a_shorter_timeout_reaches_the_definition" {
  command = apply

  variables {
    approval_timeout_seconds = 120
  }

  assert {
    condition     = output.approval_documents.state_machine.definition.States.WaitForDecision.TimeoutSeconds == 120
    error_message = "approval_timeout_seconds sets the WaitForDecision timeout."
  }
}

run "rejects_a_timeout_below_one_minute" {
  command = plan
  variables {
    approval_timeout_seconds = 30
  }
  expect_failures = [var.approval_timeout_seconds]
}

run "rejects_a_timeout_above_one_hour" {
  command = plan
  variables {
    approval_timeout_seconds = 7200
  }
  expect_failures = [var.approval_timeout_seconds]
}

run "rejects_a_retention_of_zero_days" {
  command = plan
  variables {
    audit_retention_days = 0
  }
  expect_failures = [var.audit_retention_days]
}

run "a_missing_package_stops_the_plan" {
  command = plan
  variables {
    approval_package = "tests/fixtures/missing.zip"
  }
  expect_failures = [var.approval_package]
}

run "the_waiting_mail_is_optional_and_carries_no_address_in_code" {
  command = apply

  assert {
    condition     = output.approval_documents.notify.name == "rl-approval-waiting" && output.approval_documents.notify.kms_key == "alias/aws/sns"
    error_message = "The topic is rl-approval-waiting, encrypted with alias/aws/sns."
  }

  assert {
    condition     = output.approval_documents.notify.subscriptions == 0
    error_message = "Without approval_notify_email there is no subscription."
  }

  assert {
    condition     = output.approval_documents.functions.register.environment.NOTIFY_TOPIC == "arn:aws:sns:eu-north-1:111122223333:rl-approval-waiting"
    error_message = "register publishes to the topic of this root only."
  }

  assert {
    condition     = alltrue([for key, f in output.approval_documents.functions : key == "register" || !contains(keys(f.environment), "NOTIFY_TOPIC")])
    error_message = "Only register publishes."
  }
}

run "a_mail_address_comes_from_tfvars_and_is_checked" {
  command = plan

  variables {
    approval_notify_email = "approver@example.com"
  }

  assert {
    condition     = length(aws_sns_topic_subscription.approver) == 1 && aws_sns_topic_subscription.approver[0].protocol == "email"
    error_message = "An address gives one e-mail subscription."
  }
}

run "rejects_a_malformed_mail_address" {
  command = plan

  variables {
    approval_notify_email = "not an address"
  }

  expect_failures = [var.approval_notify_email]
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


# Phase 4 (decisions P1 and P8). The origin of a proposal is the function's environment, set here.
run "the_two_proposal_functions_get_their_origin_from_terraform" {
  command = apply

  assert {
    condition = (
      output.proposal_documents.functions.dev.environment.ORIGIN == "dev" &&
      output.proposal_documents.functions.live.environment.ORIGIN == "live" &&
      length(output.proposal_documents.functions) == 2
    )
    error_message = "rl-proposal-dev has ORIGIN=dev and rl-proposal-live has ORIGIN=live; the caller never chooses it."
  }

  assert {
    condition = alltrue([
      for f in values(output.proposal_documents.functions) :
      f.role == "arn:aws:iam::111122223333:role/rl/rl-proposal-fn" &&
      f.handler == "gateway.functions.proposal.handler.lambda_handler" &&
      sort(keys(f.environment)) == sort(["EVIDENCE_BUCKET", "KILL_SWITCH", "ORIGIN", "STATE_MACHINE_ARN"]) &&
      f.environment.KILL_SWITCH == "/rl/agent/enabled" &&
      f.environment.STATE_MACHINE_ARN == aws_sfn_state_machine.approval.arn &&
      f.environment.EVIDENCE_BUCKET == "rl-evidence-111122223333-eu-north-1"
    ])
    error_message = "Both functions run as rl-proposal-fn, start the one state machine, read the one evidence bucket and the one kill switch."
  }

  assert {
    condition     = length(output.proposal_documents.targets) == 0 && length(output.proposal_documents.policies) == 0
    error_message = "Without var.gateways there is no target and no permit: nothing reaches the functions."
  }
}

run "gateways_get_the_proposal_target_and_one_permit_each" {
  command = apply

  variables {
    gateways = {
      cases_gateway_id = "rl-tools-cases-abcdefghij"
      live_gateway_id  = "rl-tools-live-klmnopqrst"
      policy_engine_id = "rl_tools-abcdefghij"
    }
  }

  assert {
    condition = (
      output.proposal_documents.targets.cases.gateway_identifier == "rl-tools-cases-abcdefghij" &&
      output.proposal_documents.targets.live.gateway_identifier == "rl-tools-live-klmnopqrst" &&
      output.proposal_documents.targets.cases.lambda_arn == aws_lambda_function.proposal["dev"].arn &&
      output.proposal_documents.targets.live.lambda_arn == aws_lambda_function.proposal["live"].arn
    )
    error_message = "The cases gateway reaches rl-proposal-dev and the live gateway rl-proposal-live, never the other way round."
  }

  assert {
    condition = alltrue([
      for t in values(output.proposal_documents.targets) :
      t.name == "proposal" && t.tool_name == "submit_proposal" && length(t.properties) == 9 &&
      toset([for k, p in t.properties : k if !p.required]) == toset(["alert", "revert_commit", "runbook_step"]) &&
      t.properties.evidence_ids.type == "array" && t.properties.evidence_ids.items == ["string"] &&
      !contains(keys(t.properties), "origin")
    ])
    error_message = "Each target offers submit_proposal with the nine schema 2 fields, required except the three that may be null (the gateway refuses a null; the function puts them back), and no origin field."
  }

  assert {
    condition = (
      output.proposal_documents.policies.cases_submit_proposal.statement == file("${path.module}/../approval/tests/rendered/cases_submit_proposal.cedar") &&
      output.proposal_documents.policies.live_submit_proposal.statement == file("${path.module}/../approval/tests/rendered/live_submit_proposal.cedar")
    )
    error_message = "Each Cedar statement Terraform renders must equal its golden file, which the Python decision table tests."
  }

  assert {
    condition = alltrue([
      for p in values(output.proposal_documents.policies) :
      p.policy_engine_id == "rl_tools-abcdefghij" && p.validation_mode == "FAIL_ON_ANY_FINDINGS"
    ])
    error_message = "Both permits go to the engine rl_tools with the analyzer on."
  }
}

run "rejects_a_gateway_id_of_the_wrong_kind" {
  command = plan

  variables {
    gateways = {
      cases_gateway_id = "rl-tools-live-klmnopqrst"
      live_gateway_id  = "rl-tools-live-klmnopqrst"
      policy_engine_id = "rl_tools-abcdefghij"
    }
  }

  expect_failures = [var.gateways]
}
