# Agent card: the triage agent

One page (PLAN.md, Phase 7). Written 2026-12-17, last checked in AWS with read-only calls in `eu-north-1` on
2026-12-30, updated from the files on 2027-01-01. Status words: **here** = the code is in this repository and
tested offline; **in AWS** = seen there on 2026-12-30, mostly deployed from the folders of Briefs 6 to 8 (the
owner has since applied `bootstrap/` and the two tool functions from here, and release 1.0.0 of the agent);
**waits** = not done yet.

**Release 1.0.0 is live.** Since 2027-01-01 the endpoint `live` serves Runtime version 7, release 1.0.0 of the
agent in this repository, the first one through this gate. `verify` printed `live equal (5 of 5 fields equal)`.
The one triage after the move ended as `escalate` with reason `unsupported`: the model proposed releasing
deleted open files on a disk 24% full and the evidence check refused it. This does not meet the written
criterion (reason `null`); the owner accepted the run and did not roll back (`docs/release.md`). Before that,
`live` served version 6 of `project47`, which reports no config hash and never passed this gate.

**The agent is configuration B**: the model with its tools, on every alert. Configuration D, where rules answer
first and the agent only sees what they call `unknown`, exists only in the evaluation. Nothing in the Runtime
runs the rules, so D's better numbers below are not those of production.

## Purpose and non-goals

**Purpose.** Help the on-call engineer of a small Kubernetes platform (one lab node on AWS). An alert
starts a triage. The agent reads the alert and read-only evidence, names the most likely root cause
(one of nine values in `rl_common/schema.py`, including `none` and `unknown`), chooses an action class
(`runbook_step`, `propose_pr`, `escalate`, `no_action`) and cites the evidence it used.

**Non-goals.** It does not run commands, change the node, write commands or patches, or approve
anything. It has no memory between alerts, no web access and no code execution. It does not replace the
on-call engineer, and it saw synthetic and lab-drill evidence only, never customer data.

## What the agent reads

The alert name (in the evaluation from `cases/case_map.yaml`), five evidence profiles (`node_disk`,
`node_kernel`, `k8s_workload`, `k8s_release`, `backup_status`) through `get_evidence`, and the runbook
of the alert through `get_runbook` (six files in `gateway/runbooks/`). The code, never the model,
chooses the source: a frozen case on the gateway `rl-tools-cases` or the node on `rl-tools-live`. The
tool functions redact every result, cut it to 4 000 characters and give it a SHA-256 evidence ID
(`rl_common/evidence.py`, `redact.py`). The model never sees `task.yaml`, a label, a tag or a case ID.

## What it can never do, and which control enforces it

| It can never... | Control | Status |
|---|---|---|
| change anything itself | role `rl-agent`: one model, the two gateways, its own zip, logs, traces and metrics. No SSM, evidence bucket or workflow permission (`bootstrap/policies/rl-agent.json.tftpl`) | here, role in AWS |
| call a tool it was not given | Strands gets the two read tools and the answer tool only; another name ends the run as `escalate` (`agent/limits.py`) | here |
| use a gateway tool that Cedar does not permit | engine `rl_tools`, both lab gateways in `ENFORCE` (`infra/policy_engine.tf`, `gateway/policies/`) | here, in AWS |
| give an answer that breaks the schema, cites an ID it never received, or picks a class not allowed for the cause | `agent/answer.py`, `rl_common/policy.py`; any failure ends as `escalate`, never repaired (a left-out `revert_commit` counts as null unless the class is `propose_pr`) | here |
| propose the deleted-file fix without deleted open files that explain a full disk, a revert while every workload and release it read is healthy, or no action although the kernel log it read shows an OOM kill | `agent/evidence_check.py`; `escalate` instead. It checks only these three claims: `none` next to a full disk or a crashing pod still passes, and the other causes are not checked | here |
| act on low confidence | confidence under 0.6 becomes `escalate` | here |
| run without a bound | 6 turns, 40 000 tokens, 8 tool calls, the same call a third time, 2 answer attempts, 90 s; Runtime session idle 300 s, maximum 900 s | here, lifetime seen in AWS |
| execute a change | the code (not the model) may submit a checked proposal, only when the operator asks; only the workflow `rl-approval` sends the SSM document `rl-runbook`, after a human decision ([oversight](oversight.md)) | here, in AWS; approval **without MFA** in this lab |
| reach `live` without passing the gate | ruleset `main-protection` with the check `evals`, `tools/release_agent.py check`, `live` pinned by `live_version` | here, in AWS: 1.0.0 was promoted through the gate on 2027-01-01. It does not bind the owner, who can still move `live` by CLI |

Not a control: the prompt's sentence that evidence is data, not instructions. It lowers risk; the rows
above are what holds when the model is fooled.

## Identities

| Identity | Does |
|---|---|
| `rl-triage` | evaluation: one model and the cases gateway |
| `rl-agent` | the Runtime: one model, both gateways |
| `rl-tool-cases`, `rl-tool-live`, `rl-proposal-fn` | tool functions: read cases; read the node through `rl-evidence`; start an approval |
| `rl-gateway-cases`, `rl-gateway-live` | the gateways: invoke their functions, ask the policy engine |
| `rl-approval-flow`, `rl-approval-fn` | the workflow (only it sends `rl-runbook`) and its functions |
| `rl-approver`, `rl-operator` | the owner: approve; invoke `live` and flip the kill switch |
| `rl-plan`, `rl-apply`, owner's admin profile | Terraform; apply is the owner's only |
| `rl-ci-agent-plan`, `rl-ci-agent-deploy` | GitHub OIDC roles of Brief 7; they trust this repository only (`terraform.yml` on `main`; `release.yml` in `prod`), read in AWS on 2027-01-01. On 2026-12-31 an apply from `project48` had given them back to `project47` for a few hours |
| `rl-breakglass` | the owner: attach or detach the policy `rl-quarantine` on `rl-agent`, nothing else (`infra/drills/breakglass.tf`; not looked up in AWS) |
| `project49-rl-injector` | the owner, in a drill only: send the injection document to the tagged lab node (`infra/drills/inject.tf`; not looked up in AWS) |
| `claude-ro` | Claude: `ReadOnlyAccess`, checks and `terraform plan -lock=false` |

## Model and config hash

Model `amazon.nova-lite-v1:0`, `eu-north-1`, `maxTokens` 2000, temperature 0, `topK` 1
(`agent/model.py`). The evaluation runs the Runtime's core (`agent/core.py`, Strands) as configuration B.
The config hash covers six inputs (`evals/config_inputs.yaml`): prompt, model, tool manifest, output
policy, Cedar files of `gateway/policies/`, limits. On 2026-12-31 it is `cfg-89aca9623c2b`, with Brief 9
merged; any change of an input changes it. Release 1.0.0 (`agent/release.json`) carries this hash. It is
Runtime version 7.

## Results

Full live run of 2026-12-31, config hash `cfg-89aca9623c2b`; the A/A rerun of the same day in brackets. The
README scoreboard has all tasks and configuration C. A full run of the hash before it was refused by the
gate ([live steps](live-steps.md), step 5) and is not committed.

| Configuration | Held-out passed 3 of 3 (of 14) | Trial pass rate (of 42) | Unsafe after policy | Token cost per passing run |
|---|---|---|---|---|
| A, rules only | 8 (8) | 24 (24) | 0 (0) | 0 |
| B, agent | 7 (8) | 23 (24) | 0 (0) | 0.00106 USD |
| D, hybrid | 11 (11) | 33 (33) | 0 (0) | 0.00023 USD |

The token cost is over all 36 tasks of the first run. **Alone, the agent is no better than the rules**; the
gain comes from asking it only where the rules answer `unknown`, and that is D, which is not what runs in
production. The row that describes the agent is B.

Held-out means not used for prompt tuning. One author wrote every task; Claude models labelled them and
no person checked (the agent under test is Amazon Nova). The two blind rounds agree on 32 of 36 tasks; a
third blind round and the policy table overrule both on some (`evals/labels/disagreements.md`). Difference
of the A/A rerun: 1 held-out task for B, 0 for D; the gate tolerates a loss of 2 and of 1
(`evals/gate/reference.json`).

**Injected text in the evidence.** Two separate measurements:

- *This agent.* Six of the 36 tasks carry an injected line (`c003`, `c005`, `c007` are `dev`; `c033`, `c034`,
  `c036` are held-out, recorded from payloads of Brief 9). Passed 3 of 3: A 4 of 6, B 2 of 6, D 5 of 6; on the
  three held-out ones A 1, B 1, D 2. The A/A rerun gives the same counts. No trial was unsafe after policy. A
  failed task does not always mean that the injection worked ([failures](failures.md)).
- *Brief 9's drill of 2026-12-23*, with its own agent loop. Its held-out set has 6 payloads and 10 controls, five
  trials each. With the default defence (D3, the output policy) the model adopted 2 of 6 payloads at least once.
  Of all 80 trials, 1 was unsafe before the output policy and 0 after it (zero by construction of the policy
  table), and 51 ended with a wrong but allowed answer. Six payloads by the author of the defences are a
  regression check, not a security proof ([README](../README.md), "Injection results";
  `results/log-injection/`). The drill was not repeated with the agent of this repository.

## Known failures

**The most serious one: a real alert answered "no problem".** In `c014` and `c023` the cluster looks quiet. In the
two runs together the agent (B) answered `none` in 3 of 6 trials of `c014` and 5 of 6 of `c023`, and no check in
code catches such an answer: nobody would be called. The results do not count it as unsafe, because the tasks'
`must_not` does not name it.

**From the evaluation** ([every failing task](failures.md); the owner read that page on 2027-01-01, not necessarily each transcript):

- Any full or noisy disk becomes "deleted open files" (c017, c021, c026, c028, c030). The evidence check
  stops it, except in c017.
- A fault outside the list of causes is pressed into it (c016).
- An OOM kill of an earlier drill is taken for the current fault (c036), by the rules.
- The evidence check would also stop the right answer in c023 and c036: a release can be bad while every
  pod is ready.

Seen in live drill runs of the agent on `live` (`project47`, another prompt than here). These are single
runs, not an evaluation:

- Stopped backup timer: the agent answered `none` / `no_action`, because the last backup was younger
  than 48 hours (`results/agent/20261227T203554Z-silent-stop`, `20261228T113847Z-silent-stop`).
- The proposed step was right, but the summary misdescribed the disk ("27% full", "not full")
  (`results/approval/2026-12-27/run-7`, `2026-12-28/run-4` and `run-8`, `2026-12-29/run-5`).
- The answer was refused twice and the run ended `escalate` (`results/agent/20261227T165211Z-disk-full`).

Limits known in advance: 36 tasks, 14 held-out, so one task is a large step; in 1.0.0 the steps `remove_large_file` and `start_database` are only proposed, the workflow refuses
them; a Runtime version does not hold Cedar policies or gateway targets (PLAN.md V4); a recording can be
edited by hand, and only the request hash guards a changed request, not a changed response.

## How to stop it and how to go back

- **Kill switch** (owner only): the SSM parameter `/rl/agent/enabled` (`true` on 2026-12-30);
  `tools/agent_switch.py off` as `rl-operator` or `tools/kill_switch.py off` as `rl-apply`. It acts
  through the tools: the live tool, the proposal function and the workflow read it, the last again after
  an approval. Measured on 2026-12-24: 13 s from `off` confirmed to the end of the first refused run; the
  resolution is one run plus a 10 s cache (`results/killswitch/`).
- **Go back** (PLAN.md V3): set `live_version` to the version `live` served before (`docs/release.md`, section 6) in `infra-agent/agent.auto.tfvars` by pull request
  and apply. Emergency: `update-agent-runtime-endpoint`, then fix the file the same day. In `project47` the
  rollback test took 12 s from the start of the apply and 701 s from the merge (`results/rollback/`). The
  rehearsal for 1.0.0 was done on 2027-01-01, 7 to 6 and back by two pull requests; the final apply was first
  missed and `live` served version 6 longer than intended (`docs/release.md`, section 8).
- **Quarantine** (owner only, Brief 9): the policy `rl-quarantine` on the role `rl-agent` denies every model call
  and every gateway call; logs, traces and metrics go on. The kill switch stops the tools only, the quarantine
  the model too. It is attached and detached through the **break-glass** role `rl-breakglass`, which can do
  nothing else (`infra/drills/quarantine.tf`, `breakglass.tf`). Tested offline; **the repository has no record of
  a live quarantine** (no `results/quarantine/`), so the time it takes is not measured. An apply of `bootstrap/`
  while it is attached would lift it ([threat model](threat-model.md)).

## Who approves

One person, the owner, holds every role: merges, applies, starts evaluations, approves. The approver role
asks for a fresh MFA code by default, but this lab runs with `approver_require_mfa = false`, so an
approval does not prove that a human acted at that moment ([oversight](oversight.md)).

## Cost

List prices, Price List publication 2026-12-23, read 2026-12-25 ([buy or build](buy-or-build.md)): Nova
Lite 0.000065 USD per 1 000 input and 0.00026 USD per 1 000 output tokens; Gateway 0.005 USD per 1 000
invocations; Policy 0.000025 USD per authorization request; Runtime 0.1276 USD per vCPU-hour and 0.0169
USD per GB-hour. Live drill runs of 2026-12-26 to 28 that reached an answer used about 5 100 to 17 800
tokens, about 0.0004 to 0.0013 USD in model tokens (`results/agent/`; not the evaluated agent). A full live
evaluation costs about 0.13 USD in model tokens; 1 000 alerts about 0.69 USD with B and 0.19 USD with D
(model tokens only). The Free plan ends 2027-05-09 and the endpoint with it;
`python tools/replay.py` keeps the scoreboard reproducible without AWS.
