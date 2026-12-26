# Buy or build, and what is portable

Two paragraphs of PLAN.md, Phase 7 (SHOULD). PLAN.md names no page for them, so they live here and
the README links to this file. First draft, 2026-12-17: statements about parts of AgentCore that this
repository does not use yet are marked *planned*, and numbers that need a live run are placeholders.

## Buy or build

AgentCore gives this lab the parts that are hard to build well and easy to rent: a Gateway that
serves the two read-only tools over MCP behind IAM (`infra/modules/tool-gateway/`, in use); a
Runtime that makes an immutable version for every update and lets a named endpoint, `live`, point
at one of them, so a rollback is one endpoint move (PLAN.md V2, V3; in `project47`, not merged here yet); and a
policy engine that enforces Cedar rules at the gateway whatever the model says (in
`ENFORCE` on both gateways, files in `project47`). The lab built the rest itself, because nothing it rents answers the question "may this
change be released?": the task format and the opaque case numbers, eight code graders that score the
outcome and not the order of tool calls, the config hash over six inputs, recordings stored by that
hash with a request-hash check, `tools/replay.py` that runs without AWS, the gate (`evals/gate.py`)
and the scoreboard that the `evals` job compares with the README. The built-in evaluators of
AgentCore Evaluations were left out on purpose: they use judge models, and their prompts and outputs
"may be processed outside that Region" (`docs/agentcore-coverage.md`), which a lab with one allowed
Region and a public repository cannot accept; a gate that must run on every pull request with no AWS
identity also cannot call them. The price of building is real: the gate is most of Brief 10, the task
set is small (one author, labels by Claude models that no person checked, 10 held-out tasks of 32),
and it must be kept up to date by hand. The managed
alternative, a ready-made operations agent, was not tried here. Its list price is 30 USD per
agent-hour, about 0.0083 USD per agent-second ([Prices](#prices), read 2026-12-26); a 60-second
investigation would be about 0.50 USD at that rate, against an estimate of about 0.0022 USD in model
tokens for one run of configuration B (PLAN.md section 9, an estimate; measured cost:
`<from manifest.json, Phase 7>`). That compares prices only, not what each one finds; this lab has
no measurement of the managed agent. Buy what is plumbing, build what decides whether to trust the
agent.

Building also has a running cost. Once a reference exists, so for every change after 1.0.0, a new
config hash needs a full live run **and** its own A/A rerun (`docs/release.md`; gate rule 1). From
the estimate in PLAN.md section 9 (about 0.25 USD and one hour per run, made for 30 tasks; there are
now 32), that is a little over 0.50 USD in model tokens and about two hours per change, before
Gateway and Policy requests. No live run has measured it yet.

## Prices

List prices in USD without tax, from the public AWS Price List API.

| Item | Price | Price List publication | Read |
|---|---|---|---|
| Amazon Nova Lite, on demand, eu-north-1, input | 0.000065 per 1,000 tokens | 2026-12-23 | 2026-12-25 |
| Amazon Nova Lite, on demand, eu-north-1, output | 0.00026 per 1,000 tokens | 2026-12-23 | 2026-12-25 |
| AgentCore Gateway, API invocations, eu-north-1 | 0.005 per 1,000 | 2026-12-23 | 2026-12-25 |
| AgentCore Policy, authorization requests, eu-north-1 | 0.000025 per request | 2026-12-23 | 2026-12-25 |
| AgentCore Runtime, consumption, microVMs v2, eu-north-1 | 0.1276 per vCPU-hour, 0.0169 per GB-hour | 2026-12-23 | 2026-12-25 |
| AWS DevOps Agent, investigation | 30 per agent-hour | 2026-11-19 | 2026-12-26 |

The [AgentCore price page](https://aws.amazon.com/bedrock/agentcore/pricing/), read 2026-12-25, gives
the same Gateway and Policy prices and names the two Runtime prices as arm64. The Price List has the
investigation price for Regions such as eu-central-1 and eu-west-1, but no entry for it in
eu-north-1, the only Region this lab may use.

## What is portable

Most of the lab is plain code. Plain Python with no AWS import: the proposal schema
(`rl_common/schema.py`), the output policy table (`rl_common/policy.py`), the redaction rules, the
fail-closed answer check (`agent/answer.py`), the graders (`evals/graders/`), the config hash, the
gate, the scoreboard and `tools/replay.py`, which makes every connection to another computer fail. The
task files (`task.yaml` plus text evidence) are YAML and text and could evaluate another agent; the
recordings are tied to one request format and one model, so they are not portable. The gate rules are plain
code too; the `evals.yml` workflow and the ruleset are GitHub features, not AWS ones. Plain Terraform and IAM: buckets, roles,
the Lambda and its policies (`bootstrap/`, `infra/`), tied to AWS but not to AgentCore. Cedar is an
open language and the policy files can be tested offline, but the principal, action and resource
types in them (`AgentCore::IamEntity`, `AgentCore::Action`, `AgentCore::Gateway`, tool names of the
form `<target>___<tool>`) belong to AgentCore, so another Cedar engine needs them rewritten
(*planned*: the policy files arrive with Brief 6 and 9). AgentCore-specific: the
`aws_bedrockagentcore_*` resources (gateway, target, policy engine, later Runtime and endpoint), the
agent package for Runtime, the endpoint update call, and the SigV4 sign-in to the gateway in
`agent/mcp_client.py` (the protocol, MCP, is open). Bedrock-specific: the Converse request and the
Nova inference parameters, which are part of the config hash, so moving to another model or
provider means a new hash, new recordings and a new live run, not a code port alone. Moving the whole
lab off AWS would keep the evaluation and lose the live path.
