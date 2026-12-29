# submit_proposal on both tool gateways (PLAN.md, Phase 4, decisions P1 and P8).
#
# Two functions from one zip, rl-proposal-dev (ORIGIN=dev) and rl-proposal-live (ORIGIN=live). The
# origin of a proposal is this environment variable and nothing else: not the tool input, not a
# decision of the approver. Both run as rl-proposal-fn (bootstrap/): start and list executions of
# rl-approval, read the evidence and the kill switch.
#
# The gateways and the policy engine belong to infra/ (Brief 6), which this root does not apply.
# var.gateways carries their IDs. With it set, this root adds the target "proposal" to each gateway
# and one Cedar permit per gateway to the engine rl_tools. A gateway in ENFORCE denies a tool that no
# permit names, so a target without its permit is unreachable; the permit comes after the target
# because the Cedar analyzer checks it against the tools the gateway has.
#
# The Cedar templates are policies/{cases,live}_submit_proposal.cedar.tftpl, with the placeholders
# account_id and gateway_arn only. approval/tests/test_proposal_policies.py renders the same files for
# the decision table and for the golden files in approval/tests/rendered/, which
# tests/approval.tftest.hcl compares with Terraform's render.

locals {
  proposal_functions = {
    dev  = { origin = "dev", gateway = "cases" }
    live = { origin = "live", gateway = "live" }
  }

  tool = jsondecode(file("${path.module}/../gateway/functions/proposal/tool.json")).tools[0]

  attach = var.gateways != null

  gateway_ids = local.attach ? {
    cases = var.gateways.cases_gateway_id
    live  = var.gateways.live_gateway_id
  } : {}

  gateway_arns = {
    for key, id in local.gateway_ids : key => "arn:${local.partition}:bedrock-agentcore:${var.region}:${local.account_id}:gateway/${id}"
  }

  proposal_policies = local.attach ? {
    cases_submit_proposal = { gateway = "cases", description = "rl-triage and rl-agent submit a change request on the cases gateway: action_class runbook_step or propose_pr." }
    live_submit_proposal  = { gateway = "live", description = "rl-agent submits a change request on the live gateway: action_class runbook_step or propose_pr." }
  } : {}
}

resource "aws_cloudwatch_log_group" "proposal" {
  for_each = local.proposal_functions

  name              = "/aws/lambda/rl-proposal-${each.key}"
  retention_in_days = var.log_retention_days
}

resource "aws_lambda_function" "proposal" {
  for_each = local.proposal_functions

  function_name    = "rl-proposal-${each.key}"
  description      = "submit_proposal, origin ${each.value.origin}: a change request for rl-approval (project48, Brief 8)"
  role             = local.role_arn["rl-proposal-fn"]
  handler          = "gateway.functions.proposal.handler.lambda_handler"
  runtime          = "python3.12"
  architectures    = ["arm64"]
  memory_size      = 256
  timeout          = 30
  filename         = var.proposal_package
  source_code_hash = filebase64sha256(var.proposal_package)
  publish          = false

  environment {
    variables = {
      ORIGIN            = each.value.origin
      EVIDENCE_BUCKET   = local.evidence_bucket
      STATE_MACHINE_ARN = aws_sfn_state_machine.approval.arn
      KILL_SWITCH       = local.kill_switch
    }
  }

  logging_config {
    log_format = "Text"
    log_group  = aws_cloudwatch_log_group.proposal[each.key].name
  }
}

resource "aws_bedrockagentcore_policy" "proposal" {
  for_each = local.proposal_policies

  name             = each.key
  description      = each.value.description
  policy_engine_id = var.gateways.policy_engine_id
  # The service's own default, set so that it stays: the analyzer refuses a policy that allows
  # everything, allows nothing, or reads an input the tool does not have.
  validation_mode = "FAIL_ON_ANY_FINDINGS"

  definition {
    cedar {
      statement = templatefile("${path.module}/policies/${each.key}.cedar.tftpl", {
        account_id  = local.account_id
        gateway_arn = local.gateway_arns[each.value.gateway]
      })
    }
  }

  depends_on = [aws_bedrockagentcore_gateway_target.proposal]
}

# The target "proposal" on each gateway: MCP and Cedar see its tool as proposal___submit_proposal. The
# tool schema is gateway/functions/proposal/tool.json as it is; `required` there is a list, here a flag
# per property, and the one array property (evidence_ids) names its item type. null and enum rules
# live in the function (decision P1): AgentCore tool schemas carry neither.
resource "aws_bedrockagentcore_gateway_target" "proposal" {
  for_each = local.gateway_ids

  name               = "proposal"
  description        = "Function rl-proposal-${each.key == "cases" ? "dev" : "live"}: ${local.tool.name}."
  gateway_identifier = each.value

  credential_provider_configuration {
    gateway_iam_role {}
  }

  target_configuration {
    mcp {
      lambda {
        lambda_arn = aws_lambda_function.proposal[each.key == "cases" ? "dev" : "live"].arn

        tool_schema {
          inline_payload {
            name        = local.tool.name
            description = local.tool.description

            input_schema {
              type = local.tool.inputSchema.type

              dynamic "property" {
                for_each = local.tool.inputSchema.properties
                content {
                  name        = property.key
                  type        = property.value.type
                  description = property.value.description
                  required    = contains(local.tool.inputSchema.required, property.key)

                  dynamic "items" {
                    for_each = property.value.type == "array" ? [property.value.items] : []
                    content {
                      type = items.value.type
                    }
                  }
                }
              }
            }
          }
        }
      }
    }
  }
}
