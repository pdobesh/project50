# Takeover of Briefs 7 to 9 into project50: dry run, 2026-12-22

**Nothing is merged yet.** This is what a trial merge in a scratch clone showed, and the order of work for Phase 0. Section 7, step 1 lists what the owner has to decide first.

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
| tool_manifest | `gateway/tools.schema.json`, `agent.tools:report_spec` | same | the same evidence tools; the answer tool comes from `agent/output.py` |
| output_policy | `rl_common.policy` | same | same |
| cedar | patterns `*.cedar`: 0 files | 0 files: the templates end in `.cedar.tftpl` | 4 templates in `gateway/policies/`, 2 in `infra-approval/policies/` |
| limits | 6 calls, 40 000 tokens | same | `agent/limits.py`: the same two, plus 8 tool calls, a loop stop, 2 answer attempts, 90 s |

The hash stays `cfg-3adcaebd08ee` through all three merges. With inputs that name the Runtime's files, five of the six change (all but `output_policy`). (V)

**D4 fits 47:** prompt, schema and `report_triage` accept the three causes and both steps, also at `852376d`. **D4 does not fit 48:** `rl_common/runbook.py` L16-26, `infra-approval/ssm/rl-runbook.yaml` L18-20 and `gateway/functions/proposal/tool.json` L39 know only the two old steps. 48 refuses the new ones: safe, but a correct answer cannot be approved. (V)

## 3. Can `evals/suite.py` still drive the agent?

**The old loop: yes.** After the merge of 47 all evals tests pass, replay and the live path with a fake client included. A real live run no longer waits for 47's files: both gateways now serve `proposal___submit_proposal` too, and since 2026-12-25 50's `agent/tools.py` and `agent/mcp_client.py` accept that one extra tool. (V in code, not run live) At the merge Brief 7's `agent/tools.py` and `agent/mcp_client.py` replace these two files. 47's `tools.py` at `269af12` has the same tool-list check, but it does not send a dropped tool call again and does not sort the keys of a tool result: carry both over by hand, or recordings made before the merge may no longer replay. (V in code; the effect on replay is I)

**The new core: no.** These parts are missing (V):

| `suite.py` needs | New core |
|---|---|
| `MODES[...](client, path, Recorder, gateway=, entry=)`, L249, L338 | `core.run_triage(alert, tools, model, system_prompt, limits)`, L53-62: no recorder, no case folder, no single-shot mode |
| `ReplayClient`, `PromptDrift`, `ReplayExhausted`, L250-254 | nothing. Strands imports boto3: allowed since 2026-12-24, the network is forbidden instead (`evals/offline.py`) |
| `steps[].latency_ms`, `unknown_tool_requested`, L110-118 | not in `Triage`; `outcome` and the token counts are |
| stop reasons known to `evals/graders/common.py` L7-12 | 10 of its 16 reasons raise `UnknownViolation` |
| `INFERENCE`, `MAX_CALLS`, `MAX_TOKENS_PER_RUN`, L301-302 | in `agent/model.py` and `agent/limits.py` |

## 4. The ten questions of docs/release.md, section 9

3 answered, 1 half, 6 open. Files are 47's unless marked.

| # | Question | State | Proof |
|---|---|---|---|
| 1 | Who builds the zip | answered: 47 | `tools/package_agent.py` L317, `release.yml` L31-73 |
| 2 | Fields, form of `version` | half: run ID is `published_by_run`, the version is still a date | `tools/publish_zip.py` L130, `tools/release_json.py` L20; 50 `tools/release_agent.py` L41 |
| 3 | Who writes `config_hash`, `results`, changelog | open | `tools/release_pr.py` L37, L122; `tools/release_json.py` L40 refuses extra keys |
| 4 | `RL_CONFIG_HASH` | open | `agent/runtime_app.py` L40-45, `infra-agent/tests/agent.tftest.hcl` L99-100 |
| 5 | Rule 7 and `runtime_version` | open, 50's own | 50 `tools/release_agent.py` L113-117, `evals/gate.py` L45 |
| 6 | Smoke test before `live` moves | open: only `live` is allowed | `bootstrap/policies/parts/rl-operator-agent.json.tftpl` L10-13; PLAN L139-140 |
| 7 | Frozen control task | open: the source is always live | `agent/runtime_app.py` L50, L114 |
| 8 | Names | answered | `infra-agent/agent.auto.tfvars` L8, `infra-agent/outputs.tf` L6 |
| 9 | Profile of `verify` | open: may only invoke and stop | the file of question 6, L7-8 |
| 10 | Agent files | answered; mapping them in `config_inputs.yaml` is 50's work | `tools/package_agent.py` L61-71 |

## 5. Wait for, or take now

**Wait for**
- 47, steps 10b to 12: first model run on the Runtime, kill switch, rollback.
- 47, step 15: `agent/local.py` on the new core and raw responses saved. Decision A7 (PLAN L369) saves them for Brief 10's replay, but the step is a SHOULD after all live drills. Ask to move it up.
- 48: `bootstrap/` (5 commits since 12-21) and the six live runs.
- 49: eleven cases recorded again, the freeze, the held-out run, and decision DF1. DF1 can switch field abstraction on by default; that changes the evidence text and so every recording of 50 (I).

**Take now, without doing it twice**
- In 50 alone: the ten stop reasons, the Cedar patterns, `gateway_policy_mode` (`suite.py` L307), rule 7, the documents of section 6. **Done** on 2026-12-23, rule 7 on 2026-12-24. The line numbers in sections 2, 3 and 6 are from before that.
- 47 at `852376d`. The next merge uses that commit as its base and brings only what is new. Tried from `ad8d37d` to `852376d`: 2 conflicts, both in documents where 50 keeps its side. (V)
- But apply nothing from 50 before 48 is merged. 47 and 48 share the state `project47/bootstrap`, and a plan from 47's `bootstrap/` destroys the 16 resources of Brief 8 (47 PLAN, "Shared state with `project48`"). Proposal S1 there: until the handover `bootstrap/` is applied only from 48, `infra/` and `infra-agent/` only from 47. (V)

## 6. Out of date in project50, and the teardown

- **"Not built yet":** PLAN.md L9-27, L66-69, L85-86, L353-356; docs/release.md L7-12, L189-190; docs/video-script.md L10-19; docs/agent-card.md L27, L41-43, L56, L91-93; docs/agentcore-coverage.md L13-14. The Runtime exists and `live` serves version 3 (47 PLAN L41 at `269af12`).
- **Policy mode:** docs/mapping.md L43, L77-79; docs/agentcore-coverage.md L15; docs/agent-card.md L38; docs/buy-or-build.md L10-14. Both gateways are in `ENFORCE` since 12-18 (47 PLAN L38, L290-293).
- **Source of the takeover:** PLAN.md L175-176 copies "the final Brief 9 tree". 49 holds 99 files and is not the sum of the others.
- **Names:** PLAN.md L140-144, L517, L524; docs/release.md L71-76, L233-235. `release.auto.tfvars`, `latest_version`, `CONFIG_HASH`, `AGENT_VERSION`, `git_dirty` and `zip_bytes` do not exist in 47's release.
- **Hash and files:** PLAN.md L291 (`cfg-c36a22e78b2a`), L206-243 (layout), L368-369 (Cedar comes from 47, not 49); docs/mapping.md L68 (`agent/telemetry.py` exists).
- **State keys:** `backend.hcl.example` L4 in `bootstrap/` and `infra/` says `project46/`. The merge of 47 corrects it.

**Teardown: yes, it would remove what 1.0.0 needs.** 47's last step (17, "End") destroys the Runtime with `live`, and a bootstrap pull request in 48 then removes both CI roles and `rl-operator`; release, `verify`, rollback rehearsal and video need them. 48 (PLAN L319) removes the approval flow that the video shows. Even if the CI roles stay, they trust only workflows of project47 (`bootstrap/roles.tf` L129-135), so 50's pipeline cannot use them. (V)

## 7. Procedure

1. **Owner decides** (**all five decided**, (a) on 2026-12-23, (b) to (e) as recommended on 2026-12-24; (b), (c) and (d) are done in `tools/release_agent.py` and `evals/offline.py`): (a) 47's step 17 becomes a handover: 50 is then the only tree that applies `bootstrap/`, `infra/` and `infra-agent/`, the state keys stay, the CI trust moves to 50, teardown follows after 1.0.0 (**accepted 2026-12-23**); (b) rule 7 as option (a) of question 5; (c) `version` is semantic, 47's date becomes `build`; (d) replay may import boto3 but not call it, because Strands needs the import (this changes a rule in CLAUDE.md); (e) 48 keeps refusing the two D4 steps for 1.0.0, because each is a new root command on the node. *Check: answers in PLAN.md, an ADR for AWS access in CI.*
2. **Prepare 50:** the "in 50 alone" list; the owner adds the missing deny rules (48: 34, 49: 20, 47: 2). *Check: `evals` green, hash still `cfg-3adcaebd08ee` (V).*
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
