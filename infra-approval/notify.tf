# The e-mail when a proposal waits for a decision (brief OPTIONAL; PLAN.md, Phase 7).
#
# rl-approval-register publishes to this topic after it stores the task token. The message holds the
# proposal ID and the command to show it, nothing else (approval/register.py). The address comes
# only from terraform.tfvars, which git ignores; without it the topic has no subscriber. AWS sends a
# confirmation e-mail first: nothing arrives until the owner confirms it.
#
# Encrypted with the AWS managed key alias/aws/sns: its key policy lets SNS use it for principals
# of this account, so no KMS permission is added to a role.

resource "aws_sns_topic" "waiting" {
  name              = "rl-approval-waiting"
  kms_master_key_id = "alias/aws/sns"
  tags              = local.tags
}

resource "aws_sns_topic_subscription" "approver" {
  count = nonsensitive(var.approval_notify_email == null) ? 0 : 1

  topic_arn = aws_sns_topic.waiting.arn
  protocol  = "email"
  endpoint  = var.approval_notify_email
}
