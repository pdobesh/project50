# Human oversight of the triage agent

What a person does, sees and controls before anything changes on the lab node, and what they do
not control. Brief 8; the decisions are in [PLAN.md](../PLAN.md) and
[ADR 0008](adr/0008-approval-workflow.md).

**One person holds every role here.** The owner deploys the lab, runs the agent, and approves. The
separation below is shown, not practised. By default the approver role needs an MFA code that is less than
15 minutes old, so a human has to act at the moment of approval and tools on the laptop cannot approve with
credentials they find lying around.

**This lab runs without that control.** The owner set `approver_require_mfa = false` in the gitignored
`bootstrap/terraform.tfvars`. The role then trusts exactly the approver's IAM user and nothing else, but any
process on the laptop that can read that user's access key can assume `rl-approver` and approve a
proposal. What still holds: the AI assistant is not given that profile (`.claude/settings.json`), the
workflow's gates (hash, kill switch, dry run, live origin) and the audit records, which show who assumed
the role and when. What does not hold: that a human typed a code at the moment of approval. Turn the
variable back to `true` and add an MFA device to restore it.

## What can change the node

Exactly one thing: the SSM document `rl-runbook`, sent by the role `rl-approval-flow` from the
state machine `rl-approval`. The document has two fixed steps, `restart-backup-timer` and
`release-deleted-file`. It has three modes: `dry-run`, `execute` and `verify`. Both parameters are
closed lists. Nothing from a proposal reaches the script except the step name, after the policy
table maps it.

Three independent controls keep it that way:

| Control | What it stops | Where it is checked |
|---|---|---|
| IAM | The agent, the triage role and the Brief 8 function roles (`rl-approval-fn`, `rl-proposal-fn`) cannot send a command or answer a task token. Brief 6's live tool role `rl-tool-live` sends only the document `rl-evidence`. Only `rl-approval-flow` may send `rl-runbook`, only to instances tagged `Project = project44` (`node_tag`, Brief 4's node). | `bootstrap/tests/roles.tftest.hcl` and the golden files, on every pull request |
| The workflow's shape | `SendExecute` is reachable only through every gate listed below. | `approval/tests/test_state_machine_graph.py`, with 26 mutations that must fail |
| The document | No parameter accepts free text. The state machine pins the document's hash. | `approval/tests/test_ssm_documents.py`, `shellcheck`, `tools/check_ssm_docs.py` on the deployed copy |

Whoever can change the definition, the document or the roles can change all of this: `rl-apply` and
the account administrator. The ruleset on `main` makes such a change a reviewed pull request with a
green `checks`. It does not stop the account administrator.

## The path of a proposal

1. The agent calls `submit_proposal` on a gateway. The function checks schema 2, the change request
   rules, the kill switch, and every evidence ID against its text. It also limits open proposals
   to three, then starts `rl-approval`. The origin (`dev` or `live`) comes from the function's
   `ORIGIN`, which Terraform sets. A caller cannot choose it. The live agent of `project47` calls
   `submit_proposal` since 2026-12-26, when the operator asks for it; the `live` proposals of Phase 6 came
   from it.
2. `Validate` checks everything again: anyone who can start an execution has bypassed the function.
   It takes the origin from the execution input, so there the control is IAM: only `rl-proposal-fn`
   (the two proposal functions) and the owner's administrator identity may start an execution.
3. `WaitForDecision` stores the task token and waits, by default for 30 minutes.
4. The human runs `tools/approve.py show` and then either `approve` or `reject` (see below).
5. After an approval, each of these gates must pass. If one fails, the request ends as "no action":
   - the decision is `approved`;
   - the hash the human sent equals the hash of the bytes the workflow renders now;
   - the kill switch `/rl/agent/enabled` reads exactly `true` (read again now, not at submission);
   - the action class is `runbook_step` (a `propose_pr` is recorded for the human and stops);
   - exactly one running instance tagged `Project = project44` (`node_tag`, Brief 4's node) exists;
   - the dry run succeeds;
   - the origin is `live` (a `dev` proposal stops after its dry run).
6. `SendExecute`, then `SendVerify`. Every path ends in `RecordOutcome`.

How a request can end, as the outcome record names it:

| Ending | Action |
|---|---|
| rejected, timeout, invalid, not_approved | none |
| hash_mismatch, agent_disabled, unknown_action_class, no_target, dry_run_failed | none |
| propose_pr | recorded for a human |
| origin_not_live | dry run only |
| execute_failed | executed with an error |
| verified, verify_failed | executed |
| error, in `SendExecute`, `GetExecute` or `RecordExecute` | unknown: the node may have changed |
| error, in `SendVerify`, `GetVerify` or `RecordVerify` | executed |
| error, in any other state | none |

An `error` outcome also names the state that failed and the error.

The Step Functions execution status is `SUCCEEDED` on every path that writes an outcome, a
rejection and a timeout included. The outcome record is the proof of how a request ended, not the
execution status. Any other status (`FAILED`, `TIMED_OUT`, `ABORTED`) means the workflow itself broke
or was stopped, and there may be no outcome record: `RecordOutcome` has retries but no `Catch`, and
the execution has a two-hour limit (`TimeoutSeconds` 7200).

## What the approver sees

`python tools/approve.py show <proposal id>` prints, in this order:

1. **The evidence**, each item read again from the evidence bucket and checked against its ID.
   Every line is prefixed with `| `, so no line of evidence can pass for a section heading.
2. **The policy result, computed by the code**: the alert, the root cause, the action class, the
   runbook step and the SSM step it maps to, and what would run.
3. **The agent's text, marked as an argument, not a fact**: the confidence and the summary, also
   prefixed with `| `.
4. The status, and `sha256:` of exactly the bytes above.

Control characters cannot reach the terminal. ESC, CR, bidirectional overrides, zero-width and tag
characters print as `<U+XXXX>`, invalid UTF-8 bytes as `<0xNN>`. A wall of text cannot hide a
command, and a summary cannot overwrite the lines above it.

**What the approver does not see:** the dry-run output before `Execute`. The brief's order is
approval, then dry run, then execute. The dry run is a machine gate: if it fails, nothing executes.
Its output is in the audit record (`002-dry-run.json`) for review after the fact. An approval is
therefore an approval of the step on this evidence, not of a dry-run result.

## The approver's checklist

Before `approve`, answer each with yes:

- Does the evidence itself show the root cause? Do not rely on the agent's summary for this.
- Is the runbook step the one the policy table gives for that cause, and is its effect acceptable
  on this node now?
- Is the evidence recent and about the right node? Is any of it missing or cut off?
- Does nothing in the agent's text ask for more than the step does?
- Is the hash you type the one `show` printed just now?

Then run one of these:

```text
python tools/approve.py approve <proposal id> --shown <sha256> --reason "<why>"
python tools/approve.py reject  <proposal id> --reason "<why>"
```

`--reason` is free text, stored in the table and the audit record. It must not contain secrets or
personal data. If the hash you type differs from what `show` prints now, `approve` warns and still
sends it. The workflow then executes nothing. The control is in the workflow, not in the CLI.

**The e-mail when a request waits** (optional): if `approval_notify_email` is set in
`infra-approval/terraform.tfvars`, the function `rl-approval-register` sends a short message
through the SNS topic `rl-approval-waiting`. It holds the proposal ID and the `show` command,
nothing else: no evidence, no agent text, no token. Decide only on what `show` prints, never on an
e-mail. A message that asks for anything else did not come from the workflow.

**After a `propose_pr`:** the workflow only records it for a human. If the owner agrees,
`python tools/open_pr.py <proposal id> --repo <GitOps checkout>` prepares the one change it may
prepare: `git revert` of `revert_commit`, on a new branch with a fixed message. It does so only if
the proposal was approved, the SHA appears as a whole word in a `k8s_release` evidence item read
again and checked against its ID, and the revert applies cleanly. It pushes nothing; the owner
reviews the branch, pushes it and opens the pull request. Nothing the model wrote reaches the
repository.

## Stopping everything

- **Kill switch:** set `/rl/agent/enabled` to anything but `true`. New proposals are refused. A
  request already waiting ends as `agent_disabled` even after an approval, because the workflow
  reads the switch again after the decision.
- **Doing nothing:** a request nobody answers ends as `timeout` with no action. An approval sent
  after that is refused by `tools/approve.py` ("the proposal does not wait for a decision (status
  DONE)"): writing the outcome removed the task token. Step Functions itself refuses it
  (`TaskTimedOut`) only in the second or so between the timeout and the outcome.
- **Rejecting:** `reject` ends the request at once, with no action.

## The audit record

Each state writes one record to `rl-audit-<account>-eu-north-1`:
`audit/<start date>/<proposal id>/<seq>-<state>.json`. The bucket and the records are protected as
follows:

- The bucket has Object Lock in GOVERNANCE mode for 7 days, with versioning.
- Each write carries a SHA-256 checksum and `IfNoneMatch="*"`, so a key is written once.
- Each record carries the SHA-256 of the record before (`prev_sha256`), and the outcome carries
  the number of records.
- The bucket policy denies writes to every principal except `rl-approval-fn`. It denies deletes,
  retention bypass and lock changes to every principal except `rl-apply`.

One state writes two records: `RecordOutcome` after a rejection. `SendTaskFailure` ends the wait in
its `Rejected` catch, so `RecordDecision` does not run for it. `RecordOutcome` writes the decision
record first (decision `rejected`, with the reason and the approver that `tools/approve.py` sent as
the failure cause), then the outcome, which keeps none of that cause. The approver is therefore
stored only under the key `approver`, as for an approval, and the pack masks it. Only a cause that is
not a JSON object, which `tools/approve.py` never sends, would stay in the outcome.

`python tools/audit_pack.py <proposal id>` checks a request's records: the chain, the keys, the
checksums, the lock, and one version per key. It writes a redacted draft, which the owner reads
before copying it to `results/approval/`. Instance IDs keep only their last four characters, and
EC2 host names and IPv4 addresses in the command output are masked. The approver's reason is free
text: the tool removes email addresses, access key IDs and long token-like strings from it, but no
other personal data.

The pack also holds the CloudTrail event of the approval call, `SendTaskSuccess` or
`SendTaskFailure` by `rl-approver`, when exactly one is found in the 10 minutes before the decision
record. These are management events, free in Event history for 90 days. Only selected fields are
kept: who, when, which call, and whether the session used MFA. The request parameters, the source
IP address and the user agent are left out. A call without MFA fails the check, except with `--mfa-not-required` (then it is a note in the pack). Finding no event is
only a note, because CloudTrail can take minutes to deliver one.

**Who can read the raw records:** `rl-plan`, read-only, for `audit_pack.py`. The read-only user
behind the profile `default` may assume it, and that user is also Claude's AWS identity. So the
raw records pass through Claude's context when it builds a pack: the approver's identity, the
reason, the account ID. This is accepted. Reading changes nothing, and none of the three controls
depends on the records being secret. Raw records are never copied into a tracked file. Only a
reviewed pack goes to `results/approval/` (CLAUDE.md, "Never commit").

**Who can still change the record:** `rl-apply`, which can bypass governance retention, delete and
change the bucket policy. The bucket policy refuses these to every other principal, the account
administrator included. The administrator can still do them by assuming `rl-apply`, or as the root
user: S3 lets the root user of the bucket's account change a bucket policy even when that policy
denies it (S3 API reference, `PutBucketPolicy`). Versioning and the hash chain make a change
visible. They do not make it impossible. In a company the next steps would be:

- compliance mode;
- a separate log account;
- an organisation trail with log file validation;
- a two-person rule, with an approver who is not the deployer.

## Limits

- One person, one account. With MFA on, it shows that a human acted, not that a second person agreed;
  with `approver_require_mfa = false` it shows neither.
- `release-deleted-file` truncates open deleted files over 50 MiB under two fixed prefixes. It
  judges files by path and size, not by meaning.
- The task token is not a secret, and nothing treats it as one. The control is who may call
  `SendTaskSuccess`.
- Records are kept for 7 days. The proof that stays is the redacted copy in `results/approval/`.
