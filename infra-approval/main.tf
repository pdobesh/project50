# Brief 8, the approval workflow (PLAN.md, decision G2). Applied by the owner as rl-apply.
#
# Roles are not created here: every IAM role is in bootstrap/ (CLAUDE.md, IAM rules), and this root
# builds their ARNs from their names, so a plan needs no IAM read. No account ID is in Git: names that
# need it take it from the caller identity.

data "aws_caller_identity" "current" {}

locals {
  partition  = "aws"
  account_id = data.aws_caller_identity.current.account_id

  tags = {
    Project   = var.project_tag
    Repo      = "project48"
    ManagedBy = "terraform-infra-approval"
  }

  evidence_bucket = "rl-evidence-${local.account_id}-${var.region}"
  audit_bucket    = "rl-audit-${local.account_id}-${var.region}"
  table_name      = "rl-proposals"
  kill_switch     = "/rl/agent/enabled"

  role_arn = {
    for name in ["rl-approval-flow", "rl-approval-fn", "rl-proposal-fn", "rl-apply"] :
    name => name == "rl-apply" ? "arn:${local.partition}:iam::${local.account_id}:role/${name}" : "arn:${local.partition}:iam::${local.account_id}:role/rl/${name}"
  }
}
