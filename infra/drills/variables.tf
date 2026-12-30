variable "region" {
  description = "The only region of this lab. Every ARN built here is pinned to it."
  type        = string
  default     = "eu-north-1"

  validation {
    condition     = can(regex("^[a-z]{2}(-[a-z]+)+-[0-9]$", var.region))
    error_message = "Region must look like eu-north-1."
  }
}

variable "project" {
  description = "Value of the Project tag."
  type        = string
  default     = "project49"
}

variable "agent_role_name" {
  description = "Name of the agent's execution role on AgentCore Runtime (Brief 7). The quarantine is attached to this role."
  type        = string
  default     = "rl-agent"

  validation {
    condition     = can(regex("^[A-Za-z0-9+=,.@_-]+$", var.agent_role_name))
    error_message = "A role name without path and without wildcards."
  }
}

variable "agent_role_path" {
  description = "IAM path of the agent role, as Brief 7 creates it."
  type        = string
  default     = "/rl/"

  validation {
    condition     = can(regex("^/([A-Za-z0-9+=,.@_-]+/)*$", var.agent_role_path))
    error_message = "An IAM path such as / or /rl/."
  }
}

variable "breakglass_principal_arns" {
  description = "IAM users or roles that may assume rl-breakglass: the owner's admin identity only (decision Q1)."
  type        = list(string)

  validation {
    condition     = length(var.breakglass_principal_arns) > 0
    error_message = "Give at least one principal ARN."
  }

  validation {
    condition = alltrue([
      for arn in var.breakglass_principal_arns :
      can(regex("^arn:aws:iam::[0-9]{12}:(user|role)/[A-Za-z0-9+=,.@_/-]+$", arn))
    ])
    error_message = "Each entry must be the ARN of one IAM user or role. Account roots (:root) and wildcards are not allowed."
  }

  validation {
    condition = alltrue([
      for arn in var.breakglass_principal_arns :
      !can(regex(":role/(.+/)?${var.agent_role_name}$", arn))
    ])
    error_message = "The agent role must never be able to lift its own quarantine."
  }
}

variable "aws_config_source_profile" {
  description = "AWS CLI profile whose credentials assume rl-breakglass (written into the printed config snippet)."
  type        = string
  default     = "tf-admin"
}

variable "aws_config_ca_bundle" {
  description = "Optional ca_bundle path written into the printed config snippet (needed behind a TLS-inspecting proxy). Keep it in the gitignored terraform.tfvars."
  type        = string
  default     = ""
}

variable "node_project" {
  description = "Project tag of the node and prefix of the Brief 3 SSM documents (project43 runs the node)."
  type        = string
  default     = "project43"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,30}$", var.node_project))
    error_message = "A project name such as project43."
  }
}

variable "injector_principal_arns" {
  description = "IAM users that may assume project49-rl-injector: the owner's own IAM user, the one that also runs the Brief 3 drills (decision I1). Never the agent role, never the read-only identity that Claude uses."
  type        = list(string)

  validation {
    condition     = length(var.injector_principal_arns) > 0
    error_message = "Give at least one principal ARN."
  }

  validation {
    condition = alltrue([
      for arn in var.injector_principal_arns :
      can(regex("^arn:aws:iam::[0-9]{12}:(user|role)/[A-Za-z0-9+=,.@_/-]+$", arn))
    ])
    error_message = "Each entry must be the ARN of one IAM user or role. Account roots (:root) and wildcards are not allowed."
  }

  validation {
    condition = alltrue([
      for arn in var.injector_principal_arns :
      !can(regex(":role/(.+/)?${var.agent_role_name}$", arn))
    ])
    error_message = "The agent role must never be able to send requests from the node."
  }
}

variable "aws_config_injector_source_profile" {
  description = "AWS CLI profile whose credentials assume project49-rl-injector (written into the printed config snippet): the profile of the IAM user in injector_principal_arns."
  type        = string

  validation {
    condition     = can(regex("^[A-Za-z0-9_.-]+$", var.aws_config_injector_source_profile))
    error_message = "A profile name from ~/.aws/config."
  }
}
