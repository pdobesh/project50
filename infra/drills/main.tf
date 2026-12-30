# Brief 9: what the two agent fault drills need in AWS, and nothing else.
#
#   tool_fault.tf  the test hook /rl/drill/tool-fault (decision L1)
#   quarantine.tf  the managed policy rl-quarantine (decision Q1)
#   breakglass.tf  the role rl-breakglass, which may attach and detach only rl-quarantine on the agent role
#   inject.tf      the SSM document project49-rl-inject and the role project49-rl-injector (decision I1)
#
# Roles of earlier briefs (rl-operator, the live tool's role, rl-agent, the apply roles) are not
# changed here: Brief 6 and 7 keep one inline policy per role in bootstrap/policies/ and manage every
# role's policies exclusively. outputs.tf prints the statements those templates need; PLAN.md,
# section 2, says where each one goes.
#
# Every policy is written with jsonencode, not aws_iam_policy_document, so its value is known at
# plan time and tests/ can assert on it with a mocked provider and no AWS credentials.

locals {
  partition  = "aws"
  account_id = data.aws_caller_identity.current.account_id

  tool_fault_name = "/rl/drill/tool-fault"
  # The ARN of a parameter whose name starts with "/" has no second slash after "parameter".
  tool_fault_arn = "arn:${local.partition}:ssm:${var.region}:${local.account_id}:parameter${local.tool_fault_name}"

  quarantine_name = "rl-quarantine"
  quarantine_path = "/rl/"
  quarantine_arn  = "arn:${local.partition}:iam::${local.account_id}:policy${local.quarantine_path}${local.quarantine_name}"

  agent_role_arn = "arn:${local.partition}:iam::${local.account_id}:role${var.agent_role_path}${var.agent_role_name}"

  breakglass_name = "rl-breakglass"
}
