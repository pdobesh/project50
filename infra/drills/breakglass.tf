# Break-glass role (decision Q1). The owner assumes it to put the agent into quarantine and to
# take it out again. It can do exactly that: attach or detach rl-quarantine on the agent role,
# and list what is attached there. It cannot attach any other policy, touch any other role, or
# change rl-quarantine itself.

locals {
  breakglass_trust = {
    Version = "2012-10-17"
    Statement = [{
      Sid       = "OwnerAdminOnly"
      Effect    = "Allow"
      Principal = { AWS = var.breakglass_principal_arns }
      Action    = "sts:AssumeRole"
    }]
  }

  breakglass_policy = {
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "ToggleQuarantineOnAgent"
        Effect   = "Allow"
        Action   = ["iam:AttachRolePolicy", "iam:DetachRolePolicy"]
        Resource = local.agent_role_arn
        Condition = {
          ArnEquals = { "iam:PolicyARN" = local.quarantine_arn }
        }
      },
      {
        Sid      = "SeeAgentAttachments"
        Effect   = "Allow"
        Action   = ["iam:ListAttachedRolePolicies"]
        Resource = local.agent_role_arn
      },
    ]
  }
}

resource "aws_iam_role" "breakglass" {
  name                 = local.breakglass_name
  path                 = "/"
  description          = "Brief 9: attach or detach rl-quarantine on the agent role. Nothing else."
  max_session_duration = 3600
  assume_role_policy   = jsonencode(local.breakglass_trust)
}

resource "aws_iam_role_policy" "breakglass" {
  name   = local.breakglass_name
  role   = aws_iam_role.breakglass.name
  policy = jsonencode(local.breakglass_policy)
}

# Keep it that way: Terraform removes any inline policy or managed policy attachment that is
# added to the role outside this file.
resource "aws_iam_role_policies_exclusive" "breakglass" {
  role_name    = aws_iam_role.breakglass.name
  policy_names = [aws_iam_role_policy.breakglass.name]
}

resource "aws_iam_role_policy_attachments_exclusive" "breakglass" {
  role_name   = aws_iam_role.breakglass.name
  policy_arns = []
}
