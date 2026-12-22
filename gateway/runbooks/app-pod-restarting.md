# AppPodRestarting

Stand-in runbook (decision X2 in PLAN.md). The runbooks of Briefs 3 and 4 replace it.

The alert fires when a container of the app has restarted in the last 3 minutes. It says that a
restart happened, not why. The cases below are in alphabetical order, not in order of likelihood.

## What to check

1. `k8s_workload`: which container restarted, when and how often; its Last State with the reason and
   the exit code; the events and the previous log from just before the restart; its memory limit; and
   whether it has been Ready since.
2. `node_kernel`: whether a memory cgroup OOM kill hit this container at that time.
3. `k8s_release`: whether a release or a configuration change went out just before the restart,
   whether its ReplicaSet is fully ready, and whether Flux reports Ready.

## What to do

- Failed liveness probe: the events show `Unhealthy` with `Liveness probe failed` for this container
  and then `Killing`, the kernel log has no OOM kill, and memory is below the limit. The last state is
  `Completed` with exit code 0 when the process stops cleanly as the kubelet asks, else `Error` with
  exit code 143 or 137. `propose_pr` that fixes the probe or the endpoint it calls, in the GitOps
  repository. There is no runbook step for this.
- OOM kill: the kernel log shows one for this container, and its last state is `OOMKilled` with exit
  code 137. `propose_pr` that raises the memory limit or lowers the setting that drives memory use,
  in the GitOps repository. There is no runbook step for this.
- Restart without an incident: neither of the two above, the previous log or a finished release
  explains the restart, the restart count has stopped growing, and the container has been Ready since.
  Nothing is wrong, `no_action`.
- None of these fits: `escalate`.
