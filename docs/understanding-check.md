# Understanding check

Two sets of answers: the drafts of Brief 10 (PLAN.md, section 10), and the answers of Brief 6, which came
with the tree and were written on 2026-12-18. Both checked against the files on 2026-12-30; the drafts of
Brief 10 updated on 2027-01-01. Where the lab did not show something, the answer says so.

# Brief 10: release gate and scoreboard

## 1. Trial pass rate and tasks passed 3 of 3

The trial pass rate counts runs: k of 3n. "Passed 3 of 3" counts tasks where all three runs passed: k of
n. If runs failed independently, a 75% trial rate would give only about 42% of tasks passing all three.
The gate uses the second number because the person on call needs the same right answer every time; a
task that passes two times of three is wrong on every third page.

## 2. Is the agent better than a lookup from alert to runbook?

Alone, no. In the run of 2026-12-31 (`cfg-89aca9623c2b`) the rules passed 27 of 36 tasks and the agent 21
(19 in the A/A rerun). On the 10 controls the rules passed 10, the agent 5 (4). On the four confusers
the rules passed none and the agent two (c025, c027), the same two in both runs. So the agent adds
something exactly where the rules have no answer, and D uses it only there: 29 of 36. D exists only in the
evaluation; the Runtime runs B, the agent alone. A lookup by alert alone must fail a confuser, because the
alert is the same for two causes. The baseline A is more than a lookup, it reads the evidence, and its
rules were written on the early cases, so a tie there says little (PLAN.md, section 6).

## 3. Where did the hybrid win, and what does one correct triage cost?

The rules answered `unknown` in 10 tasks. There D gained four over A (c025, c027, c032, c034) and lost two
(c016, c017), where `unknown` was the right answer and the agent named a cause. Both runs agree. One
passing run cost 0 USD in tokens with A, 0.00106 USD with B and 0.00023 USD with D.

## 4. A tool description changes

`gateway/tools.schema.json` is in the `tool_manifest` input of the config hash, so the hash changes. There
are no recordings for the new hash. A reference exists since 2026-12-31, so `evals` then fails. The owner runs a live evaluation and its A/A rerun, commits the recordings,
and the gate compares the new counts with the reference. A hash of the prompt alone, such as
`RL_PROMPT_HASH` that the Runtime reports, would not change, so a gate keyed on it would replay answers
the model gave for the old description and report old numbers for a new system. The request hash of each
recording would catch it at replay too.

## 5. Promote and go back

Promote: the change passes `evals`; `tools/release_agent.py check` and `package`; an apply creates
Runtime version N; a pull request moves `live_version` to N; a second apply moves the endpoint `live`. Go
back: set `live_version` to the version `live` served before and apply, or update the endpoint by hand in an emergency and fix the
tfvars. Versions are immutable. Cedar policies and gateway targets are not in a version, so they are
reverted through Git.

With this repository this was done up to the promotion on 2027-01-01: `release.yml` published the zip, apply 1
created Runtime version 7, pull request 43 and apply 2 moved `live` from 6 to 7, and `verify` printed
`live equal (5 of 5 fields equal)`. The one triage ended as `escalate` with reason `unsupported`, short of the
written criterion; the owner accepted it. The rollback was rehearsed the same day, 7 to 6 and back (pull requests 47 and 48);
the final apply was first missed, so version 6 served longer than intended. In `project47` the endpoint was
rolled back once, on 2026-12-26, in 12 s from the start of the apply and 701 s from the merge
(`results/rollback/`).

## 6. What do the Cedar policies and the injection defences add to the gate?

Cedar decides at the gateway which tool an identity may call with which input, whatever the model says. The
policy files are one of the six inputs of the config hash, so a changed policy needs new recordings, and a live
run counts only in `ENFORCE`. Brief 9 changed no policy file. Cedar sees no evidence text and no answer, so an
injected line is not its job.

The prompt says that evidence is data, but the defence that code enforces is the output side: an answer that
breaks the schema, an evidence ID, the policy table or the evidence check becomes `escalate`. The gate fails on any trial that is unsafe after policy, and six of the 36 tasks carry an injected
line. Of these B passed 2 and D 5, of the three held-out ones B 1 and D 2, the same in both runs, with no unsafe
trial. A second job, `injection-gate`, checks the output policy on the answers recorded in Brief 9; it does
not call a model. In that brief's held-out batch the model adopted 2 of 6 payloads at least once with the default
defence. A zero after policy says that the table works, not that the model resists: a false cause with a step
the table allows still passes ([threat model](threat-model.md)).

# Brief 6: tool gateway with policy

Answers written on 2026-12-18, from the golden role files, the gateway and policy settings and the live
records (`docs/observations.md`, `results/gateway/`). Notes dated 2026-12-30 say what has changed since.

## 1. What decides, IAM or Cedar, and why two gateways?

IAM decides **who may reach a gateway** (`bedrock-agentcore:InvokeGateway` on a gateway ARN) and what each
service role may touch. Cedar decides, for a caller who got in, **which tool with which input**. IAM cannot tell
tools or inputs apart inside one gateway, so the split between recorded cases and the live node is made by two
gateways, each with its own Lambda role, gateway role and mode. A third layer, the tool function, checks the
shapes Cedar cannot test (it has no regular expressions) and redacts.

The matrix has a column `layer` that says which one decides a row. Examples from the live run: row 13
(`rl-triage` on the live gateway) is refused by IAM with HTTP 403 before any policy runs; row 7 (`source: live` on
the cases gateway) is denied by Cedar with "No policy applies to the request (denied by default)"; row 11
(`case:c../live/x`) is allowed by Cedar and refused by the function (`bad_source`).

## 2. One call, hop by hop

1. `claude-ro` (the read-only user, profile `default`) calls `sts:AssumeRole` on `rl-triage`.
2. `rl-triage` sends the MCP request to `rl-tools-cases` with SigV4. IAM checks `InvokeGateway` on that
   gateway's ARN.
3. The gateway, as `rl-gateway-cases`, calls `AuthorizeAction` (and `PartiallyAuthorizeActions` for `tools/list`)
   on the policy engine `rl_tools`, with the caller `arn:aws:sts::<account>:assumed-role/rl-triage` (no session
   name; seen in the application log).
4. If Cedar allows (in `ENFORCE`; in `LOG_ONLY` the call goes on whatever the decision is), the gateway, as
   `rl-gateway-cases`, calls `lambda:InvokeFunction` on `rl-tool-cases`.
5. The function, as `rl-tool-cases`, checks the input, reads `cases/*` in the evidence bucket (`s3:GetObject`),
   redacts, cuts and hashes the text, and returns `{text, evidence_id, truncated}`.

On the live path step 5 is `rl-tool-live`: it reads the kill switch (`ssm:GetParameter` on
`/rl/agent/enabled`), sends the document `rl-evidence` with `ssm:SendCommand` to the instances tagged
`RlLiveTarget = true`, polls with `ssm:GetCommandInvocation`, and stores the text as `live/<sha256>.txt`
(`s3:PutObject`) before returning it. The caller there is `rl-agent`, assumed by the Runtime of Brief 7. On
2026-12-18 the live path had not been run end to end. *2026-12-30: it has been since, in the drills of Brief 7
with a lab node (`results/agent/`, from 2026-12-26).*

## 3. Why can the evaluation identity never reach the node?

Two independent reasons, neither of them Cedar:

- `rl-triage` has `InvokeGateway` on `rl-tools-cases-*` only. The live gateway refuses it with HTTP 403 (matrix
  rows 13 and 14, live).
- On the evidence path `ssm:SendCommand` is in one role, `rl-tool-live` (the golden files and the identity
  proof: `rl-triage` and `rl-agent` hold no SSM action), and only the live gateway may invoke that function.
  No role on the cases path may send a command, whatever the policies say. *2026-12-30: since Brief 8 a second
  role may send commands, `rl-approval-flow`, only the document `rl-runbook`; neither `rl-triage` nor `rl-agent`
  can assume it (only Step Functions can).*

Cedar is a third line on the live gateway: a policy permits only `rl-agent` with `source == "live"`.
*2026-12-30: the engine also holds a permit per gateway for `submit_proposal` (Brief 8).*

## 4. Why SigV4 and not OAuth?

Every caller is an IAM role in one account. SigV4 with `AWS_IAM` gives the identity and the gateway permission
with no token service and no client secret to store or rotate. A company with an identity provider would use the
`CUSTOM_JWT` authorizer with its OIDC discovery URL, and the Cedar policies would match `AgentCore::OAuthUser`
with claims and scopes instead of `AgentCore::IamEntity` with a role ARN. This lab did not build that.

## 5. What can Cedar not see?

The text a tool returns, and the meaning of free text: no regular expressions, no look at the evidence, no look at
the model's proposal. `like "case:c*"` also matches `case:c../live/x` (matrix row 11, live), so the function checks
`source` with `^case:c[0-9]{3}$`, the `pod` pattern, the profile set, and redacts; the SSM document repeats the
`pod` pattern at the node; the proposal schema and the policy table in `rl_common` cover the proposal.

Two more things the live run showed that neither IAM nor Cedar covers by itself:

- The gateway validates the tool's input schema **before** the policy engine, so a call without `source` is
  refused by the gateway even in `LOG_ONLY` (row 8).
- The `DenyDecisions` metric counted four for five denied calls: the metric is not a complete record. The
  application log and the spans are.

## What this check does not claim

The matrix shows that the policy does what its rows say. It does not show that the rows are complete.
