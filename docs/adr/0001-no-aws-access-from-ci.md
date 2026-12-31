# ADR 0001: No AWS access from CI

Date: 2026-12-13. Status: accepted.

In project47: superseded for the deploy of `infra-agent/` and the agent zip only, by
`0007-oidc-deploy-of-the-agent.md` (accepted there on 2026-12-17). The premise "no OIDC provider" no
longer holds since 2026-12-14.

In project48 (note of 2026-12-22): this ADR holds in full. ADR 0007 changes nothing here: its roles
trust `project47` only, and none of its jobs is brought over. This tree has no `triage-agent/`: the
evaluation is `evals/`, run in CI by `python.yml` (`python -m evals.ci`); recordings are under
`recordings/<label>/`, and Brief 5's run is archived in `recordings/v1/2026-12-15/`.

## Context

Brief 5 says GitHub Actions cannot reach AWS in this account and points to
`docs/adr/0002-no-oidc-in-this-account.md` of an earlier brief. That file does not exist (Briefs 3 and 4
were not done), so the fact is recorded here.

The account is on the AWS Free plan. Its organization's service control policy denies
`iam:CreateOpenIDConnectProvider` to every principal, the owner's admin identity included. The owner hit
this on 2026-11-12 in an earlier exercise, and on 2026-12-13 the account still has no IAM OIDC identity
provider. GitHub OIDC is therefore impossible, whatever the role trust policies say.

That earlier exercise worked around it with IAM users whose long-lived access keys sit in GitHub Secrets
of a private repository. This repository is public, the brief wants CI free and repeatable, and the
agent's evaluation does not need AWS once the model responses are recorded.

The agent's evaluation must still run on every pull request that touches `triage-agent/`.

## Decision

CI has no AWS identity of any kind: no OIDC (not possible here), no `id-token: write`, no AWS access keys
in secrets, no AWS repository variables. Every call to Bedrock happens on the owner's machine with
profile `rl-triage`. Each live run saves every raw model response under `triage-agent/recordings/<date>/`,
after redaction. CI runs `python -m evals.run --replay <dir>`, which feeds those recordings through the
same parsing, schema check, evidence-reference check, policy and metrics, and fails on regressions.

Replay rebuilds every request and compares its SHA-256 with the recorded one. A mismatch means the prompt
or the tools changed and the recordings are stale; replay then fails with "re-record".

## Consequences

- CI is free and repeatable: the same recordings give the same metrics on every run.
- A pull request cannot spend money or use the AWS account, whoever opens it, and no AWS key can leak from
  a public repository's CI.
- Replay does **not** test the IAM role, throttling and backoff, latency, or how the current model
  version behaves. A model update changes nothing in CI until someone re-records.
- Changing the system prompt or a tool needs a new local live run and new recordings in the same pull request.

## Amendment, 2026-12-23

The context above is out of date: since 2026-12-14 the account has a GitHub OIDC provider (owned by
`projekt41`), and `project47` deploys its agent through it. The decision stays for this repository:
`evals.yml` has no AWS access. Any workflow here that needs AWS (a live evaluation, the deployment after
the takeover) needs its own accepted ADR first.

## Amendment, 2026-12-30

One such ADR exists: `0009-publish-of-release-yml.md` gives AWS access to the job `publish` of
`release.yml` and to nothing else. `evals.yml` and every other job stay without it. The note of
project48 above is out of date: since the owner's apply of `bootstrap/` on 2026-12-30 the two CI roles
trust this repository and no longer `project47`.
