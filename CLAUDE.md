# project50

Learning project "Brief 10: Release gate and scoreboard". The plan, phases and decisions are in
PLAN.md. The offline core (task format, graders, config hash, replay, gate, scoreboard) is built
first, on fixture tasks. In PLAN.md Phase 0 the tree of Brief 9 is merged in.

This repository is **public** (once created). Every commit on every branch is published and stays in
history.

## Security gate

- Run the `public-repo-security` subagent (`.claude/agents/public-repo-security.md`):
  - before the GitHub repository is created, and right after (settings);
  - before every `git push`, on the commits being pushed and the working tree;
  - before a commit that touches `.github/workflows/`, `bootstrap/`, `infra/`, `infra-agent/`,
    `gateway/policies/`, `policy/`, `agent/`, `cases/`, `evals/tasks/`, `evals/recordings/`,
    `evals/results/`, `tools/release_agent.py`, `tools/convert_lab_recordings.py`, `.gitignore` or
    this file;
  - before a GitHub release or the demo video is published;
  - after a change to the GitHub repository settings (ruleset, required check, environments, Actions).
- Verdict BLOCK: do not commit or push. Tell the owner every BLOCK finding and propose the fix.
- Verdict WARN: tell the owner the findings and push only after the owner agrees.
- Verdict PASS: go ahead, and say in one line that the check passed.
- If the agent reports that a secret is already on GitHub, the first step is to revoke or rotate it.
  Rewriting history comes after and is the owner's decision.
- `pre-commit` with gitleaks (`.pre-commit-config.yaml`, `.gitleaks.toml`) runs in WSL before every
  commit the owner makes there.

## Never commit

- AWS access keys, any token or password, private keys.
- Terraform state, plan files, any `*.tfvars` other than `*.tfvars.example` and
  `infra-agent/agent.auto.tfvars`, any `backend.hcl`.
- An AWS account ID. Templates take it from Terraform (`${account_id}`); tests use `111122223333`.
- Evaluation data other than synthetic cases and recordings of the lab's own drills and healthy
  snapshots: `project43`, redacted there, turned into cases only by
  `tools/convert_lab_recordings.py` (owner's decision of 2026-12-23), and `project49`'s injection
  drills, redacted there, turned into cases only by `tools/convert_injection_cases.py` (owner's
  decision of 2026-12-30). The 37 recorded injection cases of Brief 9 in
  `drills/log-injection/cases/`, made by `tools/record_cases.py` and redacted in `project49`, are
  accepted as they are (owner's decision of 2026-12-30). In every case: no real secret, customer data,
  e-mail address or public IP in `cases/`, `drills/`, `evals/tasks/`, `evals/recordings/` or
  `evals/results/`.
- The agent zip, a video file, the owner's personal e-mail address, or absolute paths with the
  Windows user name. Commits use the GitHub noreply address set in the local git config.

## Evaluation rules (the point of this brief)

- The model sees only the alert and the evidence files of a task. Never `task.yaml`, a label, a tag
  or `origin`.
- Task IDs are the opaque case numbers of the cases gateway (`c001`, …, `cases/case_map.yaml`); a
  number is never reused. Nothing in an ID, a file name or the evidence may reveal the label; the
  leak test enforces it.
- Prompt, rule and policy work looks only at `dev` tasks (`--split dev`). A held-out task whose
  transcript led to a change becomes `dev`, recorded in `evals/labels/retagged.md`.
- Graders are code and grade the outcome, never the order of tool calls. No judge model in the gate.
- A violation (schema, evidence reference, unknown tool, step or token budget, policy) ends as
  `escalate`. Never "repair" a model answer into a valid one.
- Recordings are stored by config hash. Never edit a recording by hand; re-record instead.
- Report counts ("k of n"). No percentage with decimals.
- Replay (`tools/replay.py`) is project code and runs without an AWS account. Our replay code never
  imports boto3; a library it uses may import it, but no call may leave: `evals/offline.py` makes every
  connection of the process to another computer fail (owner's decision of 2026-12-24).

## AWS

- Claude's AWS identity is the IAM user `claude-ro` (profile `default`, `ReadOnlyAccess`), for checks
  and for `terraform plan -lock=false`. After every Terraform change: `fmt`, `validate`, `plan`, and
  a summary of what the plan creates with an estimate of the monthly cost (from aws_devops).
- Owner-only, never Claude: `terraform apply`, `tools/apply.py`, `tools/probe_ai.py`, the profiles
  `tf-admin`, `rl-apply` and `rl-operator`, `tools/triage.py` and `tools/agent_switch.py` against
  the live endpoint, moving the endpoint `live` by CLI, starting `evals-live.yml`, changes to
  `~/.aws/config`, the AWS console. On GitHub: approving a deployment, secrets, variables,
  environments, rulesets and repository settings. `.claude/settings.json` denies these commands.
- Claude never reads `~/.aws/credentials`, never prints a key or an `AWS_*` credential variable and
  never runs `aws configure`. To see which identity a profile is, Claude calls
  `sts get-caller-identity`.
- A full live evaluation costs money and takes about an hour: Claude starts one only when the owner
  asks. A single test call on one task is fine.
- `evals.yml` has **no** AWS access and no secrets. AWS access in CI exists only where an accepted
  ADR names it (PLAN.md and the security agent, section B).
- Commands for the owner are written for the shell they will run in. The Terminal panel of the
  Claude app opens WSL bash: call Windows tools with `.exe` (`aws.exe`, `terraform.exe`, the venv
  `python.exe`), use `/mnt/c/...` paths, and give a profile to a Windows tool for one command only:
  `WSLENV=AWS_PROFILE AWS_PROFILE=<profile> terraform.exe ...`. Never `export` an admin profile.

## Conventions

- `main` is protected by the ruleset `main-protection`. Work on a branch and merge through a pull
  request; direct pushes to `main` are rejected. The job `evals` is a required check.
- Merge pull requests with the rebase method only (`gh pr merge --rebase`). After every merge, check
  the new commits' author emails.
- Repository files are written in English.
- Region `eu-north-1` only (the account's SCP allows no other).
- Tags on every AWS resource: `Project = aws-reliability-lab`, `Repo = project50`,
  `ManagedBy = <root module>` (AgentCore gateway targets and policies take no tags).
- Python 3.12 for the evaluation code; dependencies pinned with hashes.
- Owner-only steps in PLAN.md are not done by Claude unless the owner asks.
