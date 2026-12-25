# AgentCore coverage

Which Amazon Bedrock AgentCore components this lab uses, where, and why the others are left out
(PLAN.md, Phase 7). "Checked" means a read-only `bedrock-agentcore-control` list call answered in
`eu-north-1` on that date, with the identity `claude-ro`; the counts are what existed then.

This is the first version, written before Phase 0 merges the trees of Briefs 7 to 9. Rows marked
*planned* name the brief that brings the component; they become "used" only when its files are in
this repository. Phase 7 checks every row again.

*2026-12-23, from the plan of `project47`, not checked again in AWS: the Runtime exists and `live` serves
version 3; both gateways have a policy engine in `ENFORCE` since 2026-12-18. The rows below keep the
counts of 2026-12-17.* *The text of the rows was corrected on 2026-12-25 from the repositories, again
without a call to AWS.*

| Component | Used | Where | What it does here, or why not | Checked in `eu-north-1` |
|---|---|---|---|---|
| Runtime | planned | Brief 7: the agent package; `infra-agent/` with the endpoint `live` (PLAN.md V2, V3) | Hosts the triage agent. Every update makes an immutable version; the endpoint `live` is pinned by `live_version` and moves only through a release pull request that passes gate rule 7 (`tools/release_agent.py check --release`). The alert path calls `live`, never `DEFAULT`. | 2026-12-17: API answers, 0 runtimes |
| Gateway | yes | Brief 6: `infra/modules/tool-gateway/`, `infra/gateways.tf`, `gateway/`; client `agent/mcp_client.py` | The cases gateway `rl-tools-cases`: MCP over Streamable HTTP, inbound `AWS_IAM` (SigV4), one Lambda target serving the read-only tools of `gateway/tools.schema.json` (frozen evidence and runbooks by case number). No semantic tool search, no debug detail in errors, no VPC. In AWS, `project47` records a second gateway, `rl-tools-live`, and since 2026-12-18 the target `proposal` of Brief 8 on both; neither is in this repository. | 2026-12-17: 1 gateway, `READY` |
| Policy | planned | Brief 6: the policy engine and Cedar templates (`gateway/policies/`); Briefs 8 and 9 extend them | Denies tool calls outside the allowed set at the gateway, independent of the model. A live evaluation counts only with the engine in `ENFORCE`; the recordings' manifest stores the mode. This repository's gateway module has no engine yet (`policy_engine` is null); in AWS both gateways have had one in `ENFORCE` since 2026-12-18 (`project47`). | 2026-12-17: API answers, 0 policy engines |
| Identity | yes, IAM only | Brief 6: `bootstrap/roles.tf` | Inbound: SigV4 with the triage role (`rl-triage`); any other identity is refused (`agent/mcp_client.py --expect-denied`). Outbound: the gateway calls its Lambda with its own IAM role. The workload identity is the one AgentCore created with the gateway. No OAuth or API-key credential providers: no tool calls a third-party API. | 2026-12-17: 1 workload identity (the gateway's) |
| Memory | no | — | Each triage starts from the alert and the evidence only. Memory would carry state from earlier alerts into a run, which the config hash and the replay cannot capture, and it would let a past injection reach a later alert. | 2026-12-17: API answers, 0 memories |
| Evaluations | no (built-in); code-based evaluator optional | Gate: `evals/` (project code) | The release gate is project code: code graders, no judge model, replayable offline in CI. The built-in evaluators are not used: their prompts and outputs "may be processed outside that Region". A code-based evaluator (`code_based.lambda_config`) may mirror one grader online; it is never the gate (PLAN.md, SHOULD items). | 2026-12-17: API answers, 32 built-in evaluators, 0 online evaluation configs |
| Observability | partly | Lambda log groups in `infra/modules/tool-gateway/`; traces planned (Briefs 6 to 8) | Today: the tool function logs to its own log group with a retention. The account's X-Ray trace destination is CloudWatch Logs (`ACTIVE`). Gateway log delivery and the agent's own logs, spans (filtered by an allow-list, `agent/telemetry.py`) and alarm exist in `project47`, not merged here. | 2026-12-17: trace destination `CloudWatchLogs`, `ACTIVE` |
| Browser | no | — | The agent needs no web access: every fact comes from evidence through the gateway (frozen cases in the evaluation). A browser would let page content reach the model and widen what an injection can do. | 2026-12-17: API answers, 0 browsers |
| Code Interpreter | no | — | The agent proposes actions and never runs code; arithmetic it needs is in the evidence or in code outside the model. Running model-written code is a capability the threat model excludes. | 2026-12-17: API answers, 0 code interpreters |
| Registry | no (not available) | — | Not offered in this Region: `ListRegistries` fails with `AccessDeniedException: Unable to determine service/operation name to be authorized`, and the Regions page lists Registry without Stockholm. The account's SCP allows only `eu-north-1`. | 2026-12-17: not available |
| A2A | no (optional) | — | One agent with one caller (the alert path); no agent talks to another. An A2A agent card at `/.well-known/agent-card.json` is optional, only if time is left (PLAN.md, SHOULD items). | 2026-12-17: no API to list; Runtime protocol setting |

## How to check again

Read-only, with the profile `default`:

```bash
for op in list-agent-runtimes list-gateways list-policy-engines list-workload-identities \
          list-memories list-evaluators list-online-evaluation-configs list-browsers \
          list-code-interpreters list-registries; do
  aws.exe bedrock-agentcore-control "$op" --region eu-north-1 --output json > /dev/null \
    && echo "$op answers" || echo "$op fails"
done
aws.exe xray get-trace-segment-destination --region eu-north-1
```

Sources: Regions per component, runtime versioning, policy modes, code-based evaluators and the
cross-Region note of the built-in evaluators, all in the AgentCore developer guide (links in PLAN.md,
"Sources checked on 2026-12-14").
