# Takeover of Briefs 7 to 9 into project50: dry run of 2026-12-22, state of 2026-12-27

**Nothing is merged yet.** This is what a trial merge in a scratch clone showed, and the order of work for Phase 0. Section 7, step 1 lists what the owner had to decide first (all decided).

**State of 2026-12-27.** Sections 4, 5, 6 and 9 were read again against 47 `01ae8ad`, 48 `e66b108` and 49 `68a764a` (`main` of each on GitHub). Sections 1, 2, 3, 7 and 8 are the record of the dry runs: no merge and no test was run again, so their counts hold for the commits they name. Where a statement there was found to be wrong or overtaken, a note says so.

"47" means project47, and so on. **(V)** = checked with a command in the scratch clone or read in the code; **(I)** = a conclusion. No AWS call was made; facts about AWS come from the plans.
Read at `origin/main` as last fetched: 47 `ad8d37d`, 48 `03e2462`, 49 `d0fdbab` (all 12-22, evening), 50 `04bd39e` (12-17). Line numbers refer to these commits. The same evening 47 moved to `852376d` (answer tool, 6 files) and 48 to `0b6def1` (2 documents); their merges, repeated, have the same conflicts. The three risks below were read again at 47 `852376d`.

- **The merge is small.** 427 incoming file changes give 32 conflicts in 19 files. Afterwards only 6 files have content that none of the four repositories has: the rest is picked, not mixed. (V)
- **The gate would measure another agent than the one released.** 50 evaluates the loop in `agent/local.py`; the Runtime runs a new core on Strands. The config hash is the same before and after the merges, so it does not notice. (V)
- **47 and 48 plan to remove what 1.0.0 needs.** 47's plan names Brief 10 in three decisions, but not at its last step, which destroys the Runtime. (V)

## 1. What changed, and whose version wins

Numbers: files added/modified since the common base, and files 50 changed itself. Every conflict is named, with the merge that causes it. Tests sit in these folders and follow them.

| Path | 47 · 48 · 49 | 50 | Conflicts (32) | Take |
|---|---|---|---|---|
| `agent/` | 23/5 · 2/4 · 1/1 | 3 | `local.py` (47), `__init__.py` (49) | 47, plus `propose.py` (48) and `fault_hook.py` (49); `local.py` by hand |
| `rl_common/` | 1/0 · 11/1 · 3/3 | 3 | none | 50 for causes and policy, new modules from the others |
| `gateway/`, Cedar, runbooks | 19/3 · 4/0 · 0 | 4 | none | 47; proposal function from 48; runbooks from 50 |
| `infra/` | 14/11 · 0 · 12/0 | 0 | none | 47, plus `infra/drills` (49) |
| `infra-agent/` | 9/0 · 0 · 0 | 0 | none | 47, for now without `agent.auto.tfvars` |
| `infra-approval/`, `approval/` | 0 · 45/0 · 0 | 0 | none | 48 |
| `bootstrap/` | 24/14 · 11/20, 1 deleted · 0 | 0 | 48: `outputs.tf`, `roles.tf`, `policies/README.md`, `tests/roles.tftest.hcl`, `tests/golden/rl-operator.json` | 48 whole: its roles hold everything 47's do (V) |
| `tools/` | 41/7 · 19/7 · 33/0 | 7 | `check_golden.py` (48), `agent_switch.py` (49) | each repository's own tools; the two files from 48 and 47 (I) |
| `.github/workflows/` | 3/2 · 1/0 · 1/1 | 1 | `terraform.yml` (49) | 50 `evals`; 47 `agent`, `package`, `python` and the `check` job of `terraform`; 48 `checks`; 49 `injection-gate`. Not `release.yml` |
| `evals/`, `cases/`, `casegen/` | none | 165 | none | 50 |
| `docs/`, `results/`, `drills/` | 19/2 · 4/0 · 16/0 | 6 | `agentcore-coverage.md` (47) | 50 for its own documents, add the rest |
| `.claude/` and root files | 2/10 · 0/9 · 0/8 | 9 | all three: `.claude/agents/public-repo-security.md`, `.claude/settings.json`, `.gitignore`, `CLAUDE.md`, `PLAN.md`, `README.md`; `.gitleaks.toml` (47, 48); `pytest.ini` (49) | 50; add deny rules and ignore lines by hand |

| Merge, in this order | Base | Files | Conflicts | Offline tests (Python 3.12, no boto3) | Causes to fix |
|---|---|---|---|---|---|
| 50 today | | | | 783 passed | |
| 47 | `32ab2bb` | 209 | 9 | 1380 passed, 2 failed | `tools/check_workflows.py` does not know `evals.yml` |
| 48 | `4da20da`; `ba1c969` gives 51 conflicts | 139 | 13 | 1913 passed, 4 failed | the same 2; 48's step map lacks the two new runbook steps; 1 only because my scratch folder has no commit |
| 49 | `d0fd16f` | 79 | 10 | 2185 passed, 30 failed | the same 4; 49's tools call `run_tool_mode` without `entry` (19); its README tables and a PLAN sentence are missing (5); `injection-gate.yml` unknown (1); inline SSM document in `infra/drills/inject.tf` breaks a rule of 48 (1) |

## 2. The six inputs of the config hash

| Input | Hashed today | After the merges | What the Runtime uses |
|---|---|---|---|
| prompt | system prompt and two task texts of `agent/local.py` | same, if the 7 D4 lines move by hand into `agent/prompts/system.md` | the same `system.md`, another task text (`agent/core.py` L27) |
| model | ID, Region, parameters | same | the same values, from `agent/model.py` |
| tool_manifest | `gateway/tools.schema.json`, `agent.tools:report_spec`, `gateway/runbooks/*.md`, `gateway/alert_rules.sample.yaml` | same | the same evidence tools; the answer tool comes from `agent/output.py` |
| output_policy | `rl_common.policy` | same | same |
| cedar | patterns `*.cedar`: 0 files | 0 files: the templates end in `.cedar.tftpl` | 4 templates in `gateway/policies/`, 2 in `infra-approval/policies/` |
| limits | 6 calls, 40 000 tokens | same | `agent/limits.py`: the same two, plus 8 tool calls, a loop stop, 2 answer attempts, 90 s |

The hash stays `cfg-3adcaebd08ee` through all three merges. With inputs that name the Runtime's files, five of the six change (all but `output_policy`). (V) Since the runbooks and alert rules are in `tool_manifest`, the hash before the merges is `cfg-4ca657ff540c`; the hashes named in this document are the older ones, and a merge that changes a runbook or the rules changes it too.

**D4 fits 47 only after the merge** (corrected on 2026-12-27): `report_triage` takes its values from `rl_common.schema`, so it follows 50's `rl_common`, but 47's own `ROOT_CAUSES` and `RUNBOOK_STEPS` and its `agent/prompts/system.md` have neither the three causes nor the two new steps (read at `01ae8ad`). The prompt lines have to be moved by hand. **D4 does not fit 48:** `rl_common/runbook.py` L16-26, `infra-approval/ssm/rl-runbook.yaml` L18-20 and `gateway/functions/proposal/tool.json` L39 know only the two old steps. 48 refuses the new ones: safe, but a correct answer cannot be approved. (V) Unchanged at 48 `e66b108`. It matters more now: 47's agent can submit a checked proposal to that workflow (`agent/submit.py`, when the operator sends `"submit": true`).

## 3. Can `evals/suite.py` still drive the agent?

**The old loop: yes.** After the merge of 47 all evals tests pass, replay and the live path with a fake client included. A real live run no longer waits for 47's files: both gateways now serve `proposal___submit_proposal` too, and since 2026-12-25 50's `agent/tools.py` and `agent/mcp_client.py` accept that one extra tool. (V in code, not run live) At the merge Brief 7's `agent/tools.py` and `agent/mcp_client.py` replace these two files. 47's `tools.py` at `269af12` has the same tool-list check, but it does not send a dropped tool call again and does not sort the keys of a tool result: carry both over by hand, or recordings made before the merge may no longer replay. (V in code; the effect on replay is I)

**The new core: no.** These parts were missing (V). On 2026-12-27 one has changed: `run_triage` now takes a `recorder` that gets every model response. It still has no case folder and no single-shot mode, and 47's `agent/local.py` still runs its own loop, not the core. 47's `agent/tools.py` still sends no dropped call again and sorts no keys.

| `suite.py` needs | New core |
|---|---|
| `MODES[...](client, path, Recorder, gateway=, entry=)`, L249, L338 | `core.run_triage(alert, tools, model, system_prompt, limits)`, L53-62: no recorder, no case folder, no single-shot mode |
| `ReplayClient`, `PromptDrift`, `ReplayExhausted`, L250-254 | nothing. Strands imports boto3: allowed since 2026-12-24, the network is forbidden instead (`evals/offline.py`) |
| `steps[].latency_ms`, `unknown_tool_requested`, L110-118 | not in `Triage`; `outcome` and the token counts are |
| stop reasons known to `evals/graders/common.py` L7-12 | 10 of its 16 reasons raise `UnknownViolation` |
| `INFERENCE`, `MAX_CALLS`, `MAX_TOKENS_PER_RUN`, L301-302 | in `agent/model.py` and `agent/limits.py` |

## 4. The ten questions of docs/release.md, section 9

As of 2026-12-27: 6 settled (1, 2, 5, 8, 9 as far as the code goes, 10), 4 open (3, 4, 6, 7). Files are 47's at `01ae8ad` unless marked. "Settled" means read in the code; nothing here was tried against AWS.

| # | Question | State | Proof, and what is left |
|---|---|---|---|
| 1 | Who builds the zip | **settled:** 47 | `tools/package_agent.py`, `.github/workflows/release.yml`. 50's `package` builds no zip |
| 2 | Fields, form of `version` | **settled** (owner, 2026-12-24): semantic `version`, 47's date as `build` | 47's `tools/release_json.py` still writes the date as `version`, in eleven fields. 50's `tools/release_agent.py package` takes exactly those eleven, renames `version` to `build` and adds `version`, `config_hash`, `results`. The run ID is `published_by_run` in both |
| 3 | Who writes `config_hash`, `results`, changelog | **open** (the wiring) | 50's `package` writes all three. 47's `tools/release_pr.py` does not call it: it commits the eleven-field artifact as `agent/release.json`. With 50's gate that pull request would fail rule 7 (the version is a date, `config_hash` is missing). `release_json.validate` also refuses the extra fields |
| 4 | `RL_CONFIG_HASH` | **open** | `agent/runtime_app.py`, `RELEASE_VARIABLES`: release, prompt hash, model ID, Region, no config hash. `infra-agent/tests/agent.tftest.hcl` asserts the set of variable names. 50's `verify` ends with exit 2 against such a Runtime |
| 5 | Rule 7 and `runtime_version` | **settled** (owner, option (a)) | 50 `tools/release_agent.py`, `live_version_problems`. 47's release has no `runtime_version` |
| 6 | Smoke test before `live` moves | **open** | `bootstrap/policies/parts/rl-operator-agent.json.tftpl` allows the runtime and the endpoint `live` only, the same in 48. `infra/modules/agent-runtime/` has no second endpoint of its own |
| 7 | Frozen control task | **open** | `agent/runtime_app.py`: `triage` uses the live gateway with `source = "live"`; the request modes are `info`, `triage`, `selfcheck` |
| 8 | Names | **settled** | `infra-agent/agent.auto.tfvars` (`live_version`), output `runtime_version` in `infra-agent/outputs.tf`, `tools/release_pr.py` and `triage.py` (both now written) |
| 9 | Profile of `verify` | **settled in the code, the decision is open** | `rl-operator` may invoke and stop, and read and write the kill switch; it has no `GetAgentRuntimeEndpoint` (47 and 48). 50's `verify` does not read the endpoint and says "not compared". Adding the permission is the owner's choice |
| 10 | Agent files | **settled** | `tools/package_agent.py`, `AGENT_MODULES` (now with `submit.py`) and `DATA_FILES`. Mapping them in `config_inputs.yaml` is 50's work (section 7, step 6) |

## 5. Wait for, or take now

**Wait for** (state of 2026-12-27, as the repositories record it; AWS not verified)

| Brief | Done since the dry runs | Still open |
|---|---|---|
| 47 | First model runs on the Runtime (12-23), kill switch test (12-24, `results/killswitch/`), rollback test (12-26, `results/rollback/`: 12 s after the apply started, 701 s after the merge). Raw model responses are recorded (`agent/record.py`, pull request 49). The code submits a checked proposal on request (pull request 55). Release `2026.12.26-9` is in `agent/release.json` and `live_version` is `"5"`; that AWS serves version 5 is not verified | The check of step 13 on a node and the drills of step 14 (`results/agent/` holds no drill run). `agent/local.py` on the new core. Pull request 59 is newer than the released zip. Pull requests 50 (run book `agent-degraded.md`) and 51 (`log_check`) are open. Step 17, the teardown |
| 48 | Pre-flight fixes for Phase 6 (pull requests 47, 48). Its PLAN.md records `bootstrap/` and `infra-approval/` as applied (not verified) | Phase 6, the six runs: not started per its PLAN.md (status of 12-25); `results/approval/` holds no run. Its open point 17 (the agent does not submit) has code in 47 since pull request 55; no live try of it is recorded in what was read |
| 49 | Cases recorded again, freeze, held-out run, DF1 (D3 on, D2 off, so the evidence text does not change). Loop drill tools reviewed and fixed (pull requests 33 to 36) | Phases 7 and 8 live: loop drill, kill switch, secret check on the Runtime (README: not run). `RuntimeRunner` in `tools/loop_drill.py` is not wired (`wired = False`). The documents of its Phase 9 |

**Changed since the second dry run:** 47 14 commits and 26 files since `269af12`; 48 5 and 9 since `ac9f960`; 49 6 and 18 since `88065ac`. The merges were not tried again, so the conflicts of section 8 are not confirmed for these commits.

**Take now, without doing it twice**
- In 50 alone: the ten stop reasons, the Cedar patterns, `gateway_policy_mode` (`suite.py` L307), rule 7, the documents of section 6. **Done** on 2026-12-23, rule 7 on 2026-12-24. The line numbers in sections 2, 3 and 6 are from before that.
- 47 at `852376d` was not taken (nothing is merged), so the bases of section 7 stay. Tried from `ad8d37d` to `852376d`: 2 conflicts, both in documents where 50 keeps its side. (V)
- Apply nothing from 50 before 48 is merged. 47 and 48 share the state `project47/bootstrap`, and a plan from 47's `bootstrap/` destroys the resources of Brief 8 (47 PLAN, "Shared state with `project48`"). Since 2026-12-24 `bootstrap/` is applied only from 48 (48 PLAN, open point 18; 47 pull request 46). That is a written rule: nothing stops a plain apply elsewhere. (V)

## 6. Out of date in project50, and the teardown

The list of 2026-12-22 ("not built yet", policy mode, names, `release.auto.tfvars`) was worked through on 2026-12-23 (section 5). Found on 2026-12-27, not an exhaustive review:

- PLAN.md says `live` serves version 3, and docs/agentcore-coverage.md gives 4 as the latest version (read on 12-25). 47 has merged `live_version = "5"` since.
- docs/mapping.md, M32 and M33, call the span allow-list and the raw model responses planned. Both have files in 47 (`agent/telemetry.py`, `agent/record.py`), not merged here.
- **State keys:** `backend.hcl.example` in `bootstrap/` and `infra/` still says `project46/`. The merge of 47 corrects it.

**Teardown: it would still remove what 1.0.0 needs.** 47's last step (17, "End") destroys the Runtime with `live`, and a bootstrap pull request in 48 then removes both CI roles and `rl-operator`; release, `verify`, rollback rehearsal and video need them. The step is unchanged in 47's PLAN.md, which does not record 50's decision that it waits (section 7, step 1 (a)). The CI roles trust only workflows of project47 (`bootstrap/variables.tf`, `github_repo`, in 47 and 48), so 50's pipeline cannot use them until that changes. 48's PLAN.md also removes its lab at the end ("Remove the lab"), with the approval flow that the video shows. (V)

## 7. Procedure

1. **Owner decides** (**all five decided**, (a) on 2026-12-23, (b) to (e) as recommended on 2026-12-24; (b), (c) and (d) are done in `tools/release_agent.py` and `evals/offline.py`): (a) 47's step 17 becomes a handover: 50 is then the only tree that applies `bootstrap/`, `infra/` and `infra-agent/`, the state keys stay, the CI trust moves to 50, teardown follows after 1.0.0 (**accepted 2026-12-23**); (b) rule 7 as option (a) of question 5; (c) `version` is semantic, 47's date becomes `build`; (d) replay may import boto3 but not call it, because Strands needs the import (this changes a rule in CLAUDE.md); (e) 48 keeps refusing the two D4 steps for 1.0.0, because each is a new root command on the node. *Check: answers in PLAN.md, an ADR for AWS access in CI.*
2. **Prepare 50:** the "in 50 alone" list; the owner adds the missing deny rules (48: 34, 49: 20, 47: 2). *Check: `evals` green, hash still `cfg-4ca657ff540c`.*
3. **Merge 47** with the commands below. In `local.py` take 47's `prompts.system_prompt()` and 50's `entry`; move the 7 D4 lines; add `evals` to the workflow checker. Leave out `agent/release.json` and `agent.auto.tfvars` (rule 7 fails on them, V), `release.yml`, and the jobs `plan` and `apply`. *Check: tests green, only `cedar` changes in the hash, security agent PASS.*
4. **Merge 48.** Take `bootstrap/` and `check_golden.py` whole; make the step-map test say that the D4 steps are refused. *Check: tests and golden files green; `terraform plan -lock=false` of `bootstrap/` destroys nothing.*
5. **Merge 49.** Keep 47's `agent_switch.py`; pass `entry`; give the inline SSM document a file or an exception; add the README tables. *Check: the 30 failures are gone; the 90 evidence IDs of the tasks are unchanged (true in the dry run, V).*
6. **Put the evaluator on the new core**; point `config_inputs.yaml` and `relevant_paths.txt` at the Runtime's files. `evals.yml` and `python.yml` then have to install boto3 with Strands: their "no boto3" step and the matching line of the security agent change in that pull request, not before, and only with the owner's agreement. On Windows the replay uses the selector event loop, which cannot start asyncio child processes; check that the core needs none. *Check: one changed word in `agent/core.py` or `agent/output.py` changes the hash.*
7. **Owner deploys** 50's runbooks (Lambda zip) and new cases, then one test call. *Check: live and local evidence IDs are equal.*
8. **Live evaluation, reference, release.** *Check: `release_agent.py check --release` passes.*

Run these only in a clean worktree or a fresh clone: `git read-tree -u --reset` overwrites uncommitted work without asking. The security agent reviews the result before the commit.

```
git fetch <sibling> refs/remotes/origin/main:refs/takeover/47   # bases: 32ab2bb is in 46, the other two in 47
git merge-tree --write-tree --name-only --merge-base=32ab2bb HEAD refs/takeover/47 > out.txt
git read-tree -u --reset $(head -1 out.txt)                      # tried: 210 files, 9 with markers
git checkout HEAD -- <the 7 shared files and agentcore-coverage.md>   # leaves only agent/local.py
```

Commit the result as a normal commit that names the commit taken; a second parent would bring in the sibling's history.

**Size.** 368 files change (313 new, 55 modified). Of the 32 conflicts, 20 are the shared documents and settings files, 12 are others. Tests alone took 34 minutes on this PC (8, 12, 14), so steps 3 to 5 fit into roughly an hour of Claude's time only if step 1 is decided and the siblings are finished (I). Reviews and CI of three pull requests come on top. Step 6 is separate, larger work.

**Not checked:** Terraform on the merged tree, anything live, and the tests of the owner-only tools. `tools/agent_switch.py` stayed unresolved in the dry run.

## 8. Second dry run, 2026-12-25

Same method and merge bases, in a fresh scratch clone, on 50 `f91cd03` with 47 `269af12`, 48 `ac9f960` and 49 `88065ac`. Nothing was merged into any repository. The three briefs are still not finished (47 and 48: live runs; 49: the owner's loop drills and kill switch).

| Merge | Conflicts | Offline tests that fail | Note |
|---|---|---|---|
| 47 | 9, the same files | `test_cost_report.py` (3) | plus the `evals` line in `tools/check_workflows.py`, made before the test run |
| 48 | 13, the same files | 51 in all | 39 missing deny rules, 3 cost report, 1 step map (D4, expected), 8 from the way the tests were run |
| 49 | 12 | 84 in all | table below |

**Changed since 2026-12-22**

- **Config hash:** `cfg-66a4d5e72b32` after the merges, not `cfg-3adcaebd08ee` as section 2 says. Only the `cedar` input differs: the templates `gateway/policies/*.cedar.tftpl` count since 2026-12-23. (V)
- **Brief 9's base:** since its recordings, 49 adds 2739 files under `drills/log-injection/`, and `d0fd16f` holds files that 49 never copied. A plain merge with that base reports them as deleted (112 conflict messages). Merge a commit of 49's tree with those 361 files restored from the base instead: 12 conflicts. (V) Those recordings include held-out cases and would enter this repository; the security gate has to see them.
- **Brief 9's defence:** D3 on, D2 off (49, DF1, 2026-12-24), so the takeover does not change the evidence text. (I)
- **47's cost report** (`tools/cost_report.py`) takes the expected cause of a drill from `cases/*/expected.json`, one per alert. With 50's cases that is not one, and its README markers are not in 50's README. (V)
- **Conflicts of 49 beyond the shared documents:** `agent/__init__.py` and `pytest.ini` (50's side), `agent/local.py` (50's side), `tools/agent_switch.py` (left open again).

**The 84 failures after the third merge**

| Count | Cause |
|---|---|
| 39 | deny rules of 48 and 49 are not in 50's `.claude/settings.json` (the owner adds them) |
| 20 | 49's tools call `run_tool_mode` without `entry` |
| 8 | artefact: `test_offline.py` run with `python -X utf8` under a user path with a non-ASCII letter; it passes without the option |
| 4 | README sections of 49 (and one cost table) that 50's README does not have |
| 3 | 47's cost report, as above |
| 3 | sentences that 49's tests expect in PLAN.md |
| 3 | files left in conflict or not collected (`agent_switch`, one Cedar test without `cedarpy`; it passes with it) |
| 2 | `injection-gate.yml` unknown to `tools/check_workflows.py` |
| 2 | step map of 48 (D4, and the inline SSM document of 49) |

The three policy-engine test files were run with `cedarpy` and pass (152 tests). The environment of 50 does not have it: add it to `requirements-ci.in` in the takeover.

## 9. Third dry run, 2026-12-27

Merged in scratch clones: 47 at `01ae8ad`, 48 at `e66b108`, 49 at `68a764a`. Targeted tests only, not the full suite.

- **Conflicts:** 12 with 47, 15 with 48, 14 with 49.
- **`agent/mcp_client.py` merges without a conflict and is wrong:** `OPTIONAL_TOOLS` and `tool_list_problem` end up defined twice, and the older copy of 50 wins. Remove it.
- **`rl_common/redact.py`:** differs between 47 and 49. Reconcile both at the merge.
- **Config hash:** `cfg-3f005b7dcee3` after the merges (47 changed one word of the prompt for its rollback test).
- **49's merge base `d0fd16f` is not on GitHub.** The owner's copy is a bundle outside this repository; keep it until the merge is done.
- **Not run:** the full suite, Terraform, CI, anything live. The deny-rule tests fail until the owner adds the rules.

Read in the code, not merged and not run:

- **The release path of 47 and the release tool of 50 do not fit yet** (section 4, question 3). To settle before or during step 3 (a proposal): `release_pr.py` calls `release_agent.py package`, and `release_json.py` accepts the added fields.
- **47's agent can submit a proposal** (`agent/submit.py`, only with `"submit": true`). The model is not offered the tool. It needs the `submit` method of 47's `agent/tools.py`; take that file and carry over the retry and the sorted keys of 50 (section 3).
- **47's `agent/mcp_client.py` also masks instance IDs, node names and IP addresses** in what it records. Keep that part in the merge.
