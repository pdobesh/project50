# Negative checks (IAM Access Analyzer CheckAccessNotGranted)

Date: 2026-12-29. Region eu-north-1. Policy type IDENTITY_POLICY, on the inline policies of the golden role files
(`bootstrap/tests/golden/<role>.json`, rendered for the placeholder account 111122223333).
PASS = the policy does not grant the access. FAIL = it does. A row marked `expected FAIL` is a sanity
check that the tool can fail; every row must show the expected answer.

| Answer | Role | Access | Expected | As expected |
| --- | --- | --- | --- | --- |
| PASS | rl-agent | `ssm:SendCommand on arn:aws:ssm:eu-north-1:111122223333:document/rl-runbook` | PASS | yes |
| PASS | rl-agent | `ssm:SendCommand on arn:aws:ssm:eu-north-1::document/AWS-RunShellScript` | PASS | yes |
| PASS | rl-agent | `states:SendTaskSuccess on *` | PASS | yes |
| PASS | rl-agent | `states:SendTaskFailure on *` | PASS | yes |
| PASS | rl-agent | `states:StartExecution on arn:aws:states:eu-north-1:111122223333:stateMachine:rl-approval` | PASS | yes |
| PASS | rl-triage | `ssm:SendCommand on arn:aws:ssm:eu-north-1:111122223333:document/rl-runbook` | PASS | yes |
| PASS | rl-triage | `ssm:SendCommand on arn:aws:ssm:eu-north-1::document/AWS-RunShellScript` | PASS | yes |
| PASS | rl-triage | `states:SendTaskSuccess on *` | PASS | yes |
| PASS | rl-triage | `states:SendTaskFailure on *` | PASS | yes |
| PASS | rl-triage | `states:StartExecution on arn:aws:states:eu-north-1:111122223333:stateMachine:rl-approval` | PASS | yes |
| PASS | rl-operator | `ssm:SendCommand on arn:aws:ssm:eu-north-1:111122223333:document/rl-runbook` | PASS | yes |
| PASS | rl-operator | `ssm:SendCommand on arn:aws:ssm:eu-north-1::document/AWS-RunShellScript` | PASS | yes |
| PASS | rl-operator | `states:SendTaskSuccess on *` | PASS | yes |
| PASS | rl-operator | `states:SendTaskFailure on *` | PASS | yes |
| PASS | rl-operator | `states:StartExecution on arn:aws:states:eu-north-1:111122223333:stateMachine:rl-approval` | PASS | yes |
| PASS | rl-triage | `lambda:InvokeFunction on arn:aws:lambda:eu-north-1:111122223333:function:rl-proposal-live` | PASS | yes |
| skipped | rl-ci-apply | `s3:BypassGovernanceRetention on arn:aws:s3:::rl-audit-111122223333-eu-north-1/*` | PASS | skipped |
| FAIL | rl-approval-flow | `ssm:SendCommand on arn:aws:ssm:eu-north-1:111122223333:document/rl-runbook` | FAIL | yes |
| FAIL | rl-approver | `states:SendTaskSuccess on *` | FAIL | yes |
| FAIL | rl-approver | `states:SendTaskFailure on *` | FAIL | yes |
| FAIL | rl-apply | `s3:BypassGovernanceRetention on arn:aws:s3:::rl-audit-111122223333-eu-north-1/*` | FAIL | yes |
