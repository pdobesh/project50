# AgentCore coverage

Which Amazon Bedrock AgentCore components this lab uses, where, and why the others are left out
(PLAN.md, Phase 7). "Checked" means a read-only `bedrock-agentcore-control` list or get call answered in
`eu-north-1` on that date, with the identity `claude-ro`; the counts are what existed then.

Last checked in AWS on 2026-12-30, after the trees of Briefs 7 and 8 were merged. Brief 9 was merged the same
day; its tree adds no AgentCore resource. Most of what runs in AWS was deployed from the folders of Briefs 6 to
8; the owner has since applied `bootstrap/` and the two tool functions from this repository. The Runtime still
runs `project47`'s release. The text was updated on 2027-01-01 without a new look at AWS. The account
also holds resources of another project (one gateway and its policy engine); they are counted below where a
list call returns them, and they are not part of this lab. Phase 7 checks every row again after the first
release.

| Component | Used | Where | What it does here, or why not | Checked in `eu-north-1` |
|---|---|---|---|---|
| Runtime | yes (Brief 7) | `infra/modules/agent-runtime/`, `infra-agent/`, `agent/runtime_app.py`, `agent/core.py` | Hosts the triage agent. Every update makes an immutable version; the endpoint `live` is pinned by `live_version` and is to move only through a release pull request that passes gate rule 7. **Not yet so:** version 6 is `project47`'s release `2026.12.27-10`, without this gate. Release 1.0.0 of this repository (`agent/release.json`, `infra-agent/agent.auto.tfvars`) was published and merged on 2027-01-01, but it is neither applied nor promoted. | 2026-12-30: 1 runtime, `rl_agent`, `READY`, version 6; `live` and `DEFAULT` serve version 6 |
| Gateway | yes (Briefs 6, 8) | `infra/modules/tool-gateway/`, `infra/gateways.tf`, `gateway/`, `infra-approval/proposal.tf`; client `agent/mcp_client.py` | MCP over Streamable HTTP, inbound `AWS_IAM` (SigV4). `rl-tools-cases` serves the frozen evidence and runbooks by case number, `rl-tools-live` the node; each has a second target, `proposal`, for the approval workflow. No semantic tool search, no VPC. | 2026-12-30: 3 gateways, all `READY` (2 of this lab, 1 of another project) |
| Policy | yes (Briefs 6, 8) | `infra/policy_engine.tf`, `gateway/policies/`, `infra-approval/policies/` | Denies tool calls that no Cedar permit names, independent of the model. Engine `rl_tools` holds six policies; both lab gateways are in `ENFORCE`. A live evaluation counts only in `ENFORCE`, and the recordings' manifest stores the mode (`ENFORCE` in the runs of 2026-12-31). Brief 9 changed no Cedar file; its quarantine is an IAM policy, not a Cedar one. | 2026-12-30: 2 policy engines, `ACTIVE` (1 of this lab); `rl_tools`: 6 policies, `ACTIVE` |
| Identity | yes, IAM only (Brief 6) | `bootstrap/roles.tf` | Inbound: SigV4 with an IAM role (`rl-triage`, `rl-agent`); any other identity is refused. Outbound: each gateway calls its Lambda with its own IAM role. The workload identities are the ones AgentCore created with the gateways and the Runtime. No OAuth or API-key credential providers: no tool calls a third-party API. | 2026-12-30: 4 workload identities (two lab gateways, the Runtime, the other project's gateway) |
| Memory | no | — | Each triage starts from the alert and the evidence only. Memory would carry state from earlier alerts into a run, which the config hash and the replay cannot capture, and it would let a past injection reach a later alert. | 2026-12-30: API answers, 0 memories |
| Evaluations | no | gate: `evals/` (project code) | The release gate is project code: code graders, no judge model, replayable offline in CI. The built-in evaluators are not used: their prompts and outputs "may be processed outside that Region". A code-based evaluator may mirror one grader online (PLAN.md, SHOULD items); none is defined here, and it would never be the gate. | 2026-12-30: 32 evaluators listed (19 built-in, 13 third-party), 0 online evaluation configs |
| Observability | yes, in part (Briefs 6, 7) | `infra/modules/tool-gateway/deliveries.tf`, `bootstrap/observability.tf`, `infra/modules/agent-runtime/observability.tf`, `agent/telemetry.py` | Log and trace delivery of both gateways (the live one without request and answer bodies), log groups with retention for the tool functions and the Runtime, agent spans filtered by an allow-list, metric filters and one token alarm. No AgentCore dashboard or online evaluation is relied on. | 2026-12-30: deliveries for both lab gateways, alarm `rl_agent-tokens-5m` `OK`, trace destination `CloudWatchLogs`, `ACTIVE` |
| Browser | no | — | The agent needs no web access: every fact comes from evidence through the gateway. A browser would let page content reach the model and widen what an injection can do. | 2026-12-30: API answers, 0 browsers |
| Code Interpreter | no | — | The agent proposes actions and never runs code. Running model-written code is a capability the threat model excludes. | 2026-12-30: API answers, 0 code interpreters |
| Registry | no (not available) | — | Not offered in this Region: `ListRegistries` fails with `AccessDeniedException: Unable to determine service/operation name to be authorized`, and on 2026-12-14 the Regions page listed Registry without Stockholm. The account's SCP allows only `eu-north-1`. | 2026-12-30: the same error |
| A2A | no (optional) | — | One agent with one caller; no agent talks to another. The Runtime module sets no A2A protocol. An agent card at `/.well-known/agent-card.json` is optional, only if time is left (PLAN.md, SHOULD items). | no list call for it; not checked in AWS |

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

The versions and modes come from `get-agent-runtime-endpoint` (endpoint `live`), `get-gateway`
(`policyEngineConfiguration.mode`) and `list-policies`.

Sources: Regions per component, runtime versioning, policy modes, code-based evaluators and the
cross-Region note of the built-in evaluators, all in the AgentCore developer guide (links in PLAN.md,
"Sources checked on 2026-12-14", read then).
