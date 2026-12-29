# ADR 0008: Human approval through a Step Functions task token

Date: 2026-12-16. Status: accepted for Brief 8.

## Context

The triage agent of Briefs 5 to 7 proposes a fix: a runbook step or a revert. Brief 8 asks that a
person approves before anything changes on the node. The approval must be bound to what the person
saw, and every state must leave a record. The model must never run the change itself. The lab is
one AWS account in `eu-north-1` on the Free plan. CI has no AWS access ([ADR 0001](0001-no-aws-access-from-ci.md)).
One person holds every role.

## Decision

- **Workflow:** a Standard Step Functions state machine `rl-approval`. It waits for the decision
  with `lambda:invoke.waitForTaskToken`, with a timeout (30 minutes by default, no retry). The
  approver answers with `SendTaskSuccess` or `SendTaskFailure` from `tools/approve.py`, as the role
  `rl-approver`. By default that role needs an MFA code less than 15 minutes old (variable
  `approver_require_mfa`, default true). The owner turned it off for this lab (2026-12-17); see
  `docs/oversight.md`, which says what that costs.
- **Gates in the graph:** after the decision, the workflow sends anything only if:
  - the decision is an approval;
  - the hash matches;
  - the kill switch is on;
  - the action class is `runbook_step`;
  - one target instance exists;
  - the dry run succeeds;
  - the origin is `live`.
  
  `approval/tests/test_state_machine_graph.py` proves on every pull request that `SendExecute`
  cannot be reached around any of them. Its mutations check that the test notices a broken
  definition.
- **Binding the decision to what was shown:** `show` prints a fixed rendering:
  - sanitized evidence first;
  - then the policy result computed by the code;
  - then the agent's text, marked as an argument;
  - then the SHA-256 of those bytes.
  
  The approver sends that hash. The workflow renders the same bytes with the same
  `rl_common/render.py` from its validated record and freshly read evidence, and compares the
  hashes. A swapped step, a changed piece of evidence, or an approval of the wrong ID or without
  `show` ends as "no action".
- **What can run:** only the SSM document `rl-runbook`. It has two fixed steps, closed parameter
  lists, and a hash pinned in the definition. Only `rl-approval-flow` may send it.
- **Origin:** set by Terraform as the proposal function's `ORIGIN`, one function per gateway. It
  never comes from the caller or the approver.
- **Audit:** each state writes one record to a bucket with Object Lock in GOVERNANCE mode for 7 days
  and versioning. The bucket policy lets only `rl-approval-fn` write. Writes carry a checksum and
  `IfNoneMatch`. Records form a hash chain. `tools/audit_pack.py` verifies a request and redacts it
  for `results/approval/`.

## Alternatives considered

- **GitHub environment approval in a deployment workflow.** It would need AWS access from CI,
  which ADR 0001 rules out. It would also put the approval in a public repository's Actions log,
  and bind it to a commit, not to the evidence the approver read.
- **SSM Automation with an `aws:approve` step, or Change Manager.** The approve step records who
  approved, but not what they saw. Change Manager adds templates, an organisation set-up and a
  cost, which a one-account lab does not need. Neither keeps the gates in one definition that a
  test can read as a graph.
- **A Lambda function polling a table for a decision.** It adds a loop to get right and leaves the
  control flow in code, where no structural test can prove that every path to the command crosses
  the gates.
- **Express workflows.** They run for at most 5 minutes and cannot wait for a task token.
- **COMPLIANCE mode for the audit bucket.** Nobody, not even the account root, could delete a record
  before its retention ends. The lab must stay removable at the end of the week, so GOVERNANCE mode
  is used: only `rl-apply` may bypass it.

## Consequences

- Seen in the runs (2026-12-27 to 29): a human decision took 1 to 17 minutes, several proposals timed out
  before anyone looked, and in one run the dry run, execute and verify of the disk step took under a minute
  after the approval.
- An approval is of the step on the shown evidence, not of a dry-run result. The approver does not
  see the dry-run output before `Execute`. The dry run is a machine gate, and its output is in the
  audit record ([oversight.md](../oversight.md)).
- The definition, the document and the roles are the security boundary. A change to any of them is
  a pull request that must pass `checks`: the graph test, the SSM test and the role tests.
- `rl-apply` and the account administrator can still change or remove the record. Versioning and
  the hash chain make it visible.
- Step Functions Standard and the record functions stay inside the Free plan at lab volume
  (PLAN.md, section 8).
- `SendTaskSuccess` and `SendTaskFailure` have no resource type, so `rl-approver` holds them on
  `"*"`. The control is who may assume the role, with MFA unless the owner turned it off.
