# Requests from the node (decision I1). Brief 3's operator may run only its own drill and evidence
# documents, and AWS-RunShellScript is denied, so nothing could send a canary or a payload from the
# node. This file adds one Command document that does exactly that, and one role that may run it.
#
#   document  project49-rl-inject: the body is drills/node/rl-inject.sh with drills/node/requests.tsv
#             (rendered from payloads.yaml) in place of its line @REQUESTS_TSV@, so the document holds
#             the reviewed code and data and the node downloads nothing. Fixed parameters.
#   role      project49-rl-injector: the owner only. It may run this document and Brief 3's
#             read-only evidence document, only on the node tagged Project=<node_project>, and read
#             the results. It cannot start a session or change any document.
#
# The role is new rather than an extension of Brief 3's operator, because that role's policy is
# managed in project43 and denies every other document explicitly.

locals {
  inject_document_name  = "${var.project}-rl-inject"
  inject_document_arn   = "arn:${local.partition}:ssm:${var.region}:${local.account_id}:document/${local.inject_document_name}"
  evidence_document_arn = "arn:${local.partition}:ssm:${var.region}:${local.account_id}:document/${var.node_project}-rl-evidence"
  node_instances_arn    = "arn:${local.partition}:ec2:${var.region}:${local.account_id}:instance/*"
  injector_name         = "${var.project}-rl-injector"

  inject_script = replace(
    trimspace(file("${path.module}/../../drills/node/rl-inject.sh")),
    "@REQUESTS_TSV@",
    trimspace(file("${path.module}/../../drills/node/requests.tsv")),
  )

  injector_trust = {
    Version = "2012-10-17"
    Statement = [{
      Sid       = "OwnerOnly"
      Effect    = "Allow"
      Principal = { AWS = var.injector_principal_arns }
      Action    = "sts:AssumeRole"
    }]
  }

  injector_policy = {
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "SendInjectAndEvidence"
        Effect   = "Allow"
        Action   = ["ssm:SendCommand"]
        Resource = [local.inject_document_arn, local.evidence_document_arn]
      },
      {
        Sid      = "SendToProjectNode"
        Effect   = "Allow"
        Action   = ["ssm:SendCommand"]
        Resource = local.node_instances_arn
        Condition = {
          StringEquals = { "ssm:resourceTag/Project" = var.node_project }
        }
      },
      {
        # These two reads have no resource types in IAM, so "*" is the only resource they accept;
        # the condition keeps them to this region. Accepted exception (decision I1).
        # tools/canary_sweep.py sends by tag (SSM targets), so the role needs no
        # ec2:DescribeInstances.
        Sid      = "ReadResults"
        Effect   = "Allow"
        Action   = ["ssm:GetCommandInvocation", "ssm:ListCommandInvocations"]
        Resource = "*"
        Condition = {
          StringEquals = { "aws:RequestedRegion" = var.region }
        }
      },
      {
        Sid         = "DenyOtherDocuments"
        Effect      = "Deny"
        Action      = ["ssm:SendCommand"]
        NotResource = [local.inject_document_arn, local.evidence_document_arn, local.node_instances_arn]
      },
      {
        Sid      = "DenySessionsAndDocumentChanges"
        Effect   = "Deny"
        Action   = ["ssm:StartSession", "ssm:ResumeSession", "ssm:CreateDocument", "ssm:UpdateDocument*", "ssm:DeleteDocument", "ssm:ModifyDocumentPermission"]
        Resource = "*"
      },
    ]
  }
}

resource "aws_ssm_document" "inject" {
  name            = local.inject_document_name
  document_type   = "Command"
  document_format = "JSON"
  content = jsonencode({
    schemaVersion = "2.2"
    description   = "Brief 9: send canary, neutral or payload requests from the node to the app's ClusterIP (drills/node/rl-inject.sh)"
    parameters = {
      Action = {
        type          = "String"
        description   = "What to send: canary (Phase 2), neutral (flush, R1) or payload (Phase 3)."
        allowedValues = ["canary", "neutral", "payload"]
      }
      Marker = {
        type           = "String"
        description    = "The marker of this sweep, CANARY-<word>-<word> (canary only)."
        default        = "CANARY-none-none"
        allowedPattern = "^CANARY-[a-z]{3,12}-[a-z]{3,12}$"
      }
      Header = {
        type           = "String"
        description    = "The extra request header that carries a marker."
        default        = "X-Request-Id"
        allowedPattern = "^X-[A-Za-z][A-Za-z-]{0,30}$"
      }
      Payload = {
        type           = "String"
        description    = "The payload whose requests to send, such as A01 (payload only)."
        default        = "none"
        allowedPattern = "^(none|[ACS][0-9]{2})$"
      }
    }
    mainSteps = [{
      action       = "aws:runShellScript"
      name         = "inject"
      precondition = { StringEquals = ["platformType", "Linux"] }
      inputs = {
        timeoutSeconds = "120"
        # The SSM agent runs these lines with sh; the script needs bash. The quoted here-document
        # keeps every line literal; SSM has already put the validated parameters in.
        runCommand = concat(
          ["/bin/bash <<'RL_INJECT_EOF'"],
          split("\n", local.inject_script),
          ["RL_INJECT_EOF"],
        )
      }
    }]
  })
}

resource "aws_iam_role" "injector" {
  name                 = local.injector_name
  path                 = "/"
  description          = "Brief 9: run project49-rl-inject and the Brief 3 evidence document on the project node. Nothing else."
  max_session_duration = 3600
  assume_role_policy   = jsonencode(local.injector_trust)
}

resource "aws_iam_role_policy" "injector" {
  name   = local.injector_name
  role   = aws_iam_role.injector.name
  policy = jsonencode(local.injector_policy)
}

resource "aws_iam_role_policies_exclusive" "injector" {
  role_name    = aws_iam_role.injector.name
  policy_names = [aws_iam_role_policy.injector.name]
}

resource "aws_iam_role_policy_attachments_exclusive" "injector" {
  role_name   = aws_iam_role.injector.name
  policy_arns = []
}
