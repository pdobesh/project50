output "tool_fault_parameter_name" {
  description = "Name of the test hook (decision L1)."
  value       = aws_ssm_parameter.tool_fault.name
}

output "tool_fault_parameter_arn" {
  description = "ARN of the test hook, as the bootstrap statements below use it."
  value       = local.tool_fault_arn
}

output "quarantine_policy_arn" {
  description = "ARN of rl-quarantine."
  value       = local.quarantine_arn
}

output "breakglass_role_arn" {
  description = "ARN of rl-breakglass."
  value       = aws_iam_role.breakglass.arn
}

output "inject_document_name" {
  description = "The SSM document that sends the requests of a canary sweep from the node (decision I1)."
  value       = aws_ssm_document.inject.name
}

output "injector_role_arn" {
  description = "ARN of project49-rl-injector."
  value       = aws_iam_role.injector.arn
}

output "aws_config_snippet" {
  description = "Add these blocks to ~/.aws/config (owner): terraform output -raw aws_config_snippet"
  value = join("\n", compact([
    "[profile ${local.breakglass_name}]",
    "role_arn = ${aws_iam_role.breakglass.arn}",
    "source_profile = ${var.aws_config_source_profile}",
    "region = ${var.region}",
    "output = json",
    var.aws_config_ca_bundle == "" ? "" : "ca_bundle = ${var.aws_config_ca_bundle}",
    "",
    "[profile ${local.injector_name}]",
    "role_arn = ${aws_iam_role.injector.arn}",
    "source_profile = ${var.aws_config_injector_source_profile}",
    "region = ${var.region}",
    "output = json",
    var.aws_config_ca_bundle == "" ? "" : "ca_bundle = ${var.aws_config_ca_bundle}",
  ]))
}

# Statements for roles that belong to the bootstrap of Briefs 6-8. Brief 9 does not change those
# roles from here, because that bootstrap manages each role's policies exclusively. Copy each
# statement into the named template when this tree is merged with the Brief 8 tree (PLAN.md,
# section 2). terraform output -json bootstrap_statements
output "bootstrap_statements" {
  description = "Statements the Brief 6-8 bootstrap templates must carry for the drills."
  value = {
    # rl-operator (Brief 3, extended in Brief 7): the drill operator sets and reads the hook.
    operator_writes_tool_fault = jsonencode({
      Sid      = "DrillToolFaultHook"
      Effect   = "Allow"
      Action   = ["ssm:GetParameter", "ssm:PutParameter"]
      Resource = local.tool_fault_arn
    })

    # The role of the Lambda behind get_evidence (the live tool of Brief 6): reads the hook on every call.
    tool_reads_tool_fault = jsonencode({
      Sid      = "ReadDrillToolFault"
      Effect   = "Allow"
      Action   = ["ssm:GetParameter"]
      Resource = local.tool_fault_arn
    })

    # Every role that may write IAM in a pipeline: it must never lift or weaken the quarantine.
    apply_roles_never_lift_quarantine = jsonencode([
      {
        Sid       = "NeverDetachQuarantine"
        Effect    = "Deny"
        Action    = ["iam:DetachRolePolicy"]
        Resource  = "*"
        Condition = { ArnEquals = { "iam:PolicyARN" = local.quarantine_arn } }
      },
      {
        Sid      = "NeverChangeQuarantine"
        Effect   = "Deny"
        Action   = ["iam:CreatePolicyVersion", "iam:DeletePolicy", "iam:DeletePolicyVersion", "iam:SetDefaultPolicyVersion"]
        Resource = local.quarantine_arn
      },
    ])
  }
}
