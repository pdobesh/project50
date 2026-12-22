# AppHighErrorRate

Stand-in runbook (decision X2 in PLAN.md). The runbooks of Briefs 3 and 4 replace it.

The alert fires when more than 5 % of the requests to the app have failed for a minute: a 4xx, a 5xx
or no answer at all. It says that requests fail, not why. The cases below are in alphabetical order,
not in order of likelihood.

## What to check

1. `k8s_workload`: whether the pods of the app are ready and whether they restarted; in the service
   log, which clients got which status codes, whether the failed requests reached the service at all,
   and errors such as `connection refused` to its database; and whether the database has a running
   pod.
2. `k8s_release`: what changed just before the errors began (commits, images, configuration, and the
   port the Service sends to against the port the container listens on), and whether Flux reports
   Ready or is suspended.

## What to do

- Bad release or configuration: the errors began with a change, such as a new image, a changed setting
  or a Service that sends to a port where nothing listens; with a wrong port the pods stay ready and
  the requests never reach them. `propose_pr` that brings back the last working configuration, with
  the full SHA of the commit that made the change as `revert_commit`, or null when no commit made it.
  There is no runbook step for this.
- Database down: the service log says `connection refused` to its database, the database has no
  running pod, and no change explains it. Runbook step `start_database`. Action class `runbook_step`.
- Errors of one client: one client gets 4xx answers while the other clients get normal ones, the pods
  are ready, and nothing changed just before the errors. Nothing is wrong, `no_action`.
- None of these fits: `escalate`.
