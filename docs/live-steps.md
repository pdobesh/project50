# From today to release 1.0.0 and the video

The owner's run book, written 2026-12-30. The reasons and the details of the release are in
[release.md](release.md). Commands and flags were read in the tools' source; the owner-only ones have
not been run from this repository. **(inferred)** marks what was read from the code and not tried.

**Use the WSL distribution `Ubuntu-24.04` for everything here.** The commit hook's Python and gitleaks
are there; the default distribution `Ubuntu` lacks them, and `git.exe commit` cannot run the hook.
So commit with `git commit`, never `git.exe commit`. In each new tab:

```bash
echo "$WSL_DISTRO_NAME"     # must print Ubuntu-24.04; if not: wsl.exe -d Ubuntu-24.04 (inferred)
```

State read on 2026-12-30 (read-only): the deployed `rl-tool-cases` and `rl-tool-live` differ from this
tree; the evidence bucket holds cases `c001` to `c015` of 36; the cases gateway is in `ENFORCE`;
`live` serves version 6; there are no recordings and no `evals/gate/reference.json`.

## Missing before some steps can run

| ID | What is missing | Blocks |
|---|---|---|
| M1 | Brief 9 is not on `main`. It changes the config hash or the task set, so merge it before step 4. Decide by then whether the `database_down` policy row (PLAN.md D4) is confirmed. | 4 to 9, attack scene |
| M3 | The environment `prod` exists since 2026-12-30 (reviewer `pdobesh`, no admin bypass, `main` only). Open, in this order: the `release.yml` pull request; the `bootstrap/` pull request and its apply (below); the repository secret `ACCOUNT_ID`. | 9 |
| M4 | The Runtime reports the config hash (`RL_CONFIG_HASH`) only from the release pull request of 2026-12-30 on. Build the zip of 1.0.0 after it is merged. | 9 |

**M3, after both pull requests are merged** (owner; set `PY` as in "Once per terminal tab"). This apply
moves the trust of the CI roles away from `project47` to this repository: no workflow of `project47`
can assume them afterwards **(inferred)**. Read the `--plan-only` summary before the apply; a destroy or
a replace means stop.

```bash
git.exe switch main && git.exe pull --ff-only
cp ../project48/bootstrap/backend.hcl ../project48/bootstrap/terraform.tfvars bootstrap/   # ignored by Git
"$PY" tools/apply.py bootstrap --plan-only     # as tf-admin
"$PY" tools/apply.py bootstrap                 # asks for "apply"
gh.exe secret set ACCOUNT_ID                   # asks for the value (inferred); never on the command line
```

## Steps

Costs and times of model runs are estimates of PLAN.md section 9, not measurements. "-" means no
figure is recorded.

| # | Step | Who | Profile | USD | Time | Needs |
|---|---|---|---|---|---|---|
| 1 | Deploy runbooks to the gateways | owner | `rl-apply` | - | - | |
| 2 | Upload the evidence | owner | `rl-apply` | - | - | |
| 3 | One test call | owner or Claude | `rl-triage` | 0.0022 | - | 1, 2 |
| 4 | Dev rounds, at most two | owner | `rl-triage` | 0.29 for both | 73 min for both | 3, M1 |
| 5 | Full live run | owner | `rl-triage` | 0.27 | 64 min | 4 |
| 6 | A/A rerun | owner | `rl-triage` | 0.27 | 64 min | 5 |
| 7 | Failures, reference, merge | owner, Claude | none | 0 | - | 6 |
| 8 | Gate demo (SHOULD) | owner, Claude | `rl-triage` | 0.55 | 128 min | 7 |
| 9 | Release 1.0.0 | owner, Claude | `rl-apply`, `rl-operator` | - | - | 7, M3, M4 |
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
`bootstrap/` would give the CI roles back to `project47` **(inferred)**. Run it with `--plan-only` first
and read the summary.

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

### 6. A/A rerun

```bash
"$PY" -m evals.suite --live --aa --policy-mode ENFORCE --endpoint "$GW" --label "$L"
"$PY" -m evals.suite --replay --aa
```

Check: as step 5, in `evals/recordings/$CFG.aa/`. Claude: nothing until step 7.

### 7. Failures, reference, merge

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

PLAN.md says "remove the instruction to look for the confirming signal", but
`agent/prompts/system.md` has no such sentence. Choose another weakening without reading held-out
transcripts; a failing held-out count is not guaranteed.

1. Claude: branch `gate-demo`, one edit of `system.md`, pull request. `evals` fails: no recordings.
2. Owner, on that branch: the commands of steps 5 and 6 (new `CFG`, new `L`).
3. Claude: runs `"$PY" tools/replay.py --markdown`, commits the recordings and `README.md` (security
   agent first) and pushes. `evals` fails on the held-out count; without the new README it also fails
   on the scoreboard **(inferred)**. Close without merging, keep the branch.
4. Claude: a documentation-only pull request, where `evals` passes and says the replay was skipped.
   Link both runs in the README with their summary lines.

### 9. Release 1.0.0 (blocked by M3 and M4)

The order once they are solved (release.md section 5).

**Before apply 1:** `project47` writes the same state (`project47/infra-agent/terraform.tfstate`): its
`terraform.yml` has an apply job behind the environment `prod`. Disable that job in `project47`, or never
approve it again. One approved run there would move `live` back to its own pin, around this gate.

`release.yml` starts only by hand (read in its pull request's file, not run).

```bash
git.exe switch main && git.exe pull --ff-only
"$PY" -I tools/release_agent.py check                      # "release check passed for cfg-..."
gh.exe workflow run release.yml --ref main
gh.exe run list --workflow release.yml --limit 1 --json databaseId,headSha,status
git.exe rev-parse origin/main                              # must equal headSha; databaseId is the run ID
# Owner, GitHub, Actions, that run: approve `publish` in `prod`. Wait until the run has succeeded.
"$PY" tools/release_pr.py <run ID> --version 1.0.0         # branch release/1.0.0, files staged
cp ../project47/infra-agent/agent.auto.tfvars infra-agent/ # V1, live_version "6"
git.exe add infra-agent/agent.auto.tfvars
# Claude: the security agent on the staged files, before the commit (CLAUDE.md), then:
git commit -m "Release 1.0.0 of the agent zip"             # all staged files; Ubuntu-24.04
"$PY" tools/release_pr.py open 1.0.0                       # nothing left to commit: checks, pushes, opens
gh.exe pr merge <n> --rebase
git.exe fetch && git.exe log --format='%h %ae' -5 origin/main   # noreply addresses only

cp infra-agent/backend.hcl.example infra-agent/backend.hcl # first time; fill in the state bucket
git.exe switch main && git.exe pull --ff-only
"$PY" tools/apply.py infra-agent                           # apply 1: the Runtime only, version N
# no call of N before live moves (decided 2026-12-30): move live, then verify, rollback ready
# pull request promote/1.0.0: live_version = "N" and "runtime_version": "N" in agent/release.json
"$PY" -I tools/release_agent.py check --release --base origin/main
# merge the pull request, then: git.exe switch main && git.exe pull --ff-only
"$PY" tools/apply.py infra-agent                           # apply 2: the endpoint live only
WSLENV=AWS_PROFILE AWS_PROFILE=rl-operator "$PY" -I tools/release_agent.py verify --runtime-id "$RID"
```

Check: apply 1 leaves the endpoint alone, apply 2 changes only the endpoint; `verify` exits 0.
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

After step 10 or 11, before step 12 at the latest, they go into a pull request, so nothing is lost:

```bash
git.exe switch -c run-records
git.exe add results/
# Claude: the security agent on the staged files, before the commit
git commit -m "Records of the release runs"   # then Claude pushes and opens the pull request
git.exe switch main
```

### 10. Rollback rehearsal

The normal way, twice: a pull request that sets `live_version` and `runtime_version` to N-1 (then back
to N), `check --release`, merge. After each merge (stash as above when `results/` has changes):

```bash
git.exe switch main && git.exe pull --ff-only
"$PY" tools/apply.py infra-agent
"$PY" tools/triage.py --info --runtime-id "$RID"           # rl-operator by default; no model call
```

Check: `release` and `prompt_hash` of the version meant. `verify` cannot confirm N-1 (version 6 has no
config hash). `tools/rollback_test.py` cannot time it here: it reads the runs of `project47`, and this
`terraform.yml` has no apply job. Measured there on 2026-12-26: 12 s from the start of the apply, 701 s
from the merge. Emergency command by CLI: release.md section 6. Claude: writes release.md section 8.

### 11. Video and GitHub release

The storyboard and the privacy rules are in [video-script.md](video-script.md). The attack scene needs
M1. Record before step 12, and before Brief 8 is destroyed (planned from 2027-01-06).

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

The destroy cannot delete the audit bucket while it holds objects: records are locked for 7 days, and
the lifecycle rules remove them only some days later. Either wait for that, or **before the first
destroy** add `audit_force_destroy = true` to `infra-approval/terraform.tfvars` and run
`"$PY" tools/apply.py infra-approval`. An apply after a failed destroy would create again what it had
removed **(inferred)**. **The forced destroy deletes the locked audit records for good**: check first
that the copies in `results/approval/` are complete.

Brief 7 (`backend.hcl` from step 9), after the AWS jobs have left the workflows:

```bash
WSLENV=AWS_PROFILE AWS_PROFILE=rl-apply terraform.exe -chdir=infra-agent init -backend-config=backend.hcl
WSLENV=AWS_PROFILE AWS_PROFILE=rl-apply terraform.exe -chdir=infra-agent destroy
# pull request that removes rl-ci-agent-plan, rl-ci-agent-deploy and rl-operator from bootstrap/, merge, then:
"$PY" tools/apply.py bootstrap --allow-destroy             # as tf-admin; the two files of M3 are there
```

The last plan may destroy only `rl-ci-agent-plan`, `rl-ci-agent-deploy`, `rl-operator` and what hangs on
them. Anything else in it: stop.

Check: `list-agent-runtimes` and `list-state-machines` show nothing of the lab. Claude: writes the
bootstrap pull request, checks read-only, says in the README that the live system is gone and that
`tools/replay.py` still reproduces the numbers.
