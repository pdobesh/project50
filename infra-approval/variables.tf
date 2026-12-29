variable "region" {
  description = "The one region of the lab."
  type        = string
  default     = "eu-north-1"

  validation {
    condition     = var.region == "eu-north-1"
    error_message = "The account's SCP allows eu-north-1 only."
  }
}

variable "project_tag" {
  description = "Value of the Project tag on this root's resources."
  type        = string
  default     = "aws-reliability-lab"
}

variable "node_tag" {
  description = "Value of the Project tag of the node the workflow runs rl-runbook on: the one running instance with this tag (decision R5). Brief 4's node, the one with rl-backup.timer (PLAN.md, open point 13). Must match node_tag in bootstrap/."
  type        = string
  default     = "project44"

  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9-]{0,62}$", var.node_tag))
    error_message = "node_tag is one Project tag value: lower-case letters, digits and hyphens."
  }

  validation {
    condition     = var.node_tag != var.project_tag
    error_message = "node_tag names Brief 4's node, not the lab's resource tag (PLAN.md, open point 13)."
  }
}

variable "approval_timeout_seconds" {
  description = "How long WaitForDecision waits for a human (decision W2). Never from a proposal. Run 5 of Phase 6 sets 120 for one apply; the default comes back after it."
  type        = number
  default     = 1800

  validation {
    condition     = var.approval_timeout_seconds >= 60 && var.approval_timeout_seconds <= 3600 && floor(var.approval_timeout_seconds) == var.approval_timeout_seconds
    error_message = "approval_timeout_seconds must be a whole number from 60 to 3600."
  }
}

variable "audit_retention_days" {
  description = "Object Lock default retention of the audit bucket, governance mode (decision U1)."
  type        = number
  default     = 7

  validation {
    condition     = var.audit_retention_days >= 1 && var.audit_retention_days <= 30 && floor(var.audit_retention_days) == var.audit_retention_days
    error_message = "audit_retention_days must be a whole number from 1 to 30."
  }
}

variable "audit_force_destroy" {
  description = "Only for removing the lab before the retention ends: rl-apply then deletes locked versions with a governance bypass. Keep false otherwise."
  type        = bool
  default     = false
}

variable "approval_package" {
  description = "Zip of the four workflow functions, relative to infra-approval/. Build it with python tools/package_lambda.py approval."
  type        = string
  default     = "../build/lambda/rl-approval.zip"

  validation {
    condition     = fileexists(var.approval_package)
    error_message = "The function package is missing: run python tools/package_lambda.py approval first."
  }
}

variable "log_retention_days" {
  description = "Retention of the functions' log groups."
  type        = number
  default     = 7
}

variable "approval_notify_email" {
  description = "Address for the e-mail when a proposal waits. Only in terraform.tfvars (ignored by git), never in a committed file. null: no subscription."
  type        = string
  default     = null
  sensitive   = true

  validation {
    condition     = var.approval_notify_email == null || can(regex("^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$", var.approval_notify_email))
    error_message = "approval_notify_email must be an e-mail address or null."
  }
}

variable "proposal_package" {
  description = "Zip of the two submit_proposal functions (one zip, deployed twice), relative to infra-approval/. Build it with python tools/package_lambda.py proposal."
  type        = string
  default     = "../build/lambda/rl-proposal.zip"

  validation {
    condition     = fileexists(var.proposal_package)
    error_message = "The function package is missing: run python tools/package_lambda.py proposal first."
  }
}

variable "gateways" {
  description = <<-EOT
    The two tool gateways and the policy engine, created by infra/ (Brief 6). Take the IDs from
    `terraform output` of infra/: cases_gateway.gateway_id, live_gateway.gateway_id and
    policy_engine.policy_engine_id. null: the submit_proposal functions are created, but no target
    and no Cedar permit, so no gateway can reach them. The target and the permit of a gateway come
    together: a gateway in ENFORCE denies the new tool until its permit exists.
  EOT
  type = object({
    cases_gateway_id = string
    live_gateway_id  = string
    policy_engine_id = string
  })
  default = null

  validation {
    condition = var.gateways == null || (
      can(regex("^rl-tools-cases-[a-z0-9]{10}$", var.gateways.cases_gateway_id)) &&
      can(regex("^rl-tools-live-[a-z0-9]{10}$", var.gateways.live_gateway_id)) &&
      can(regex("^rl_tools-[a-z0-9]{10}$", var.gateways.policy_engine_id))
    )
    error_message = "gateways: cases_gateway_id is rl-tools-cases-<10 characters>, live_gateway_id is rl-tools-live-<10 characters>, policy_engine_id is rl_tools-<10 characters>."
  }
}
