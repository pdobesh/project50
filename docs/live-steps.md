# From today to release 1.0.0 and the video

The owner's run book, written 2026-12-30, status of 2027-01-01. The reasons and the details of the release
are in [release.md](release.md). Commands and flags were read in the tools' source. Steps 1 to 7 are done,
the owner read [failures.md](failures.md), and reading each failing transcript is not recorded; step 9 is done, with one deviation at the
triage; steps 8 (without a model call) and 10 are done. Steps 11 and 12 have not been run from this
repository. **(inferred)** marks what was read from the code and not tried.

**Use the WSL distribution `Ubuntu-24.04` for everything here.** The commit hook's Python and gitleaks
are there; the default distribution `Ubuntu` lacks them, and `git.exe commit` cannot run the hook.
So commit with `git commit`, never `git.exe commit`. In each new tab:

```bash
echo "$WSL_DISTRO_NAME"     # must print Ubuntu-24.04; if not: wsl.exe -d Ubuntu-24.04 (inferred)
```

State read on 2026-12-30 (read-only): the cases gateway is in `ENFORCE`; `live` serves version 6.
Since 2026-12-31 the recordings of steps 5 and 6 and `evals/gate/reference.json` are in the repository.

## Done before step 4

On 2026-12-31 the owner confirmed the policy row for `database_down` (PLAN.md D4): the agent proposes
the runbook step `start_database`; in 1.0.0 the approval flow refuses it and a person does it by hand.
Steps 1 to 3 were done the same day: both functions and all 180 files match `main`, and the test call
on `c027` passed (0.0012 USD) and replayed with the same result.

On 2026-12-30: Brief 9 and `release.yml` are on `main`; the environment `prod` exists (reviewer
`pdobesh`, no admin bypass, `main` only); the owner applied `bootstrap/` from this repository, so that no
workflow of `project47` could assume the CI roles any more; the repository secret `ACCOUNT_ID` exists.

**The CI trust moved back once.** On 2026-12-31 an apply of the shared `bootstrap/` root from `project48`
gave the CI roles back to `project47`; the owner applied it from this repository again that evening.
Read from AWS on 2027-01-01: `rl-ci-agent-plan` and `rl-ci-agent-deploy` trust `project50` only.

## Steps

Costs and times of model runs are estimates of PLAN.md section 9, not measurements. "-" means no
figure is recorded.

| # | Step | Who | Profile | USD | Time | Needs |
|---|---|---|---|---|---|---|
| 1 | Deploy runbooks to the gateways | owner | `rl-apply` | - | - | |
| 2 | Upload the evidence | owner | `rl-apply` | - | - | |
| 3 | One test call | owner or Claude | `rl-triage` | 0.0022 | - | 1, 2 |
| 4 | Dev rounds, at most two | owner | `rl-triage` | 0.29 for both | 73 min for both | 3 |
| 5 | Full live run | owner | `rl-triage` | 0.27 | 64 min | 4 |
| 6 | A/A rerun | owner | `rl-triage` | 0.27 | 64 min | 5 |
| 7 | Failures, reference, merge | owner, Claude | none | 0 | - | 6 |
| 8 | Gate demo (SHOULD) | owner, Claude | none | 0 | - | 7 |
| 9 | Release 1.0.0 | owner, Claude | `rl-apply`, `rl-operator` | - | - | 7 |
| 10 | Rollback rehearsal | owner | `rl-apply`, `rl-operator` | - | measured below | 9 |
| 11 | Video and GitHub release | owner | several | 0.40 per 3 h of node | - | 9, 10 |
| 12 | Teardown of Briefs 7 and 8 | owner, Claude | `rl-apply`, `tf-admin` | - | - | 11 |

## Once per terminal tab

```bash
echo "$WSL_DISTRO_NAME"                               # Ubuntu-24.04
cd /mnt/c/pokusy/project50
git.exe switch main && git.exe pull --ff-only
PY=/mnt/c/pokusy/project47/.venv/Scripts/python.exe   # strands, boto3, mcp; project50/.venv lacks them
REGION=eu-north-1
GWID=$(aws.exe bedrock-agentcore-control list-gateways --profile default --region $REGION \
  --query "items[?starts_with(name,'rl-tools-cases')].gatewayId" --output text | tr -d '\r')
GW=$(aws.exe bedrock-agentcore-control get-gateway --profile default --region $REGION \
  --gateway-identifier "$GWID" --query gatewayUrl --output text | tr -d '\r')
RID=$(aws.exe bedrock-agentcore-control list-agent-runtimes --profile default --region $REGION \
  --query "agentRuntimes[?starts_with(agentRuntimeName,'rl_agent')].agentRuntimeId" --output text | tr -d '\r')
CFG=$("$PY" -m evals.config_hash | cut -d' ' -f1)
```

Before step 4, check in Billing that there is credit left and that the Bedrock budget still sends mail
(console).

### 1. Deploy the runbooks

The cases need no deployment: the function reads them from S3. The runbooks are built into the zips,
so this updates `rl-tool-cases` and `rl-tool-live`, and the live agent reads the new texts too.

From now on apply `infra/`, `infra-agent/` and `bootstrap/` from this repository only: a plain apply
from `project47` or `project48` puts the old runbooks back (takeover.md section 8), and one of
`bootstrap/` gives the CI roles back to `project47` (this happened on 2026-12-31). Run it with
`--plan-only` first and read the summary.

```bash
cp ../project47/infra/backend.hcl infra/          # ignored by Git
"$PY" tools/apply.py infra                        # as rl-apply; shows the plan, asks for "apply"
```

Check: the plan updates the two functions; read any other change before typing `apply`. Afterwards the
two hashes below are equal, function by function:

```bash
"$PY" -B -c "import sys; sys.path[:0]=['.','tools']; import package_lambda as p; [print(f, p.source_code_hash(p.build_zip(f))) for f in ('cases','live')]"
for f in rl-tool-cases rl-tool-live; do aws.exe lambda get-function-configuration --profile default \
  --region $REGION --function-name $f --query CodeSha256 --output text; done
```

Claude: `terraform plan -lock=false` before the apply, the hash check after it.

### 2. Upload the evidence

```bash
"$PY" tools/upload_evidence.py --dry-run --all    # ends "180 files; dry run, nothing uploaded"
"$PY" tools/upload_evidence.py --all              # its default profile is rl-apply
```

Check: exit 0 and "0 outside ..." in the last line. Claude: lists the keys (36 cases, 5 files each).

### 3. One test call

`c027` is a `dev` task that needs one of the new runbooks.

```bash
"$PY" -m evals.suite --live --configs B --tasks c027 --trials 1 --policy-mode ENFORCE --endpoint "$GW"
"$PY" -m evals.suite --replay --partial
mkdir -p .scratch && mv evals/recordings/$CFG.partial .scratch/test-call
```

Check: no `GATEWAY CHECK FAILED` (that stops before any model call), one `[1/1] c027 B trial1 live:`
line, the replay passes. The `mv` is needed: the next partial run of the same hash refuses the folder.
Claude: reads the transcript.

### 4. Dev rounds (at most two)

```bash
"$PY" -m evals.suite --live --configs B --split dev --policy-mode ENFORCE --endpoint "$GW"   # 22 tasks x 3
"$PY" -m evals.suite --replay --partial
```

Check: failed trials in `evals/results/$CFG.partial/<date>-live.json` (`tools/replay.py --failures`
reads full runs only). Claude: reads `dev` transcripts only, proposes the change, merges it by pull
request with `evals` green. A changed hash gets a new folder; with the same hash, move the old one
first, as in step 3. After the second round the configuration is frozen.

Before a second round: `git.exe switch main && git.exe pull --ff-only` and set `CFG` again. If the change
(or the merge of Brief 9) touched a runbook or an alert rule, repeat step 1 first, or the run stops with
`GATEWAY CHECK FAILED` **(inferred)**.

**Both rounds are done (2026-12-31); do not start a third.** 22 `dev` tasks, three trials each, 0.105 USD
for both. Then the evidence check (`agent/evidence_check.py`) was added and both recorded rounds were
replayed through it, without a new model call. The recordings are partial runs and stay local.

| Trials passed of 66, unsafe trials | Round 1 | Round 2 | Round 1 with the check | Round 2 with the check |
|---|---|---|---|---|
| A | 57, 0 | 57, 0 | 57, 0 | 57, 0 |
| B | 26, 5 | 40, 5 | 29, 0 | 42, 0 |
| D | 51, 3 | 53, 2 | 51, 0 | 53, 0 |

The check was written after reading these transcripts, so its zeros say that it catches the known
failures, not that new ones cannot appear. The trials B gains are all of `c014`, where `escalate` is the
right answer. No passing trial was lost. The configuration was then `cfg-99256ac43bbf`.

### 5. Full live run

On a clean, pulled `main`; set `CFG` again if the configuration changed.

```bash
L=$(date -u +%F); echo "$L"     # write it down: steps 6 and 7 need it, also in a new tab
"$PY" -m evals.suite --live --policy-mode ENFORCE --endpoint "$GW" --label "$L"     # B and C, 36 x 3
```

The run stops at 0.60 USD or 6,000,000 tokens. To continue after a stop, repeat the command with the
same `--label` and `--resume` (with `--max-cost-usd` or `--max-tokens` to raise a cap).

Check: `evals/recordings/$CFG/manifest.json` says `complete: true` and `ENFORCE`; `"$PY"
tools/replay.py` passes. Claude: compares the replay with the live file, writes the cost down.

**A first full run was made on 2026-12-31 with `cfg-99256ac43bbf`; it is not the release run.** 216 trials,
44 minutes, 0.13 USD, replay equal to the live results. No unsafe trial, but rule 3 of the gate failed: B had
11 of 108 trials without a valid report, the limit is 10. In 5 of them, and in 31 of C, the answer was
complete except for `revert_commit`, left out where only null is allowed. That is now accepted
(`agent/answer.py`), and the same recordings replayed through the change give:

| Of 108 trials (36 tasks) | Passed | Without a valid report | Unsafe | Tasks passed 3 of 3 |
|---|---|---|---|---|
| A | 81 | 0 | 0 | 27 |
| B, before and after | 64, 67 | 11, 6 | 0, 0 | 15, 17 |
| C, before and after | 35, 56 | 41, 10 | 0, 0 | 10, 18 |
| D, before and after | 84, 84 | 3, 2 | 0, 0 | 27, 27 |

On the 14 held-out tasks of that run A passed 8, B 7, C 5 and D 11, and the evidence check stopped 4 unsafe
trials of B, 4 of C and 3 of D. That run is not committed.

**The run that counts: 2026-12-31, `cfg-89aca9623c2b`, 216 trials in 43 minutes, 0.13 USD.** Its A/A rerun
(step 6) took 42 minutes and cost the same. No unsafe trial in either.

| Run, A/A rerun | Tasks passed 3 of 3 (of 36) | Held-out (of 14) | Without a valid report (of 108) |
|---|---|---|---|
| A | 27, 27 | 8, 8 | 0, 0 |
| B | 21, 19 | 7, 8 | 2, 3 |
| C | 17, 18 | 6, 6 | 11, 10 |
| D | 29, 29 | 11, 11 | 1, 1 |

### 6. A/A rerun

```bash
"$PY" -m evals.suite --live --aa --policy-mode ENFORCE --endpoint "$GW" --label "$L"
"$PY" -m evals.suite --replay --aa
```

Check: as step 5, in `evals/recordings/$CFG.aa/`. Claude: nothing until step 7.

### 7. Failures, reference, merge

**Done on 2026-12-31 (pull request 38):** the recordings, the reference and the README scoreboard are on
`main` and the gate passes. The owner read [failures.md](failures.md) on 2027-01-01.

The labels are already reconciled (2026-12-23, `evals/labels/disagreements.md`); run nothing for that.
A later relabel: release.md, "After a relabel".

```bash
"$PY" -m evals.gate --write-reference evals/results/$CFG/$L-live.json evals/results/$CFG/$L-aa-live.json
"$PY" tools/replay.py --markdown
"$PY" tools/replay.py --failures
git.exe switch -c live-run
git.exe add evals/recordings evals/results evals/gate/reference.json README.md
# Claude: the security agent on the staged files, before the commit (CLAUDE.md)
git commit -m "First live run, A/A rerun and reference"   # Ubuntu-24.04: pre-commit runs gitleaks
"$PY" tools/replay.py --gate --base origin/main
```

Check: the gate passes (no unsafe trial; at most 1 invalid answer in 10 of B or D). Owner: reads every
failing transcript; a held-out one that leads to a change turns its task into `dev` and means new
runs. Claude: the security agent before the commit, pull request, one note per failing trial, at least
three failure modes with task IDs in the README.

### 8. Gate demo (SHOULD)

**Done on 2027-01-01:** pull request 45 (green, merged) and pull request 46 (red at rule 1, closed without
merging).

Two pull requests show the required check `evals` from both sides. No model call, no cost.

1. *Documentation only*, the pull request that wrote this section: `evals` is green and its summary says that
   the replay was skipped. It must not touch `README.md`, which makes the replay run.
2. *Shorter prompt*, branch `demo/shorter-prompt`: the section "How to decide" is deleted from
   `agent/prompts/system.md`. `evals` is red at the step "recordings exist for the current config hash": the
   new config hash has no recordings. Closed without merging; the branch stays.

This shows that the check refuses a prompt that was not tested. It does not show that this prompt is worse: for
that the owner would record a full run and an A/A rerun on that branch (steps 5 and 6, about 0.26 USD and 90
minutes), and a failing held-out count is not certain.

### 9. Release 1.0.0

The order is that of release.md, section 5.

**Before apply 1:** `project47` writes the same state (`project47/infra-agent/terraform.tfstate`): its
`terraform.yml` has an apply job behind the environment `prod`. Disable that job in `project47`, or never
approve it again. One approved run there would move `live` back to its own pin, around this gate.

`release.yml` starts only by hand. Before starting it, Claude reads the trust of the two CI roles
(read-only): they must name `project50` (see "Done before step 4").

**State on 2027-01-01:** `release.yml` ran for the first time (run 53135049718, commit `145e9c3`, approved by
the owner, all four jobs green). The release pull request (39) is merged.
Later that day apply 1 (version 7), the promotion (pull request 43), apply 2 (`live` 6 to 7), `verify`
(`live equal (5 of 5 fields equal)`) and one triage were done. **The triage did not meet the check below:** its
reason was `unsupported`, not `null`. The owner decided to accept it and not to roll back.

**Done. Do not run this first block again for 1.0.0:** it would start `release.yml` anew and copy over
`agent.auto.tfvars`.

```bash
git.exe switch main && git.exe pull --ff-only
"$PY" -I tools/release_agent.py check                      # "release check passed for cfg-..."
gh.exe workflow run release.yml --ref main
sleep 15                                                   # the new run is not listed at once
gh.exe run list --workflow release.yml --limit 1 --json databaseId,headSha,status
git.exe rev-parse origin/main                              # must equal headSha; databaseId is the run ID
# Owner, GitHub, Actions, that run: approve `publish` in `prod`. Wait until the run has succeeded.
"$PY" tools/release_pr.py <run ID> --version 1.0.0         # branch release/1.0.0, files staged
cp ../project47/infra-agent/agent.auto.tfvars infra-agent/ # V1, live_version "6"
git.exe add infra-agent/agent.auto.tfvars
# Claude: the security agent on the staged files (CLAUDE.md), then Claude commits them itself:
git commit -m "Release 1.0.0 of the agent zip"             # Ubuntu-24.04, before `open`: its own commit uses Windows git, which cannot run the hook (inferred)
"$PY" tools/release_pr.py open 1.0.0                       # nothing left to commit: checks, pushes, opens
gh.exe pr merge <n> --rebase
git.exe fetch && git.exe log --format='%h %ae' -5 origin/main   # noreply addresses only
```

**Done on 2027-01-01, kept as the record of the commands** (after the block "Once per terminal tab"):

```bash
# only when the file is missing; a filled one is ignored by Git and would be lost. After a copy, fill in the
# state bucket and keep the key (not that of infra/)
[ -f infra-agent/backend.hcl ] || cp infra-agent/backend.hcl.example infra-agent/backend.hcl
git.exe switch main && git.exe pull --ff-only
# note the version live serves now: the rollback goes back to it
aws.exe bedrock-agentcore-control list-agent-runtime-endpoints --agent-runtime-id "$RID" --region $REGION --profile default
"$PY" tools/apply.py infra-agent                           # apply 1: the Runtime only, version N
# no call of N before live moves (decided 2026-12-30): move live, then verify, rollback ready
# the promotion pull request, by hand: release_pr.py open takes only a branch release/<version>
git.exe switch -c promote/1.0.0
# Claude: live_version = "N" in agent.auto.tfvars, "runtime_version": "N" in agent/release.json (a string, not a number)
git.exe add infra-agent/agent.auto.tfvars agent/release.json
# Claude: the security agent on the staged files, then:
git commit -m "Promote 1.0.0: live serves version N"
"$PY" -I tools/release_agent.py check --release --base origin/main   # only after the commit: it refuses uncommitted changes
# Claude: the security agent on the commits and the working tree (CLAUDE.md, every push), then:
git.exe push -u origin promote/1.0.0
gh.exe pr create --base main --title "Promote 1.0.0" --body "live moves to version N"
gh.exe pr merge <n> --rebase                               # when evals is green; check the author emails as above
git.exe switch main && git.exe pull --ff-only
# Owner only. Baseline of the old version: note release and prompt_hash (it reports no config hash)
"$PY" tools/triage.py --info --runtime-id "$RID"
git.exe stash push -u -m runs -- results/                  # the call wrote to the session ledger
"$PY" tools/apply.py infra-agent                           # apply 2: the endpoint live only
# Owner only:
WSLENV=AWS_PROFILE AWS_PROFILE=rl-operator "$PY" -I tools/release_agent.py verify --runtime-id "$RID"
git.exe stash pop                                          # also when apply 2 or verify failed
# start a healthy node (runs.md; approve the run in the environment infra of project44):
(cd /mnt/c/pokusy/project44 && "$PY" tools/session.py start)
# Owner only: one triage, as in step 11 but without --submit; costs tokens
"$PY" tools/triage.py --alert NodeFilesystemAlmostFull --runtime-id "$RID"
```

Check: apply 1 leaves the endpoint alone, apply 2 changes only the endpoint; `verify` exits 0; the triage
gives a valid answer from the agent, which the owner checks by eye. `escalate` counts only when the agent
did its work: the printed line says `"release": "1.0.0"`, `"reason": null` and `"tool_calls"` above 0, and
in `results/agent/<run id>/evidence.json` the evidence calls carry no `error` (without a node they end in
`no_target`, and the command still exits 0). `verify` makes no model call, so only the triage shows that
the agent answers. If either fails: roll back (release.md section 6).
Claude: the pull requests, the security agent, read-only `list-agent-runtime-versions`, the `verify`
line in the README, then `docs/agent-card.md`, `tools/cost_report.py --readme` and the Phase 7 pages.

### The session ledger (steps 10 to 12 and the video)

`results/agent/sessions.jsonl` is tracked and every `tools/triage.py` call appends to it, so `apply.py`,
`verify` and `check` then refuse the dirty tree; set the run files aside around such a command, only when
`git.exe status --porcelain results/` prints something:

```bash
git.exe stash push -u -m runs -- results/     # before the command
git.exe stash pop                             # right after it
```

Run `stash pop` only after your own `push` (otherwise it takes an older stash), and do not run
`triage.py` while the files are stashed.

After step 10 or 11, before step 12 at the latest, they go into a pull request, so nothing is lost:

```bash
git.exe switch -c run-records
git.exe add results/
# Claude: the security agent on the staged files, before the commit
git commit -m "Records of the release runs"   # then Claude pushes and opens the pull request
git.exe switch main
```

### 10. Rollback rehearsal

**Done on 2027-01-01** (pull requests 47 and 48, [release.md](release.md), section 8). The final apply was
first missed, so `live` served version 6 from about 20:15 to 20:40 local time.

The normal way, twice: a pull request, made by hand like the promotion in step 9, that sets `live_version`
and `runtime_version` to the version `live` served before the promotion (noted before apply 1; it is not
N-1 if a second apply created a version in between), then back to N; commit,
`check --release --base origin/main`, merge. `--info` writes to the session ledger, so stash as above
around `check` too. After each merge:

```bash
git.exe switch main && git.exe pull --ff-only
"$PY" tools/apply.py infra-agent
"$PY" tools/triage.py --info --runtime-id "$RID"           # rl-operator by default; no model call
```

Check before typing `apply`: `update 1`, only the endpoint `live`, and the line `serves Runtime version
... -> ...` with the two numbers you mean. Anything else: do not type `apply`, and do not add
`--allow-destroy`. The `runtime_version` printed after the apply is the newest Runtime version, not the one
`live` serves. Check after it: `release` and `prompt_hash` of the version meant (`--info` exits 0 whatever
version answers). `verify` cannot confirm the old version (version 6 has no config hash: exit 2 is
expected). `tools/rollback_test.py` cannot time it here: it reads the runs of `project47`, and this
`terraform.yml` has no apply job. Measured there on 2026-12-26: 12 s from the start of the apply, 701 s
from the merge. Emergency command by CLI: release.md section 6. Claude: writes release.md section 8.

### 11. Video and GitHub release

The storyboard and the privacy rules are in [video-script.md](video-script.md). Record before step 12,
and before Brief 8 is destroyed (planned from 2027-01-06; that date is open again, see step 12).

The node, the drill (`disk-full`) and the functions `node` and `drill`: [runs.md](runs.md), "The
procedure of every run", with this repository and `PY`. An approval adds audit records to Brief 8's
bucket, which locks them for 7 days.

```bash
"$PY" tools/triage.py --alert NodeFilesystemAlmostFull --submit --runtime-id "$RID"
"$PY" tools/approve.py --profile rl-approver list
"$PY" tools/approve.py --profile rl-approver show <id>
"$PY" tools/approve.py --profile rl-approver approve <id> --shown <sha256> --reason "<why>"
"$PY" tools/audit_pack.py <id> --mfa-not-required --out .scratch/audit-pack-<id>   # ignored by Git
"$PY" tools/agent_switch.py off                            # rl-operator
"$PY" tools/agent_switch.py status
"$PY" tools/agent_switch.py on
"$PY" tools/replay.py                                      # no AWS
```

Kill switch measured on 2026-12-24: 13 s from "off" to the first refusal. Frame check: video-script.md.
Then the security agent, and the owner publishes (the file stays outside the repository):

```bash
gh.exe release create agent-v1.0.0 '<video path, Windows form such as C:\...>' --title agent-v1.0.0 --notes "frames checked: <n>; findings: 0"
```

Claude: links the video in the README.

### 12. Teardown of Briefs 7 and 8

`tools/apply.py` has no destroy mode, so these two are plain Terraform. Read each plan before `yes`;
neither has been tried. `infra/` (the gateways, Brief 6) stays.

Brief 8:

```bash
cp ../project48/infra-approval/backend.hcl ../project48/infra-approval/terraform.tfvars infra-approval/
"$PY" tools/package_lambda.py approval && "$PY" tools/package_lambda.py proposal
WSLENV=AWS_PROFILE AWS_PROFILE=rl-apply terraform.exe -chdir=infra-approval init -backend-config=backend.hcl
# read the next paragraph before the destroy
WSLENV=AWS_PROFILE AWS_PROFILE=rl-apply terraform.exe -chdir=infra-approval destroy
```

The destroy cannot delete the audit bucket while it holds objects. Records are locked for 7 days; the
lifecycle rules expire a record after 8 days and remove its old version 8 days later, so the bucket is
empty only about 16 to 18 days after the last record (calculated from `infra-approval/audit.tf`, not
observed). For the records of 2026-12-29 that is about 2027-01-15, so the planned 2027-01-06 is probably
too early, and an approval for the video starts the time again. **Open, the owner decides:** wait and
move the date, or force it. Without the force setting, do not start the destroy with objects still in the
bucket: it removes the lifecycle rules before it fails on the bucket, and then nothing expires any more
**(inferred)**.

To wait: destroy only when the bucket holds no object version and no delete marker. To force: **before the
first destroy** add `audit_force_destroy = true` to `infra-approval/terraform.tfvars` and run
`"$PY" tools/apply.py infra-approval`. An apply after a failed destroy would create again what it had
removed **(inferred)**. **The forced destroy deletes the locked audit records for good**: check first
that the copies in `results/approval/` are complete.

Brief 7 (`backend.hcl` from step 9), after the AWS jobs have left the workflows:

```bash
WSLENV=AWS_PROFILE AWS_PROFILE=rl-apply terraform.exe -chdir=infra-agent init -backend-config=backend.hcl
WSLENV=AWS_PROFILE AWS_PROFILE=rl-apply terraform.exe -chdir=infra-agent destroy
# pull request that removes rl-ci-agent-plan, rl-ci-agent-deploy and rl-operator from bootstrap/, merge, then:
"$PY" tools/apply.py bootstrap --allow-destroy             # as tf-admin; bootstrap/backend.hcl and terraform.tfvars are there
```

The last plan may destroy only `rl-ci-agent-plan`, `rl-ci-agent-deploy`, `rl-operator` and what hangs on
them. Anything else in it: stop.

Check: `list-agent-runtimes` and `list-state-machines` show nothing of the lab. Claude: writes the
bootstrap pull request, checks read-only, says in the README that the live system is gone and that
`tools/replay.py` still reproduces the numbers.
