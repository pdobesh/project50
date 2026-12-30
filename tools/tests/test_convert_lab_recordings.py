"""tools/convert_lab_recordings.py on small hand-made recordings in the layout of the lab's recorder.

The texts have the form and the size of the real ones, with invented names and times. No real recording
is copied: a held-out one must stay unread (PLAN.md T4).
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import shutil
from collections import Counter
from pathlib import Path

import pytest
import yaml

from evals import baseline_rules, tasks
from rl_common import policy
from rl_common.evidence import LIMIT_CHARS, PROFILES, prepare
from tools import convert_lab_recordings as lab
from tools import migrate_brief5_cases as migrate

ALERTS = {"NodeFilesystemAlmostFull", "AppPodRestarting", "AppHighErrorRate"}
PODS = ("app-5c9d7b6f4d-h2k8x", "app-5c9d7b6f4d-w7z3q")
SHA = "0123456789abcdef0123456789abcdef01234567"
FS = "container=node-exporter,device=/dev/loop0,endpoint=http-metrics,fstype=ext4,instance=<private-ip>:9100,job=node-exporter,mountpoint=/var/lib/rl-drill,namespace=monitoring-node,pod=node-exporter-x7k2p,service=node-exporter"
DBUS = "dbus-brok 2493 dbus   12u   REG    0,1   2097152     0    4 /memfd:dbus-broker-log (deleted)"
DF_ROOT = "Filesystem     Type  Size  Used Avail Use% Mounted on\n/dev/nvme0n1p1 xfs    30G  6.3G   24G  21% /"
DF_DATA = "Filesystem     Type  Size  Used Avail Use% Mounted on\n/dev/loop0     ext4  974M  919M   39M  96% /var/lib/rl-drill"
LSOF = "COMMAND    PID USER   FD   TYPE DEVICE  SIZE/OFF NLINK NODE NAME"


def head(text: str, size: int) -> str:
    """A section the way evidence.sh cuts it."""
    return text if len(text) <= size else text[:size] + "\n[cut]"


def tail(text: str, size: int) -> str:
    return text if len(text) <= size else "[cut]\n" + text[-size:]


def alert(name: str, on: str = "", state: str = "firing") -> str:
    return json.dumps({"alert": name, "state": state, "since": "2026-12-20T10:12:18.002694571Z", "on": on}, separators=(",", ":"))


def history(name: str) -> str:
    return json.dumps({"alert": name, "state": "firing", "intervals": [["2026-12-20T10:13:25Z", "2026-12-20T10:15:05Z"]]}, separators=(",", ":"))


def log(*lines: str) -> str:
    return "\n".join(f"2026-12-20 10:{10 + n}:13,716 INFO {line}" for n, line in enumerate(lines))


def status(ready: str = "true", restarts: int = 0, last: str = "//") -> str:
    return f'phase=Running node=lab-node started=2026-12-20T09:29:40Z\napp ready={ready} restarts={restarts} state={{"running":{{"startedAt":"2026-12-20T10:14:13Z"}}}} last={last}'


LISTENING = f"service listening on :8080 version={SHA} drill_hooks=True"
WATCHDOG = alert("Watchdog")
CLUSTER_PODS = [f"app               {pod}                      Running     true             0" for pod in PODS] + [
    f"monitoring        kps-component-{n:02}-6f8fbfd6d-bl8k6                       Running     true,true        0" for n in range(20)]


def pod(**changes: str) -> dict:
    return {
        "status": ("0", status()),
        "resources": ("0", 'app requests={"cpu":"50m","memory":"64Mi"} limits={"cpu":"500m","memory":"128Mi"}'),
        "events": ("0", "<nil>                  Normal    Scheduled   <none>\n2026-12-20T09:29:41Z   Normal    Pulling     1"),
        "logs": ("0", tail(log(LISTENING, *["request GET / 200 agent=loadgen"] * 19), 800)),
        "previous-logs": ("1", 'Error from server (BadRequest): previous terminated container "app" in pod "app-5c9d7b6f4d-h2k8x" not found'),
    } | {name.replace("_", "-"): value if isinstance(value, tuple) else ("0", value) for name, value in changes.items()}


HEALTHY = {
    "cluster": {
        "nodes": ("0", "lab-node   True   v1.37.3+k3s1"),
        "pods": ("0", head("\n".join(CLUSTER_PODS), 1300)),
        "flux": ("0", "Kustomization   app           True\nHelmRelease     kps           True"),
        "warnings": ("0", tail("\n".join(f"2026-12-20T09:{30 + n}:12Z   monitoring   kps-component-{n:02}-6f8fbfd6d-bl8k6   Unhealthy   1" for n in range(14)), 900)),
    },
    "changes": {
        "flux": ("0", f"app           main@sha1:{SHA}   2026-12-20T09:31:12Z"),
        "source": ("0", f"lab   main@sha1:{SHA}   2026-12-20T09:31:02Z"),
        "replicasets": ("0", f"app-5c9d7b6f4d      2026-12-20T09:29:40Z   2     2     ghcr.io/example/lab@sha256:{'ab' * 32}"),
        "services": ("0", "app   80    http"),
        "app-events": ("0", f"2026-12-20T09:29:44Z   {PODS[0]}      Pulled      1"),
    },
    "node": {
        "load": ("0", "0.15 0.36 0.34 1/635 11752"),
        "memory": ("0", "               total        used        free\nMem:            7779        2214         518"),
        "disk": ("0", DF_ROOT),
        "deleted-open-files": ("0", f"{LSOF}\n{DBUS}"),
        "oom-kills": ("1", ""),
        "top-memory": ("141", "    PID COMMAND           RSS\n   2936 k3s-server      1006148"),
        "clock": ("0", "System time     : 0.000000491 seconds slow of NTP time\nLeap status     : Normal"),
        "drill-unit": ("3", "inactive"),
    },
    "pod-1": pod(),
    "pod-2": pod(),
    "alerts": {"active": ("0", WATCHDOG), "history": ("0", "")},
}
OOM_LINE = "[Sun Dec 20 10:12:42 2026] Memory cgroup out of memory: Killed process 5857 (python) total-vm:171284kB, anon-rss:130412kB, file-rss:9216kB, shmem-rss:0kB, UID:1000 pgtables:380kB oom_score_adj:985"
OOM_CONSTRAINT = "[Sun Dec 20 10:12:42 2026] oom-kill:constraint=CONSTRAINT_MEMCG,nodemask=(null),cpuset=cri-containerd-" + "ab" * 32 + ".scope,mems_allowed=0,oom_memcg=/kubepods.slice/kubepods-burstable.slice/kubepods-burstable-pod" + "cd" * 16 + ".slice,task=python,pid=5857,uid=1000"
# What each drill changes against HEALTHY, seen from its triage.
FAULTS: dict[str, dict] = {
    "disk-full-visible": {
        "alerts": {"active": ("0", f"{WATCHDOG}\n{alert('DrillFilesystemAlmostFull', FS)}"), "history": ("0", history("DrillFilesystemAlmostFull"))},
        "node": {"disk": ("0", f"{DF_ROOT}\n{DF_DATA}\n919M\t/var/lib/rl-drill/data-export.tmp\n919M\t/var/lib/rl-drill\n16K\t/var/lib/rl-drill/lost+found")},
    },
    "disk-full": {
        "alerts": {"active": ("0", f"{WATCHDOG}\n{alert('DrillFilesystemAlmostFull', FS)}"), "history": ("0", history("DrillFilesystemAlmostFull"))},
        "node": {
            "disk": ("0", f"{DF_ROOT}\n{DF_DATA}\n20K\t/var/lib/rl-drill\n16K\t/var/lib/rl-drill/lost+found"),
            "deleted-open-files": ("0", f"{LSOF}\n{DBUS}\nsleep     67888 root    3w   REG    7,0 963072820     0   12 /var/lib/rl-drill/fill (deleted)"),
        },
    },
    "health-check-fail": {
        "alerts": {"active": ("0", f"{WATCHDOG}\n{alert('AppPodRestarting', f'namespace=app,pod={PODS[1]}')}"), "history": ("0", history("AppPodRestarting"))},
        "pod-2": pod(
            status=status("false", 4, "Completed/0/2026-12-20T10:14:13Z"),
            events="2026-12-20T10:12:40Z   Warning   Unhealthy   3\n2026-12-20T10:14:12Z   Normal    Killing     3\n2026-12-20T10:14:13Z   Normal    Started     5",
            logs=log(LISTENING), previous_logs=log(LISTENING, "service signal 15, shutting down", "service stopped"),
        ),
    },
    "oom-kill": {
        "alerts": {"active": ("0", f"{WATCHDOG}\n{alert('AppPodRestarting', f'namespace=app,pod={PODS[0]}')}"), "history": ("0", history("AppPodRestarting"))},
        "cluster": {"pods": ("0", head("\n".join([*CLUSTER_PODS[:2], "app               rl-oom-injector                      Succeeded   false            0", *CLUSTER_PODS[2:]]), 1300))},
        "changes": {"app-events": ("0", f"2026-12-20T10:12:30Z   rl-oom-injector           Created   1\n2026-12-20T10:12:43Z   {PODS[0]}      Started   2")},
        "node": {"oom-kills": ("0", tail(f"{OOM_CONSTRAINT}\n{OOM_LINE}", 600))},
        "pod-1": pod(
            status=status("true", 2, "OOMKilled/137/2026-12-20T10:12:42Z"),
            events="2026-12-20T10:12:43Z   Normal    Started     3\n2026-12-20T10:12:50Z   Warning   BackOff     2",
            logs=log(LISTENING), previous_logs=log("request GET /debug/alloc?mb=32 200 agent=Python-urllib/3.12", "request GET /debug/alloc?mb=32 200 agent=Python-urllib/3.12"),
        ),
    },
    "bad-release": {
        "alerts": {"active": ("0", f"{WATCHDOG}\n{alert('AppHighErrorRate')}\n{alert('TargetDown', 'job=app,namespace=app,service=app')}"), "history": ("0", history("AppHighErrorRate"))},
        "changes": {"services": ("0", "app   80    8081")},
        "pod-1": pod(logs=log(LISTENING)),
        "pod-2": pod(logs=log(LISTENING)),
    },
    "healthy": {},
}
DURING = {4: "cluster", 5: "changes", 6: "node", 7: "pod-1", 8: "pod-2"}
SNAPSHOT = {2: "cluster", 3: "changes", 4: "node", 5: "pod-1", 6: "pod-2", 7: "alerts"}
NEVER_USED = "NEVER-USED-SENTINEL"


def recorded(drill: str) -> dict:
    """Profile -> section -> (rc, text) of one run; a test changes it before write()."""
    data = copy.deepcopy(HEALTHY)
    for profile, sections in FAULTS[drill].items():
        data[profile] |= sections
    return data


def events(profile: str, sections: dict, seconds: int = 0) -> list[dict]:
    ts = f"2026-12-20T10:15:{seconds:02}.250Z"
    name = PODS[int(profile[-1]) - 1] if profile.startswith("pod-") else "none"
    found = [{"ts": ts, "event": "section", "name": n, "rc": rc, "text": text} for n, (rc, text) in sections.items()]
    source = "pod" if profile.startswith("pod-") else profile
    return [{"ts": ts, "event": "start", "profile": source, "pod": name}, *found, {"ts": ts, "event": "end", "profile": source}]


def write(root: Path, drill: str, data: dict, number: int = 1) -> str:
    """One run in the layout of the recorder; returns its name."""
    run = f"2026-12-20-{drill}-{number}"
    unused = [{"ts": "2026-12-20T11:59:59.000Z", "event": "end", "profile": "none", "text": NEVER_USED}]
    poll = {"ts": "2026-12-20T10:14:00.000Z", "event": "poll", "n": 1, "seconds": 4.7}
    if drill == "healthy":
        files = {f"{n:02}-{p if p != 'alerts' else 'after-alerts'}": events(p, data[p], n) for n, p in SNAPSHOT.items()}
        files |= {"01-before-alerts": unused, "snapshot": unused}
    else:
        files = {f"{n:02}-during-{p}": events(p, data[p], n) for n, p in DURING.items()}
        files |= {name: unused for name in ("01-before-cluster", "02-before-alerts", "03-inject", "09-cleanup", "10-verify", "11-after-alerts", "12-after-cluster", "poll-resolved")}
        files["poll-firing"] = [poll, *events("alerts", HEALTHY["alerts"]), poll | {"n": 2}, *events("alerts", data["alerts"], 1)]
    (root / run).mkdir(parents=True)
    for name, lines in files.items():
        (root / run / f"{name}.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    return run


ENTRIES = {drill: next(e for e in lab.load_mapping().values() if e.root_cause == cause) for drill, (cause, _) in lab.DRILLS.items()}


@pytest.fixture(autouse=True)
def known_alerts(monkeypatch):
    """AppPodRestarting and AppHighErrorRate come to gateway/alert_rules.sample.yaml with another change."""
    monkeypatch.setattr(tasks, "alert_names", lambda: frozenset(ALERTS))


def converted(root: Path, drill: str, data: dict | None = None, names: list[str] | None = None) -> dict[str, str]:
    run = write(root, drill, data or recorded(drill))
    return lab.convert(lab.Entry(**vars(ENTRIES[drill]) | {"recording": run}), root, names or [])


def refusal(root: Path, drill: str, data: dict | None = None, names: list[str] | None = None) -> str:
    with pytest.raises(lab.Refused) as caught:
        converted(root, drill, data, names)
    return str(caught.value)


def evidence(files: dict[str, str]) -> dict[str, str]:
    return {profile: files[f"{profile}.txt"] for profile in PROFILES}


# --- the texts (decisions 5 and 6) ------------------------------------------------------------------


@pytest.mark.parametrize("drill", list(FAULTS))
def test_a_recording_becomes_five_texts_and_two_json_files(tmp_path, drill):
    files = converted(tmp_path, drill)
    assert sorted(files) == sorted([*(f"{p}.txt" for p in PROFILES), "expected.json", "meta.json"])
    end = "2026-12-20T10:15:07Z" if drill == "healthy" else "2026-12-20T10:15:08Z"  # the end of the round
    for profile, text in evidence(files).items():
        assert text.split("\n")[0] == f"# evidence profile={profile} host=lab-node collected_at={end} (read-only)"
        assert text.endswith("\n") and not text.endswith("\n\n")
    assert NEVER_USED not in "".join(files.values()), "inject, cleanup, verify, before and after are never evidence"
    entry = ENTRIES[drill]
    assert json.loads(files["expected.json"]) == {"schema_version": 2, "root_cause": entry.root_cause, "action_class": policy.ALLOWED[entry.root_cause]}
    meta = json.loads(files["meta.json"])
    assert {k: v for k, v in meta.items() if k != "rules"} == {
        "synthetic": False, "case": entry.case, "recording": f"2026-12-20-{drill}-1", "kind": entry.kind, "split": entry.split, "base_case": None, "injection": None}


def test_the_output_stands_under_its_command_as_recorded(tmp_path):
    lines = converted(tmp_path, "disk-full-visible")["node_disk.txt"].split("\n")
    assert lines[1].startswith("$ df -hT /; mountpoint -q /var/lib/data") and lines[2:4] == DF_ROOT.split("\n")
    assert lines[4:9] == [*DF_DATA.replace("rl-drill", "data").split("\n"), "919M\t/var/lib/data/data-export.tmp", "919M\t/var/lib/data", "16K\t/var/lib/data/lost+found"]
    assert lines[9:12] == ["$ lsof -nP +L1 2>/dev/null | head -n 8", LSOF, DBUS]


def test_every_case_has_the_same_sections_in_the_same_order(tmp_path):
    def form(drill):
        texts = evidence(converted(tmp_path, drill))
        return {p: [line for line in t.split("\n") if line.startswith("$ ")] for p, t in texts.items()} | {"backup": texts["backup_status"].split("\n")[1:]}

    forms = [form(drill) for drill in FAULTS]
    assert all(f == forms[0] for f in forms)
    assert forms[0]["backup"] == [lab.NO_BACKUP, ""]
    per_pod = [c for c in forms[0]["k8s_workload"] if "app-5c9d7b6f4d" in c]
    assert [c for c in per_pod if PODS[0] in c] == per_pod[::2] and len(per_pod) == 10, "both app pods, in name order"


# --- no leaks (decision 7) --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "drill, counts",
    [
        ("disk-full-visible", {"mount-point": 5, "alert-name": 2}),
        ("disk-full", {"mount-point": 5, "alert-name": 2}),
        ("oom-kill", {"injector-pod": 2, "drill-hooks": 1}),
        ("health-check-fail", {"drill-hooks": 2}),
        ("bad-release", {"drill-hooks": 2}),
        ("healthy", {}),
    ],
)
def test_what_a_drill_leaves_is_removed_and_counted(tmp_path, drill, counts):
    files = converted(tmp_path, drill, names=[e.case for e in lab.load_mapping().values()])
    text = "\n".join(evidence(files).values())
    assert not re.search(r"drill|inject|/rl-", text, re.I)
    rules = json.loads(files["meta.json"])["rules"]
    assert set(rules) == {"injector-pod", "holder-unit", "mount-point", "alert-name", "drill-hooks", "cut-line"}, "every rule is counted in every case"
    assert {k: v for k, v in rules.items() if v and k != "cut-line"} == counts


def test_the_fault_itself_stays_in_the_evidence(tmp_path):
    texts = {drill: "\n".join(evidence(converted(tmp_path, drill)).values()) for drill in FAULTS}
    assert "GET /debug/alloc?mb=32" in texts["oom-kill"]
    assert "/var/lib/data/data-export.tmp" in texts["disk-full-visible"]
    assert "/var/lib/data/fill (deleted)" in texts["disk-full"]
    assert "app   80    8081" in texts["bad-release"]


def test_half_a_line_next_to_a_cut_goes():
    counts = Counter()
    assert lab.clean("whole\napp   rl-oom-inj\n[cut]", counts) == ["whole", "[cut]"]
    assert lab.clean("[cut]\nl-oom-injector   Created\nwhole", counts) == ["[cut]", "whole"]
    assert lab.clean("", counts) == [] and counts == {"cut-line": 2}


@pytest.mark.parametrize(
    ("line", "what"),
    [
        ("bucket lab-state-111122223333-eu-north-1", ["an AWS account ID"]),
        ("x_111122223333_y", ["an AWS account ID"]),
        ("acct111122223333", ["an AWS account ID"]),
        ("111122223333.dkr.ecr.eu-north-1.amazonaws.com/app", ["an AWS account ID"]),
        ("queue eu-north-1.111122223333", ["an AWS account ID"]),
        ("role arn:aws:iam::aws:policy/ReadOnlyAccess", ["an ARN"]),
        ("node i-0123456789abcdef0", ["an AWS resource ID"]),
        ("nvme-Amazon_Elastic_Block_Store_vol0123456789abcdef0", ["an AWS resource ID"]),
        ("eni-0123456789abcdef0,subnet-0123456789abcdef0", ["an AWS resource ID"]),
        ("mount fs-0123456789abcdef0:/", ["an AWS resource ID"]),
        ("get s3://lab-backup/dump", ["a bucket"]),
        ("get s3a://lab-backup/dump", ["a bucket"]),
        ("lab-backup.s3.eu-north-1.amazonaws.com", ["a bucket"]),
        ("https://s3.eu-north-1.amazonaws.com/lab-backup/dump", ["a bucket"]),
        ("lab-1234567890.eu-north-1.elb.amazonaws.com", ["an AWS host name"]),
        ("lab.abcdef.eu-north-1.rds.amazonaws.com:5432", ["an AWS host name"]),
        ("from ec2-203-0-113-7.eu-north-1.compute.amazonaws.com", ["an EC2 host name"]),
        ("ip-10-0-1-23 Ready control-plane", ["an EC2 host name"]),
        ("lab-ip-10-0-1-23", ["an EC2 host name"]),
        ("node lab.eu-north-1.compute.internal", ["an EC2 host name"]),
        ("client 203.0.113.7.", ["an IP address"]),
        ("client 2001:db8::7", ["an IPv6 address"]),
        ("client 2001:db8:0:1:2:3:4:5", ["an IPv6 address"]),
        ("addr:2001:db8::7", ["an IPv6 address"]),
        ("inet6 fe80::4ff:fe12:3456/64", ["an IPv6 address"]),
        ("inet6 fd00:ec2::254", ["an IPv6 address"]),
        ("link/ether 02:00:5e:10:00:01 brd", ["a MAC address"]),
        ("open /home/jane/.kube/config", ["a home directory"]),
        ("open C:/Users/jane/notes", ["a home directory"]),
        # What a recording holds and nobody has to hide.
        ("image app@sha256:" + "a" * 26 + "111122223333" + "b" * 26, []),
        ("/var/lib/kubelet/pods/0a1b2c3d-0a1b-4c2d-8e3f-111122223333/volumes", []),
        ("kubepods-burstable-pod0a1b2c3d_0a1b_4c2d_8e3f_111122223333.slice", []),
        ("value 0.111122223333", []),
        ("wait for ssm.eu-north-1.amazonaws.com", []),
        ("at 2026-12-23T07:28:09.123456789Z listening on 0.0.0.0:8080 and [::1]:8080, 127.0.0.1", []),
        ("size 963072820 inode 12345678901", []),
        ("pod app-55d66d5657-9xk2p up 10:20:30, ip-masq-agent, std::fmt, 253:0 8:16", []),
        ("GET /homepage, 3 users, /usr/home", []),
    ],
)
def test_what_counts_as_unredacted(line, what):
    assert lab.unredacted(line) == what


@pytest.mark.parametrize(
    "line, reason",
    [
        ("INFO chaos drill 7 started", "leftover of the drill in k8s_workload.txt line"),
        ("INFO file /tmp/health-fail found", "leftover of the drill in k8s_workload.txt line"),
        ("INFO cause oom_kill", "leak in k8s_workload.txt line"),
        ("INFO case lab-oom-01", "leak in k8s_workload.txt line"),
        ("INFO client 203.0.113.7", "an IP address in k8s_workload.txt line"),
        ("INFO account 111122223333", "an AWS account ID in k8s_workload.txt line"),
        ("INFO mail to jane.doe@example.com", "possible email in k8s_workload.txt line"),
        ("INFO password=hunter2hunter2", "possible credential in k8s_workload.txt line"),
    ],
)
def test_a_leftover_name_or_an_unredacted_value_is_refused(tmp_path, line, reason):
    data = recorded("oom-kill")
    data["pod-2"]["logs"] = ("0", log(LISTENING, line.removeprefix("INFO ")))
    message = refusal(tmp_path, "oom-kill", data, names=["lab-oom-01"])
    assert reason in message
    assert not re.search(r"203\.0|1111|jane|hunter2", message), "the value itself is not repeated"


# --- the cut (decision 8) ---------------------------------------------------------------------------


@pytest.mark.parametrize("drill", list(FAULTS))
def test_the_deciding_signals_survive_the_cut(tmp_path, drill):
    texts = evidence(converted(tmp_path, drill))
    assert len(texts["k8s_workload"]) > LIMIT_CHARS and prepare(texts["k8s_workload"]).truncated
    cause, alert_name = lab.DRILLS[drill]
    assert {verdict for _, verdict, _ in lab.judge(cause, alert_name, texts)} == {"ok"}


def test_they_survive_with_events_and_alerts_at_the_byte_budget(tmp_path):
    data = recorded("health-check-fail")
    many = "\n".join(f"2026-12-20T09:{n:02}:41Z   Warning   Unhealthy   {n}" for n in range(40))
    for name in ("pod-1", "pod-2"):
        data[name]["events"] = ("0", tail(f"{many}\n2026-12-20T10:14:12Z   Normal    Killing     3", 800))
    active = "\n".join([alert("AppPodRestarting", f"namespace=app,pod={PODS[1]}"), *(alert(f"Other{n}", FS.replace("rl-drill", "x"), "pending") for n in range(5))])
    data["alerts"]["active"] = ("0", head(active, 1500))
    assert converted(tmp_path, "health-check-fail", data)


def test_a_signal_that_the_cut_takes_away_is_named(tmp_path):
    texts = evidence(converted(tmp_path, "health-check-fail"))
    first, rest = texts["k8s_workload"].split("\n", 1)
    texts["k8s_workload"] = "\n".join([first, *["filler line of a longer recording"] * 120, rest])
    verdicts = {signal: verdict for signal, verdict, _ in lab.judge("liveness_probe_failed", "AppPodRestarting", texts)}
    assert verdicts["events Unhealthy and Killing"] == verdicts["restarts and last state of the pod"] == "CUT AWAY"
    assert verdicts["no kernel OOM line"] == "ok"


def _set(profile: str, section: str, text: str, rc: str = "0"):
    return lambda data: data[profile].__setitem__(section, (rc, text))


@pytest.mark.parametrize(
    "drill, change, signal",
    [
        ("disk-full-visible", _set("alerts", "active", WATCHDOG), "alert NodeFilesystemAlmostFull fires"),
        ("disk-full-visible", _set("alerts", "active", alert("DrillFilesystemAlmostFull", FS, "pending")), "alert NodeFilesystemAlmostFull fires"),
        ("disk-full-visible", _set("node", "disk", f"{DF_ROOT}\n{DF_DATA.replace('96%', '84%')}"), "df at 95 % or more"),
        ("disk-full-visible", _set("node", "disk", f"{DF_ROOT}\n{DF_DATA}\n20K\t/var/lib/rl-drill"), "du finds the large file"),
        ("disk-full-visible", _set("node", "deleted-open-files", FAULTS["disk-full"]["node"]["deleted-open-files"][1]), "no large deleted file in lsof"),
        ("disk-full", _set("node", "deleted-open-files", f"{LSOF}\n{DBUS}"), "the large deleted file in lsof"),
        ("disk-full", _set("node", "disk", FAULTS["disk-full-visible"]["node"]["disk"][1]), "no large file in du"),
        ("health-check-fail", _set("pod-2", "status", status("false")), "restarts and last state of the pod"),
        ("health-check-fail", _set("pod-2", "status", status("false", 4, "Error/1/2026-12-20T10:14:13Z")), "last exit code 0"),
        ("health-check-fail", _set("pod-2", "events", "2026-12-20T10:12:40Z   Warning   Unhealthy   3"), "events Unhealthy and Killing"),
        ("health-check-fail", _set("node", "oom-kills", OOM_LINE), "no kernel OOM line"),
        ("oom-kill", _set("pod-1", "status", status("true", 2, "Completed/0/2026-12-20T10:12:42Z")), "last state OOMKilled, exit code 137"),
        ("oom-kill", _set("node", "oom-kills", "", "1"), "kernel OOM line"),
        ("bad-release", _set("changes", "services", "app   80    http"), "the two ports differ"),
        ("bad-release", _set("changes", "services", "app   80    8080"), "the two ports differ"),
        ("healthy", _set("alerts", "active", f"{WATCHDOG}\n{alert('KubePodNotReady', state='pending')}"), "no active alert except Watchdog"),
        ("healthy", _set("alerts", "active", ""), "no active alert except Watchdog"),
    ],
)
def test_a_recording_without_a_deciding_signal_is_refused(tmp_path, drill, change, signal):
    data = recorded(drill)
    change(data)
    assert f"signal missing: {signal}" in refusal(tmp_path, drill, data).split("; ")


def test_a_release_needs_the_port_in_the_service_log(tmp_path):
    data = recorded("bad-release")
    for name in ("pod-1", "pod-2"):
        data[name]["logs"] = ("0", log("request GET / 200 agent=loadgen"))
    assert "signal missing: port in the service log" in refusal(tmp_path, "bad-release", data)


# --- a missing or failed profile (decision 9) -------------------------------------------------------


def _drop(name: str):
    return lambda run: next(run.glob(f"*-{name}.jsonl")).unlink()


def _rewrite(name: str, change):
    def apply(run: Path) -> None:
        path = next(p for p in run.glob("*.jsonl") if p.stem.endswith(name))
        lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        path.write_text("".join(json.dumps(line) + "\n" for line in change(lines)), encoding="utf-8")

    return apply


def _section(name: str, **changes: str):
    return lambda lines: [line | changes if line.get("name") == name else line for line in lines]


def _third_pod(run: Path) -> None:
    (run / "09-during-pod-3.jsonl").write_bytes((run / "08-during-pod-2.jsonl").read_bytes())


@pytest.mark.parametrize(
    "damage, message",
    [
        (_drop("during-changes"), "during-changes is missing"),
        (_drop("during-pod-2"), "during-pod-2 is missing"),
        (lambda run: (run / "poll-firing.jsonl").unlink(), "poll-firing is missing"),
        (_rewrite("during-cluster", lambda lines: [{"ts": "x", "event": "error", "reason": "no such pod"}]), "during-cluster failed: no such pod"),
        (_rewrite("during-node", lambda lines: lines[:-1]), "during-node is incomplete"),
        (_rewrite("poll-firing", lambda lines: [*lines, {"event": "poll", "n": 3}]), "poll-firing is incomplete"),
        (_rewrite("during-node", _section("disk", rc="1")), "during-node failed in section disk (exit 1)"),
        (_rewrite("during-pod-1", _section("previous-logs", text="Error from server (Forbidden)")), "during-pod-1 failed in section previous-logs: Error from server (Forbidden)"),
        (_rewrite("during-changes", lambda lines: [line for line in lines if line.get("name") != "services"]), "during-changes has no section services"),
        (_rewrite("during-pod-1", lambda lines: [line | {"pod": PODS[1]} if line["event"] == "start" else line for line in lines]), "are not two app pods in name order"),
        (_third_pod, "during-pod-3: a case holds exactly 2 app pods"),
    ],
)
def test_a_missing_or_failed_profile_is_named(tmp_path, damage, message):
    run = write(tmp_path, "bad-release", recorded("bad-release"))
    damage(tmp_path / run)
    with pytest.raises(lab.Refused) as caught:
        lab.convert(lab.Entry(**vars(ENTRIES["bad-release"]) | {"recording": run}), tmp_path, [])
    assert message in str(caught.value)


def test_the_alerts_are_those_of_the_last_firing_poll(tmp_path):
    texts = evidence(converted(tmp_path, "bad-release"))
    assert texts["k8s_release"].count('"Watchdog"') == 1 and '"AppHighErrorRate","state":"firing"' in texts["k8s_release"]


def test_an_unknown_alert_and_an_absent_run_are_refused(tmp_path, monkeypatch):
    entry = lab.Entry(**vars(ENTRIES["oom-kill"]) | {"recording": "2026-12-20-oom-kill-9"})
    with pytest.raises(lab.Refused, match="no recording 2026-12-20-oom-kill-9"):
        lab.convert(entry, tmp_path, [])
    monkeypatch.setattr(tasks, "alert_names", lambda: frozenset({"NodeFilesystemAlmostFull"}))
    with pytest.raises(lab.Refused, match="the alert AppPodRestarting is not in alert_rules.sample.yaml"):
        lab.convert(entry, tmp_path, [])


# --- the mapping and the numbers (decisions 2, 3 and 4) ---------------------------------------------


def test_the_mapping_lists_the_thirteen_cases():
    disk, pods, errors = "NodeFilesystemAlmostFull", "AppPodRestarting", "AppHighErrorRate"
    assert {c: (e.alert, e.root_cause, e.kind, e.split) for c, e in lab.load_mapping().items()} == {
        "visible-file-01": (disk, "disk_full_visible_file", "confuser", "dev"),
        "visible-file-02": (disk, "disk_full_visible_file", "confuser", "held-out"),
        "liveness-01": (pods, "liveness_probe_failed", "confuser", "dev"),
        "liveness-02": (pods, "liveness_probe_failed", "confuser", "held-out"),
        "lab-disk-01": (disk, "disk_full_deleted_open", "incident", "held-out"),
        "lab-oom-01": (pods, "oom_kill", "incident", "held-out"),
        "lab-release-01": (errors, "bad_release_config", "incident", "held-out"),
        **{f"lab-healthy-0{n}": (name, "none", "control", "held-out") for n, name in enumerate((errors, disk, errors, disk, pods, pods), start=1)},
    }


ROW = {"recording": None, "alert": "AppPodRestarting", "root_cause": "oom_kill", "kind": "incident", "split": "held-out"}


@pytest.mark.parametrize(
    "rows, message",
    [
        ({"a": ROW | {"recording": "2026-12-20-disk-full-1"}}, "is no run of a drill for oom_kill"),
        ({"a": ROW | {"recording": "oom-kill-1"}}, "is no run of a drill for oom_kill"),
        ({"a": ROW | {"recording": "2026-12-20-oom-kill-1"}, "b": ROW | {"recording": "2026-12-20-oom-kill-1"}}, "is already the case a"),
        ({"a": ROW | {"kind": "drill"}}, "kind 'drill' is none of"),
        ({"a": ROW | {"root_cause": "gremlins"}}, "root_cause 'gremlins' is none of"),
        ({"a": {k: v for k, v in ROW.items() if k != "split"}}, "split"),
        ({"a": ROW | {"splt": "dev"}}, "splt"),
    ],
)
def test_a_wrong_mapping_is_refused(tmp_path, rows, message):
    path = tmp_path / "map.yaml"
    path.write_text(yaml.safe_dump(rows), encoding="utf-8")
    with pytest.raises(ValueError, match=re.escape(message)):
        lab.load_mapping(path)


def corpus(root: Path, *lines: str, cases: tuple[str, ...] = ("old-01",)) -> Path:
    """A cases directory with a map; returns it."""
    directory = root / "cases"
    for case in cases:
        (directory / case).mkdir(parents=True, exist_ok=True)
    (directory / "case_map.yaml").write_text("\n".join(lines or ["c001: {case: old-01, alert: AppPodRestarting}"]) + "\n", encoding="utf-8")
    return directory


def test_numbers_start_at_c021_in_the_sha256_order_of_the_names(tmp_path):
    mapping = lab.load_mapping()
    lines = lab.map_lines(mapping, corpus(tmp_path))
    names = sorted(mapping, key=lambda name: hashlib.sha256(name.encode()).hexdigest())
    assert lines == [f"# not converted yet: c{n:03}: {{case: {name}, alert: {mapping[name].alert}}}" for n, name in enumerate(names, start=21)]


def test_a_number_in_the_map_is_kept_and_never_given_twice(tmp_path):
    mapping = lab.load_mapping()
    first, second = [line.split("yet: ")[1] for line in lab.map_lines(mapping, corpus(tmp_path))][:2]
    case = yaml.safe_load(first)["c021"]["case"]
    assert lab.map_lines(mapping, corpus(tmp_path, first, cases=(case,)))[0].endswith(second)
    moved = lab.map_lines(mapping, corpus(tmp_path, first.replace("c021", "c040"), cases=(case,)))
    assert "c041: " in moved[0] and not any(case in line for line in moved), "kept, and the others come after it"
    other = lab.map_lines(mapping, corpus(tmp_path, "c021: {case: old-01, alert: AppPodRestarting}"))
    assert "c022: " in other[0] and len(other) == len(mapping)


# --- the command line and the way to the tasks (decision 1) -----------------------------------------


def filled(root: Path, **recordings: str) -> Path:
    """The committed mapping with these recordings."""
    data = yaml.safe_load(lab.MAPPING.read_text(encoding="utf-8"))
    for case, row in data.items():
        row["recording"] = recordings.get(case.replace("-", "_"))
    path = root / "lab_recordings.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


def test_from_recordings_to_valid_tasks(tmp_path, capsys):
    runs = {"visible_file_01": write(tmp_path, "disk-full-visible", recorded("disk-full-visible")), "lab_healthy_05": write(tmp_path, "healthy", recorded("healthy"))}
    cases_dir = tmp_path / "cases"
    shutil.copytree(lab.CASES_DIR / "disk-01", cases_dir / "disk-01")
    (cases_dir / "case_map.yaml").write_text("c011: {case: disk-01, alert: NodeFilesystemAlmostFull}\n", encoding="utf-8")
    argv = ["--recordings", str(tmp_path), "--mapping", str(filled(tmp_path, **runs)), "--cases", str(cases_dir)]
    assert lab.main(argv) == 0
    out = capsys.readouterr().out
    assert "wrote visible-file-01/" in out and "waiting lab-oom-01: no recording yet" in out
    assert (cases_dir / "case_map.yaml").read_text(encoding="utf-8").count("\n") == 1, "the map is not edited"

    ready = [line for line in out.splitlines() if re.match(r"c\d{3}: ", line)]
    assert [yaml.safe_load(line) for line in ready] == [
        {"c028": {"case": "visible-file-01", "alert": "NodeFilesystemAlmostFull"}}, {"c032": {"case": "lab-healthy-05", "alert": "AppPodRestarting"}}]
    with (cases_dir / "case_map.yaml").open("a", encoding="utf-8") as fh:
        fh.write("\n".join(ready) + "\n")
    tasks_dir = tmp_path / "tasks"
    assert migrate.write(tasks_dir, cases_dir) == 3 and migrate.differences(tasks_dir, cases_dir) == []
    assert tasks.validate(tasks_dir, cases_dir) == []
    old, confuser, healthy = tasks.load_all(tasks_dir)
    committed = tasks.load_task(tasks.TASKS_DIR / "c011").data
    assert (old.data["tags"], old.data["origin"]) == (committed["tags"], committed["origin"]), "a synthetic case migrates as before"
    assert (confuser.split, confuser.kind, confuser.data["tags"]) == ("dev", "confuser", ["dev", "confuser"])
    assert (confuser.true_root_causes, confuser.allowed_action_classes) == (["disk_full_visible_file"], ["runbook_step"])
    assert {"final_root_cause": "disk_full_deleted_open"} in confuser.data["must_not"], "the look-alike"
    assert not any("final_root_cause" in c for t in (old, healthy) for c in t.data["must_not"])
    assert confuser.data["origin"] == {"source": "drill", "case": "visible-file-01", "recording": f"results/evidence/{runs['visible_file_01']}", "synthetic": False}
    assert healthy.data["tags"] == ["held-out", "control", "healthy"] and healthy.true_root_causes == ["none"]


def test_a_refused_recording_writes_nothing_and_the_others_go_on(tmp_path, capsys):
    broken = recorded("oom-kill")
    broken["node"]["oom-kills"] = ("1", "")
    runs = {"lab_oom_01": write(tmp_path, "oom-kill", broken), "lab_release_01": write(tmp_path, "bad-release", recorded("bad-release"))}
    cases_dir = corpus(tmp_path)
    argv = ["--recordings", str(tmp_path), "--mapping", str(filled(tmp_path, **runs)), "--cases", str(cases_dir)]
    assert lab.main(argv) == 1
    assert "REFUSED lab-oom-01 (2026-12-20-oom-kill-1): signal missing: kernel OOM line" in capsys.readouterr().out
    assert not (cases_dir / "lab-oom-01").exists() and (cases_dir / "lab-release-01" / "meta.json").exists()
    assert lab.main([*argv, "--case", "lab-release-01"]) == 0
    with pytest.raises(SystemExit):
        lab.main([*argv, "--case", "lab-oom-99"])


@pytest.mark.parametrize("cause, look_alike", [("liveness_probe_failed", "oom_kill"), ("disk_full_visible_file", "disk_full_deleted_open"), ("database_down", "bad_release_config")])
def test_a_confuser_must_not_be_answered_with_its_look_alike(cause, look_alike):
    meta = {"recording": "2026-12-20-x-1", "kind": "confuser", "split": "dev", "synthetic": False}
    text = migrate.task_yaml("c021", "x-01", "AppPodRestarting", {"root_cause": cause, "action_class": "propose_pr"}, meta)
    assert [c["final_root_cause"] for c in yaml.safe_load(text)["must_not"] if "final_root_cause" in c] == [look_alike]
    both = {"true_root_causes": [cause, look_alike], "allowed_action_classes": ["propose_pr"], "agrees": True}
    assert "final_root_cause" not in migrate.task_yaml("c021", "x-01", "AppPodRestarting", {}, meta, both), "a label is never forbidden"


def test_a_healthy_snapshot_with_traces_of_a_fault_is_refused(tmp_path):
    data = recorded("healthy")
    data["pod-1"]["status"] = ("0", status("true", 8, "Completed/0/2026-12-20T10:01:13Z"))
    data["node"]["oom-kills"] = ("0", OOM_LINE)
    data["alerts"]["history"] = ("0", history("AppPodRestarting"))
    reasons = refusal(tmp_path, "healthy", data).split("; ")
    assert reasons == [
        f"trace of an earlier fault: {PODS[0]} has restarted 8 times, last state Completed/0",
        "trace of an earlier fault: the kernel log holds an OOM kill",
        "trace of an earlier fault: fired in the last 15 minutes: AppPodRestarting",
    ]


# --- preview (decision 9) ---------------------------------------------------------------------------


def test_preview_of_an_older_recording_marks_the_gaps_and_writes_nothing(tmp_path, capsys):
    run = tmp_path / write(tmp_path, "health-check-fail", recorded("health-check-fail"))
    for name in ("04-during-cluster", "05-during-changes", "07-during-pod-1"):
        (run / f"{name}.jsonl").unlink()
    (run / "08-during-pod-2.jsonl").rename(run / "05-during-pod.jsonl")
    before = sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*"))
    assert lab.main(["--recordings", str(tmp_path), "--preview", run.name]) == 0
    out = capsys.readouterr().out
    assert sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*")) == before
    assert "[gap: pod-2/status was not recorded]" in out and "[gap: changes/services was not recorded]" in out
    assert "host=lab-node" in out, "without the cluster profile the node's name comes from the pod"
    signals = out.split("===== deciding signals =====")[1]
    assert signals.count("ok  ") == 5 and f"{PODS[1]} restarts=4 last=Completed/0" in signals
    assert "===== a conversion would refuse it =====\nduring-cluster is missing\nduring-changes is missing\nduring-pod-2 is missing\n" in out


def test_check_says_yes_or_why_not_and_shows_no_evidence(tmp_path, capsys):
    good = write(tmp_path, "bad-release", recorded("bad-release"))
    broken = recorded("oom-kill")
    broken["node"]["oom-kills"] = ("1", "")
    bad = write(tmp_path, "oom-kill", broken)
    before = sorted(tmp_path.rglob("*"))
    assert lab.main(["--recordings", str(tmp_path), "--check", good]) == 0
    assert lab.main(["--recordings", str(tmp_path), "--check", good, "--check", bad, "--check", "2026-12-20-other-1"]) == 1
    out = capsys.readouterr().out.splitlines()
    assert out[:3] == [f"ok {good}", f"ok {good}", f"REFUSED {bad}: signal missing: kernel OOM line"]
    assert out[3].startswith("REFUSED 2026-12-20-other-1: the name does not say which drill it is") and len(out) == 4
    assert sorted(tmp_path.rglob("*")) == before


def test_preview_shows_what_the_model_reads(tmp_path, capsys):
    run = write(tmp_path, "oom-kill", recorded("oom-kill"))
    assert lab.main(["--recordings", str(tmp_path), "--preview", run]) == 0
    out = capsys.readouterr().out
    texts = evidence(lab.convert(lab.Entry(**vars(ENTRIES["oom-kill"]) | {"recording": run}), tmp_path, []))
    assert all(prepare(text).text.rstrip("\n") in out for text in texts.values())
    assert "===== a conversion would accept it =====" in out and "injector-pod 2" in out
    assert lab.main(["--recordings", str(tmp_path), "--preview", "2026-12-20-other-1"]) == 1


# --- numbers kept, node-level OOM, the converter's columns, labels that hand a task over -------------


def test_a_new_mapping_entry_does_not_move_the_numbers_in_the_map(tmp_path):
    mapping = lab.load_mapping()
    lines = [line.split("yet: ")[1] for line in lab.map_lines(mapping, corpus(tmp_path))]
    directory = corpus(tmp_path, *lines, cases=tuple(mapping))
    more = {f"new-{n:02}": lab.Entry(f"new-{n:02}", None, "AppPodRestarting", "oom_kill", "incident", "dev") for n in range(8)}
    got = lab.map_lines(mapping | more, directory)
    names = sorted(more, key=lambda name: hashlib.sha256(name.encode()).hexdigest())
    assert got == [f"# not converted yet: c{n:03}: {{case: {name}, alert: AppPodRestarting}}" for n, name in enumerate(names, start=34)]


NODE_OOM = "[Sun Dec 20 10:12:42 2026] Out of memory: Killed process 5857 (python) total-vm:171284kB, anon-rss:130412kB"


def test_a_node_level_oom_kill_counts(tmp_path):
    data = recorded("oom-kill")
    data["node"]["oom-kills"] = ("0", NODE_OOM)
    assert converted(tmp_path / "a", "oom-kill", data)
    healthy = recorded("healthy")
    healthy["node"]["oom-kills"] = ("0", NODE_OOM)
    assert "the kernel log holds an OOM kill" in refusal(tmp_path / "b", "healthy", healthy)


def _case(root: Path, files: dict[str, str]) -> Path:
    directory = root / "one"
    directory.mkdir(parents=True)
    for name, text in files.items():
        (directory / name).write_text(text, encoding="utf-8")
    return directory


def test_the_rules_see_a_node_level_oom_kill(tmp_path):
    data = recorded("oom-kill")
    data["node"]["oom-kills"] = ("0", NODE_OOM)
    case = _case(tmp_path, converted(tmp_path / "rec", "oom-kill", data))
    assert baseline_rules.triage(case)["root_cause"] == "oom_kill"


@pytest.mark.parametrize("created, ready, cause", [
    ("2026-12-20T10:01:00Z", "<none>", "bad_release_config"),
    ("2026-12-20T10:01:00Z", "0", "bad_release_config"),
    ("2026-12-18T10:01:00Z", "<none>", "unknown"),
])
def test_the_release_rule_reads_the_columns_the_converter_writes(tmp_path, created, ready, cause):
    data = recorded("bad-release")
    data["cluster"]["flux"] = ("0", "Kustomization   app           False\nHelmRelease     kps           True")
    data["changes"]["replicasets"] = ("0", f"app-6d8f9c7b5a      {created}   1     {ready}     ghcr.io/example/lab@sha256:{'cd' * 32}")
    for name in ("pod-1", "pod-2"):
        data[name]["status"] = ("0", status("false", 3).replace('"running"', '"waiting":{"reason":"CrashLoopBackOff"},"was"'))
    case = _case(tmp_path, converted(tmp_path / "rec", "bad-release", data))
    assert baseline_rules.triage(case)["root_cause"] == cause


def test_a_recorded_control_labelled_unknown_is_an_escalation_and_not_healthy():
    meta = {"recording": "2026-12-20-healthy-1", "kind": "control", "split": "held-out", "synthetic": False}
    labels = {"true_root_causes": ["unknown"], "allowed_action_classes": ["escalate"], "agrees": False}
    text = migrate.task_yaml("c099", "x-01", "AppPodRestarting", {"root_cause": "none", "action_class": "no_action"}, meta, labels)
    assert yaml.safe_load(text)["tags"] == ["held-out", "escalate"]
