# Buy or build, and what is portable

Two paragraphs of PLAN.md, Phase 7 (SHOULD). PLAN.md names no page for them, so they live here and
the README links to this file. First draft 2026-12-17, checked against the files on 2026-12-30, updated on
2027-01-01 with the cost of the first live evaluation and with Brief 9. The prices were not read again.

## Buy or build

AgentCore gives this lab the parts that are hard to build well and easy to rent: a Gateway that serves
the tools over MCP behind IAM (`infra/modules/tool-gateway/`); a Runtime that makes an immutable version
for every update and lets a named endpoint, `live`, point at one of them, so a rollback is one endpoint
move (`infra/modules/agent-runtime/`, `infra-agent/`); and a policy engine that enforces Cedar rules at
the gateway whatever the model says (`infra/policy_engine.tf`). The agent loop is the open-source
Strands SDK with the lab's own limits and checks around it (`agent/core.py`, `limits.py`, `output.py`;
ADR 0006). The approval path is not an AgentCore feature: it is Step Functions, Lambda, DynamoDB, an S3
bucket with Object Lock and one SSM document (`infra-approval/`, `approval/`). The lab built the rest
itself, because nothing it rents answers the question "may this change be released?": the task format
and the opaque case numbers, eight code graders that score the outcome and not the order of tool calls,
the config hash over six inputs, recordings stored by that hash with a request-hash check,
`tools/replay.py` that runs without AWS, the gate (`evals/gate.py`) and the scoreboard that the `evals`
job compares with the README. The built-in evaluators of AgentCore Evaluations were left out on purpose:
they use judge models, and their prompts and outputs "may be processed outside that Region"
(`docs/agentcore-coverage.md`), which a lab with one allowed Region cannot accept; a gate that must run
on every pull request with no AWS identity also cannot call them. The price of building is real: the
gate is most of Brief 10, the task set is small (one author, labels by Claude models that no person
checked, 14 held-out tasks of 36), and it must be kept up to date by hand. The managed alternative, a
ready-made operations agent, was not tried here. Its list price is 30 USD per agent-hour, about 0.0083
USD per agent-second ([Prices](#prices), read 2026-12-26); a 60-second investigation would be about 0.50
USD at that rate, against about 0.0004 to 0.0013 USD in model tokens per run that reached an answer in
the live drill runs of 2026-12-26 to 28 (`results/agent/`, `project47`'s release, not the evaluated
agent). In the evaluation of 2026-12-31 configuration B, the agent alone as release 1.0.0 will run it, cost
0.00106 USD in model tokens per passing run and passed 21 of 36 tasks (19 of 36 in the A/A rerun). That compares prices only,
not what each one finds; this lab has no measurement of the managed agent. Buy what is plumbing, build
what decides whether to trust the agent.

Building also has a running cost. A reference exists since 2026-12-31, so from now on a new config hash
needs a full live run **and** its own A/A rerun (`docs/release.md`; gate rule 1). Since B runs the
agent core, any edit of a file in the hash, a comment included, is a new hash. Measured on 2026-12-31
([live steps](live-steps.md), step 5): one run of B and C on 36 tasks, three trials each, took 43 minutes
and 0.13 USD in model tokens, its A/A rerun 42 minutes and the same again. So a change costs about 0.26 USD
and an hour and a half, before Gateway and Policy requests and the owner's time.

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
fail-closed answer check (`agent/answer.py`), the graders (`evals/graders/`), the config hash, the gate
and the scoreboard; `tools/replay.py` makes every connection to another computer fail. The task files
(`task.yaml` plus text evidence) are YAML and text and could evaluate another agent; the recordings are
tied to one request format and one model, so they are not portable. The gate rules are plain code; the
`evals.yml` workflow and the ruleset are GitHub features, not AWS ones. Strands is not AWS-only, but the
model class (`agent/model.py`), the replay models (`evals/core_agent.py`, which record the shape of a
Converse response) and the Nova inference parameters are Bedrock-specific; the parameters are part of
the config hash, so another model or provider means a new hash, new recordings and a new live run, not a
code port alone. Plain Terraform and IAM: buckets, roles, the Lambdas and their policies (`bootstrap/`,
`infra/`), tied to AWS but not to AgentCore; so are the approval workflow and its SSM document. Cedar is
an open language and the policy files are tested offline with `cedarpy`, but the principal, action and
resource types in them (`AgentCore::IamEntity`, `AgentCore::Action`, `AgentCore::Gateway`, tool names of
the form `<target>___<tool>`) belong to AgentCore, so another Cedar engine needs them rewritten.
AgentCore-specific: the `aws_bedrockagentcore_*` resources (gateway, target, policy engine, policy,
Runtime, endpoint), the Runtime entry point (`agent/runtime_app.py`) and zip, the endpoint update call,
and the SigV4 sign-in to the gateway in `agent/mcp_client.py` (the protocol, MCP, is open). Moving the
whole lab off AWS would keep the evaluation and lose the live path.

## Brief 9: injection defences and quarantine

**Built, and portable.** The defences are project code: the output policy with the schema and evidence ID checks
(D3, on), the field abstraction (D2, `rl_common/abstraction.py`, off by default), the payloads, and the CI gate
over recorded answers (`tools/injection_gate.py`). They are plain Python and data files and need no AWS. A
managed guardrail was planned as D1 and not run (`results/cost.json`), so this lab cannot say how it compares.

**Rented, and tied to AWS.** The quarantine is an IAM policy that denies model and gateway calls, and the
break-glass role that may attach it (`infra/drills/`); the drill sends its payloads through an SSM document.
The idea carries over to another cloud, the code does not. The repository holds no record that the quarantine
was ever used. The Cedar policies did not change with Brief 9.
