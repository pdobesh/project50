# The audit bucket (PLAN.md, decisions U1 and U2): Object Lock from creation, versioning, default
# retention in governance mode, SSE-S3, no public access, TLS only. Only rl-approval-fn writes, and
# only rl-apply may delete or bypass the retention (the bucket policy, policies/rl-audit.json.tftpl).
# A lifecycle rule removes what the retention no longer protects, so the lab empties itself.

resource "aws_s3_bucket" "audit" {
  bucket              = local.audit_bucket
  object_lock_enabled = true
  force_destroy       = var.audit_force_destroy
}

resource "aws_s3_bucket_versioning" "audit" {
  bucket = aws_s3_bucket.audit.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_object_lock_configuration" "audit" {
  bucket = aws_s3_bucket.audit.id
  rule {
    default_retention {
      mode = "GOVERNANCE"
      days = var.audit_retention_days
    }
  }

  depends_on = [aws_s3_bucket_versioning.audit]
}

resource "aws_s3_bucket_public_access_block" "audit" {
  bucket                  = aws_s3_bucket.audit.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "audit" {
  bucket = aws_s3_bucket.audit.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "audit" {
  bucket = aws_s3_bucket.audit.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "audit" {
  bucket = aws_s3_bucket.audit.id

  rule {
    id     = "expire-after-retention"
    status = "Enabled"
    filter {}

    expiration {
      days = var.audit_retention_days + 1
    }
    noncurrent_version_expiration {
      noncurrent_days = var.audit_retention_days + 1
    }
    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }

  rule {
    id     = "remove-expired-delete-markers"
    status = "Enabled"
    filter {}

    expiration {
      expired_object_delete_marker = true
    }
  }

  depends_on = [aws_s3_bucket_versioning.audit]
}

resource "aws_s3_bucket_policy" "audit" {
  bucket = aws_s3_bucket.audit.id
  policy = local.audit_policy

  depends_on = [aws_s3_bucket_public_access_block.audit]
}

locals {
  # The bucket name and role ARNs come from the locals, so the plan and the tests see the whole document.
  audit_policy = templatefile("${path.module}/policies/rl-audit.json.tftpl", {
    partition  = local.partition
    bucket     = local.audit_bucket
    apply_role = local.role_arn["rl-apply"]
    writer     = local.role_arn["rl-approval-fn"]
  })
}
