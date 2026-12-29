# One item per proposal: status RECEIVED -> WAITING -> DECIDED -> DONE, the record as JSON, the task
# token while WAITING (approval/register.py, approval/record.py, tools/approve.py). Items expire 30
# days after they are written; the audit bucket keeps the proof.
resource "aws_dynamodb_table" "proposals" {
  name         = local.table_name
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "proposal_id"

  attribute {
    name = "proposal_id"
    type = "S"
  }

  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }

  deletion_protection_enabled = false
}
