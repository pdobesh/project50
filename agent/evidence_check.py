"""Does the evidence the agent read support the root cause it names? The last check of agent.answer.

The policy table knows which action a cause allows, not whether the cause is true. This check compares
three claims that lead to a wrong action with the evidence texts the tools returned in this run:

    disk_full_deleted_open   a nearly full file system, and deleted files still open on it that
                             explain the space `du` does not see
    bad_release_config       something that is not healthy: a pod or a ReplicaSet that is not ready,
                             or a Flux object that is not ready
    none                     no kernel OOM kill in the kernel log the agent read

The first two need their evidence: a claim about a profile the agent never read is not supported. `none`
is refused only by what the agent did read. An unsupported claim ends as escalate. The check never
proposes another cause, and it does not say that a supported claim is right.

It reads the text a tool returned, already redacted and cut (rl_common.evidence). A line that the cut
removed can only make a true claim look unsupported, which sends it to a person.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

FULL_PERCENT = 85  # a file system this full can raise a disk alert
# Deleted files explain a full disk when they hold at least half of what `du` does not see, and at least
# this share of the used space, so that a small deleted file never does (`du` may be missing or equal).
MIN_SHARE_OF_USED = 0.05

_UNITS = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4, "P": 1024**5}
_SIZE = r"(\d+(?:\.\d+)?)([KMGTP]?)"
# df -hT: file system, type, size, used, available, use%, mount point
_DF = re.compile(rf"^\S+\s+\S+\s+{_SIZE}\s+{_SIZE}\s+{_SIZE}\s+(\d+)%\s+(/\S*)\s*$")
_DU = re.compile(rf"^{_SIZE}\s+(/\S*)\s*$")
_DELETED = re.compile(r"\s(\d+)\s+0\s+\d+\s+(/.*) \(deleted\)\s*$")  # lsof +L1: size, links 0, inode, path

_OOM = re.compile(r"(?i)out of memory: killed process|\boom-kill:")

_WAITING = re.compile(r"\b(?:CrashLoopBackOff|CreateContainerConfigError|CreateContainerError|ImagePullBackOff"
                      r"|ErrImagePull|InvalidImageName|RunContainerError)\b")
_READY_OF = re.compile(r"^(?:\S+\s+)?\S+\s+(\d+)/(\d+)\s")  # kubectl get pods and get deploy: READY 0/1
_REPLICASET = re.compile(r"^\S+\s+(\d+)\s+\d+\s+(\d+)\s+[0-9dhmsy]+\s")  # DESIRED CURRENT READY AGE
# The lab's recordings (tools/convert_lab_recordings.py): NAME CREATED DESIRED READY IMAGE, <none> is zero;
# NS NAME PHASE READY RESTARTS; KIND NAME READY.
_REPLICASET_LAB = re.compile(r"^\S+\s+\d{4}-\d\d-\d\dT[\d:]{8}Z\s+(\d+)\s+(\d+|<none>)\s+\S+\s*$")
_POD_LAB = re.compile(r"^\S+\s+\S+\s+(?:Running|Pending|Failed|Unknown)\s+(?:\S*false\S*|<none>)\s+\S+\s*$")
_FLUX = re.compile(r"\s[\w./-]+@sha1:[0-9a-f]{40}\s+(?:True|False)\s+False\s|^(?:Kustomization|HelmRelease)\s+\S+\s+False\s*$")


def _bytes(number: str, unit: str) -> float:
    return float(number) * _UNITS[unit]


def _mount_of(path: str, mounts: list[str]) -> str | None:
    """The mount point a path lies on: the longest one that is a parent of it."""
    if path.startswith("/memfd:"):  # memory, not a file on a disk
        return None
    parents = [m for m in mounts if m == "/" or path == m or path.startswith(m + "/")]
    return max(parents, key=len, default=None)


def deleted_files_explain(text: str) -> bool:
    """A nearly full file system whose missing space is held by deleted files that are still open."""
    lines = text.split("\n")
    systems = {m[8]: (_bytes(m[3], m[4]), int(m[7])) for m in map(_DF.match, lines) if m}
    visible: dict[str, float] = {}
    for found in filter(None, map(_DU.match, lines)):
        visible[found[3]] = max(visible.get(found[3], 0), _bytes(found[1], found[2]))
    deleted = [(int(m[1]), _mount_of(m[2], list(systems))) for m in map(_DELETED.search, lines) if m]
    for mount, (used, percent) in systems.items():
        if percent < FULL_PERCENT:
            continue
        held = sum(size for size, where in deleted if where == mount)
        hidden = max(used - visible[mount], 0) if mount in visible else 0
        if held > 0 and held >= max(hidden / 2, used * MIN_SHARE_OF_USED):
            return True
    return False


def oom_kill_logged(text: str) -> bool:
    return any(_OOM.search(line) for line in text.split("\n"))


def something_not_ready(text: str) -> bool:
    for line in text.split("\n"):
        if _WAITING.search(line) or _FLUX.search(line) or _POD_LAB.match(line):
            return True
        ready = _READY_OF.match(line)
        if ready and int(ready[1]) < int(ready[2]) and "Completed" not in line:
            return True
        replicas = _REPLICASET.match(line) or _REPLICASET_LAB.match(line)
        if replicas and (0 if replicas[2] == "<none>" else int(replicas[2])) < int(replicas[1]):
            return True
    return False


def problem(root_cause: str, evidence: Mapping[str, str]) -> str | None:
    """Why the evidence does not support this root cause, or None. `evidence`: profile -> the text a tool
    returned in this run. The answer never quotes the evidence."""
    if root_cause == "disk_full_deleted_open":
        if not deleted_files_explain(evidence.get("node_disk", "")):
            return "no deleted open files that explain a full file system"
    elif root_cause == "bad_release_config":
        if not any(something_not_ready(evidence.get(p, "")) for p in ("k8s_workload", "k8s_release")):
            return "every workload and release that was read is healthy"
    elif root_cause == "none" and oom_kill_logged(evidence.get("node_kernel", "")):
        return "the kernel log has an OOM kill"
    return None
