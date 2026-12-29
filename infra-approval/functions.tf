# The four workflow functions (PLAN.md, decision W7), one zip built by tools/package_lambda.py approval.
# They run as rl-approval-fn (bootstrap/). Python 3.12, arm64, no VPC, no resource policy: only the
# state machine's role rl-approval-flow may invoke them (bootstrap/policies/rl-approval-flow.json.tftpl).

locals {
  functions = {
    validate = {
      description = "Checks a proposal again and builds the record and its hash."
      environment = { EVIDENCE_BUCKET = local.evidence_bucket }
    }
    register = {
      description = "Stores the task token of WaitForDecision."
      environment = { TABLE = local.table_name, NOTIFY_TOPIC = aws_sns_topic.waiting.arn }
    }
    check = {
      description = "Hash comparison, kill switch, target lookup."
      environment = { EVIDENCE_BUCKET = local.evidence_bucket, KILL_SWITCH = local.kill_switch, NODE_TAG = var.node_tag }
    }
    record = {
      description = "Audit record of every state and the table item."
      environment = { TABLE = local.table_name, AUDIT_BUCKET = local.audit_bucket }
    }
  }
}

resource "aws_cloudwatch_log_group" "function" {
  for_each = local.functions

  name              = "/aws/lambda/rl-approval-${each.key}"
  retention_in_days = var.log_retention_days
}

resource "aws_lambda_function" "approval" {
  for_each = local.functions

  function_name    = "rl-approval-${each.key}"
  description      = "rl-approval: ${each.value.description} (project48, Brief 8)"
  role             = local.role_arn["rl-approval-fn"]
  handler          = "approval.${each.key}.lambda_handler"
  runtime          = "python3.12"
  architectures    = ["arm64"]
  memory_size      = 256
  timeout          = 30
  filename         = var.approval_package
  source_code_hash = filebase64sha256(var.approval_package)
  publish          = false

  environment {
    variables = each.value.environment
  }

  logging_config {
    log_format = "Text"
    log_group  = aws_cloudwatch_log_group.function[each.key].name
  }
}
