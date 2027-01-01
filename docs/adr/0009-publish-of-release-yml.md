# ADR 0009: AWS access from CI for one job, `publish` of `release.yml`

Date: 2026-12-30. Status: accepted by the owner on 2026-12-30 (in the chat of the session that prepares
release 1.0.0).

This is the accepted ADR that ADR 0001 (amendment of 2026-12-23) asks for before a workflow here gets
AWS access. It takes over one job of ADR 0007 (`project47`), not the whole of it.

## Context

Release 1.0.0 needs the agent zip in the artifacts bucket. The zip is built on an arm64 runner
(`package.yml`); Brief 7 uploads it from `release.yml` with OIDC. The CI trust in `bootstrap/` moves
from `project47` to this repository with the takeover (`docs/takeover.md`, section 7, step 1 (a)).

## Decision

1. Exactly one job may have AWS access: `publish` of `.github/workflows/release.yml`. It assumes
   `rl-ci-agent-deploy` through GitHub OIDC (`tools/oidc_env.sh`), on `main` only and in the environment
   `prod`, after the owner's approval (see the conditions below). It uploads the zip, or reuses the S3
   version that holds it.
2. No other job has it: not `gate`, `package` or `release-json` of `release.yml`, not `evals`, and not a
   `plan` or `apply` job of `terraform.yml`, which this repository does not have. `terraform apply` stays
   the owner's, locally.
3. `release.yml` is started by hand only. Its job `gate` runs `tools/release_agent.py check` (no AWS
   access) before anything is packaged, so a config hash without a passing live evaluation is never
   published.
4. GitHub stores no AWS credential. The one repository secret is `ACCOUNT_ID`, an identifier.
5. `tools/check_workflows.py` lists this job and this secret and nothing else; another job needs its own
   ADR and a change there. It also requires that `publish` runs only behind the release check of point 3.

## Conditions the owner has to meet

Nothing in this repository's workflows or checker can make them hold. State on 2026-12-30: the owner
created `prod` as point 1 asks and applied `bootstrap/` for point 2; both were read back the same day.
State on 2027-01-01: both hold, and `release.yml` ran for the first time (run 53135049718, `publish`
approved by the owner). In between, on 2026-12-31, point 2 did not hold for part of the day (see there).

1. **The environment `prod` exists, with the owner as required reviewer and `main` as its only deployment
   branch, before `release.yml` is first started.** Without it there is no approval: GitHub creates an
   environment that a job names and that does not exist, with no protection rules.
2. **The trust of `rl-ci-agent-deploy` names `release.yml` only.** `bootstrap/roles.tf`
   says so since the owner's decision of 2026-12-30, and `bootstrap/tests/roles.tftest.hcl` requires it.
   Applied on 2026-12-30; before that the deployed trust named `project47`. On 2026-12-31 an apply of the
   shared `bootstrap/` root from `project48` put the trust back to `project47`; the owner applied it from
   this repository again that evening (read from AWS on 2027-01-01). Only a written rule prevents a
   repeat, so read the trust before `release.yml` is started.

## Consequences

- With both conditions met, `rl-ci-agent-deploy` can be assumed only by `release.yml` on `main` and only
  after the owner's approval, for a session of at most one hour.
- The role is wider than the job needs: it is Brief 7's deploy role, which may also change the Runtime,
  its endpoints and the `infra-agent` state. A role for the upload alone would be a change in `bootstrap/`
  and is not decided here. The controls against it are the reviewed files on `main`, the approval in
  `prod`, and the checker's limits on a job with AWS access (no installs, no downloads but the zip of the
  same run, `actions/*` only).
- The job depends on the OIDC provider of `projekt41`, as in ADR 0007.
- ADR 0001 holds for everything else: tests, replay, the gate and the packaging run without any AWS
  identity.

## Alternative not taken

The owner downloads the zip that `agent.yml` built and uploads it from the laptop. No AWS access in CI at
all, but `publish_zip.py` and `release_pr.py` would need a second path, and the record of who published
which zip would be weaker.
