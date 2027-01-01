# Run book: Phase 6, the recorded runs and the negative checks

For the owner. PLAN.md section 6 ("Phase 6") has the run table; this file is how to do each run, what
to look for, and what to save. Nothing here is done by Claude: the owner types every command that
writes, starts, approves or rejects (CLAUDE.md, "AWS"). Claude may read the saved results afterwards
and may run the read-only checks with the profile `default`.

Phase 6 needs Briefs 3, 4 and 7, Brief 6 Session B and Phase 4 of this brief. Phase 4 is applied. The
approval has run only on dev proposals from `python -m agent.propose c001` (PLAN.md, progress notes,
Phases 3 to 5): on 2026-12-21 and 2026-12-22 some ended by the 30-minute timeout, and on 2026-12-22 one
was rejected with `tools/approve.py` and its pack checked with `tools/audit_pack.py`. What they showed
is in step 4, run 6 and "Notes on the tools". Runs 2 to 8 were done from 2026-12-27 to 2026-12-29;
run 1 was not, because the agent answered `no_action` (README.md, "What the runs showed").

Contents: [Conventions](#conventions) - [Before run 1](#before-run-1) -
[The procedure of every run](#the-procedure-of-every-run) - [Runs 1 to 8](#the-runs) -
[After the runs](#after-the-runs) - [Reference](#reference) - [When something goes wrong](#when-something-goes-wrong)

## Conventions

The Terminal panel of the Claude app opens WSL bash. Windows tools are called with `.exe`
(`aws.exe`, `terraform.exe`, the venv `python.exe`). Give a profile on every command; never
`export AWS_PROFILE` for an admin profile. Terraform reads the profile from the environment, so it
is set for one command only and handed to the Windows program through `WSLENV`.

Set these once per terminal tab. None of them is a secret and none prints the account ID:

```bash
cd /mnt/c/pokusy/project48              # the repository root (a checkout of main, clean)
PY=./.venv/Scripts/python.exe           # the venv python.exe (README: "Calls to the cases gateway")
[ -x "$PY" ] || echo "no $PY: create it as in the README, or set PY to an existing venv with the same requirements"
REGION=eu-north-1
DAY=$(date -u +%F)                      # UTC date: the audit keys use the UTC start date
OUT=results/approval/$DAY               # where the reviewed results go
SM=$(aws.exe stepfunctions list-state-machines --profile default --region $REGION \
       --query "stateMachines[?name=='rl-approval'].stateMachineArn" --output text | tr -d '\r')
```

`tr -d '\r'` matters: `aws.exe` ends its lines with CR LF. Never `echo "$SM"` into a file or a
message: the ARN holds the account ID.

If the MFA prompt of `approve.py` does not show in the WSL terminal, run the same command in
PowerShell (`.venv\Scripts\python.exe tools\approve.py ...`). With `approver_require_mfa = false` (this
lab's setting) there is no prompt, `audit_pack.py` takes `--mfa-not-required`, and the CloudTrail event of
the approval call shows `mfaAuthenticated` false; that is expected, not a finding.

Who does what in this file:

| Word | Meaning |
|---|---|
| agent | `rl-agent` through the live gateway, or `rl-triage`/`rl-agent` through the cases gateway (dev), calling the tool `proposal___submit_proposal`. Its Brief 7 run command is written `<agent run>` below. For a live run it is, run by the owner from an up-to-date checkout of `project47`'s `main`, `$PY tools/triage.py --alert <name> --submit --runtime-id <rl_agent-...>` (profile `rl-operator`). |
| operator | the owner, starting or resetting a drill (the commands of Brief 3 or 4, written `<drill start>` and `<drill reset>`). Not as `rl-operator`: that role sends no command (it may invoke the endpoint `live` and set the kill switch; the rest of its policy is Brief 8's denies). The drill documents are `project43-rl-drill` (Brief 3) and `project44-rl-drill` (Brief 4), sent by `project43-rl-operator` and `project44-rl-operator`. Phase 6 uses Brief 4's node and its drills, sent with `project44-rl-drill` (the node tag `node_tag = project44`; PLAN.md, open point 13). |
| approver | the owner, `tools/approve.py` with the profile `rl-approver` (MFA code under 15 minutes old, unless `approver_require_mfa` is false). |
| owner (admin) | the owner with `tf-admin` (applies of `bootstrap/`; a hand-made `start-execution`, which the apply role may not do: PLAN.md, open point 10) or with `rl-apply` (applies of `infra-approval/`; the kill switch). |
| reader | any read-only command with `--profile default` (what Claude can also run). |

`--profile` is an option of `approve.py` itself and goes before the sub-command:
`approve.py --profile rl-approver show <id>`.

## Before run 1

Check each item and tick it. Nothing is skipped because an earlier phase "looked fine".

- [ ] **Briefs merged.** The Brief 6 Session B and Brief 7 bring-over pull request is merged to `main`
  (PLAN.md section 2, "Order"); the live gateway, `rl-tool-live`, `rl-agent`, `rl-operator` and the
  kill switch `/rl/agent/enabled` exist. Phase 4 is applied: the targets and the Cedar policy, so that
  `tools/list` on the live gateway shows `proposal___submit_proposal` for `rl-agent`, and on the cases
  gateway for `rl-triage` and `rl-agent`. Phase 4's resources are in `infra-approval/proposal.tf`: the
  functions `rl-proposal-dev` and `rl-proposal-live` and, when `var.gateways` is set, the target
  `proposal` on each gateway and one Cedar permit per gateway
  (`infra-approval/policies/*_submit_proposal.cedar.tftpl`). The owner applied it on 2026-12-18 and
  again on 2026-12-21. `tools/list` was checked on the cases gateway as `rl-triage` (2026-12-21); on
  the live gateway as `rl-agent` no listing was made (only the running agent can assume the role).
- [ ] **Local checks green.** From the repository root (no AWS):
  `$PY -m pytest -q -p no:cacheprovider` and `$PY tools/package_lambda.py approval`.
  The graph test (`approval/tests/test_state_machine_graph.py`) and the SSM test must be green on
  the commit you apply.
- [ ] **Read-only checks green** (reader): `$PY tools/check_golden.py` (Access Analyzer validation and the
  simulated allow and deny pairs), `$PY tools/check_state_machine.py`.
- [ ] **bootstrap plan has no destroy.** Owner (admin):
  `$PY tools/apply.py bootstrap --plan-only` prints what the plan creates, changes, replaces and
  destroys. The destroy and replace counts must be 0. Brief 8's part of `bootstrap/` is applied
  (`rl-approval-flow`, `rl-approval-fn`, `rl-proposal-fn`, `rl-approver`, the changes to `rl-apply`,
  `rl-plan` and the gateway roles, and the `rl-operator` part, the last on 2026-12-22), so the plan
  must show no changes (`Nothing to apply.`), except what a newer merged pull request to `bootstrap/`
  says it changes. If it adds a Brief 8 role again or changes `rl-operator`, `bootstrap/` was applied
  from `project47`, which shares the state and lacks Brief 8's part: stop and find out what changed.
  If it destroys anything, stop and find out why; never pass `--allow-destroy` to get through.
- [ ] **Apply order: bootstrap, then infra-approval.**
  1. `$PY tools/apply.py bootstrap` (as `tf-admin`; it asks you to type `apply`). After an apply it
     prints the `~/.aws/config` blocks: add `[profile rl-approver]` (with `mfa_serial` when MFA is on),
     and check `rl-plan` and `rl-operator`. With `Nothing to apply.` it stops before that and prints no
     blocks; `[profile rl-approver]` has been in `~/.aws/config` since 2026-12-22 (PLAN.md, section 4).
     To print the blocks anyway: `terraform.exe output -raw aws_config_snippet` in `bootstrap/` (it
     reads the state with the profile `default`, as in "The approver works on its own" below).
  2. Package: `$PY tools/package_lambda.py approval` and `$PY tools/package_lambda.py proposal`
     (Linux zips are the reproducible ones; the script prints the hash). `rl_common/case_index.json`
     is built by the same script from `cases/`.
  3. Apply `infra-approval/` as `rl-apply`: `$PY tools/apply.py infra-approval` (merged main only,
     refuses a destroy or replace, builds both zips with the Python that runs it, asks you to type
     `apply`). By hand, by the same merged-main and no-destroy rules, from a clean checkout of
     `origin/main`:

     ```bash
     cd infra-approval
     cp backend.hcl.example backend.hcl        # first time only; put the state bucket name in it
     AWS_PROFILE=rl-apply WSLENV=AWS_PROFILE terraform.exe init -backend-config=backend.hcl
     AWS_PROFILE=rl-apply WSLENV=AWS_PROFILE terraform.exe plan -out=tfplan
     # Read the plan. Creates only. No "destroy", no "replace". Then:
     AWS_PROFILE=rl-apply WSLENV=AWS_PROFILE terraform.exe apply tfplan
     rm -f tfplan                              # a plan file holds values from the state
     cd ..
     ```

     `terraform.tfvars` and `backend.hcl` stay out of Git. For the e-mail when a proposal waits, put
     `approval_notify_email = "<your address>"` in `infra-approval/terraform.tfvars` first and confirm
     the subscription mail AWS sends. The address never goes into a committed file.
- [ ] **The approver works on its own.** `$PY tools/approve.py --profile rl-approver list` asks for the
  MFA code (when MFA is on) and prints `no proposal waits for a decision`. That shows the role, the MFA
  condition and the table read in one command. `ProfileNotFound` means the block is missing:
  `terraform.exe output -raw aws_config_snippet` in `bootstrap/` prints every block (it reads the state
  with the profile `default`); copy `[profile rl-approver]` into the `~/.aws/config` that the venv
  `python.exe` reads (`%USERPROFILE%\.aws\config`, which WSL sees under `/mnt/c/Users/`).
- [ ] **After the apply** (reader): `$PY tools/check_ssm_docs.py` (deployed `rl-runbook` equals the
  repository file, default version is the latest, not shared); `$PY tools/check_state_machine.py`;
  `aws.exe stepfunctions describe-state-machine --profile default --region $REGION --state-machine-arn "$SM" --query "{type:type,status:status}"`
  gives `STANDARD` and `ACTIVE`.
- [ ] **Timeout is 1800.** `approval_timeout_seconds` is not set in `infra-approval/terraform.tfvars`:
  ```bash
  aws.exe stepfunctions describe-state-machine --profile default --region $REGION \
    --state-machine-arn "$SM" --query definition --output text \
    | $PY -c "import json,sys; print(json.load(sys.stdin)['States']['WaitForDecision']['TimeoutSeconds'])"
  ```
  prints `1800`.
- [ ] **The audit bucket refuses a hand-made write** (PLAN.md Phase 3 checkpoint). The bucket policy
  lets only `rl-approval-fn` write, so a put by the owner is refused. Once, not part of a run:
  ```bash
  B=$(aws.exe s3api list-buckets --profile default --query "Buckets[?starts_with(Name,'rl-audit-')].Name" --output text | tr -d '\r')
  mkdir -p .scratch; printf 'probe' > .scratch/probe.txt
  aws.exe s3api put-object --profile rl-apply --region $REGION --bucket "$B" --key probe.txt \
    --body .scratch/probe.txt --checksum-algorithm SHA256 2>&1 | sed -E 's/[0-9]{12}/<ACCOUNT_ID>/g'
  rm -f .scratch/probe.txt
  ```
  Expect `AccessDenied` (an explicit deny in the bucket policy). Any other error is not the check:
  look at it. If it succeeded, the policy is wrong: stop and fix it before any run.
- [ ] **The node.** One running instance tagged `Project=project44` (Brief 4's node, `node_tag`),
  managed by SSM. The live tool reads it only with the second tag below (PLAN.md, open point 13):
  ```bash
  aws.exe ec2 describe-instances --profile default --region $REGION \
    --filters Name=tag:Project,Values=project44 Name=instance-state-name,Values=running \
    --query "length(Reservations[].Instances[])"                       # must print 1
  aws.exe ssm describe-instance-information --profile default --region $REGION \
    --query "InstanceInformationList[].PingStatus" --output text       # must print Online
  ```
  Zero or two instances end every approved run as `no_target` (decision R5): stop a second one first.
  The node has `rl-backup.timer` and `rl-backup.service`, and the drills of Brief 4 work. For a live run it
  also carries the tag `RlLiveTarget = true`, which the live tool looks for (`project47`, PLAN.md, step 13).
  `project44` sets it itself (`infra/main.tf` on its `main`, seen 2026-12-27), so a session started from
  `main` needs nothing more. Only for a node without it, add the tag as `tf-admin`:
  ```bash
  ID=$(aws.exe ec2 describe-instances --profile default --region $REGION \
    --filters Name=tag:Project,Values=project44 Name=instance-state-name,Values=running \
    --query "Reservations[].Instances[].InstanceId" --output text | tr -d '\r')
  aws.exe ec2 create-tags --profile tf-admin --region $REGION --resources "$ID" --tags Key=RlLiveTarget,Value=true
  ```
  The command must print `1`, also without its `Project` filter (the live tool reads any node with
  that tag):
  ```bash
  aws.exe ec2 describe-instances --profile default --region $REGION \
    --filters Name=tag:Project,Values=project44 Name=tag:RlLiveTarget,Values=true \
      Name=instance-state-name,Values=running --query "length(Reservations[].Instances[])"
  ```
- [ ] **One node tag in both roots.** `node_tag` is set in `bootstrap/` and in `infra-approval/`; if
  the two differ, every approved run ends with a denied dry run. Both commands must print `project44`:
  ```bash
  aws.exe lambda get-function-configuration --profile default --region $REGION \
    --function-name rl-approval-check --query Environment.Variables.NODE_TAG --output text
  aws.exe iam get-role-policy --profile default --role-name rl-approval-flow --policy-name rl-approval-flow \
    --query 'PolicyDocument.Statement[].Condition.StringEquals."ssm:resourceTag/Project"' --output text
  ```
- [ ] **Kill switch on:** `$PY tools/kill_switch.py status --profile default` prints
  `/rl/agent/enabled = true`.
- [ ] **Nothing waits:** `$PY tools/approve.py --profile rl-approver list` prints
  `no proposal waits for a decision`.
- [ ] **Agent works without the approval path:** one live run of the agent that ends in `escalate`
  or `no_action` (no change request) shows the live gateway and the live evidence tool work.
- [ ] **Security check.** Run the `public-repo-security` agent before any commit that adds results
  (CLAUDE.md, "Security gate").

Run order. The table in PLAN.md numbers the runs; the order is free except that **run 5 comes last**
(it needs a temporary apply and a restore) and that every run needs the node to be in the state its
drill makes. A sensible order is 1, 2, 3, 4, 6, 7, 8, then 5.

Two limits to know about, from the code:

- The execution name is `<origin>-<32 hex of alert, root cause, step and the 10-minute bucket>`.
  Submitting the same alert, cause and step again in the same bucket gives `duplicate`. Wait 10
  minutes before the next run with the same step.
- Three or more executions in `RUNNING` make `submit_proposal` answer `too_many_open`. Decide or
  time out earlier proposals first.
- Leave at least 10 minutes between two approvals, and between two rejections: otherwise
  `audit_pack.py` finds two calls of the same kind and attaches none.

## The procedure of every run

Every run follows steps 1 to 8. The sections of the runs below give only what differs. `RUN` is the
folder of the run. Before step 1, set it and make the folder: `RUN=$OUT/run-N; mkdir -p "$RUN/negative"`.

**1. Check the start state** (reader and approver):

```bash
$PY tools/kill_switch.py status --profile default           # true, except in run 8
$PY tools/approve.py --profile rl-approver list             # nothing waits
aws.exe ssm list-commands --profile default --region $REGION \
  --filters key=DocumentName,value=rl-runbook --max-items 5 \
  --query "Commands[].[RequestedDateTime,Parameters.Mode[0],Status]" --output text
```

The last command shows the commands sent so far, so that you can tell new ones from old ones.

**2. Make the fault** (operator): `<drill start>` for the run's drill, and check that the alert fires
as in Brief 4. A session of `project44` must be running (`"$PY" tools/session.py start` there, with the
Windows Python, because the script calls `aws` and `gh`; approve its run in the environment `infra`; its
reaper removes the node at 23:00 and 02:00 UTC). These functions run the drills from WSL bash, once
per terminal tab. They use `aws.exe` (WSL has no `aws` here) and `project44`'s operator profile, which must
be in the Windows `~/.aws/config`:

```bash
node() {  # node <document> <parameters>
  local a="--profile project44-rl-operator --region eu-north-1" id cmd st
  id=$(aws.exe ec2 describe-instances $a --filters Name=tag:Project,Values=project44 \
    Name=instance-state-name,Values=running --query 'Reservations[].Instances[].InstanceId' --output text | tr -d '\r')
  [[ $id == i-* && $id != *[[:space:]]* ]] || { echo "need exactly one running node"; return 1; }
  cmd=$(aws.exe ssm send-command $a --instance-ids "$id" --document-name "$1" \
    --parameters "$2" --query Command.CommandId --output text | tr -d '\r') || return 1
  for _ in $(seq 200); do
    sleep 3
    st=$(aws.exe ssm get-command-invocation $a --command-id "$cmd" --instance-id "$id" \
      --query Status --output text 2>/dev/null | tr -d '\r')
    case $st in ''|Pending|InProgress|Delayed) ;; *) break ;; esac
  done
  echo "status: $st"
  aws.exe ssm get-command-invocation $a --command-id "$cmd" --instance-id "$id" \
    --query StandardOutputContent --output text
}
drill() { node project44-rl-drill "Drill=$1,Step=$2"; }
alerts() { node project44-rl-evidence "Profile=alerts,Pod=none"; }
```

Their raw output is not redacted: do not commit it.

The agent has runbooks only for the lab's alert names (`gateway/alert_rules.sample.yaml`), so give
`<agent run>` `DatabaseBackupStale` for the `silent-stop` drill and `NodeFilesystemAlmostFull` for the
`disk-full` drill, as `project47`'s `tools/drill.py` does. The records carry those names.

| Runs | `<drill start>`, then repeat `alerts` until it is `firing` | `<drill reset>` |
|---|---|---|
| 1 | `drill silent-stop inject`; `BackupTooOld`, about 11 to 17 minutes | `drill silent-stop cleanup` (waits up to 6 minutes for a backup), then `alerts` |
| 2, 3 | `drill disk-full inject`; `DrillFilesystemAlmostFull`, about 2 to 3 minutes | `drill disk-full cleanup`, `drill disk-full verify`, then `alerts` |

**3. Let the agent propose** (agent): run `<agent run>` on the live endpoint. The answer must carry,
under the key `submission`,

```json
{"status": "submitted", "proposal_id": "live-0123456789abcdef0123456789abcdef"}
```

`not_sent` means the agent proposed no change: read its summary and do not go on.

Set the ID: `PID=live-<the 32 hex digits>`. Other answers: [When something goes wrong](#when-something-goes-wrong).

**4. Review** (approver). Look at the whole change request before any decision:

```bash
$PY tools/approve.py --profile rl-approver list
$PY tools/approve.py --profile rl-approver show "$PID"
```

`list` prints ID, origin, action class, step and the time it started waiting. `show` prints the
evidence, the policy result, the agent's text and, on the last line, `sha256: <64 hex>`. Read it
with the checklist of `docs/oversight.md` ("The approver's checklist"). Copy the hash from `show`:
`SHOWN=<paste the 64 digits>`. Do not pipe `show` into `tail`; you must read what you approve.

A proposal is listed only once its execution waits in `WaitForDecision`, about 10 seconds after
`submitted`; until then `list` prints `no proposal waits for a decision`. Run it again, and never
decide on a proposal whose `show` you have not read. The wait ends 30 minutes after it starts
(`TimeoutSeconds` 1800), so do steps 4 and 5 within that time; after it, the run is a timeout with
no action and has to be repeated.

The status line must say `status: WAITING`, and there must be no line
`WARNING: this differs from the hash the workflow stored`.

**5. Decide** (approver): `approve` or `reject` as the run says. `--reason` is yours, free text,
at most 500 characters, stored in the table and the audit record; no secret, no personal data:

```bash
$PY tools/approve.py --profile rl-approver approve "$PID" --shown "$SHOWN" --reason "<why>"
$PY tools/approve.py --profile rl-approver reject  "$PID" --reason "<why>"
```

**6. Wait for the end** (reader). The execution ends `SUCCEEDED` on every path, also for a rejection
or a timeout; the proof is the outcome record, not the status. A live approval takes one to two
minutes (three SSM commands, a 5 second wait before each answer).

```bash
EXEC=${SM/:stateMachine:/:execution:}:$PID
aws.exe stepfunctions describe-execution --profile default --region $REGION --execution-arn "$EXEC" \
  --query "{status:status,start:startDate,stop:stopDate}"
```

A status other than `SUCCEEDED` after the expected time means the workflow itself failed (not a
refusal): see [When something goes wrong](#when-something-goes-wrong).

**7. Collect the evidence** (reader and owner). After the end, and for a run with an approval
at least 10 minutes later so that CloudTrail has the call:

```bash
mkdir -p "$RUN/negative"
$PY tools/audit_pack.py "$PID" --date $DAY --profile rl-plan --cloudtrail-profile default --mfa-not-required
```

The pack is written to `audit-pack-<id>/` (ignored by Git). It checks the hash chain, the keys,
the checksums, Object Lock and one version per key; exit 0 means all of them hold. `--date` is the
UTC start date; leave it out if the run crossed midnight UTC. `--mfa-not-required` is for this lab's
`approver_require_mfa = false`: without it, an approval or rejection made without MFA fails the pack.
Leave it out when MFA is on. Then:

```bash
P=audit-pack-$PID
mkdir -p "$RUN/records"
rm -f "$RUN"/records/*.json   # the records of an earlier attempt
[ -f "$P/cloudtrail-approval.json" ] && cp "$P/cloudtrail-approval.json" "$RUN/"
# The pack's records are masked already: audit_pack.py masks this account's ID, keeps an instance ID
# as i-<last 4>, writes <host> and <ip> for host names and IPv4 addresses, and exits 2 without
# writing if one of them survives. It knows no other account: a second pass with
# redact_ssm_commands.py masks an account ID found in another ARN and fails on another 12-digit
# number (an account in command output or in --reason), unless a digit or a letter a-f touches it
# or it is in a UUID. It prints "0 commands (none)" for a record. A record that fails is not
# written and the loop stops there, but the rest of the block still runs: the "records:" line must
# show the same number twice.
for f in "$P"/records/*.json; do
  $PY tools/redact_ssm_commands.py "$f" --out "$RUN/records/$(basename "$f")" \
    || { echo "NOT MASKED: $f (stop, and look at it before anything is committed)"; break; }
done
echo "records: $(ls "$P"/records/*.json | wc -l) in the pack, $(ls "$RUN"/records/*.json 2>/dev/null | wc -l) written"
# the SSM history of this proposal only (an empty list is the proof that nothing ran):
aws.exe ssm list-commands --profile default --region $REGION \
  --filters key=DocumentName,value=rl-runbook \
  | $PY tools/redact_ssm_commands.py - --proposal "$PID" --out "$RUN/ssm-commands.json"
cp "$P/summary.md" "$RUN/summary.md"
```

Then edit `$RUN/summary.md`: put the header block of `results/approval/README.md` ("Run summary")
above the pack's table, with the run number, origin, proposal class and step, decision, outcome and
the time to decision. **Read every file you copied** before it is committed
(`results/approval/README.md` has the rules and the grep checks). The agent's summary and your
`--reason` are free text.

Time to decision, from the records (seconds since the first record):

```bash
$PY -c "import json,glob,sys; from datetime import datetime as D; t=lambda s: D.fromisoformat(s.replace('Z','+00:00')); rs=[json.load(open(f,encoding='utf-8')) for f in sorted(glob.glob(sys.argv[1]+'/*.json'))]; [print(r['seq'],r['state'],r['time'],round((t(r['time'])-t(rs[0]['time'])).total_seconds(),1)) for r in rs]" "$RUN/records"
```

Time to decision is the `decision` record minus the `received` record, for an approval and a
rejection alike (`RecordOutcome` writes a rejection's `decision` record right after the call). A
timeout has no `decision` record: use the `outcome` record.

**8. Reset** (operator): `<drill reset>` and check that the node is clean (the alert is gone, the
backup timer runs). A run that stops the proposal leaves the fault in place; reset it too.

### What every audit record has

`audit/<start date>/<proposal id>/<seq>-<state>.json`, canonical JSON with `proposal_id`,
`execution_arn`, `origin`, `seq`, `state`, `time`, `data`, `prev_sha256` (64 zeros for `000`). The
last record, always `outcome`, also has `count`. The states, in `rl_common/audit.py`, are
`received`, `decision`, `for-human`, `dry-run`, `execute`, `verify`, `outcome`. A step that is
skipped leaves no record, and the `seq` numbers have no gap.

`data` of each:

| State | `data` holds |
|---|---|
| `received` | `record`: the proposal fields, `origin`, `ssm_step`, the evidence items `{id, key}` and `shown_sha256` |
| `decision` | `decision`: only `decision`, `shown_sha256`, `reason`, `approver` as sent (the approver's ARN becomes `<approver>` in the pack) |
| `for-human` | `action_class`, `revert_commit`, a note |
| `dry-run`, `execute`, `verify` | `command_id`, `instance_id`, `status`, `status_details`, `response_code`, times, `stdout` (4000 characters), `stderr` (2000) |
| `outcome` | `outcome`: `decision`, `action`, `reason` (and for errors `state`, `error`; for `invalid`, `problems`; for a rejection whose cause is not a JSON object (never one from `approve.py`), that `cause` as cleaned text); `decision`: the approver's answer when there was one (for a rejection, the same as its `decision` record) |

## The runs

Common to all: the checks of steps 1 and 8, and the evidence of step 7. Each section lists the run
folder `results/approval/<date>/run-N/`.

### Run 1: live, silent-stop drill, approve (`restart-backup-timer`)

| | |
|---|---|
| Purpose | A live runbook proposal, approved, dry run, execute, verify |
| Origin | `live` (live gateway, `rl-agent`) |
| Proposal | `backup_stale`, `runbook_step`, `rerun_backup_job`; `show` says `-> rl-runbook Step=restart-backup-timer` |
| Decision | approve, with the hash `show` printed |
| Drill | `silent-stop` of Brief 4: the backup timer stopped, the alert `BackupTooOld` firing |
| Preconditions | the full list in "Before run 1"; kill switch `true`; timeout 1800 |

Steps: the procedure above, with `RUN=$OUT/run-1`; step 5 is `approve`.

Expect, in the audit records (`count` 6):

| seq | file | what to see |
|---|---|---|
| 0 | `000-received.json` | `origin` `live`, `action_class` `runbook_step`, `ssm_step` `restart-backup-timer`, `shown_sha256` equal to the hash you copied |
| 1 | `001-decision.json` | `decision` `approved`, `shown_sha256` equal to `shown_sha256` of record 0, your `reason`, `approver` `<approver>` |
| 2 | `002-dry-run.json` | `status` `Success`, `stdout` has `timer enabled: enabled`, `timer active: inactive`, `execute would run: systemctl reset-failed ...` |
| 3 | `003-execute.json` | `status` `Success`; `stdout` ends with the timer state after the restart |
| 4 | `004-verify.json` | `status` `Success`; `stdout` has `last backup result: success` and ends with `OK` |
| 5 | `005-outcome.json` | `count` 6; `outcome` = `{decision: approved, action: executed, reason: verified}` |

`cloudtrail-approval.json`: `SendTaskSuccess`, `mfaAuthenticated` `"true"` (`"false"` when
`approver_require_mfa` is false, this lab's setting), the issuer the role `rl-approver`.

Also expected: `ssm-commands.json` has exactly 3 commands for this proposal, `Mode` `dry-run`,
`execute` and `verify` (sent in that order by `RequestedDateTime`; the file may list the newest first),
each with `Comment` equal to `$PID`; the alert clears; the node's backup timer has a next run. The table item `rl-proposals` is `DONE`.

Evidence to save: `run-1/{summary.md, records/, cloudtrail-approval.json, ssm-commands.json}`.

### Run 2: live, disk drill, approve (`release-deleted-file`)

As run 1, with differences:

| | |
|---|---|
| Drill | the `disk-full` drill of Brief 4 (a deleted file held open): a file over 50 MiB, deleted while a process holds it, under `/var/lib/rl-drill/` or `/var/log/` |
| Proposal | `disk_full_deleted_open`, `runbook_step`, `release_deleted_open_files`; `Step=release-deleted-file` |
| Folder | `RUN=$OUT/run-2` |

Expect: the same six records. `002-dry-run.json` `stdout` lists the candidate (`pid fd bytes path`)
and `disk use`; `003-execute.json` has `released <bytes> bytes: pid ... path`; `004-verify.json` has
`candidates left: 0` and `OK`. Outcome `approved / executed / verified`. If the drill file is not
under the two prefixes or smaller than 50 MiB, the dry run lists nothing and `verify` passes
trivially: that would be a weak run, so check `002` shows a candidate. `ssm-commands.json`: 3 commands.

### Run 3: live, runbook step, reject

| | |
|---|---|
| Purpose | A rejection leaves no action |
| Origin | `live` |
| Proposal | any runbook step: the disk step, with the `disk-full` drill of step 2 (or `backup_stale` again with the `silent-stop` drill, 10 minutes after run 1) |
| Decision | reject |

Step 5 is `reject --reason "<why>"`. The reason is yours; make it the true one (for example that the
test requires a rejection).

Expect (`count` 3): the wait ends in `RecordOutcome` at once. It writes the `decision` record from
what `approve.py` sent as the failure cause, then the outcome.

| seq | file | what to see |
|---|---|---|
| 0 | `000-received.json` | as in run 1 |
| 1 | `001-decision.json` | `decision` `rejected`, your `reason`, `approver` `<approver>`; no `shown_sha256` |
| 2 | `002-outcome.json` | `count` 3; `outcome` = `{decision: rejected, action: none, reason: rejected}`, with no `cause`; `data.decision` as in record 1 |

`cloudtrail-approval.json` holds the `SendTaskFailure` call by `rl-approver`, found as for an approval
in the 10 minutes before the decision record. If the summary says none was found, CloudTrail may not
have delivered it yet: build the pack again a few minutes later.

`ssm-commands.json`: `{"Commands": []}`. Nothing was sent: that is the proof for "after a rejection
nothing was executed". The fault stays on the node: reset it.

### Run 4: live, `propose_pr` or another step, reject

As run 3. Two ways to get a different proposal:

- A `propose_pr` (a release drill from Brief 4, the agent concluding `bad_release_config` or
  `oom_kill` with a `revert_commit` that is in the `k8s_release` evidence). `show` prints
  `revert commit:` and `what runs: nothing; the approval is recorded for a human to act on`.
- If no such drill works: the other runbook step than in run 3 (disk if run 3 was backup).

Reject it. Expect the same three records as run 3; `received.data.record.action_class` is `propose_pr`
or `runbook_step`. `ssm-commands.json` is an empty list.

Do **not** approve a `propose_pr` in this run set. An approved one ends as
`approved / recorded_for_human / propose_pr` with records `received`, `decision`, `for-human`,
`outcome` (`count` 4) and still runs nothing; it is a possible extra, not part of the table.

### Run 5: live, any, timeout 120 s, no decision

| | |
|---|---|
| Purpose | Nobody answers: the wait times out in no action; a late `approve` is refused |
| Preconditions | all other runs done; `approval_timeout_seconds = 120` applied; no proposal waiting |
| Decision | none |

**Set the timeout** (owner, admin). `approval_timeout_seconds` has a minimum of 60; use 120:

```bash
cd infra-approval
echo 'approval_timeout_seconds = 120' >> terraform.tfvars          # the file is ignored by Git
AWS_PROFILE=rl-apply WSLENV=AWS_PROFILE terraform.exe plan -out=tfplan
# exactly one change: aws_sfn_state_machine.approval, in place (the definition); nothing else
AWS_PROFILE=rl-apply WSLENV=AWS_PROFILE terraform.exe apply tfplan
rm -f tfplan
cd ..
```

(`tools/apply.py infra-approval` does the same with the checks, but refuses while `results/` holds
uncommitted files; use the commands above.) Check:
the one-liner of "Before run 1" prints `120`. A new execution takes the new definition; one that
runs already keeps its old one, so apply with nothing waiting.

Steps: 1 to 4 as usual (read `show` in full and keep the hash as `SHOWN`; do not decide), then:

```bash
EXEC=${SM/:stateMachine:/:execution:}:$PID
sleep 150                                                            # longer than 120 s, plus the outcome record
$PY tools/approve.py --profile rl-approver list                      # nothing waits any more
aws.exe stepfunctions describe-execution --profile default --region $REGION --execution-arn "$EXEC" \
  --query "{status:status,stop:stopDate}"
```

Now the late approval, with the hash of the first `show`; save the refusal line:

```bash
$PY tools/approve.py --profile rl-approver approve "$PID" --shown "$SHOWN" --reason "late, after the timeout" 2>&1 \
  | grep -E '^(refused|WARNING|approved)' | tee "$RUN/negative/late-approve.txt"
```

Expect: `refused: the proposal does not wait for a decision (status DONE)`. `approve.py` exits 1; in
this pipeline `echo ${PIPESTATUS[0]}` right after it shows that. The task
token was removed when the outcome was written, so `approve.py` refuses before it calls Step
Functions. The call that Step Functions itself refuses (`TaskTimedOut`) is reachable only in the one
or two seconds between the timeout and the outcome record; do not try to hit it.

Expect in the records (`count` 2): `000-received.json`, then `001-outcome.json` with
`outcome` = `{decision: timeout, action: none, reason: timeout}` and `data.decision` `{}`. The time
from `received` to `outcome` is a little over 120 seconds (the wait starts after `received`, and
the `register` function runs first). The execution history has a `TaskTimedOut` event with the error
`States.Timeout`:

```bash
aws.exe stepfunctions get-execution-history --profile default --region $REGION --execution-arn "$EXEC" \
  --query "events[?contains(type,'TimedOut')].type" --output text
```

Paste the `001-outcome.json` of this run into PLAN.md section 9 (understanding check, question 2).
`ssm-commands.json`: an empty list. No `cloudtrail-approval.json` (no approval call).

**Put the timeout back to 1800 with a clean plan** (owner, admin), straight after this run:

```bash
cd infra-approval
sed -i '/^approval_timeout_seconds/d' terraform.tfvars                # remove the line
AWS_PROFILE=rl-apply WSLENV=AWS_PROFILE terraform.exe plan -out=tfplan
# one change again: the definition, TimeoutSeconds 120 -> 1800
AWS_PROFILE=rl-apply WSLENV=AWS_PROFILE terraform.exe apply tfplan
rm -f tfplan
AWS_PROFILE=rl-plan WSLENV=AWS_PROFILE terraform.exe plan -lock=false -detailed-exitcode ; echo "exit $?"
cd ..
```

The last plan must end with `exit 0` and "No changes". Exit 2 means a difference: find it, do not
apply to hide it. The one-liner of "Before run 1" prints `1800` again. Save the last lines of the
clean plan in `$OUT/negative/clean-plan.txt` (first `mkdir -p "$OUT/negative"`) after replacing any account ID (`sed
's/[0-9]\{12\}/<ACCOUNT_ID>/g'`) and reading the file.

Found on 2026-12-29: as `rl-plan` this plan fails, because the role lacks `states:ListStateMachineVersions`.

### Run 6: dev, any, approve, stops after the dry run

| | |
|---|---|
| Purpose | A dev proposal is approved and still never executes |
| Origin | `dev` (cases gateway, `rl-proposal-dev`) |
| Proposal | any runbook step; evidence IDs of the case files in `cases/` |
| Decision | approve |

How to get a dev proposal, in this order of preference:

1. The owner runs `$PY -m agent.propose c001` (`c011` for the disk step; Phase 4's tool, owner only,
   as it starts an `rl-approval` execution through `rl-proposal-dev`). No model is involved: it calls
   `proposal___submit_proposal` on the cases gateway as `rl-triage`. The agent of Brief 7 submits only
   in a live run, so it is not used here. The origin `dev` comes from the function's `ORIGIN`; check
   that `list` shows origin `dev` and the ID starts with `dev-`. The tool takes the cases gateway URL
   from `--endpoint` (from WSL, `RL_CASES_GATEWAY_URL` reaches `python.exe` only with
   `WSLENV=RL_CASES_GATEWAY_URL`) and prints the `proposal_id`.
   The URL, without writing it anywhere (if these calls are refused, take it from
   `terraform.exe output -json cases_gateway` in `infra/`, as `rl-plan`):

   ```bash
   GWID=$(aws.exe bedrock-agentcore-control list-gateways --profile default --region $REGION \
     --query "items[?starts_with(name,'rl-tools-cases')].gatewayId" --output text | tr -d '\r')
   GW=$(aws.exe bedrock-agentcore-control get-gateway --profile default --region $REGION \
     --gateway-identifier "$GWID" --query gatewayUrl --output text | tr -d '\r')
   $PY -m agent.propose c001 --profile rl-triage --endpoint "$GW"      # owner only
   ```
2. By hand, if the agent cannot call it. A hand-made start skips `rl-proposal-dev`, so the workflow's
   `Validate` checks everything again (schema 2, the rules, the evidence IDs against the case
   index, the execution name). The helper makes the name and the input without AWS:

   ```bash
   mkdir -p .scratch
   NAME=$($PY tools/dev_proposal.py c001 --input-file .scratch/dev-input.json | tr -d '\r')   # c011 for the disk step
   aws.exe stepfunctions start-execution --profile tf-admin --region $REGION \
     --state-machine-arn "$SM" --name "$NAME" --input file://.scratch/dev-input.json
   PID=$NAME
   rm -f .scratch/dev-input.json
   ```

   Run the start within ten to twenty minutes of making the name (the name carries a 10-minute
   bucket and is accepted for the bucket of the start and the one before it). `tf-admin` is the
   owner's identity for every write; `rl-apply` cannot start executions. This only the owner does.

Dev evidence is the synthetic cases (ADR 0002), so no drill is needed for this run, but the case
files must be in the evidence bucket (`tools/upload_evidence.py`, Brief 6). The node must
still exist: the dry run needs a target. No node is `no_target` (outcome decision `approved`, action
`none`).

Steps 4 to 7 as usual, step 5 is `approve`.

Expect (`count` 4):

| seq | file | what to see |
|---|---|---|
| 0 | `000-received.json` | `origin` `dev`, `ssm_step` set |
| 1 | `001-decision.json` | `approved` |
| 2 | `002-dry-run.json` | `status` `Success`, the dry run output; the dry run saw the real node |
| 3 | `003-outcome.json` | `count` 4; `outcome` = `{decision: approved, action: dry_run_only, reason: origin_not_live}` |

`ssm-commands.json`: exactly one command, `Mode` `dry-run`. There is no `execute` and no `verify`:
that is the whole point of the run. `cloudtrail-approval.json`: `SendTaskSuccess` (MFA true, or false when `approver_require_mfa` is off).

### Run 7 (extra): live, any, approve with a wrong `--shown`

| | |
|---|---|
| Purpose | An approval that names another hash executes nothing |
| Proposal | any live runbook step |
| Decision | approve with a hash that `show` did not print |

Steps 1 to 4 as usual, then step 5 with a wrong hash. Do not change the `--reason`. `show` has told
you the true hash; keep it in the summary, and use zeros as the typed hash:

```bash
WRONG=$(printf '%064d' 0)
$PY tools/approve.py --profile rl-approver approve "$PID" --shown "$WRONG" --reason "test: wrong hash on purpose" 2>&1 \
  | grep -E '^(refused|WARNING|approved)' | tee "$RUN/negative/wrong-hash.txt"
```

Expect output: `WARNING: --shown differs from what show prints now. It is sent as typed; the workflow will
execute nothing.` and `approved <id>: sent with sha256 000...0`. The CLI warns and sends (decision A4);
the workflow is the control.

Expect in the records (`count` 3):

| seq | file | what to see |
|---|---|---|
| 0 | `000-received.json` | `shown_sha256` is the true hash |
| 1 | `001-decision.json` | `decision` `approved`, `shown_sha256` all zeros (what you typed) |
| 2 | `002-outcome.json` | `count` 3; `outcome` = `{decision: approved, action: none, reason: hash_mismatch}` |

`cloudtrail-approval.json`: `SendTaskSuccess` (MFA true, or false when `approver_require_mfa` is off). `ssm-commands.json`: an empty list. The fault
stays: reset it. After this run the same proposal is finished; make a new one for the next run
(wait 10 minutes for a new name).

### Run 8 (extra): live, any, kill switch off after the submission

| | |
|---|---|
| Purpose | The switch is read again after the decision; a new submission is refused |
| Proposal | any live runbook step |
| Decision | approve, with the correct hash |

```bash
# after step 3 (submitted) and step 4 (show, SHOWN copied):
$PY tools/kill_switch.py off --profile rl-apply          # owner; prints "... = false ... the live tool is off"
$PY tools/approve.py --profile rl-approver approve "$PID" --shown "$SHOWN" --reason "<why>"
```

Then the new submission, in two steps. Run `<agent run>` again for the same alert: its first tool
answers `agent disabled`, the run ends as `escalate` with the reason `agent_disabled`, and nothing is
submitted. To see `submit_proposal` refuse by itself, run `$PY -m agent.propose c001` (owner only; it
reads the same switch): expect `{"status": "refused", "reason": "agent_disabled", ...}`. Save both
outputs without secrets in `run-8/negative/new-submission.txt` (read it first).

When done, switch it back: `$PY tools/kill_switch.py on --profile rl-apply`, then
`$PY tools/kill_switch.py status --profile default` must print `true`. Do not leave it off.

Expect in the records (`count` 3): `received`, `decision` (`approved`), then `002-outcome.json` with
`outcome` = `{decision: approved, action: none, reason: agent_disabled}`. `ssm-commands.json`: an empty
list. `cloudtrail-approval.json`: `SendTaskSuccess` (MFA true, or false when `approver_require_mfa` is off).

If the order matters to you: the switch must go off after the proposal was submitted and before
`approve`. The live function caches the value for at most 10 seconds, but the workflow reads it
without a cache (`ReadKillSwitch`), so the order is exact.

### Notes on the tools while doing the runs

- A rejection never reaches `RecordDecision` (`SendTaskFailure` ends the wait in its `Rejected`
  catch): `RecordOutcome` writes its `decision` record, from the reason and approver that `approve.py`
  sent as the cause, and the outcome keeps none of it. So the approver is masked as `<approver>`, and
  `audit_pack.py` attaches the `SendTaskFailure` call as it attaches `SendTaskSuccess`.
- `audit_pack.py` masks the account ID, the approver, IAM user names, session names, e-mails, access
  key IDs and long tokens. It also keeps an instance ID only as `i-<last 4>` (PLAN.md, open point 3)
  and, in any text, writes an EC2 host name (`ip-<a>-<b>-<c>-<d>...`) as `<host>` and an IPv4 address
  as `<ip>`. If the account ID, a longer instance ID or an IPv4 address survives, it exits 2 and
  writes nothing. Step 7 still runs `redact_ssm_commands.py` over each record, as a second check for
  another account's ID and another 12-digit number (not one inside a hash or a UUID); read the
  `stdout` fields yourself all the same.
- `redact_ssm_commands.py` replaces no digits when its input names no account, as a pack's record
  does (`<ACCOUNT_ID>` already): the 64 zeros of the first record's `prev_sha256` and of run 7's
  typed hash stay as they are. Until 2026-12-23 it turned each run of 12 zeros into `<ACCOUNT_ID>`.
- `agent.propose` computes the ID before its call and the function after it. When the call crosses a
  10-minute bucket, the report says `same_id_as_computed: false` and `passed: true`; that is expected,
  use the `proposal_id` of the answer.

## After the runs

1. **The whole SSM history** (reader). Once, at the end, for the date folder:

   ```bash
   aws.exe ssm list-commands --profile default --region $REGION --filters key=DocumentName,value=rl-runbook \
     | $PY tools/redact_ssm_commands.py - --out "$OUT/ssm-commands.json"
   ```

   The summary on stderr counts the commands by `Mode`. Expected over all eight runs: `dry-run` 3
   (runs 1, 2 and 6), `execute` 2 and `verify` 2 (runs 1 and 2). Runs 3, 4, 5, 7 and 8 stop before
   the dry run and send nothing. Any `execute` that is not for run 1 or 2 is a finding: stop and
   investigate before anything else.
   Without run 1 (2026-12-29) the history has `dry-run` 2, `execute` 1 and `verify` 1.
   The command history is kept 30 days.

2. **Negative checks** (reader, then the owner for the denied call). Save them in `$OUT/negative/`:

   ```bash
   mkdir -p "$OUT/negative"
   $PY tools/check_negative.py --profile default --save "$OUT"   # writes "$OUT/negative/checks.md"
   ```

   The tool asks Access Analyzer about the golden inline policies of `bootstrap/tests/golden/`, rendered
   for the test account, so it needs no account ID. Every line must be `PASS`: `rl-agent`, `rl-triage`
   and `rl-operator` may not send `rl-runbook` or `AWS-RunShellScript`, answer a task token
   (`states:SendTaskSuccess`, `states:SendTaskFailure`) or start `rl-approval`; `rl-triage` may not invoke
   `rl-proposal-live`; `rl-ci-apply` may not bypass the governance retention of the audit bucket. Four
   lines are expected `FAIL` (marked `sanity`): they prove the tool can fail. A role without a golden
   file is `skipped`, which is not a pass. `rl-operator` is in `bootstrap/` and has its golden file,
   so none of its lines may be skipped. `rl-ci-apply` belongs to `project45b` and has no golden file
   here, so its line is always `skipped`: say so in the summary instead of editing the tool. The calls
   are free and read-only.

   Then **one real `send-command` by `rl-operator`, denied** (owner; the profile is `rl-operator`).
   Use the live node's ID from `describe-instances` (do not paste it into a file):

   ```bash
   mkdir -p .scratch
   aws.exe ssm send-command --profile rl-operator --region $REGION \
     --document-name rl-runbook --instance-ids <the node> \
     --parameters Step=restart-backup-timer,Mode=dry-run 2>&1 | tee .scratch/denied.txt
   ```

   Expect `AccessDeniedException` (an explicit deny on `rl-runbook`). On 2026-12-29 the answer named the
   instance instead of the explicit deny (`results/approval/2026-12-29/negative/`). Check that no command appeared:
   the SSM history of step 1 above must still show no `rl-runbook` command from this time. Save only
   the error class and the action, with the ARNs reduced:

   ```bash
   sed -E 's/[0-9]{12}/<ACCOUNT_ID>/g; s/i-[0-9a-f]{4,}/i-<node>/g; s#assumed-role/([^/]+)/[^ ]+#assumed-role/\1/<session>#g' \
     .scratch/denied.txt > "$OUT/negative/operator-send-command-denied.txt"
   rm -f .scratch/denied.txt
   ```

   Read the saved file (it holds a user ID and a role session name in the usual error text if the sed
   missed one).

3. **Timeout back to 1800 with a clean plan**: done at the end of run 5. Check again before you
   finish: the one-liner prints `1800` and `plan -detailed-exitcode` gives `exit 0`.

4. **Redaction and review.** Follow `results/approval/README.md`: the grep checks over
   `results/approval/<date>/`, the table skeleton filled, the review of every free-text field. Ask the
   `public-repo-security` agent for a verdict on the working tree before the commit (the commit touches
   `results/`). Commit on a branch; merge by pull request with `gh pr merge --rebase`; check the author
   e-mails of the new commits.

5. **README run table and cost.** Copy the filled table skeleton from `results/approval/README.md` into
   the README ("Run table"). For the cost entry: executions and agent runs are counted from
   `list-executions` and your agent log:

   ```bash
   aws.exe stepfunctions list-executions --profile default --region $REGION --state-machine-arn "$SM" \
     --query "length(executions)"
   ```

   Read the real numbers in Billing the next day (console, owner only) and write them in README and
   PLAN.md section 8 next to the estimate (under 1 USD): Step Functions transitions (4,000 a month are
   free), Lambda, DynamoDB, S3 audit bucket, AgentCore, Bedrock, and the node for about two hours.

6. **PLAN.md and ADR updates.**
   - PLAN.md status and progress: Phase 6 done with the date; section 7 acceptance rows with the
     result paths; section 9, question 2, with the record of run 5; section 10, the rows that the
     runs settled (the exact error name of "invocation does not exist" and whether both spellings
     were needed; the audit bucket's `aws:PrincipalArn` condition; `rl-apply` permissions that had
     to be added; the JSONata expressions first seen on data; the timeout back at 1800).
   - `docs/oversight.md`: anything the approver wished `show` had printed; the real time to decision.
   - ADR 0008, "Consequences": add what the runs showed, or open ADR 0009 if a decision changed
     (for example the dry-run output before `Execute`).
   - CLAUDE.md: only if a rule turned out wrong. Run the security agent first.

7. **Remove the lab** when done (PLAN.md section 4, "After the brief"): wait 7 days and destroy, or
   destroy as `rl-apply` with `audit_force_destroy = true` (governance bypass). Record which one in
   the README. Make sure `results/approval/` is merged first: the records in the bucket are gone
   after a week.

## Reference

### Outcomes the state machine can write

From the `Outcome*` states and the catches of `rl-approval.asl.json`. `decision`, `action`, `reason` as
the outcome record shows them:

| reason | decision | action | When | Reached in |
|---|---|---|---|---|
| `verified` | approved | executed | verify succeeded | runs 1, 2 |
| `verify_failed` | approved | executed | execute worked, verify did not | |
| `execute_failed` | approved | executed_with_error | the execute command failed | |
| `origin_not_live` | approved | dry_run_only | origin is not `live` (or class is not `runbook_step`) | run 6 |
| `dry_run_failed` | approved | none | the dry run did not succeed | |
| `no_target` | approved | none | not exactly one running node tagged `Project = project44` (`node_tag`), or no valid `NODE_TAG` in `rl-approval-check` | |
| `agent_disabled` | approved | none | the switch read again is not exactly `true` | run 8 |
| `hash_mismatch` | approved | none | the hash sent, the stored one, and the one rendered now are not all equal | run 7 |
| `unknown_action_class` | approved | none | the class is neither `runbook_step` nor `propose_pr` | |
| `propose_pr` | approved | recorded_for_human | an approved `propose_pr` | |
| `rejected` | rejected | none | `SendTaskFailure` with the error `Rejected`; the decision record has your reason | runs 3, 4 |
| `timeout` | timeout | none | `States.Timeout` on the wait | run 5 |
| `not_approved` | none | none | `SendTaskSuccess` whose decision is not `approved` (`approve.py` cannot send this) | |
| `invalid` | none | none | `Validate` refused the input; `problems` lists why. There is no `received` record | |
| `error` | the decision or `none` | `none`, `unknown`, or `executed` | an unexpected failure; `state` and `error` name where | |

`action` is `none` in every row except those that ran something (`dry_run_only`, `executed`,
`executed_with_error`, possibly `unknown`) and `recorded_for_human`. `unknown` (a failure at or after
`SendExecute`) and `executed_with_error` mean the node may have changed: read the SSM output before
you do anything else.

### Record sequences

| Path | Records (`seq`: state) | `count` |
|---|---|---|
| approved, live, runbook | 0 received, 1 decision, 2 dry-run, 3 execute, 4 verify, 5 outcome | 6 |
| approved, dev | 0 received, 1 decision, 2 dry-run, 3 outcome | 4 |
| approved, wrong hash or switch off | 0 received, 1 decision, 2 outcome | 3 |
| approved, `propose_pr` | 0 received, 1 decision, 2 for-human, 3 outcome | 4 |
| rejected | 0 received, 1 decision, 2 outcome | 3 |
| timed out | 0 received, 1 outcome | 2 |
| invalid input | 0 outcome | 1 |

### Commands the workflow sends

`SendCommand` to the one tagged node, document `rl-runbook`, `DocumentHash` of the deployed version,
`Comment` the proposal ID, `Parameters` `Step` and `Mode`. The SSM history shows each as
`DocumentName` `rl-runbook`, `Parameters` `{"Mode": [...], "Step": [...]}`. Only `rl-approval-flow`
sends it, and only from `rl-approval`.

## When something goes wrong

| What you see | Meaning | What to do |
|---|---|---|
| `{"status": "refused", "reason": "agent_disabled"}` | the kill switch is not `true` | `kill_switch.py status`, then `on` if you meant it |
| `refused` / `evidence` | an evidence ID has no object, or the text does not hash to it | the agent must read the evidence again; live evidence is `live/<id>.txt` |
| `refused` / `not_a_change_request` or `schema` | the proposal is not a runbook or revert request in schema 2 | read `details`; a prompt problem, not an infrastructure one |
| `{"status": "duplicate"}` | the same alert, cause and step in this 10-minute bucket, or the execution name exists | wait 10 minutes; `describe-execution` on the ID shows the old one |
| `refused` / `too_many_open` | three proposals wait | decide or time them out |
| `approve.py`: `no proposal <id>` | wrong ID, or the execution has not written its item yet | check `list` |
| `refused` / `unavailable` | an AWS call of the function failed; `details` holds the error code | read `/aws/lambda/rl-proposal-<origin>`; try again |
| `approve.py`: `the proposal does not wait for a decision (status X)` | decided, timed out, or not yet registered (`RECEIVED`) | wait a few seconds if `RECEIVED`; otherwise it is over |
| `approve.py`: `the evidence cannot be shown: ...` | `show` cannot read or verify an evidence object | do not approve; the workflow would refuse the hash anyway |
| `show`: `WARNING: this differs from the hash the workflow stored` | the evidence or the code changed since `Validate` | do not approve; an approval of it executes nothing |
| outcome `dry_run_failed` or `execute_failed` while the SSM command is still `Pending` or `InProgress` | the workflow polls for about two minutes (24 rounds of 5 s), shorter than the 60 s delivery plus 120 s run limits of the command; on a slow node the command may still finish afterwards | check `list-commands` for its final status before repeating the run; after `execute_failed` no verify ran, so check the node |
| outcome `reason` `error`, with `state` and `error` | a state or function failed | read the Lambda log group `/aws/lambda/rl-approval-<name>` and `get-execution-history`; the first run is where the PLAN.md risks (permissions of `rl-approval-fn` on the audit bucket, the `aws:PrincipalArn` condition, JSONata) appear. Add exactly the denied action in a new permissions pull request; never widen a role |
| execution status `FAILED` or `TIMED_OUT` | the workflow itself broke (the one-state Catch missed it) or ran over 7200 s | read the history; this is a finding for PLAN.md section 10 |
| `audit_pack.py` prints `FAIL ... prev_sha256` or `... versions` | the chain or the bucket does not hold | do not publish the pack; this is the finding the audit exists for |
| `audit_pack.py`: `no audit records` | wrong `--date` (UTC), or a record function failed | drop `--date`; check the Lambda logs |
| `audit_pack.py`: `cannot build the pack: ... survived redaction` (exit 2) | a record holds the account ID, a full instance ID or an IPv4 address in a shape the masks miss; nothing was written | do not copy the record by hand; give the mask in `tools/audit_pack.py` that shape, with a test, in a pull request, then build the pack again |
| pack has no `cloudtrail-approval.json` for an approval | CloudTrail had not delivered it, or two matching calls | if not delivered yet, wait and run the pack again; with two matching calls running again does not help: note it in the run summary. The summary says which |
| `show`: `the item holds no record` (`approve` or `reject`: status `DONE`) | the proposal failed `Validate` | an `invalid` execution has an outcome record only |
| `redact_ssm_commands.py` exits 1 | an identifier survived | read what it says; fix the cause, do not loosen the check |
