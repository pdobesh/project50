# Quarantine for the agent (decision Q1, SHOULD of the brief).
#
# Attached to the agent role by tools/agent_quarantine.py on, detached by off, both through
# rl-breakglass. It denies the two things a runaway or hijacked agent spends or reaches: model
# calls and the tool gateway. Converse is authorised by bedrock:InvokeModel, ConverseStream by
# bedrock:InvokeModelWithResponseStream; the wildcard in a Deny covers both and any later variant.
# Logs, traces and metrics are not touched, so telemetry keeps working while the agent is out.
#
# Nothing in this root attaches the policy. The attachment is made and removed at run time.

locals {
  quarantine_policy = {
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "NoModelCalls"
        Effect   = "Deny"
        Action   = ["bedrock:InvokeModel*"]
        Resource = "*"
      },
      {
        Sid      = "NoToolCalls"
        Effect   = "Deny"
        Action   = ["bedrock-agentcore:InvokeGateway"]
        Resource = "*"
      },
    ]
  }
}

resource "aws_iam_policy" "quarantine" {
  name        = local.quarantine_name
  path        = local.quarantine_path
  description = "Brief 9: attached to the agent role to stop model and gateway calls at once. Telemetry keeps working."
  policy      = jsonencode(local.quarantine_policy)
}
