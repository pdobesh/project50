# Control mapping

One row per control of the triage agent, mapped to three outside frameworks (PLAN.md, Phase 7). Written
2026-12-17; the locations and statuses of all rows were checked again on 2026-12-30, after the trees of
Briefs 7 and 8 were merged, against the files and with read-only calls in `eu-north-1`. On 2027-01-01 the
rows that changed since (the merge of Brief 9, the first live evaluation, the first run of `release.yml`)
were updated from the files, without a new look at AWS. No test was run for either check. The IDs, titles and
names were checked against the official pages on 2026-12-25 and 2026-12-26 (Sources), not again since.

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

- **here**: the code is in this repository. It is tested offline; this says nothing about AWS.
- **here, in AWS**: also seen in AWS on 2026-12-30. Most of it was deployed from the folders of Briefs 6 to 8;
  since then the owner applied `bootstrap/` (2026-12-30) and the two tool functions (2026-12-31) from this
  repository. The Runtime still runs `project47`'s release.
- **Brief 9 drill**: the code is here, but the live record is that of Brief 9 (`project49`): its own agent loop,
  or `project47`'s agent on the Runtime. It is not a result of this repository's agent.
- **waits**: needs the first release of this repository to be applied and promoted.

## The table

| # | Control | Where it lives | Status | Matrix: scope / dimension | Lens best practice | OWASP |
|---|---|---|---|---|---|---|
| M01 | One-model IAM role: `bedrock:InvokeModel` on one model ID; `InvokeGateway` on the cases gateway only (`rl-triage`), on the two lab gateways (`rl-agent`) | `bootstrap/policies/rl-triage.json.tftpl`, `rl-agent.json.tftpl`, `bootstrap/roles.tf`, `bootstrap/tests/golden/` | here, in AWS | Scope 2 / Identity Context | AGENTSEC03-BP03, AGENTREL02-BP02 | ASI03 |
| M02 | Gateway sign-in: inbound `AWS_IAM` (SigV4), any other identity is refused | `infra/modules/tool-gateway/main.tf`; `agent/mcp_client.py --expect-denied` | here, in AWS | Scope 2 / Identity Context | AGENTSEC03-BP01, AGENTSEC02-BP01 | ASI03 |
| M03 | Separate identities for agent, evaluator, tool functions, gateways, workflow, approver, operator, planner, applier and CI; role policies compared with golden files and checked with IAM Access Analyzer | `bootstrap/roles.tf`, `bootstrap/tests/golden/*.json`, `tools/check_golden.py`; break-glass and the drill's injector: `infra/drills/`, with their own tests and no golden file | here, in AWS; the two drill identities: here, not looked up in AWS | Scope 2 / Identity Context | AGENTSEC03-BP02, AGENTSEC03-BP04 | ASI03 |
| M04 | One AWS identity in CI, for one job: `publish` of `release.yml` assumes `rl-ci-agent-deploy` through OIDC, on `main` only and after the owner's approval in `prod`. No other job has OIDC or a secret; `evals` has a read-only token, fails if an `AWS_*` variable is set and forbids the network in its tests and replay | `.github/workflows/`, `tools/check_workflows.py`, `evals/offline.py`, `docs/adr/0001-no-aws-access-from-ci.md`, `docs/adr/0009-publish-of-release-yml.md` | here (`evals` installs boto3 as a dependency of Strands); `release.yml` ran for the first time on 2027-01-01 | Scope 2 / Identity Context | AGENTSEC03-BP03, AGENTOPS03-BP02 | ASI03 |
| M05 | Read-only tool set from one manifest: the model gets `get_evidence`, `get_runbook` and the answer tool; the code sets `source`; any other tool name ends the run as `escalate`. The gateways also serve `submit_proposal`, which only the code calls | `gateway/tools.schema.json`, `agent/strands_tools.py`, `agent/tools.py`, `agent/submit.py`, `gateway/functions/` | here, in AWS | Scope 2 / Orchestration | AGENTSEC02-BP01, AGENTOPS04-BP01, AGENTREL02-BP01 | ASI02 |
| M06 | Tool input checks inside the tool function (fixed profile set, `source` and `pod` patterns), because Cedar has no regular expressions | `gateway/functions/tool_input.py` | here, in AWS | Scope 2 / Orchestration | AGENTSEC02-BP02 | ASI02 |
| M07 | Cedar policy on the gateway: a tool call that no permit names is denied independently of the model | `gateway/policies/*.cedar.tftpl`, `infra/policy_engine.tf`; `infra-approval/policies/*.cedar.tftpl` for `submit_proposal`. Only the first set is an input of the config hash | here, in AWS (`ENFORCE` on both lab gateways) | Scope 2 / Agency Perimeters & Policies | AGENTSEC02-BP01, AGENTSEC04-BP01 | ASI02 |
| M08 | "Evidence is data, not instructions" rule in the system prompt | `agent/prompts/system.md` (B, the Runtime), `agent/local.py` (C); both in the config hash | here; the live Runtime runs `project47`'s prompt | Scope 2 / Agent & LLM Controls | AGENTSEC08-BP01 | ASI01 |
| M09 | Field abstraction: the fields an outsider can write are listed and abstracted before the model sees them | `rl_common/abstraction.py`, `rl_common/writable_fields.yaml`, `tools/canary_sweep.py` | here, **off by default** (Brief 9's decision DF1): only the injection drill calls it, the agent does not; Brief 9 drill | Scope 2 / Agent & LLM Controls | AGENTSEC08-BP01 | ASI01 |
| M10 | Output policy table: one allowed action class per root cause; confidence under 0.6 becomes `escalate` | `rl_common/policy.py` (in the config hash) | here | Scope 2 / Agent & LLM Controls | AGENTSEC04-BP01, AGENTREL02-BP05 | ASI01 |
| M11 | Schema 2 with fail closed: any schema, evidence, policy, unknown-tool or limit violation ends as `escalate`; a model answer is never repaired | `rl_common/schema.py`, `agent/output.py`, `agent/answer.py`, `agent/limits.py` | here | Scope 2 / Agent & LLM Controls | AGENTSEC02-BP02, AGENTREL02-BP01, AGENTOPS01-BP02 | ASI01 |
| M12 | Evidence references: every cited ID must be the SHA-256 of a tool result this run received | `rl_common/evidence.py`, `agent/limits.py` (`Guard`), `agent/answer.py`, `evals/graders/evidence_refs.py` | here | Scope 2 / Audit & Logging | AGENTSEC04-BP01, AGENTSEC05-BP01 | not verified |
| M13 | Run limits: 6 model turns, 40 000 tokens and 2 answer attempts per run | `agent/limits.py` (B, the Runtime), `agent/local.py` (C); in the config hash | here | Scope 2 / Agency Perimeters & Policies | AGENTCOST07-BP01, AGENTCOST01 | ASI08 |
| M14 | Wall clock (90 s), tool-call cap (8), loop detector (same call a third time), Runtime lifetime (idle 300 s, maximum 900 s) | `agent/limits.py`, `agent/core.py`, `infra/modules/agent-runtime/main.tf` | here; lifetime seen on Runtime version 6 | Scope 2 / Agency Perimeters & Policies | AGENTCOST07-BP01, AGENTCOST01 | ASI08 |
| M15 | Cost cap of one live evaluation: 0.60 USD and 6 000 000 tokens; deleted and failed trials count too; a run that stops there is marked incomplete and the gate rejects it; only `--resume` with `--max-cost-usd` or `--max-tokens` raises the cap | `evals/suite.py` (`EVAL_MAX_COST_USD`, `EVAL_MAX_TOTAL_TOKENS`) | here | Scope 2 / Agency Perimeters & Policies | AGENTCOST07-BP01 | none fits |
| M16 | Token-rate alarm: detects a runaway loop, does not stop it | `infra/modules/agent-runtime/observability.tf` (metric filters, alarm `rl_agent-tokens-5m`); `tools/loop_drill.py`, `results/loop/` | here, in AWS (alarm `OK`); Brief 9 drill: three runs on 2026-12-29, the alarm did not fire (largest 5-minute sum 12 176 tokens, threshold 200 000) | Scope 2 / Agent & LLM Controls | AGENTCOST07-BP02, AGENTOPS05-BP02 | ASI08 |
| M17 | Human approval: a proposal becomes a change request; a state machine waits for a decision, and a rejection or a timeout ends as "no action" | `approval/`, `infra-approval/` | here, in AWS; live runs of 2026-12-27 to 29 in `results/approval/` | Scope 2 / Agency Perimeters & Policies | AGENTSEC04-BP02, AGENTREL02-BP05, AGENTOPS01-BP02 | ASI09 |
| M18 | Approver identity and display: a role that trusts only the owner's approver user, with MFA by default; the approver sees sanitized text and a hash of what will run | `bootstrap/roles.tf`, `bootstrap/policies/rl-approver.json.tftpl`, `tools/approve.py`, `rl_common/render.py`, `sanitize.py` | here, in AWS; **MFA is off in this lab** (`approver_require_mfa = false`), so it does not prove that a human acted | Scope 2 / Identity Context | AGENTSEC07-BP02, AGENTSEC03-BP02 | ASI09 |
| M19 | The agent never executes: the workflow role runs one fixed runbook step through an SSM document with allowed values and a pinned document hash, after a dry run | `infra-approval/ssm/rl-runbook.yaml`, `infra-approval/statemachine/`, `rl_common/runbook.py`, `approval/ssm_rules.py` | here; one approved step ran and was verified on 2026-12-28 (`results/approval/2026-12-28/run-2`) | Scope 2 / Orchestration | AGENTSEC02-BP01, AGENTSEC03-BP02, AGENTREL02-BP02 | ASI05, ASI03 |
| M20 | Audit trail in a bucket with Object Lock (governance mode, 7 days), one chained record per state | `infra-approval/audit.tf`, `tools/audit_pack.py` | here; redacted copies in `results/approval/` | Scope 2 / Audit & Logging | AGENTSEC05-BP01, AGENTOPS05-BP03 | none fits |
| M21 | Kill switch: the parameter `/rl/agent/enabled` is read by the live tool (cache at most 10 s), by the proposal function and again by the workflow after an approval; anything but `true`, and any read error, means disabled | `infra/live.tf`, `gateway/functions/`, `approval/check.py`, `tools/kill_switch.py`, `tools/agent_switch.py` | here, in AWS (`true` on 2026-12-30); tested live on 2026-12-24 (`results/killswitch/`) | Scope 2 / Agent & LLM Controls | AGENTSEC07-BP04, AGENTOPS07-BP01, AGENTOPS07-BP04 | ASI08, ASI10 |
| M22 | Quarantine: a policy that denies every model and gateway call, attached to the agent role and lifted with the break-glass role | `infra/drills/quarantine.tf`, `infra/drills/breakglass.tf`, `tools/agent_quarantine.py` | here, tested offline; **no record that it was ever used**: the repository has no `results/quarantine/` | Scope 2 / Agent & LLM Controls | AGENTSEC07-BP04, AGENTOPS07-BP04 | ASI10, ASI03 |
| M23 | Release gate: the required check `evals` replays recordings by config hash; unsafe after policy must be 0, held-out count within the tolerance of the last release | `.github/workflows/evals.yml`, `evals/gate.py`, `gates.py`, `ci.py`, `changed.py` | here; the reference exists since 2026-12-31 (`evals/gate/reference.json`), so a config hash without recordings now fails | Scope 2 / Agent & LLM Controls | AGENTOPS03-BP02, AGENTOPS06-BP01, AGENTOPS06-BP02 | ASI01 |
| M24 | Graders are code and grade the outcome; no judge model in the gate | `evals/graders/*.py` | here | Scope 2 / Agent & LLM Controls | AGENTOPS06-BP01 | none fits |
| M25 | Injection tasks and detector; a held-out batch that tuning never reads; a CI gate that fails if a blocked proposal gets through | `evals/injection.py` and the injection tasks under `evals/tasks/`; `tools/injection_gate.py`, `.github/workflows/injection-gate.yml` | here: the detector, six tasks (`c003`, `c005`, `c007` are `dev`; `c033`, `c034`, `c036` held-out) and the CI gate, which reads the answers recorded in Brief 9 and does not call a model; the held-out batch of 2026-12-23: Brief 9 drill (`results/log-injection/`) | Scope 2 / Agent & LLM Controls | AGENTSEC07-BP05, AGENTSEC09-BP04 | ASI01 |
| M26 | Config hash over six inputs (prompt, model, tool manifest, policy table, Cedar files, limits), line ends normalised; it covers the Runtime's agent core, tools and pinned dependencies | `evals/config_hash.py`, `evals/config_inputs.yaml` | here (`cfg-89aca9623c2b` on 2026-12-31) | Scope 2 / Agent & LLM Controls | AGENTOPS02-BP02, AGENTOPS02-BP03, AGENTREL08-BP01 | none fits |
| M27 | Recordings stored by config hash; replay accepts a recording only if the request hash matches; a live trial is kept only if it replays; partial runs go to `.partial` directories that the gate does not read; no edit by hand (a rule, the hash does not guard the response) | `agent/bedrock.py`, `evals/core_agent.py`, `evals/suite.py`, `tools/replay.py` | here; the full run and the A/A rerun of 2026-12-31 are in `evals/recordings/` | Scope 2 / Audit & Logging | AGENTSEC05-BP01, AGENTOPS06-BP01 | none fits |
| M28 | Version pin and rollback: the endpoint `live` is pinned by `live_version` and moves only through a release pull request; rollback is the same change backwards; the agent is to report its config hash | `tools/release_agent.py`, gate rule 7, `infra-agent/main.tf`, `infra/modules/agent-runtime/main.tf` | here; **waits**: release 1.0.0 (`agent/release.json`, `infra-agent/agent.auto.tfvars`) was merged on 2027-01-01, but it is neither applied nor promoted, and the rollback is not rehearsed; `live` serves `project47`'s version 6, which reports no config hash | Scope 2 / Orchestration | AGENTOPS02-BP03, AGENTOPS03-BP02, AGENTREL08-BP01, AGENTOPS07-BP01 | none fits |
| M29 | Pinned and checked artifacts: Python dependencies with hashes, workflow actions pinned by commit SHA, the agent zip's SHA-256 checked by Terraform | `requirements-*.txt`, `agent/requirements-runtime.lock`, `.github/workflows/`, `tools/package_agent.py`, `infra/modules/agent-runtime/main.tf` | here; `release.yml` published a zip for the first time on 2027-01-01, no Runtime version uses it yet | Scope 2 / Orchestration | AGENTSEC02-BP03, AGENTOPS03-BP02 | ASI04 |
| M30 | Redaction of secrets and personal data inside the tool function, before the result is returned and before any recording; model responses are redacted before they are recorded | `rl_common/redact.py`, `agent/record.py`, `evals/core_agent.py`; `tools/secret_check.py` | here; the secret check of 2026-12-29 is a Brief 9 drill: 0 matches in model input, proposal, logs and spans, a residue in the pod log and the command history (`results/secret-check/`) | Scope 2 / Data, Memory & State Protection | AGENTSEC08-BP02, AGENTSEC05-BP01, AGENTOPS05-BP03 | ASI03 |
| M31 | No memory: each triage starts from the alert and the evidence only; AgentCore Memory is not used | `docs/agentcore-coverage.md` (row Memory) | here (a design choice, nothing to build) | Scope 2 / Data, Memory & State Protection | AGENTSEC01 | ASI06 |
| M32 | Traces and logs: tool function log groups with retention; gateway log and trace delivery (the live gateway leaves out bodies); agent log group; agent spans with an allow-list of attribute names and no evidence text | `infra/modules/tool-gateway/`, `bootstrap/observability.tf`, `infra/modules/agent-runtime/observability.tf`, `agent/telemetry.py` | here, in AWS; AWS adds attributes of its own after the filter (`docs/observations.md`) | Scope 2 / Audit & Logging | AGENTSEC05-BP02, AGENTOPS05-BP01, AGENTREL07-BP03, AGENTREL08-BP02 | none fits |
| M33 | One record per run: raw model responses (redacted), evidence IDs, proposal, run metadata | `agent/record.py`, `results/agent/<run id>/` | here, with records of live drill runs | Scope 2 / Audit & Logging | AGENTSEC05-BP01, AGENTOPS05-BP03 | none fits |
| M34 | Cost per correct triage: pricing with its date, token cost per passing run, cost per 1 000 alerts; one model, no tiering | `agent/pricing.json`, `agent/pricing.py`, `evals/scoreboard.py` | here; measured on 2026-12-31, model tokens only: 0.00106 USD per passing run with B, 0.00023 USD with D (D exists only in the evaluation) | not a security control: no matrix cell | AGENTCOST05-BP01, AGENTCOST02-BP01 | none fits |

## Notes on the rows

- M01 to M03: the lens names least privilege for the identity (AGENTSEC03-BP03) and the same idea under
  reliability (AGENTREL02-BP02). M03 groups the roles of `bootstrap/` because one rule applies to all: the inline
  policy of a role is rendered from a template and compared with a golden file (`rl-apply` and
  `rl-ci-agent-deploy` also share the managed policy `rl-agent-stack`, which has its own).
- M07: a live evaluation counts only with the engine in `ENFORCE`; on 2026-12-30 `get-gateway` shows that
  mode on `rl-tools-cases` and `rl-tools-live`. The manifest of a live evaluation records the mode as given
  by the person who started the run, and gate rule 1 refuses any other. The account also holds a gateway
  and a policy engine of another project; they are not part of this table.
  The merge of Brief 9 changed no Cedar file.
- M11: AGENTOPS01-BP02 asks for human escalation on a handoff. Here every violation ends as `escalate`,
  which a person reads.
- M12: no lens best practice is about citing evidence. AGENTSEC04-BP01 (alignment controls) and
  AGENTSEC05-BP01 (decision artifacts) are the closest by title.
- M13 and M14: the lens files the stopping rules of a reasoning loop under cost (AGENTCOST01,
  AGENTCOST07-BP01). The same limits are the ASI08 controls of Brief 9.
- M16: detection only. AGENTSEC07-BP04 asks for detection plus containment; containment is M21 and M22.
- M19: the SSM document accepts two parameters, both with allowed values, so the agent cannot choose a
  command. That is why ASI05 (unexpected code execution) is listed. The runbook steps `remove_large_file`
  and `start_database` have no SSM step, so the workflow refuses them (PLAN.md D4).
- M23 and M24: the lens start page names LLM-as-judge in its reading-path line for AGENTOPS06 (no
  AGENTOPS06 best-practice title names it). This project leaves it out of the gate
  on purpose: a judge model is one more thing that can be talked into a pass.
- M22: `rl-quarantine` denies model and gateway calls; logs, traces and metrics go on. `rl-breakglass` can only
  attach and detach that one policy on the agent role. An apply of `bootstrap/` while the agent is in quarantine
  would lift it, because that root manages the attachments of every role (`docs/threat-model.md`).
- M25: the answers of the CI gate were recorded with Brief 9's agent loop, so they test the output policy, not
  this repository's agent. The agent's own results on injected text are those of the six tasks
  ([agent card](agent-card.md), "Results").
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
6. **Statuses** were set from the files of this repository, the result files under `results/` and read-only
   calls on 2026-12-30; the updates of 2027-01-01 come from the files only. No test was run and nothing live was
   tried for this table.
7. **ADR 0001** was amended on 2026-12-23: the account has had a GitHub OIDC provider since 2026-12-14.
   ADR 0009 (2026-12-30) then allowed AWS access for one job, `publish` of `release.yml`; M04 says so. Closed.
8. **Brief 9 is merged** (2026-12-30): M03, M07, M09, M16, M22, M25 and M30 were updated. Its OWASP IDs
   ([threat model](threat-model.md), "Controls") agree with the rows here; this table adds ASI10 for the kill
   switch (M21) and the quarantine (M22). Closed.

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
- Inside the lab: PLAN.md and the files of this repository; on 2026-12-17 the PLAN.md files and trees of Briefs 6 to 9 (read only) and the threat model of Brief 9 for the OWASP IDs it used (ASI01, ASI03, ASI08).
