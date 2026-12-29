# The only document the workflow sends (decisions R1 to R4). Its content is loaded with file() from
# ssm/<name>.yaml, never inline: approval/tests/test_ssm_documents.py checks both the file and this
# rule. The state machine pins every SendCommand to this version's hash.
resource "aws_ssm_document" "runbook" {
  name            = "rl-runbook"
  document_type   = "Command"
  document_format = "YAML"
  content         = file("${path.module}/ssm/rl-runbook.yaml")
}
