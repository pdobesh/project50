# The workflow (PLAN.md, decisions W1 to W6). The definition is statemachine/rl-approval.asl.json,
# rendered with templatefile(); approval/tests/test_state_machine_graph.py renders the same
# placeholders and checks the graph. Every SendCommand is pinned to the hash of this version of
# rl-runbook.
#
# Not set on purpose: logging_configuration (CloudWatch log delivery needs "*" actions on the role;
# the execution history keeps every state for 90 days) and tracing.

resource "aws_sfn_state_machine" "approval" {
  name     = "rl-approval"
  type     = "STANDARD"
  role_arn = local.role_arn["rl-approval-flow"]

  definition = templatefile("${path.module}/statemachine/rl-approval.asl.json", {
    fn_validate              = aws_lambda_function.approval["validate"].arn
    fn_register              = aws_lambda_function.approval["register"].arn
    fn_check                 = aws_lambda_function.approval["check"].arn
    fn_record                = aws_lambda_function.approval["record"].arn
    runbook_hash             = aws_ssm_document.runbook.hash
    approval_timeout_seconds = var.approval_timeout_seconds
  })
}
