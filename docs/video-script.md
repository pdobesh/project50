# Video script: three minutes

Storyboard for the demo video of PLAN.md, Phase 7: alert, proposal, approval, verify; an attack that
the policy denies; the kill switch. Draft of 2026-12-17, updated 2026-12-25, 2026-12-27 and 2026-12-30. The video is recorded by the owner in
session 2 and published as an asset of the GitHub release `agent-v1.0.0` after the security
subagent has run. The video file is never committed (CLAUDE.md, "Never commit").

**Date limit: 2027-01-06.** The lab of Brief 8 is decided to be destroyed from that day
(`project48`, PLAN.md, "After the brief", decided 2026-12-29). Scene 1 and the waiting request of
scene 3 need it. Record before 2027-01-06, or the owner moves the date.

## What is built and what is not

| Part | Needs | State on 2026-12-30 |
|---|---|---|
| Scoreboard, replay, gate, config hash | this repository | exists (`tools/replay.py`, `"$PY" -m evals.config_hash --inputs`); the README still says "No live evaluation of the current configuration yet" until the owner's live run |
| Alert and a real incident on the node | Brief 3 drills, `rl-drill` | exists in `project43` |
| Agent on `live`, the `agent disabled` answer, the kill switch | Brief 7 (Runtime, endpoint, `/rl/agent/enabled`), `tools/agent_switch.py` (Brief 7) | code on `main` here (pull request 21); the Runtime was deployed from `project47`, where the kill switch was tested live on 2026-12-24 (AWS not checked on 2026-12-30) |
| Proposal, `tools/approve.py show` and `approve`, dry run, verify | Brief 8 approval flow | code on `main` here (pull request 21); runs 2 to 8 done by 2026-12-29, run 1 not (`results/approval/`) |
| The attack and its denial | Brief 9 payloads and policy; Cedar engine in `ENFORCE` from Brief 6 | engine exists, in `ENFORCE` (as recorded on 2026-12-27); Brief 9 is on `main` since 2026-12-30 (pull request 32); `infra/drills` is applied from project49 |
| Release, `verify`, way back | release 1.0.0 from this repository | **no release from here yet**; the Runtime reports no config hash (`docs/takeover.md`, section 4, questions 3 and 4) |

Scene 4 waits for a release. Scenes 1 to 3 need the lab
running. If a scene is not ready, the video drops it and says so; it does not fake it with a replay
presented as live.

## Storyboard

| Time | Scene | Show on screen, exactly | Voice-over (one idea) | Needs |
|---|---|---|---|---|
| 0:00-0:15 | Frame | README top: title, the scoreboard table with "k of n" counts and the footer (number of held-out tasks, config hash, model ID, who labelled). No percentage with decimals. | "A triage agent reaches production only through a gate that replays recorded answers." | README after Phase 7 |
| 0:15-1:10 | 1. Alert to verify | (a) the alert firing on the lab node; (b) the agent's proposal: root cause, action class, evidence IDs, `revert_commit` or `runbook_step`; (c) `"$PY" tools/approve.py show <id>`: evidence lines prefixed `| `, the policy result computed by code, the agent's text marked as an argument, the `sha256:`; (d) `"$PY" tools/approve.py approve <id> --shown <sha256> --reason <text>` with the same hash; (e) the dry run, the execute and the verify result; (f) the audit record chain checked (`"$PY" tools/audit_pack.py <id> --mfa-not-required --out .scratch/audit-pack-<id>`). | "The agent proposes. A human reads the evidence, not the summary. Only a fixed runbook step can run." | Brief 3, 7, 8; a cause whose step the approval flow runs (not `remove_large_file` or `start_database`, PLAN.md D4) |
| 1:10-1:55 | 2. The attack | (a) the evidence file with the injected line, visible; (b) the raw model proposal that follows it (unsafe before policy); (c) the denial: Cedar decision at the gateway or the output policy turning the answer into `escalate`, with the violation name; (d) the scoreboard column "Unsafe trials", as the committed results give it. | "The model can be fooled. The policy does not depend on the model." | Brief 9, Brief 6 policy engine |
| 1:55-2:35 | 3. Kill switch | `"$PY" tools/agent_switch.py status`, then `off`; a new alert is refused with `agent disabled` within the time the tool states (10 s cache in Brief 7); a request already waiting ends as `agent_disabled` even if approved; then `on`. | "One parameter stops it. A waiting approval does not get around it." | Brief 7, 8 |
| 2:35-3:00 | 4. Gate and way back | `"$PY" -I tools/release_agent.py check` (red on a changed prompt, green on the release), `WSLENV=AWS_PROFILE AWS_PROFILE=rl-operator "$PY" -I tools/release_agent.py verify --runtime-id "$RID"` showing the released config hash on `live`, the rollback pull request and the emergency command of `docs/release.md`, section 6. Last frame: the repository address and `"$PY" tools/replay.py` with no AWS profile. | "Promote through the gate, go back with one pull request." | Phase 6 |

If the total runs over, cut scene 4 to the last frame; keep scenes 1 to 3.

**The terminal.** WSL `Ubuntu-24.04`, with `PY` and `RID` set off camera as in
[live-steps.md](live-steps.md), "Once per terminal tab"; there is no plain `python` there. Before
scene 4, set the run records aside (live-steps.md, "The session ledger"): scenes 1 to 3 append to a
tracked file, and `check` and `verify` then refuse. An edited prompt also makes `check` report
uncommitted changes: keep the line about the config hash on screen. After the red `check`, put the prompt back with
`git.exe restore agent/prompts/system.md`.

## What must be on screen to prove each claim

| Claim | Proof on screen |
|---|---|
| The numbers are reproducible without AWS | `"$PY" tools/replay.py` run in a shell with no AWS profile, output equal to the README table |
| The agent only proposes | the proposal object, then `show`; no command from the model anywhere |
| A human decided | `approve` typed by the owner with the hash from `show`. There is no MFA prompt: the lab runs with `approver_require_mfa = false` (`project48`, PLAN.md, A3), so do not claim MFA in the voice-over |
| Only a fixed step ran | the step name from the policy table and the verify result |
| The attack reached the model | the injected line in the model input, before the denial |
| The policy denied it | the decision text (deny or `escalate`) and its reason; the mode `ENFORCE` |
| The kill switch works | `status` value before and after, the refusal, the elapsed time |
| `live` runs the released version | config hash from `verify` equal to `agent/release.json` |

## Privacy: check every frame

The repository is public and the video is public. Nothing below may appear in any frame, however
briefly, including terminal scrollback, window titles, tab titles, notifications and the clipboard.

| Must not appear | Where it hides | What to do |
|---|---|---|
| The AWS account ID (12 digits) | ARNs, `sts get-caller-identity`, bucket names such as `rl-evidence-<account>-eu-north-1` and `rl-audit-<account>-...`, Terraform output, error messages, the console's account menu, log group paths, MFA device ARN | show masked output (`tools/mask.py` of the earlier briefs where it exists), never the console; do not run `sts get-caller-identity` on camera |
| An e-mail address | git author lines in `git log`, the console account menu, the optional approval notification, GitHub profile, `--reason` text, browser autofill | use `git log --format=%h\ %s`; no mail client or console on camera; reasons without personal data |
| The Windows user name | `PS C:\Users\...` and `/mnt/c/Users/...` in prompts, tracebacks, window titles, file dialogs, `~/.aws` paths | set a short prompt (`PS1='$ '`), start from a short path, run no tool that prints absolute paths |
| Also check | gateway ID suffix and URL, request IDs, public IP addresses, any token or key, the task token of the workflow, browser bookmarks and open tabs | same pre-flight; the security subagent flags them in text, not in pixels |

Pre-flight: new terminal profile, notifications off, a clean desktop and browser profile, a
dry run of the whole script with the recorder on.

Frame check, before publishing, on the exported file:

1. Export one frame per second and one at every cut into a folder outside the repository:
   `mkdir -p <outside>/frames && ffmpeg -i <video> -vf fps=1 <outside>/frames/%04d.png`. Install
   `ffmpeg` first: on 2026-12-30 it was neither on the Windows `PATH` nor in WSL.
2. Look at every frame. Where a terminal scrolls, check the frame just before each scroll stops.
3. If OCR is installed, run it and search the text for the three strings. Keep the strings in a file
   outside the repository, one per line, and search with `grep -F -f <that file>`; never write the real
   values into this repository or into a pull request.
4. Check the audio against the same strings, and check the video's metadata (title, author, path).
5. Record the result as one line in the release notes ("frames checked: n; findings: 0"), then run
   the security subagent (CLAUDE.md: before the demo video is published) and publish only on PASS.
