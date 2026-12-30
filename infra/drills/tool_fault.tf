# Test hook for the loop drill (decision L1). Documented in drills/loop/README.md.
#
# Values: "off", or "retryable-until:<unix time>". While the time is in the future, get_evidence
# answers every call with a retryable error. An expired, malformed or unreadable value means "off",
# so a forgotten flag switches itself off and an outage of Parameter Store never breaks the tool.
#
# Only the drill operator writes it (rl-operator, statement in outputs.tf). The agent role never can.

resource "aws_ssm_parameter" "tool_fault" {
  name        = local.tool_fault_name
  description = "Brief 9 test hook: off, or retryable-until:<unix time> makes get_evidence fail with a retryable error."
  type        = "String"
  tier        = "Standard"

  # Not a secret: insecure_value keeps it readable in plans and tests.
  insecure_value = "off"

  # The drill operator changes the value during a drill. A routine apply must not reset a running
  # drill, and must not turn a fault back on either.
  lifecycle {
    ignore_changes = [insecure_value]
  }
}
