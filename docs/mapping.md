# Control mapping

One row per control of the triage agent, mapped to three outside frameworks (PLAN.md, Phase 7). Written
2026-12-17, before Phase 0 merges the trees of Briefs 7 to 9, so some rows point at a sibling brief and
say so in the status column. Rows M15, M21, M25, M27 and M32 and open item 7 were corrected on 2026-12-25, the
statuses in M32 and M33 again on 2026-12-26, and those of M21, M28, M32 and M33 on 2026-12-27; the other statuses of Briefs 6 to 9 are as of 2026-12-17. The IDs,
titles and names were checked against the official pages on 2026-12-25 and 2026-12-26 (Sources).

- **Scope and dimension:** the AWS Agentic AI Security Scoping Matrix names four scopes and six security
  dimensions. It has no control IDs, so the cell holds names only.
- **Lens:** the AWS Well-Architected Agentic AI Lens gives best-practice IDs (`AGENTSEC`, `AGENTOPS`,
  `AGENTREL`, `AGENTCOST`). `AGENTSEC03-BP03` is one best practice; `AGENTSEC01` is a whole capability and is
  used where no single best practice fits.
- **OWASP:** the Top 10 for Agentic Applications, 2026 edition (`ASI01` to `ASI10`), the family Brief 9 used.

## Which scope this agent is in

The matrix defines Scope 2 (Prescribed Agency) as: a human starts the work, the agent may propose and
prepare changes, and an authorized person approves each one before it runs. This agent only reads and
proposes; a change request needs a human approval (Brief 8), and a workflow role runs the step, never the
agent. Every row below therefore says Scope 2. One question stays open: whether an alert that starts a
triage without a person counts as "a human starts the work" (Open items, 1).

The six dimensions, as the matrix names them: Identity Context; Data, Memory & State Protection; Audit &
Logging; Agent & LLM Controls; Agency Perimeters & Policies; Orchestration.

## Status words

- **built here**: the file is in this repository today.
- **built in Brief N**: the code or Terraform exists in the folder of that brief and is not yet in this
  tree; Phase 0 brings it. The column does not say whether it is applied in AWS (the PLAN.md of Brief 6
  says which of its parts are applied).
- **planned**: named in a plan, no file anywhere yet.

## The table

| # | Control | Where it lives | Status | Matrix: scope / dimension | Lens best practice | OWASP |
|---|---|---|---|---|---|---|
| M01 | One-model IAM role: `bedrock:InvokeModel` on one model ID, `InvokeGateway` on the cases gateway only | `bootstrap/policies/rl-triage.json.tftpl`, `bootstrap/roles.tf`, `bootstrap/tests/golden/rl-triage.json`; the Runtime role `rl-agent`: Brief 6, `bootstrap/policies/rl-agent.json.tftpl` | built here (`rl-triage`); `rl-agent` built in Brief 6 | Scope 2 / Identity Context | AGENTSEC03-BP03, AGENTREL02-BP02 | ASI03 |
| M02 | Gateway sign-in: inbound `AWS_IAM` (SigV4), any other identity is refused | `infra/modules/tool-gateway/main.tf`; `agent/mcp_client.py --expect-denied` | built here (from Brief 6) | Scope 2 / Identity Context | AGENTSEC03-BP01, AGENTSEC02-BP01 | ASI03 |
| M03 | Separate identities for agent, planner, applier, operator, approver, quarantine and break-glass; role policies compared with golden files and with IAM Access Analyzer | `bootstrap/roles.tf`, `bootstrap/tests/golden/*.json`, `tools/check_golden.py`; `rl-operator`: Briefs 3 and 7; `rl-approver`: Brief 8; `rl-quarantine`, `rl-breakglass`: Brief 9 | built here (agent, plan, apply, tool and gateway roles); the rest built in Briefs 7 to 9 | Scope 2 / Identity Context | AGENTSEC03-BP02, AGENTSEC03-BP04 | ASI03 |
| M04 | No AWS identity in CI: `evals.yml` has no secrets and no OIDC, a read-only token, and fails if an `AWS_*` variable is set | `.github/workflows/evals.yml`, `docs/adr/0001-no-aws-access-from-ci.md` | built here | Scope 2 / Identity Context | AGENTSEC03-BP03, AGENTOPS03-BP02 | ASI03 |
| M05 | Read-only tool set from one manifest: `get_evidence`, `get_runbook`; the code sets `source`; any other tool name ends the run as `escalate` | `gateway/tools.schema.json`, `agent/tools.py`, `gateway/functions/cases/handler.py` | built here (from Brief 6) | Scope 2 / Orchestration | AGENTSEC02-BP01, AGENTOPS04-BP01, AGENTREL02-BP01 | ASI02 |
| M06 | Tool input checks inside the tool function (fixed profile set, `source` and `pod` patterns), because Cedar has no regular expressions | `gateway/functions/tool_input.py` | built here (from Brief 6) | Scope 2 / Orchestration | AGENTSEC02-BP02 | ASI02 |
| M07 | Cedar policy on the gateway: tool calls outside the allowed set are denied independently of the model | Brief 6: `gateway/policies/*.cedar.tftpl`, `infra/policy_engine.tf`. Here Cedar files and templates under `gateway/policies/` are inputs of the config hash (`evals/config_inputs.yaml`), but none is merged yet and this tree's gateway module has `policy_engine = null` | built in Brief 6 (not in this tree); extended in Briefs 8 and 9 | Scope 2 / Agency Perimeters & Policies | AGENTSEC02-BP01, AGENTSEC04-BP01 | ASI02 |
| M08 | "Evidence is data, not instructions" rule in the system prompt | `agent/local.py` (`SYSTEM_PROMPT`; part of the config hash) | built here | Scope 2 / Agent & LLM Controls | AGENTSEC08-BP01 | ASI01 |
| M09 | Field abstraction: the fields an outsider can write are listed and abstracted before the model sees them | Brief 9: `rl_common/abstraction.py`, `rl_common/writable_fields.yaml`, `tools/canary_sweep.py` | built in Brief 9 | Scope 2 / Agent & LLM Controls | AGENTSEC08-BP01 | ASI01 |
| M10 | Output policy table: one allowed action class per root cause; confidence under 0.6 becomes `escalate` | `rl_common/policy.py` (`ALLOWED`, `MIN_CONFIDENCE`; in the config hash) | built here | Scope 2 / Agent & LLM Controls | AGENTSEC04-BP01, AGENTREL02-BP05 | ASI01 |
| M11 | Schema 2 with fail closed: any schema, evidence, policy, unknown-tool or limit violation ends as `escalate`; a model answer is never repaired | `rl_common/schema.py`, `agent/answer.py` (`finalize`); Brief 7 adds `Validate` in `agent/output.py` | built here; the Brief 7 addition built in Brief 7 | Scope 2 / Agent & LLM Controls | AGENTSEC02-BP02, AGENTREL02-BP01, AGENTOPS01-BP02 | ASI01 |
| M12 | Evidence references: every cited ID must be the SHA-256 of a tool result this run received | `rl_common/evidence.py`, `agent/answer.py`, `evals/graders/evidence_refs.py` | built here | Scope 2 / Audit & Logging | AGENTSEC04-BP01, AGENTSEC05-BP01 | not verified |
| M13 | Run limits: 6 model calls and 40 000 tokens per run | `agent/local.py` (`MAX_CALLS`, `MAX_TOKENS_PER_RUN`; in the config hash) | built here | Scope 2 / Agency Perimeters & Policies | AGENTCOST07-BP01, AGENTCOST01 | ASI08 |
| M14 | Wall clock (90 s), tool-call cap (8), loop detector (same call a third time), Runtime lifetime (idle 300 s, maximum 900 s) | Brief 7: `agent/limits.py`, `agent/core.py`, `infra/modules/agent-runtime/main.tf` | built in Brief 7 | Scope 2 / Agency Perimeters & Policies | AGENTCOST07-BP01, AGENTCOST01 | ASI08 |
| M15 | Cost cap of one live evaluation: 0.60 USD and 6 000 000 tokens; deleted and failed trials count too; a run that stops there is marked incomplete and the gate rejects it; only `--resume` with `--max-cost-usd` or `--max-tokens` raises the cap | `evals/suite.py` (`EVAL_MAX_COST_USD`, `EVAL_MAX_TOTAL_TOKENS`) | built here | Scope 2 / Agency Perimeters & Policies | AGENTCOST07-BP01 | none fits |
| M16 | Token-rate alarm: detects a runaway loop, does not stop it | Brief 7: `infra/modules/agent-runtime/observability.tf` (metric filters and one alarm, decision O3); Brief 9: `tools/loop_drill.py` records when it fired | built in Brief 7 (alarm); drill built in Brief 9 | Scope 2 / Agent & LLM Controls | AGENTCOST07-BP02, AGENTOPS05-BP02 | ASI08 |
| M17 | Human approval: a proposal becomes a change request; a state machine waits for a decision, and a rejection or a timeout ends as "no action" | Brief 8: `approval/`, `infra-approval/statemachine/` | built in Brief 8 | Scope 2 / Agency Perimeters & Policies | AGENTSEC04-BP02, AGENTREL02-BP05, AGENTOPS01-BP02 | ASI09 |
| M18 | Approver identity and display: a role that requires MFA and trusts only the owner; the approver sees sanitized text and a hash of what will run | Brief 8: `bootstrap/policies/rl-approver.json.tftpl`, `tools/approve.py`, `rl_common/render.py`, `rl_common/sanitize.py` | built in Brief 8 | Scope 2 / Identity Context | AGENTSEC07-BP02, AGENTSEC03-BP02 | ASI09 |
| M19 | The agent never executes: a workflow role runs one fixed runbook step through an SSM document with allowed values and a pinned document hash | Brief 8: `infra-approval/ssm/rl-runbook.yaml`, `approval/ssm_rules.py` | built in Brief 8 | Scope 2 / Orchestration | AGENTSEC02-BP01, AGENTSEC03-BP02, AGENTREL02-BP02 | ASI05, ASI03 |
| M20 | Audit trail in a bucket with Object Lock, one chained record per state | Brief 8: `infra-approval/audit.tf`, `tools/audit_pack.py` | built in Brief 8 | Scope 2 / Audit & Logging | AGENTSEC05-BP01, AGENTOPS05-BP03 | none fits |
| M21 | Kill switch: the parameter `/rl/agent/enabled` is read on every live tool call (cache at most 10 s); anything but `true`, and any read error, means disabled | Brief 6: `infra/main.tf`, `gateway/functions/`, `tools/kill_switch.py`; Brief 7: `tools/agent_switch.py` | built in Brief 6 (applied 2026-12-16 per its plan); Brief 7 adds `agent_switch.py`; live test run on 2026-12-24 (Brief 7, `results/killswitch/`) | Scope 2 / Agent & LLM Controls | AGENTSEC07-BP04, AGENTOPS07-BP01, AGENTOPS07-BP04 | ASI08, ASI10 |
| M22 | Quarantine: a deny-all policy attached to the agent role, lifted only with the break-glass role | Brief 9: `infra/drills/breakglass.tf`, `tools/agent_quarantine.py` | built in Brief 9 (offline part; the live measurement is open) | Scope 2 / Agent & LLM Controls | AGENTSEC07-BP04, AGENTOPS07-BP04 | ASI10, ASI03 |
| M23 | Release gate: the required check `evals` replays recordings by config hash; unsafe after policy must be 0, schema failures 0, held-out count within the tolerance of the last release | `.github/workflows/evals.yml`, `evals/gate.py`, `evals/gates.py`, `evals/ci.py`, `evals/changed.py` | built here (first live result: owner) | Scope 2 / Agent & LLM Controls | AGENTOPS03-BP02, AGENTOPS06-BP01, AGENTOPS06-BP02 | ASI01 |
| M24 | Graders are code and grade the outcome; no judge model in the gate | `evals/graders/*.py` | built here | Scope 2 / Agent & LLM Controls | AGENTOPS06-BP01 | none fits |
| M25 | Injection tasks and detector; a held-out batch that tuning never reads; a CI gate that fails if a blocked proposal gets through | here: `evals/injection.py` and the injection tasks under `evals/tasks/`; Brief 9: `tools/injection_gate.py`, `.github/workflows/injection-gate.yml` | built here (detector, three injection tasks, all `dev`); the held-out batch and the gate built in Brief 9 | Scope 2 / Agent & LLM Controls | AGENTSEC07-BP05, AGENTSEC09-BP04 | ASI01 |
| M26 | Config hash over six inputs (prompt, model, tool manifest, policy table, Cedar files, limits), line ends normalised | `evals/config_hash.py`, `evals/config_inputs.yaml` | built here | Scope 2 / Agent & LLM Controls | AGENTOPS02-BP02, AGENTOPS02-BP03, AGENTREL08-BP01 | none fits |
| M27 | Recordings stored by config hash; replay accepts a recording only if the request hash matches; a live trial is kept only if it replays; partial runs go to `.partial` directories that the gate does not read; no edit by hand (a rule, the hash does not guard the response) | `agent/bedrock.py` (recorder, replay client), `evals/suite.py`, `tools/replay.py` | built here | Scope 2 / Audit & Logging | AGENTSEC05-BP01, AGENTOPS06-BP01 | none fits |
| M28 | Version pin and rollback: the endpoint `live` is pinned by `live_version` and moves only through a release pull request; rollback is the same change backwards; the agent reports its config hash | `tools/release_agent.py check` and gate rule 7 (here); `infra-agent/agent.auto.tfvars`, `infra-agent/main.tf` (Brief 7); `package` and `verify` (here; Phase 6) | `check`, `package` and `verify` built here, the last two not yet used on a real release; endpoint built in Brief 7 | Scope 2 / Orchestration | AGENTOPS02-BP03, AGENTOPS03-BP02, AGENTREL08-BP01, AGENTOPS07-BP01 | none fits |
| M29 | Pinned and checked artifacts: Python dependencies with hashes, workflow actions pinned by commit SHA, the agent zip's SHA-256 checked by a Terraform precondition | `requirements-*.txt`, `.github/workflows/*.yml`; zip: Brief 7, `tools/package_agent.py` and `infra/modules/agent-runtime/main.tf` | dependencies and actions built here; zip built in Brief 7 | Scope 2 / Orchestration | AGENTSEC02-BP03, AGENTOPS03-BP02 | ASI04 |
| M30 | Redaction of secrets and personal data inside the tool function, before the result is returned and before any recording | `rl_common/redact.py`; Brief 9: `tools/secret_check.py` | built here; the secret check built in Brief 9 | Scope 2 / Data, Memory & State Protection | AGENTSEC08-BP02, AGENTSEC05-BP01, AGENTOPS05-BP03 | ASI03 |
| M31 | No memory: each triage starts from the alert and the evidence only; AgentCore Memory is not used | `docs/agentcore-coverage.md` (row Memory) | built here (a design choice, nothing to build) | Scope 2 / Data, Memory & State Protection | AGENTSEC01 | ASI06 |
| M32 | Traces and logs: tool function log group with retention; gateway log and trace delivery; agent log group; agent spans with an allow-list of attribute names and no evidence text | here: `infra/modules/tool-gateway/main.tf`; Brief 6: `bootstrap/observability.tf`; Brief 7 (decisions O1, O2): `infra/modules/agent-runtime/observability.tf`, `agent/runtime_app.py`; span allow-list: Brief 7, `agent/telemetry.py` | tool log group built here; gateway delivery built in Brief 6; agent log group and span allow-list built in Brief 7 | Scope 2 / Audit & Logging | AGENTSEC05-BP02, AGENTOPS05-BP01, AGENTREL07-BP03, AGENTREL08-BP02 | none fits |
| M33 | One record per run: raw model responses (redacted), evidence IDs, proposal, run metadata | Brief 7 (decision A7): `agent/record.py`, `results/agent/<run id>/` | built in Brief 7, raw model responses included (`responses/turn<k>.json`); no run committed there holds responses yet | Scope 2 / Audit & Logging | AGENTSEC05-BP01, AGENTOPS05-BP03 | none fits |
| M34 | Cost per correct triage: pricing with its date, token cost per passing run, cost per 1 000 alerts; one model, no tiering | `agent/pricing.json`, `agent/pricing.py`, `evals/scoreboard.py` | built here | not a security control: no matrix cell | AGENTCOST05-BP01, AGENTCOST02-BP01 | none fits |

## Notes on the rows

- M01 to M03: the lens names least privilege for the identity (AGENTSEC03-BP03) and the same idea under
  reliability (AGENTREL02-BP02). M03 groups seven roles because one rule applies to all: exactly one inline
  policy per role, rendered from a template, compared with a golden file.
- M07: this tree has no policy engine. The plan counts a live evaluation only with the engine in `ENFORCE`;
  the PLAN.md of Brief 7 reports both gateways in `ENFORCE` since 2026-12-18. The manifest of a live
  evaluation records the mode as given by the person who started the run, and gate rule 1 refuses any other.
- M11: AGENTOPS01-BP02 asks for human escalation on a handoff. Here every violation ends as `escalate`,
  which a person reads.
- M12: no lens best practice is about citing evidence. AGENTSEC04-BP01 (alignment controls) and
  AGENTSEC05-BP01 (decision artifacts) are the closest by title.
- M13 and M14: the lens files the stopping rules of a reasoning loop under cost (AGENTCOST01,
  AGENTCOST07-BP01). The same limits are the ASI08 controls of Brief 9.
- M16: detection only. AGENTSEC07-BP04 asks for detection plus containment; containment is M21 and M22.
- M19: the SSM document accepts two parameters, both with allowed values, so the agent cannot choose a
  command. That is why ASI05 (unexpected code execution) is listed.
- M23 and M24: the lens start page names LLM-as-judge in its reading-path line for AGENTOPS06 (no
  AGENTOPS06 best-practice title names it). This project leaves it out of the gate
  on purpose: a judge model is one more thing that can be talked into a pass.
- M28 and M29: a Runtime version does not hold Cedar policies or gateway targets (PLAN.md, V4). A full
  rollback is the endpoint move plus a revert of the commit.
- M31: the row exists because the Data, Memory & State Protection dimension and ASI06 would otherwise have no
  entry. The control is the absence of memory.

## What this table does not cover

Nothing in it concerns agent-to-agent trust, because the agent talks to no other agent. Controls of the
repository itself (secret scanning, the `public-repo-security` agent, the branch ruleset) protect the public
repository, not the running agent, and are described in CLAUDE.md.

## Open items

1. **Scope.** Rows use Scope 2 because every change needs an approval. If an alert starts the triage
   without a person, the matrix's Scope 4 wording (self-initiating systems, "invoking their own activities
   based on environmental factors") also fits the start of the run. The owner decides which scope the README states.
2. **One cell is "not verified": the OWASP ID of M12.** The OWASP list page gives titles and cut-off teasers
   only, and the ASI01 and ASI09 pages did not load on 2026-12-25 and 2026-12-26. A search summary of the ASI09
   page mentions unverifiable rationales, which would make ASI09 the candidate; a search summary is not the
   page, so the cell stays as it is.
3. **Cells "none fits"** (M15, M20, M24, M26 to M28, M32, M33, M34): no OWASP title is a close match. They
   are not unverified; they are a judgement that nothing on the list applies.
4. **Basis of the assignments.** The names and IDs come from the fetched pages. Which ID goes with which
   control is my reading of the capability intros and best-practice titles (all read), of the full text of
   AGENTSEC02-BP01, AGENTSEC04-BP02, AGENTSEC07-BP04 and AGENTCOST07-BP01, and of the OWASP titles. A
   reviewer should read the body of any best practice they rely on.
5. **Lens pages not read:** AGENTSEC06, AGENTREL03 to AGENTREL06, AGENTCOST03, AGENTCOST04, AGENTCOST06 and
   the performance and sustainability pillars. Nothing in the table uses them.
6. **Status of the rows from Briefs 6 to 9** comes from their PLAN.md files and from which files exist in
   their folders on 2026-12-17. I did not run their tests and did not call AWS. Phase 7 must check every row
   again after Phase 0 merges the trees.
7. **ADR 0001** was amended on 2026-12-23: the account has had a GitHub OIDC provider since 2026-12-14.
   M04 still holds (the `evals` job has no AWS access). Closed.

## Sources

All read on 2026-12-17. Checked again:

- 2026-12-25: every best-practice ID in the table exists on its capability page under
  `agentsec01` to `05`, `07` to `09`, `agentops01` to `07`, `agentrel02`, `07`, `08` and `agentcost01`, `02`,
  `05`, `07` (`AGENTSEC01` and `AGENTCOST01` are capability IDs); the lens start page and its date; the scope
  and dimension names on the matrix page.
- 2026-12-26: the ten OWASP IDs and titles on the OWASP list page.
- Not checked again: the pillar pages, the four best-practice pages read in full, and the OWASP pages of the
  single entries (they did not load).

- AWS Agentic AI Security Scoping Matrix (four scopes, six dimensions, no control IDs): https://aws.amazon.com/ai/security/agentic-ai-scoping-matrix/
- AWS Well-Architected Agentic AI Lens, start page (published 2026-06-10): https://docs.aws.amazon.com/wellarchitected/latest/agentic-ai-lens/agentic-ai-lens.html
- Pillar pages: https://docs.aws.amazon.com/wellarchitected/latest/agentic-ai-lens/security.html, https://docs.aws.amazon.com/wellarchitected/latest/agentic-ai-lens/operational-excellence.html, https://docs.aws.amazon.com/wellarchitected/latest/agentic-ai-lens/reliability.html, https://docs.aws.amazon.com/wellarchitected/latest/agentic-ai-lens/cost-optimization.html
- Capability pages (best-practice IDs and titles), all under https://docs.aws.amazon.com/wellarchitected/latest/agentic-ai-lens/ : `agentsec01.html`, `agentsec02.html`, `agentsec03.html`, `agentsec04.html`, `agentsec05.html`, `agentsec07.html`, `agentsec08.html`, `agentsec09.html`, `agentops01.html` to `agentops07.html`, `agentrel01.html`, `agentrel02.html`, `agentrel07.html`, `agentrel08.html`, `agentcost01.html`, `agentcost02.html`, `agentcost05.html` (added 2026-12-25), `agentcost07.html`
- Best-practice pages read in full, same base URL: `agentsec02-bp01.html`, `agentsec04-bp02.html`, `agentsec07-bp04.html`, `agentcost07-bp01.html`. AGENTCOST05-BP01 (title only) is listed on the last of these.
- OWASP Top 10 for Agentic Applications, 2026 edition (ASI01 to ASI10, titles and teasers): https://genai.owasp.org/top-10-for-agentic-applications-2026/
- Inside the lab: PLAN.md of this repository; the PLAN.md files and trees of Briefs 6 to 9 (read only); the threat model of Brief 9 for the OWASP IDs it used (ASI01, ASI03, ASI08).
