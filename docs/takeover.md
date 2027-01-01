# Takeover of Briefs 7 to 9 into project50: record of 2026-12-30, state of 2027-01-01

| Brief | State |
|---|---|
| 7 (`project47`) | on `main`, pull request 21 |
| 8 (`project48`) | on `main`, pull request 21 |
| 9 (`project49`) | merged on 2026-12-30 (pull request 32) |

The evaluator runs on the Runtime's agent core (pull request 22).

"47" means project47, and so on. **(V)** = checked with a command or read in the code; **(I)** = a conclusion. Facts about AWS come from the plans, except where sections 6 and 8 name a read.

The long form (dry runs of 2026-12-22, 25 and 27: tables by path, conflicts and test failures by cause) is no longer here. Read it with `git show 363ef17:docs/takeover.md`. Section numbers 4 and 7 are kept, other files refer to them.

## 1. What was taken

| Commit on `main` | What | Pull request |
|---|---|---|
| `4719f77` | tree of 47 at `e028da5` (its `main` of 12-29), merge base `32ab2bb` | 21 |
| `1545f2d`, `dc74011` | the workflow checker lists `checks`; a failing agent test fails its CI step | 21 |
| `036e900` | tree of 48 at `5f1a91c` (its `main` of 12-29), merge base `4da20da` | 21 |
| `0839767` | deny rules for the owner-only commands of Briefs 7 and 8, added by the owner | 21 |
| `8cf15b4`, `81daa97`, `a760d64`, `8f879a3` | evaluator on the Runtime's core, its gate tests, the security agent file | 22 |
| `363ef17` | narrower redaction stop in the evaluator | 23 |

Each takeover is one normal commit without a second parent, so no sibling history came in.

Tests at the takeover (from pull request 21, Windows, Python 3.12, not run again for this record): after 47, 2010 passed, 36 skipped, 0 failed; after 48, 2584 passed, 36 skipped, 39 failed, all on deny rules that `0839767` then added. The CI checks of pull requests 21 to 23 succeeded. (V)

## 2. What was left out, kept or changed, and why

**Left out of 47:**

| What | Why |
|---|---|
| `agent/release.json`, `infra-agent/agent.auto.tfvars` | rule 7 of the gate fails on them: 47's release has a date as `version`, no `config_hash` and no `runtime_version` |
| `release.yml`, the `plan` and `apply` jobs of `terraform.yml` | no workflow here gets AWS access; that needs its own accepted ADR (`docs/adr/0001-no-aws-access-from-ci.md`) |

**Kept from 50** in both takeovers: `.claude/`, `.gitignore`, `.gitleaks.toml`, `CLAUDE.md`, `PLAN.md`, `README.md` (plus the two cost report markers). At 47 also `docs/agentcore-coverage.md`. At 48 also `agent/mcp_client.py` and `agent/tests/test_gateway_tools.py` as they were after 47.

**Taken whole from 48:** `bootstrap/` (its roles hold everything 47's do) and `tools/check_golden.py`.

**Changed by hand:**
- `agent/local.py` takes its prompt from `agent/prompts/system.md`; the lines of decision D4 moved there.
- `agent/tools.py` keeps 50's retry of a dropped call and its sorted keys, without which older recordings might not replay.
- `agent/mcp_client.py`: a second, older copy of the tool-list check was removed. It merged without a conflict and was wrong.
- The release path calls `release_agent.py package` in two steps (owner's decision).
- `check_workflows.py` knows `evals.yml`; some tests and the cost report were fitted to this repository; fake account IDs replaced.

**Not adopted:** 48 knows only the two old runbook steps and refuses the two of D4 for 1.0.0 (decision (e) in section 7). A test says so.

## 3. The evaluator and the config hash

- Configuration B runs `agent/core.py` through `evals/core_agent.py`, live and replayed. Configuration C, the single-shot comparison, stays on the loop of `agent/local.py`, because the core has no such mode. (V)
- Replay now loads Strands and, with it, `boto3`; the network stays blocked. The `evals` job installs both from a hashed lock and has no AWS access.
- `evals/config_inputs.yaml` names the files of that core, so a change to them changes the hash. At `363ef17` the hash is `cfg-d63e7f3aa510` (`python -m evals.config_hash --inputs`). The hashes in the dry runs are all older.
- The first recordings in `evals/recordings/` are those of `cfg-89aca9623c2b`, the hash since 2026-12-31: the full live run and its A/A rerun (pull request 38). The redaction stop (`Redacted`) uses a private Strands function: check it again when Strands is upgraded.

## 4. The ten questions of docs/release.md, section 9

Rows 1 to 4, 8 and 10 were looked at again on 2026-12-30, when the owner decided rows 6 and 7. Rows 5 and 9 stand as read in 47's files on 2026-12-27. Nothing here was tried against AWS.

| # | Question | State | Proof, and what is left |
|---|---|---|---|
| 1 | Who builds the zip | **settled:** 47 | `tools/package_agent.py`; `package.yml` builds and checks a zip here. `release.yml` publishes it, started by hand and approved in the environment `prod` (ADR 0009); first run on 2027-01-01 |
| 2 | Fields, form of `version` | **settled** (owner, 2026-12-24) | semantic `version`, 47's date as `build`; `release_agent.py package` adds them to the artifact of `release_json.py` |
| 3 | Who writes `config_hash`, `results`, changelog | **wired**, first used on 2027-01-01 for 1.0.0 | `tools/release_pr.py` calls `release_agent.py package`. It starts from a `release.yml` run |
| 4 | `RL_CONFIG_HASH` | **wired**, not deployed yet (it comes with the first apply of 1.0.0) | `infra-agent/` passes the hash of `agent/release.json` to the Runtime, which reports it; `verify` ends with exit 2 against a Runtime built before that |
| 5 | Rule 7 and `runtime_version` | **settled** (owner, option (a)) | `tools/release_agent.py`, `live_version_problems` |
| 6 | Smoke test before `live` moves | **settled** (owner, 2026-12-30): none | move `live`, then `verify`, with the rollback ready. `rl-operator` may use the endpoint `live` only; there is no second endpoint |
| 7 | Frozen control task | **settled** (owner, 2026-12-30): none | `triage` uses the live gateway; the request modes are `info`, `triage`, `selfcheck` |
| 8 | Names | **settled** | `live_version` belongs in `infra-agent/agent.auto.tfvars`, which the first release adds |
| 9 | Profile of `verify` | **settled in the code, the decision is open** | `rl-operator` has no `GetAgentRuntimeEndpoint`; `verify` says "not compared". Adding it is the owner's choice |
| 10 | Agent files | **settled** | `AGENT_MODULES` and `DATA_FILES` in `tools/package_agent.py`; the core's files are hashed (section 3) |

## 5. Brief 9: what its merge has to handle

From the dry runs; the counts and causes hold for the 49 commits they read (`88065ac`, then `68a764a`), on a `main` without the takeover of 47 and 48.

- **Merge base `d0fd16f` is not on GitHub.** The owner's copy is a bundle outside this repository; keep it until the merge is done.
- `d0fd16f` holds 361 files that 49 never copied. A plain merge reports them as deleted: merge a commit of 49's tree with them restored from the base.
- 49's recordings under `drills/log-injection/` include held-out cases. The security gate has to see what enters this repository.
- Its defence is D3 on, D2 off (49, DF1), so the evidence text should not change. (I) Check that the 90 evidence IDs of the tasks are unchanged.
- Keep 47's `tools/agent_switch.py`; keep 50's `pytest.ini`, `agent/__init__.py` and `agent/local.py`; reconcile `rl_common/redact.py`.
- Expected test failures: 49's tools call `run_tool_mode` without `entry`; its deny rules, README sections and PLAN sentences are missing; `check_workflows.py` does not know `injection-gate.yml`; the inline SSM document in `infra/drills/inject.tf` breaks a rule of 48.

## 6. Still open after the takeover

- **Teardown.** 47's step 17 waits until after release 1.0.0 (decision (a)). The lab of Brief 8 is decided to be destroyed from 2027-01-06 (48 PLAN.md, "After the brief"); the approval scenes of the video need it (`docs/video-script.md`). That date is probably too early: the locked audit bucket empties only about 16 to 18 days after the last record. **Open, the owner decides** (`docs/live-steps.md`, step 12).
- **CI roles: done on 2026-12-30, undone and done again on 2026-12-31.** The owner applied `bootstrap/` from here on 2026-12-30 and both roles trusted only this repository (read back in IAM). On 2026-12-31 an apply of the same root from project48 gave them back to project47; the owner applied it from here again that evening. Read from AWS on 2027-01-01: both roles trust only this repository, and project47 can assume neither.
- **One state, one tree.** 47, 48 and 50 share Terraform state. A plan of `bootstrap/` from 47 would destroy the roles of Brief 8, and an apply from 47 or 48 gives the CI roles back to project47, as on 2026-12-31. Apply it from this repository only. That is a written rule only: nothing stops a plain apply elsewhere.
- **The plan check of step 4: done on 2026-12-30.** `terraform plan` of `bootstrap/` before the apply: 0 to add, 3 to change, 0 to destroy.
- **Live work** left in the siblings (drills, loop drills, kill switch of 49) is tracked in their own plans.

## 7. Procedure

1. **Owner decides. Done**, (a) on 2026-12-23, (b) to (e) on 2026-12-24: (a) 47's step 17 becomes a handover: 50 is then the only tree that applies `bootstrap/`, `infra/` and `infra-agent/`, the state keys stay, the CI trust moves to 50, teardown follows after 1.0.0; (b) rule 7 as option (a) of question 5; (c) `version` is semantic, 47's date becomes `build`; (d) replay may import `boto3` but not call it; (e) 48 keeps refusing the two D4 steps for 1.0.0, because each is a new root command on the node.
2. **Prepare 50. Done** (pull request 11; deny rules in `0839767`).
3. **Merge 47. Done** (`4719f77`).
4. **Merge 48. Done** (`036e900`); the plan check followed on 2026-12-30 (section 6).
5. **Merge 49. Done** (`43f87f6`).
6. **Put the evaluator on the new core. Done** (pull request 22), ahead of step 5.
7. **Done** on 2026-12-31: the owner deployed 50's runbooks (Lambda zip) and new cases, then one test call (`docs/live-steps.md`, steps 1 to 3). *Check: live and local evidence IDs are equal.*
8. **Done except the applies, the promotion and `verify`:** live evaluation and reference on 2026-12-31 (pull request 38); the release pull request of 1.0.0 (39) merged on 2027-01-01. *Check: `release_agent.py check --release` passes.*

The commands of a merge, only in a clean worktree or a fresh clone (`git read-tree -u --reset` overwrites uncommitted work without asking):

```
git fetch <sibling> refs/remotes/origin/main:refs/takeover/49
git merge-tree --write-tree --name-only --merge-base=<base> HEAD refs/takeover/49 > out.txt
git read-tree -u --reset $(head -1 out.txt)
git checkout HEAD -- <files where 50 keeps its side>
```

Commit the result as a normal commit that names the commit taken; a second parent would bring in the sibling's history. The security agent reviews it before the commit.

## 8. Handover of the applies, 2026-12-30

`tools/apply.py` now applies `infra/` and `infra-agent/` from this repository (decision (a) of section 7, step 1). Compared with 47 `e028da5`, the tracked files of both roots are identical; only `agent.auto.tfvars` is missing.

**AWS matches 47 (read on 2026-12-30).** Both tool Lambdas have the code hash of a zip built from 47 `e028da5`. The Runtime's latest version and `live` are 6, release `2026.12.27-10`, the zip version in 47's `agent/release.json`.

**State against this tree (read from S3, not a plan).** `infra/` (42 instances) and `infra-agent/` (8) hold no resource type and name that this configuration lacks, and the configuration declares none that the state lacks; the instance keys and the attributes were not compared, except the two function hashes, the text of the SSM document `rl-evidence` and the Runtime's version and release. All carry `Repo = project47`. **`terraform plan` of `infra/`, read-only, on `43f87f6` (2026-12-30):** 0 to add, 2 to change, 0 to destroy; only the code of the two Lambda functions changes. `infra-agent/` was not planned.

**What an apply of `infra/` from here changes in the zips.** Nothing is older than 47: the two function zips add the three causes and two runbook steps of D4, the newer runbooks with `project50` URLs, and six `rl_common` modules of Brief 8. The released agent (version 6) does not know the new causes and steps until the next release.

**Owner, before the first apply:**
- Create `infra/backend.hcl` (and later `infra-agent/backend.hcl`) from the examples; the keys stay `project47/…`.
- Stop applying these roots from project47 and project48. A plain apply there puts the old runbooks back.

**No longer missing for `infra-agent/`:** `agent/release.json` and `agent.auto.tfvars` are on `main` since 2027-01-01 (pull request 39, zip published by `release.yml`), so nothing in this repository holds back an apply of `infra-agent/` any more. Both applies and the promotion are still open.
