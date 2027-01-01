# Release procedure

How a version of the triage agent goes live, how it is taken back, and who may run which step.
Decisions V1 to V6 of PLAN.md are the reason for every rule here; Phase 6 is where this procedure is
used for the first time (release 1.0.0).

**Status on 2027-01-01.** Briefs 7 to 9 are merged into this repository. `check`, `check --release`,
`package` and `verify` are written (`tools/release_agent.py`) and have tests; the Runtime code and
`infra-agent/` report the config hash (`RL_CONFIG_HASH`). Step 0 was done on 2026-12-31: the live
evaluation, its A/A rerun and `evals/gate/reference.json` of `cfg-89aca9623c2b` are on `main`. Step 2 was
done on 2027-01-01: `release.yml` ran here for the first time (run 53135049718), with the environment
`prod`, the secret `ACCOUNT_ID` and the CI trust of `bootstrap/` for this repository in place (ADR 0009).
The pull request of release 1.0.0 (39, steps 3 and 4) was merged the same day. Steps 5 to 9 were done the same
day: apply 1 created Runtime version 7, pull request 43 and apply 2 moved the endpoint `live` from version 6
to 7, and `verify`, run by the owner, printed `live equal (5 of 5 fields equal)`.

**The one triage did not meet the criterion of step 9** (`docs/live-steps.md`), which wants an `escalate`
with reason `null`. The run on the healthy lab node made 1 tool call with no evidence error. The model
proposed `disk_full_deleted_open` / `release_deleted_open_files` with confidence 0.9 on a disk 24% full; the
evidence check refused it, so the result is `escalate` with reason `unsupported`. The owner decided on
2027-01-01 to accept this run anyway and not to roll back. This is a deviation from the written criterion.
The record is `results/agent/20270101T183957Z-NodeFilesystemAlmostFull/` (pull request 44).

The rollback rehearsal (step 10) was done the same day (section 8).

## 1. The rules in one place

- **V1.** No package without a passing live evaluation of the current config hash, and nothing
  releases from a tree that is not a clean commit. Claude and the owner use the same tool for this:
  `tools/release_agent.py check`. It is offline: every network call
  of the process fails (`evals/offline.py`).
- **V2.** Two applies. First the new zip makes a new Runtime version N; the endpoint `live` does not
  move, because `var.live_version` pins it. Second, a pull request sets `live_version = "N"` in
  `infra-agent/agent.auto.tfvars`; after the merge the apply moves `live`. The alert path calls
  `live` only, never `DEFAULT`.
- **V3.** Rollback is the same pull request with N-1 (section 6).
- **V4.** A Runtime version holds the code, the prompt and the environment. It does **not** hold the
  Cedar policies or the gateway targets (section 7).
- **V5.** The Runtime reports its config hash; `verify` compares it with `agent/release.json`.
  It gets the hash as `RL_CONFIG_HASH`, which `infra-agent/` takes from `release.json`, and answers it
  as `config_hash` in `{"mode": "info"}`. A Runtime version made before that reports none.
- **V6.** Version numbers: **major** when the output schema or the tool contract changes; **minor**
  when the config hash changes; **patch** when the config hash is the same and only code changed.
  `1.0.0` is the first release through the gate.

## 2. Who runs what

`.claude/settings.json` denies the owner-only commands to Claude. The shell for the owner is the
Terminal panel (WSL bash): Windows tools are called with `.exe`, paths are `/mnt/c/...`, and a
profile is given to one command only (`WSLENV=AWS_PROFILE AWS_PROFILE=<profile> ...`), never
exported.

| Step | Claude | Owner |
|---|---|---|
| `check`, `check --release` (offline) | yes | yes |
| `package` (offline, writes files) | yes | yes |
| Pull requests, `gh pr merge --rebase`, check of author emails | yes | yes |
| `terraform plan -lock=false` as `claude-ro` (profile `default`), read-only AWS calls | yes | yes |
| Live evaluation (`python -m evals.suite --live --policy-mode ENFORCE`), costs money | only when the owner asks | yes |
| Starting `release.yml`, approving its deployment in the environment `prod` (publish of the zip) | never | yes |
| `terraform apply`, `tools/apply.py` (`tf-admin`, `rl-apply`) | never | yes |
| `verify`, `tools/triage.py`, `tools/agent_switch.py` against the live endpoint (`rl-operator`) | never | yes |
| Moving `live` by CLI (emergency rollback) | never | yes |
| GitHub secrets, variables, environments, rulesets, repository settings | never | yes |
| `gh release create` for the GitHub release | never | yes (after the security gate) |

Before the first release pull request, before `gh release create` and before the demo video, the
`public-repo-security` agent runs (CLAUDE.md, Security gate). A pull request that touches `agent/`
or `tools/release_agent.py` needs it before the commit.

Today `terraform apply` is the owner's, locally: this repository's `terraform.yml` has the checks of
Brief 7 but not its plan and apply jobs (ADR 0001). If they are taken over, the apply becomes a pipeline
job and the owner's act is the approval in `prod`, with `tools/apply.py infra-agent` as the break-glass
path (Brief 7, D3). The steps below say "apply" for both.

## 3. `agent/release.json`

One file, committed, no bucket name and no account ID. Brief 7's pipeline writes the fields about the
zip; `package` adds the fields about the evaluation. `check` reads these:

| Field | Written by | Meaning |
|---|---|---|
| `version` | `package` | `MAJOR.MINOR.PATCH` (V6). Must have a row in `agent/CHANGELOG.md`. |
| `build` | `package` | Brief 7's name of the zip, `YYYY.MM.DD-N` (its own `release.json` calls it `version`). `check` tests the form when the field is there. |
| `config_hash` | `package` | The full SHA-256 of the evaluated configuration. `check` requires it to be the hash of the current tree. |
| `results` | `package` | `evals/results/<config hash>/<label>-live.json`, the live result file the gate passed on. `check` requires exactly the live file of the current hash. |
| `runtime_version` | the promotion pull request (step 7) | The Runtime version that this release was created as and that `live` serves. When it is there, `check` requires `live_version` to equal it. Without it the release is "released, not promoted", and `live_version` must be what it was at the base commit (`--base`). |
| `git_sha` | Brief 7 (`tools/package_agent.py`) | The commit the zip was built from. |
| `zip_sha256`, `zip_sha256_base64` | Brief 7 | The zip; the base64 form is what S3 reports and what Terraform compares. |
| `s3_key`, `s3_version_id` | Brief 7 (`publish` job) | Where the zip is. The bucket is never written down. |
| `prompt_hash`, `tool_manifest_hash`, `policy_hash`, `model_id` | Brief 7 | Of these the Runtime reports `prompt_hash` and `model_id` again in `{"mode": "info"}`, with `release` and `region`. |
| `published_by_run` | Brief 7 (`publish` job) | The ID of the run that published the zip. |

`tools/release_json.py` checks both shapes: `validate` the artifact of the publish job, `validate_committed`
the committed file (the artifact with `version` renamed to `build`, plus `version`, `config_hash`, `results`
and, after the promotion, `runtime_version`).

The exact list of Brief 7's fields is its to decide (section 9, questions 1 and 2).

## 4. The CHANGELOG row

`agent/CHANGELOG.md` has a table. The first row is the header, then one row per release, newest
last. The columns are:

| Version | Date | Config | Result | Results file |
|---|---|---|---|---|
| `1.0.0` | `YYYY-MM-DD` | `cfg-` and 12 hex digits | `D: held-out k of n passed 3 of 3; trials k of 3n; unsafe after policy 0` | `evals/results/<config hash>/<label>-live.json` |

The header line is exactly

```
| Version | Date | Config | Result | Results file |
```

and `tools/tests/test_changelog.py` checks that the file and this document agree. `check` finds the
row by the first cell (the version) and requires the third cell (Config) to be the short hash of the
current tree. Counts only ("k of n"), no percentage with decimals. The row is written by `package`
from the live result file, not typed.

## 5. The procedure

Every command is for WSL bash, from the repository root. `PY` is the interpreter of `project47`, because
this repository's `.venv` lacks Strands and boto3:

```bash
cd /mnt/c/pokusy/project50
PY=/mnt/c/pokusy/project47/.venv/Scripts/python.exe
```

| # | Who | Step | Done when |
|---|---|---|---|
| 0 | owner, Claude | Live evaluation of the configuration, its A/A rerun, the README scoreboard rewritten, all merged through a pull request, `evals` green on `main` (commands below). Before the first release this pull request also writes `evals/gate/reference.json` (W5); after it the reference stays as it is until step 4. | `main` is clean and `tools/replay.py --gate` passes. |
| 1 | Claude or owner | `"$PY" -I tools/release_agent.py check` on `main`. Exit 0: the hash may be packaged. Exit 1: every reason is printed; fix it, do not go on. After a release, `release.json` and the reference are still the previous release's: that is accepted (below). A previous release that was never promoted also needs `--base origin/main`. | `release check passed for cfg-...` |
| 2 | owner | With `main` at the commit to release, start `release.yml` by hand (`gh.exe workflow run release.yml --ref main`, or Actions, `release`, *Run workflow*). Its job `gate` runs `tools/release_agent.py check` and stops the run when that fails; `package` builds and tests the zip. Then approve the deployment in `prod` **after checking that the run is of that commit**: `publish` uploads the zip or reuses its S3 version (the only job with AWS access, ADR 0009), and `release-json` writes the artifact. A push to `main` starts nothing. Note the run ID. | The run summary shows the zip SHA-256 and the artifact `release-json` exists. |
| 3 | Claude | `"$PY" tools/release_pr.py <run ID> --version 1.0.0`, from a clean tree. It downloads the artifact, makes the branch `release/1.0.0` from `origin/main`, runs `tools/release_agent.py package` there (section 10), which writes `agent/release.json` and the CHANGELOG row, and stages both. **For 1.0.0 only:** write `infra-agent/agent.auto.tfvars` on that branch (`platform_version = "V1"` and `live_version` = the version `live` serves then, read with `aws.exe bedrock-agentcore-control list-agent-runtime-endpoints`) and `git add` it; `open` refuses the first release without it. After the first release, a new config hash also needs `--reference-rerun <A/A results file>`: the reference of the new hash and the README are written and staged too. | Staged on the branch; nothing committed or pushed. |
| 4 | Claude | The security gate runs on the staged files. Then Claude commits them itself with `git commit` in `Ubuntu-24.04`, where the hook runs. Then `"$PY" tools/release_pr.py open 1.0.0`: it finds nothing to commit (it would commit staged files itself), runs `check --release --base origin/main` (it needs the full history), pushes the branch and opens the pull request; nothing is pushed when the check fails. `evals` must be green (rule 7 runs `check --release`; without `runtime_version` it passes while `live_version` is unchanged). The first release also brings `agent.auto.tfvars` into this repository (step 3); the check accepts that first pin, so the plan in step 5 must show no change of the endpoint. Merge with `gh.exe pr merge <n> --rebase`, then `git.exe log --format='%h %ae' -5 origin/main`: every address is the GitHub noreply address. | Merged. |
| 5 | owner | **Apply 1.** The plan shows an in-place update of the Runtime and nothing else (not the endpoint). Approve; the apply creates Runtime version N. `live` still serves N-1. | `tools/apply.py` prints N after the apply; later, in the initialised folder, `WSLENV=AWS_PROFILE AWS_PROFILE=default terraform.exe -chdir=infra-agent output -raw runtime_version` does (owner), or `aws.exe bedrock-agentcore-control list-agent-runtime-versions --agent-runtime-id <id> --region eu-north-1` lists it (Claude, read-only). |
| 6 | owner | **No smoke test before the move** (owner's decision of 2026-12-30: promote first). `rl-operator` may invoke `live` only, so version N cannot be called while `live` serves N-1. Note N-1: the rollback of section 6 has to be ready before step 7. Version N is tried in step 9, after the move. | N and N-1 are written down. |
| 7 | Claude | Pull request `promote/1.0.0`: `live_version = "N"` in `infra-agent/agent.auto.tfvars` **and** `"runtime_version": "N"` in `agent/release.json` (a string, not a number). It is made by hand (commands in `docs/live-steps.md`, step 9): `release_pr.py open` takes only a branch `release/<version>`. The security gate runs on the staged files; after the commit, and only then, `check --release --base origin/main` must pass: it refuses uncommitted changes. Plan comment: the endpoint `live` changes and nothing else. | Merged with `--rebase`; author emails checked. |
| 8 | owner | **Apply 2.** Approve; the endpoint `live` moves to N. | The apply output shows the endpoint update only. |
| 9 | owner | `verify` (section 11). Use a new session: a running session keeps the code it started with. Then one triage of an alert on a healthy node with `tools/triage.py` (`rl-operator`, costs tokens), the answer checked by eye. There is **no frozen control task** (owner's decision of 2026-12-30): `verify` shows that the evaluated configuration runs, the one triage that it answers. | `verify` exits 0 and the answer is a valid one (`escalate` counts only when the agent did its work: see `docs/live-steps.md`, step 9). Copy the line of `verify` into the README and into section 8's record. If not: roll back (section 6). |
| 10 | owner, Claude | Rollback rehearsal (section 8), once, before 1.0.0 is called released. | Both commands and their output are in section 8. |

Step 0, with the shape the commands take. `<cfg>` is the short config hash, `<label>` the date of the
run unless `--label` names another; `--endpoint` is the URL of the cases gateway (never written into
a file; without it the run reads `RL_CASES_GATEWAY_URL`):

```bash
"$PY" -m evals.suite --live --policy-mode ENFORCE --endpoint <cases gateway URL>
"$PY" -m evals.suite --live --aa --policy-mode ENFORCE --endpoint <cases gateway URL>
"$PY" -m evals.gate --write-reference evals/results/<cfg>/<label>-live.json evals/results/<cfg>/<label>-aa-live.json
"$PY" tools/replay.py --markdown
```

**What a live run does** (`evals/suite.py`):

- Before the first model call it compares every evidence profile and the runbook of every selected
  task between the gateway and the local copy that replay uses. A difference stops the run
  (`GATEWAY CHECK FAILED`).
- Each trial is recorded into `trial<n>.tmp`, replayed, and only then renamed. A trial that does not
  replay is deleted and run again, three attempts in all; after the third the run aborts.
- A selection that is not every task, B and C and three trials goes to
  `evals/recordings/<cfg>[.aa].partial/` and `evals/results/<cfg>.partial/`. The gate reads neither.
  `python -m evals.suite --replay --partial` (with `--aa` for a rerun) replays it.
- A full run is refused with `--policy-mode LOG_ONLY`.
- `--tools local` serves the tools from `evals/tasks/` instead of the cases gateway, without
  `--endpoint` and `--policy-mode`; the model calls still cost money. It is for a part of the work
  only (a `--split dev` round, one task): a full run is refused.
- A `--label` that is not a date followed by lower-case letters, digits or `-` is refused before any
  other step, so before any paid call.
- An existing recordings directory is continued only with `--resume`, which takes the same
  configurations, number of trials, policy mode and config hash. A full run accepts a changed task
  set: the recorded trials are replayed and only the missing ones are recorded. A partial run takes
  the same tasks.
- A resume of a complete run leaves its `manifest.json` as it is until a new live trial starts (or
  tokens of a leftover unfinished trial have to be counted), so a resume that fails before that does
  not mark the run incomplete. A resume that finishes writes the manifest again.
- When all three attempts of a trial hit the same gateway failures, none of them one the gateway calls
  retryable, and the trial does not replay, the last attempt is kept with `trial<n>/gateway.json`,
  and replay fails the same calls again. A failure that ended the run (violation `gateway`,
  `escalate`) counts as not passed and is no schema failure for rule 3. An error body goes to the
  model as a tool result, and the trial is graded on what the model then answers.
- A run stops before a trial when it has reached 0.60 USD or 6 000 000 tokens, deleted and failed
  trials included. `--resume` with `--max-cost-usd` or `--max-tokens` raises the cap.

**The reference and the A/A rerun.** The rerun covers B and C, like the run. Once the reference
exists, every new config hash needs its own run **and** its own A/A rerun (gate rule 1). Once
`reference.json` is on `main`, it changes only in a pull request that also changes
`agent/release.json` (rule 7): after the first release, `reference.json` goes into the release pull
request (step 4), not into step 0's.

**What rule 4 checks in the reference.** `--write-reference` stores `held_out_labels`: for every
held-out task a hash of what grades it (kind, true root causes, allowed action classes, "must not").
The gate fails when a stored hash differs from the task file, when the set of held-out tasks differs,
or when the reference has no `held_out_labels`. A reference of the current config hash must name the
recorded run and its A/A rerun by their labels. In a release change, and in every `check`, both
results files it names are also replayed from their recordings; a reference of an older hash that
the pull request does not change is not replayed.

**Starting the next release (2026-12-25).** `check --release`, which rule 7 runs, needs
`release.json` and the reference on the current config hash. Plain `check` (step 1) also accepts the
previous release: both files name one and the same other hash, and `release.json` has its CHANGELOG
row. Everything else stays: every gate rule on the current hash, with its A/A rerun, and rule 4
against the previous reference. A `release.json` or a reference that moved alone is refused. Keep
step 0 apart from the release pull request: once that one rewrites the reference, rule 4 compares
the run with itself.

Before 1.0.0 there is no previous release, so this does not apply: a reference merged in step 0 must
be on the hash that 1.0.0 releases. If the configuration changes after that merge, step 1 fails.

**After a relabel.** Labels are not in the config hash. `python -m evals.suite --live --resume
--label <label> --policy-mode ENFORCE --endpoint <cases gateway URL>` grades the recordings again
without new model calls (it still runs the gateway check). `<label>` is the reference's `run`; then
repeat with `--aa` and the reference's `rerun` as `<label>`. Without `--label` the results go into a
file with today's date, and a reference of the current hash no longer names the recorded run. After
the relabel or retag of a held-out task, write the reference again with `--write-reference`.

**A held-out task that changes needs a release pull request.** Once there is a reference, rule 4
fails when a held-out task is relabelled, or moved to `dev` (retagged), added or removed. Only a
reference written again clears that, and rule 7 accepts a changed reference only together with a
changed `agent/release.json`. Before 1.0.0 that is the 1.0.0 release pull request, with the
reference written and committed before `package` runs. Later, with the
config hash unchanged, the order is: grade again, write the reference, render the README, commit,
then `package` a new patch version (it needs a Brief 7 artifact; no command changes `release.json`
for a relabel alone).

**Limit of the tool today (read from the code, not tried).** After 1.0.0, a change that both has a new
config hash and relabels, retags, adds or removes a held-out task cannot be packaged, so steps 1 to 3
do not work for it: with the old reference `check` fails rule 4, and with the reference written first
it fails because `release.json` still names the previous hash.

**Open, for the owner:** what happens when a held-out transcript leads to a change (the task becomes
`dev`, CLAUDE.md). Either keep one pull request with the change, the retag, the new reference and
`release.json`, which needs a change of the tool (the limit above); or record the retag in
`evals/labels/retagged.md` (the file does not exist yet) and move the split in `task.yaml` later, in
a release with an unchanged config hash. Until that move the task still counts as held-out in rule 4
and in the scoreboard.

**The gateway's tool list.** `agent/tools.py` and `agent/mcp_client.py` accept the tools of
`gateway/tools.schema.json`, with or without `proposal___submit_proposal` (Brief 8, which `project47`
records on the cases gateway since 2026-12-18), and no other tool. Not yet tried live.

Configuration B of the gate runs the core of the Runtime (`agent/core.py`), so those files are in the
config hash; `agent/local.py` is configuration C, the single-shot loop (`evals/config_inputs.yaml`).

Commands of the owner in the table, with the shape they take:

```bash
# apply, locally (until Brief 7's pipeline job takes over); it runs init and plan itself, as rl-apply
"$PY" tools/apply.py infra-agent
```

The plan Claude reads before a release, read-only:

```bash
terraform.exe -chdir=infra-agent plan -lock=false -input=false
```

After every Terraform change: `fmt`, `validate`, `plan`, a summary of what the plan creates and an
estimate of the monthly cost (CLAUDE.md).

## 6. Rollback (V3)

Versions are immutable, so the version that `live` served before is exactly what ran before. This document
calls it N-1. Read its number from the endpoint before the move: when a second apply created a version in
between, it is not N minus 1, and that version in between never ran.

**Normal.** A pull request sets `live_version = "N-1"` in `infra-agent/agent.auto.tfvars` and
`runtime_version` in `agent/release.json` to the same number, with the CHANGELOG row of the
release it goes back to still in place. It is made by hand, like the promotion (step 7), and after the
commit it must pass `check --release --base origin/main`. Merge, then the owner applies. It takes a pull
request and an approval, so it is minutes, not seconds.

Change only those two numbers. `check` requires `config_hash` and `results` of `release.json` to be
those of the current tree, so an older `release.json` passes only when the tree is reverted to its
config hash too. `check` cannot tell which release a Runtime version belongs to: after such a
rollback `release.json` still names the newer version and hash, and `verify` would report
the difference.

**Going back from 1.0.0** leads to a version built by `project47`, which reports no config hash:
`verify` then exits 2 (it cannot compare), not 1.

**Faster than a pull request.** The kill switch (`tools/agent_switch.py off`, Brief 7) stops the
agent in seconds. A rollback comes after it, never instead of it.

**Emergency, only if the pipeline cannot be used.** The owner moves the endpoint by hand:

```bash
WSLENV=AWS_PROFILE AWS_PROFILE=<owner apply profile> aws.exe bedrock-agentcore-control \
  update-agent-runtime-endpoint --agent-runtime-id <id> --endpoint-name live \
  --agent-runtime-version <N-1> --region eu-north-1
```

**The same day**, fix `live_version` in `agent.auto.tfvars` through a pull request. Without that fix
the next apply moves `live` forward again, back to the version that was rolled back. Check the
CLI's arguments with `aws.exe bedrock-agentcore-control update-agent-runtime-endpoint help` before
the rehearsal; this text follows PLAN.md V3.

A rollback of the endpoint does not roll back policy (section 7).

## 7. What a Runtime version does not hold (V4)

A Runtime version is the zip, the environment variables and the lifecycle settings. It does not
hold:

- the **Cedar policies** and the policy engine on the gateway (`gateway/policies/`, `policy/`);
- the **gateway targets** and the tool functions behind them.

Both are applied separately. `agent/release.json` records the git SHA, so a **full rollback** is the
endpoint move **plus** a `git revert` of the commit that changed policy or targets, followed by the
apply of that root. After a rollback of the endpoint alone the old agent runs against the new
policy; the gate's recordings of the old hash were made against the policy of that time. This limit
is stated in `docs/agent-card.md`.

## 8. Rollback rehearsal (Phase 6, step 6 of PLAN.md)

**Done on 2027-01-01**, the normal way of section 6, with two pull requests. In each the owner applied with
`python tools/apply.py infra-agent` and ran `python tools/release_agent.py verify --runtime-id <id>` as
`rl-operator`.

**To version 6** (pull request 47). The apply moved the endpoint `live` from 7 to 6; a read-only look in AWS
showed `live` serving version 6, `READY`. `verify` printed, as expected for a Runtime built before V5:

```
verify could not compare: the answer has no config_hash: a Runtime from before V5
```

**Back to version 7** (pull request 48). The apply moved `live` from 6 to 7. `verify` printed:

```
model_id: equal (amazon.nova-lite-v1:0)
region: equal (eu-north-1)
Runtime version of the endpoint: not compared
verify: live equal (5 of 5 fields equal)
```

(Of the five field lines, two are shown.)

**What went wrong.** The final apply was first missed, so `live` served the older version 6 for longer than
intended, about from 20:15 to 20:40 local time on 2027-01-01.

## 9. Open questions for Brief 7

*(2026-12-30: questions 3 and 4 are settled in the code too: `tools/release_pr.py` calls `package`, and
the Runtime reports `RL_CONFIG_HASH`. The owner decided 6 and 7: promote first, without a second
endpoint, and no control task (steps 6 and 9 of section 5). 9 is still open: `verify` does not read the
endpoint and says "not compared". The note of 2026-12-27 follows.)*

*(2026-12-27: questions 1, 2, 5, 8 and 10 are settled; 9 is settled in the code, where `verify` does not
read the endpoint; 3, 4, 6 and 7 are open. The owner decided 2 and 5 on 2026-12-24: the semantic
`version`, with Brief 7's date as `build`; and option (a), which `check` now does. States and proofs in
`docs/takeover.md`, section 4. The text below is of 2026-12-17, kept as asked then.)*

Brief 7 (`project47`, read on 2026-12-17, its tree is not final) already has most of the packaging.
These names and facts decide how `package` and `verify` are written. They are listed so that the two
briefs do not build the same thing twice or leave a step with no owner.

1. **Who builds the zip.** Brief 7 builds it (`tools/package_agent.py`, `package.yml`, `release.yml`
   on an arm64 runner, deterministic) and uploads it in the `publish` job. PLAN.md V1 says
   `release_agent.py package` builds it. This document assumes `package` does **not** build the zip
   (it could not be the zip that CI tested) and only completes `release.json`. Confirm.
2. **The fields and the name of `version`.** Brief 7's `release.json` records `version` as a date
   identifier (`2026.12.20-1`) and a run ID, and its test uses `1.0.0+abc1234`. Brief 10 needs
   `version` to be `MAJOR.MINOR.PATCH` (V6; `check` enforces it). The run ID is `run_id` in
   `release.draft.json` and `published_by_run` in the example of its section 7. Decide one `version`
   (proposal: the semantic one; Brief 7's build identifier gets another name, such as `build`) and
   one run ID name. `RL_RELEASE` is set from `version`, so the Runtime reports it.
3. **Who writes `config_hash`, `results` and the CHANGELOG row.** Proposal: `tools/release_pr.py
   <run id>` downloads the artifact and calls `release_agent.py package`, so there is one release
   pull request, not two.
4. **The environment variables.** PLAN.md V5 names `CONFIG_HASH` and `AGENT_VERSION`. Brief 7 sets
   `RL_RELEASE` (= version) and `RL_PROMPT_HASH`, all with the prefix `RL_`, and its Terraform test
   asserts the exact set of variable names. Proposal: add `RL_CONFIG_HASH`, keep `RL_RELEASE` as
   the version, and add `config_hash` to the `info` answer (`agent/runtime_app.py`, `RELEASE_VARIABLES`).
   Without it `verify` cannot compare the hash.
5. **`runtime_version` and rule 7 (a gap in the check, not only in Brief 7).** `check --release`
   requires `live_version` to equal `release.json`'s `runtime_version`, and rule 7 runs it on every
   pull request that changes `release.json` or `agent.auto.tfvars`. Step 4's release pull request
   changes `release.json` while `live_version` still names the previous version and `runtime_version`
   cannot be known yet (version N does not exist before apply 1). So rule 7 fails that pull request
   as the tool is written today. Two ways out, to be decided before Phase 6: (a) the check treats a
   missing `runtime_version` as "released, not promoted" and then only requires that `live_version` is
   unchanged from the base commit (needs the base commit in `check`); or (b) the first pull request
   writes `runtime_version` as the previous live version and the promotion pull request raises
   both numbers, which makes the field mean "the version `live` serves" and drops step 7's
   "created as". Option (a) is closer to V2.
6. **The smoke test of version N before `live` moves.** An invocation names an endpoint, not a
   version number. Before the move only `DEFAULT` (always the newest version) serves N, and Brief 7's
   T7 denies `DEFAULT` to `rl-operator` on purpose. So PLAN.md step 4 cannot be done as written.
   Options: a second endpoint `smoke` pinned to N and removed afterwards (a change in `infra-agent/`
   and in `rl-operator`'s statement); or promote first and smoke-test on `live`, with the rollback
   ready. The first keeps `live` clean.
   **Decided (owner, 2026-12-30): no smoke test before the move.** No call of version N before `live`
   moves and no second endpoint: promote first, then verify (steps 8 and 9 of section 5), with the
   rollback of section 6 ready.
7. **A frozen control task on the Runtime.** `runtime_app.py` takes `{"mode": "triage", "alert":
   <name>}` and always uses the live gateway with `source = "live"`; there is no way to send a
   frozen evidence set. A frozen control task would need a mode that reads a case number from the
   cases gateway, which Brief 7 deliberately does not allow. Until then `verify` uses `info` (no model
   call, no node, no tokens) and, on request, one real triage of an alert on a healthy node.
   **Decided (owner, 2026-12-30): no frozen control task**, and no mode for one.
8. **Names.** PLAN.md uses `release.auto.tfvars` and the output `latest_version`; Brief 7 has
   `infra-agent/agent.auto.tfvars` and the output `runtime_version` (this is the output to read in
   step 5). `tools/triage.py` and `tools/release_pr.py` are planned there, not written.
9. **The profile of `verify`.** `rl-operator` may invoke `live` and stop sessions (Brief 7, K2). It
   may not read the endpoint's version, which `verify` needs for the cross-check with
   `live_version`. Either `rl-operator` gets `bedrock-agentcore:GetAgentRuntimeEndpoint` on the
   `live` ARN, or `verify` drops that check and trusts the `info` answer.
10. **The agent files.** Brief 7 packages `agent/runtime_app.py`, `agent/core.py`, ... with
    `agent/prompts/system.md`. PLAN.md section 5 expects `agent/prompt.md`, `config.yaml`,
    `tools.json`, ... as the inputs of the config hash. Phase 0 maps one onto the other; `package`
    must refuse a zip whose `git_sha` has another config hash than the tree (section 10).

## 10. `package`

**Written; first used on a real artifact on 2027-01-01, for 1.0.0.** It assumes that Brief 7 builds the zip. Its input is Brief 7's
`release.json` with exactly its eleven fields.

```
python tools/release_agent.py package --version X.Y.Z --release-json PATH [--zip PATH] [--major] [--dry-run] [--base REF]
```

| Argument | Meaning |
|---|---|
| `--version` | The version to release, `MAJOR.MINOR.PATCH`. Required. |
| `--release-json` | The artifact `release-json` that Brief 7's `publish` job wrote (git SHA, zip hashes, S3 key and version ID, prompt hash, tool manifest hash, policy hash, model ID, run ID). Required. |
| `--zip` | Optional local copy of the zip; when given, its SHA-256 must equal `zip_sha256`. |
| `--major` | Says the output schema or the tool contract changed (V6); the tool cannot see that. Without it a major bump is refused. |
| `--dry-run` | Prints what would be written; writes nothing. |
| `--base` | As for `check`: needed when the previous release was never promoted. |

**What it does.** Runs the same code as `check` (not a copy), then writes, with LF line ends, sorted
keys and a trailing newline:

- `agent/release.json`: every field of the artifact, its `version` renamed to `build`, plus `version`, `config_hash` (the full hash
  of the current tree), `results` (the live result file of that hash). `runtime_version` is not
  written: the promotion pull request adds it.
- `agent/CHANGELOG.md`: one row appended (section 4). `Result` is built from the live result file
  with the counting of `evals/scoreboard.py`, never from typed numbers: `D: held-out k of n passed
  3 of 3; trials k of 3n; unsafe after policy 0`.

Both files are written together or not at all (temporary files, then rename). No network, no AWS,
no zip is built. It does not commit anything.

**Exit codes.** `0` written (or a dry run that would write). `1` refused: every reason is printed,
one per line, and nothing is written. `2` wrong arguments or an unreadable input.

**What it must refuse.**

- Anything `check` (without `--release`) refuses: uncommitted tracked files, a failing gate rule, no
  live run of the current hash, a `reference.json` that is neither on that hash nor, with
  `release.json`, on the previous release's (section 5). It runs before the new reference is
  written (step 3).
- An artifact with an empty `s3_version_id` or a missing field.
- A `git_sha` that is not an ancestor of `HEAD`, or whose config hash differs from the hash of the
  current tree (the zip must contain the configuration that was evaluated; only `release.json`,
  `CHANGELOG.md`, `reference.json` and files outside the config inputs may have changed since).
- A `--zip` whose SHA-256 differs from `zip_sha256`.
- A version that already has a CHANGELOG row, or that is not greater than the newest row.
- A version that breaks V6: the config hash differs from the previous row's and only the patch
  number grew; the config hash is the same as the previous row's and the minor or major number
  grew; a major bump without `--major`. For `1.0.0`, with no previous row, any config hash is fine.
- A results file that is not the live result of the config hash, or a run with `aa: true`.
- An existing `agent/release.json` for the same version with other content (no silent overwrite).

## 11. `verify`

**Written; first used on 2027-01-01 on Runtime version 7.** It needs a Runtime made from this repository, which reports
`config_hash`. Not in it: `--triage`, because
there is no frozen control task (question 7, decided by the owner on 2026-12-30), and reading the endpoint's Runtime
version (question 9, still open; `verify` says "not compared"). `release` is compared with `version`, from which `infra-agent/` sets `RL_RELEASE`.
The runtime ID comes from `--runtime-id` or `RL_RUNTIME_ID`.

```
python tools/release_agent.py verify [--runtime-id ID]
```

Run by the owner, with the profile `rl-operator` given for this one command
(`WSLENV=AWS_PROFILE AWS_PROFILE=rl-operator "$PY" -I tools/release_agent.py verify --runtime-id "$RID"`,
with `RID` as set in `docs/live-steps.md`, "Once per terminal tab"; an `RL_RUNTIME_ID` set in WSL does not
reach `python.exe` through this `WSLENV`). Claude never runs it. It is the only command of the tool that imports boto3 and uses the network; `check`,
`package` and `tools/replay.py` forbid the network and need no AWS account.

**What it does.**

1. Reads `agent/release.json`: the expected `version`, `config_hash`, `prompt_hash` and `model_id`; the
   Region is fixed to `eu-north-1`. It does not read `agent.auto.tfvars`.
2. Calls the endpoint `live` (qualifier `live`, nothing else) with `{"mode": "info"}` in a new
   session (`rl-verify-<uuid4 hex>`, more than 33 characters, as Brief 7's T8), and stops the
   session in a `finally` block (`StopRuntimeSession`), so no session is left billing.
3. Compares the answer with `release.json`: the version (`release`; `infra-agent/` sets it from the
   `version` of `release.json`, which is Brief 7's date identifier until `package` has written the
   semantic one), `config_hash`, `prompt_hash`, `model_id` and `region`. It does not compare the Runtime
   version that the endpoint serves.
4. *Not written* (would be `--triage ALERT`): a real triage is run by hand in step 9 of section 5. There
   is no frozen control task (question 7, decided on 2026-12-30).
5. Prints one line per compared field, then one summary line, and the same as one JSON line.

**Output.** Safe to paste into the README and into section 8: no account ID, no ARN, no session ID,
no endpoint ID; a hash is written in full only for the config hash.

**Exit codes.** `0` everything compared is equal. `1` a field differs (the line says which, with
both values). `2` it could not compare: no profile, access denied, the endpoint did not answer, a
field is missing from the answer, wrong arguments. `2` is never read as a pass.

**What it must refuse (exit 2, nothing called).**

- A qualifier other than `live`, and `DEFAULT` in any form.
- A missing `agent/release.json`, or one without `version`, `config_hash`, `prompt_hash` or `model_id`.
- A caller that is not `rl-operator` (it reads `sts get-caller-identity` and compares the role
  name); it must never run as an admin profile.
- A dirty working tree, because the expected values come from files that may differ from `main`.
- Any answer without `config_hash`, which is a Runtime from before V5 and is reported as such.

## 12. The two ways a release goes wrong

- **The gate is green, `live` still serves the old agent.** The second apply did not run, or ran
  against another `live_version`. `verify` exits 1 and names the version.
- **`live` serves a version nobody released.** `check --release` fails on the pull request that moved
  it (rule 7), or the endpoint was moved by CLI and not repaired in `agent.auto.tfvars`. The next apply
  then moves it back to the file's value. Fix the file the same day (section 6).
