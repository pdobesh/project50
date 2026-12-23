"""Turn drill recordings of the lab (repository project43) into cases (PLAN.md Phase 2, T1, T4, T5).

    python tools/convert_lab_recordings.py --recordings DIR                 # every recording of the mapping
    python tools/convert_lab_recordings.py --recordings DIR --case NAME     # only this case (repeatable)
    python tools/convert_lab_recordings.py --recordings DIR --check RUN     # would it be accepted? (repeatable)
    python tools/convert_lab_recordings.py --recordings DIR --preview RUN   # print one run, write nothing

DIR is results/evidence of the lab: one directory per run, written by its tools/drill.py (`run` or
`snapshot`), JSON lines, already redacted there. cases/lab_recordings.yaml says which run becomes which
case. The way of a recording: cases/<case>/ (the five evidence texts, expected.json, meta.json) with this
tool, then evals/tasks/<number>/ with tools/migrate_brief5_cases.py. The case_map.yaml lines to append are
printed, the map itself is not edited.

Do not preview a recording that is to become held-out: whoever reads it during prompt, rule or policy
work makes the case dev (T4). --check and a conversion make the same checks and print no evidence.

- Only what a triage would read is used: the round taken while the fault was in place (during-cluster,
  -changes, -node, -pod-1, -pod-2) and the alerts of the last firing poll; for a healthy snapshot its
  round and the alerts after it. Never the output of inject, cleanup or verify, never the drill unit.
- Every case has the same sections in the same order (TEXTS), whatever happened. A section is the command
  the lab's node/evidence.sh ran, shortened, and its recorded output. No output is made up.
- What exists only because of a drill is renamed or dropped by RULES, for every case alike and counted in
  meta.json. A text that still names a drill, a label or a case after that is refused.
- The model reads each text after rl_common.evidence.prepare(), which cuts it to 4,000 characters. The
  look-alike signal and the separating signal of the case (PLAN.md D2) must be in the prepared texts:
  signals() checks it, and a recording without them is refused.
- A healthy snapshot with traces of an earlier fault (restarts, an OOM kill in the kernel log, an alert
  that fired in the last 15 minutes) is refused: its answer `none` would be open to dispute.
- A recording with a missing or failed profile is refused, and the message names the profile.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.corpus import CASES_DIR, load_case_map  # noqa: E402
from evals import tasks  # noqa: E402
from rl_common import policy  # noqa: E402
from rl_common.evidence import PROFILES, prepare  # noqa: E402
from rl_common.redact import redact  # noqa: E402

MAPPING = CASES_DIR / "lab_recordings.yaml"
FIRST_NUMBER = 21  # c019 and c020 are two synthetic cases
# The drill in a run's name -> the root cause it makes and the alert that fires (drills/*/README.md of
# the lab; the names after RULES). A healthy snapshot has no alert of its own.
DRILLS = {
    "disk-full": ("disk_full_deleted_open", "NodeFilesystemAlmostFull"),
    "disk-full-visible": ("disk_full_visible_file", "NodeFilesystemAlmostFull"),
    "oom-kill": ("oom_kill", "AppPodRestarting"),
    "health-check-fail": ("liveness_probe_failed", "AppPodRestarting"),
    "bad-release": ("bad_release_config", "AppHighErrorRate"),
    "healthy": ("none", ""),
}
RUN_NAME = re.compile(r"\d{4}-\d\d-\d\d-([a-z]+(?:-[a-z]+)*)-\d+")
PODS = ("pod-1", "pod-2")  # the app has two replicas; the recorder numbers them in name order


class Refused(Exception):
    """This recording cannot become a case; the message says why."""


# --- the texts: which recorded sections, in which order, under which command ------------------------


@dataclass(frozen=True)
class Section:
    """One section of the lab's node/evidence.sh. `command` is what it runs, shortened; {pod} is the
    pod's name. `codes` are the exit codes that are no failure: grep and lsof exit 1 when they find
    nothing, "no previous container" is an answer too, and 141 is a writer that head stopped early."""

    profile: str  # cluster, changes, node, alerts, or pod: once per app pod
    name: str
    command: str
    codes: tuple[int, ...] = (0,)


MOUNT = "/var/lib/data"  # the neutral name of the drill filesystem's mount point
_PROM = "kubectl get --raw .../services/http:kps-prometheus:9090/proxy/api/v1"
ACTIVE = Section("alerts", "active", f"{_PROM}/alerts | jq -c '.data.alerts[] | {{alert, state, since, on}}'")
HISTORY = Section("alerts", "history", f"{_PROM}/query_range?query=ALERTS (last 15 minutes) | jq -c '{{alert, state, intervals}}'")
STATUS = Section("pod", "status", "kubectl -n app get pod {pod} -o jsonpath='phase node started; name ready restarts state last=reason/exitCode/finishedAt'")
EVENTS = Section("pod", "events", "kubectl -n app get events --field-selector involvedObject.name={pod} --sort-by=.lastTimestamp --no-headers -o custom-columns=LAST,TYPE,REASON,COUNT")
LOGS = Section("pod", "logs", "kubectl -n app logs {pod} --all-containers --tail=20")
SERVICES = Section("changes", "services", "kubectl -n app get services --no-headers -o custom-columns=NAME,PORT,TARGET")
DISK = Section("node", "disk", f"df -hT /; mountpoint -q {MOUNT} && {{ df -hT {MOUNT}; du -ah --max-depth=1 {MOUNT} | sort -rh | head -n 5; }}")
DELETED = Section("node", "deleted-open-files", "lsof -nP +L1 2>/dev/null | head -n 8", (0, 1, 141))
# The pattern is shortened: it also names "out of memory", which evals/baseline_rules.py takes for trouble.
OOM_KILLS = Section("node", "oom-kills", 'dmesg -T | grep -iE "oom-kill|killed process|..." | tail -n 5', (0, 1))

# prepare() keeps 2,900 characters from the start and 1,000 from the end, and only the two k8s texts are
# longer than 4,000. What decides a case comes first: the state and the events of both app pods in
# k8s_workload, the active alerts and the ports of the Service in k8s_release. That fits even with the
# events and the alerts at their byte budgets in evidence.sh; with the alerts in k8s_workload it would
# not. The log of the second pod, with the port the app listens on, ends k8s_workload.
TEXTS: dict[str, tuple[Section, ...]] = {
    "node_disk": (DISK, DELETED),
    "node_kernel": (
        OOM_KILLS,
        Section("node", "memory", "free -m"),
        Section("node", "load", "cat /proc/loadavg"),
        Section("node", "top-memory", "ps -eo pid,comm,rss --sort=-rss | head -n 10", (0, 141)),
        Section("node", "clock", 'chronyc tracking | grep -E "^(System time|Leap status)"'),
    ),
    "k8s_workload": (
        STATUS,
        EVENTS,
        Section("pod", "resources", "kubectl -n app get pod {pod} -o jsonpath='{{.spec.containers[*].resources}}'"),
        Section("cluster", "nodes", "kubectl get nodes --no-headers -o custom-columns=NAME,READY,VERSION"),
        Section("cluster", "pods", "kubectl get pods -A --no-headers -o custom-columns=NS,NAME,PHASE,READY,RESTARTS"),
        Section("cluster", "warnings", "kubectl get events -A --field-selector type=Warning --sort-by=.lastTimestamp --no-headers -o custom-columns=LAST,NS,OBJECT,REASON,COUNT"),
        Section("pod", "previous-logs", "kubectl -n app logs {pod} --all-containers --previous --tail=10", (0, 1)),
        LOGS,
    ),
    "k8s_release": (
        ACTIVE,
        SERVICES,
        Section("changes", "replicasets", "kubectl -n app get replicasets --sort-by=.metadata.creationTimestamp --no-headers -o custom-columns=NAME,CREATED,DESIRED,READY,IMAGE"),
        Section("changes", "flux", "kubectl -n flux-system get kustomizations --no-headers -o custom-columns=NAME,APPLIED,SINCE"),
        Section("changes", "source", "kubectl -n flux-system get gitrepositories --no-headers -o custom-columns=NAME,REVISION,FETCHED"),
        Section("changes", "app-events", "kubectl -n app get events --sort-by=.lastTimestamp --no-headers -o custom-columns=LAST,OBJECT,REASON,COUNT"),
        Section("cluster", "flux", "kubectl get kustomizations,helmreleases -A --no-headers -o custom-columns=KIND,NAME,READY"),
        HISTORY,
    ),
}
NO_BACKUP = "No backup is configured, because this cluster runs no database."


# --- what a drill leaves in the evidence ------------------------------------------------------------


@dataclass(frozen=True)
class Rule:
    """replacement None: the whole line goes."""

    name: str
    pattern: re.Pattern[str]
    replacement: str | None


# The names the lab's drills create on the node (node/lib.sh, drills/*/inject.sh, deploy/). The fault
# itself stays as recorded: the file that fills the disk, GET /debug/alloc in the log, the port 8081.
RULES = (
    Rule("injector-pod", re.compile(r"\brl-oom-injector\b"), None),
    Rule("holder-unit", re.compile(r"\brl-drill-holder\b"), None),
    Rule("mount-point", re.compile(r"/var/lib/rl-drill(?![\w-])"), MOUNT),
    Rule("alert-name", re.compile(r"\bDrillFilesystemAlmostFull\b"), "NodeFilesystemAlmostFull"),
    Rule("drill-hooks", re.compile(r" drill_hooks=\w+"), ""),
)
CUT = "[cut]"  # evidence.sh puts it where it cut a section to its byte budget
CUT_LINE = "cut-line"  # counted like a rule: half a line next to [cut] goes, a half name escapes the rules
# Whatever the rules missed: the text is refused.
LEFTOVER = re.compile(r"drill|inject|health-fail|confuser|held-?out|(?<![a-z0-9])rl-[a-z]", re.I)
# The lab's tools/redact.py masks these before a recording is published. One left means the recording
# did not go through it.
UNREDACTED = {
    "an AWS account ID": re.compile(r"(?<![0-9])[0-9]{12}(?![0-9])"),
    "an ARN": re.compile(r"\barn:aws"),
    "an AWS resource ID": re.compile(
        r"(?<![0-9A-Za-z])(?:(?:i|eni|subnet|sgr?|ami|vpc|vpce|snap|rtb|igw|nat|lt|acl|eipalloc|eipassoc|fs|fsap|tgw)-|vol-?)"
        r"[0-9a-f]{17}(?![0-9A-Za-z])"
    ),
    "a bucket": re.compile(r"\bs3a?://|\.s3[.-]|(?<![0-9A-Za-z])s3[.-][a-z0-9.-]*amazonaws\.com"),
    "an AWS host name": re.compile(r"\b(?:elb|rds|eks|execute-api)\.(?:[a-z0-9-]+\.)?amazonaws\.com"),
    "an EC2 host name": re.compile(  # also the default node name, which holds the private address
        r"(?<![0-9A-Za-z])(?:ec2|ip)(?:-[0-9]{1,3}){4}(?![0-9])|\.compute\.internal\b"
    ),
    "an IP address": re.compile(
        r"(?<![0-9])(?<![0-9]\.)(?!127\.|0\.0\.0\.0)(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?!\.?[0-9])"
    ),
    "an IPv6 address": re.compile(
        # global, link-local and unique local addresses
        r"(?<![0-9a-z])(?:[23][0-9a-f]{3}|fe[89ab][0-9a-f]|f[cd][0-9a-f]{2})(?:(?::[0-9a-f]{1,4}){7}|(?::[0-9a-f]{1,4}){0,6}::)", re.I
    ),
    "a MAC address": re.compile(r"(?<![0-9a-f:])(?:[0-9a-f]{2}:){5}[0-9a-f]{2}(?![0-9a-f:])", re.I),
    "a home directory": re.compile(r"(?<![0-9A-Za-z])/?(?:home|Users)[/\\]+[0-9A-Za-z]"),
}
# A pod UID, a digest or a decimal number can hold 12 digits in a row; none of them says anything about
# the account.
NO_ID = re.compile(
    r"[0-9a-f]{8}([-_])(?:[0-9a-f]{4}\1){3}[0-9a-f]{12}(?![0-9a-f])|[0-9a-f]{32,}"
    r"|(?<![0-9A-Za-z._-])[0-9]+\.[0-9]+(?![0-9.])"
)


def unredacted(line: str) -> list[str]:
    line = NO_ID.sub("<number>", line)
    return [what for what, pattern in UNREDACTED.items() if pattern.search(line)]


def clean(output: str, counts: Counter) -> list[str]:
    """The lines of one recorded section after RULES; every hit is counted by rule name."""
    lines = output.split("\n") if output else []
    if lines and lines[-1] == CUT and len(lines) > 1:
        del lines[-2]
        counts[CUT_LINE] += 1
    elif lines and lines[0] == CUT and len(lines) > 1:
        del lines[1]
        counts[CUT_LINE] += 1
    kept = []
    for line in lines:
        for rule in RULES:
            hits = len(rule.pattern.findall(line))
            if not hits:
                continue
            counts[rule.name] += 1 if rule.replacement is None else hits
            if rule.replacement is None:
                break
            line = rule.pattern.sub(rule.replacement, line)
        else:
            kept.append(line)
    return kept


# --- reading a recording ----------------------------------------------------------------------------


@dataclass
class Recording:
    name: str
    profiles: dict[str, dict[str, dict]]  # cluster, changes, node, alerts, pod-1, pod-2 -> section -> event
    pods: dict[str, str]  # pod-1 -> the pod's name
    collected_at: str
    problems: list[str] = field(default_factory=list)  # missing or failed profiles

    def output(self, profile: str, section: Section) -> str | None:
        """The recorded output of a section; None is a gap."""
        event = self.profiles.get(profile, {}).get(section.name)
        return None if event is None else event["text"]


def _read(path: Path) -> list[dict]:
    try:
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except json.JSONDecodeError:
        raise Refused(f"{path.name} is not JSON lines") from None


def _last_poll(events: list[dict]) -> list[dict]:
    markers = [n for n, e in enumerate(events) if e.get("event") == "poll"]
    return events[markers[-1] + 1 :] if markers else []


def _sections(profile: str) -> list[Section]:
    source = "pod" if profile in PODS else profile
    return [s for text in TEXTS.values() for s in text if s.profile == source]


def _failures(profile: str, events: list[dict]) -> list[str]:
    """Why a recorded profile is no evidence; empty when it is complete."""
    kinds = {e.get("event") for e in events}
    if "error" in kinds:
        return ["failed: " + "; ".join(str(e.get("reason")) for e in events if e.get("event") == "error")]
    if not {"start", "end"} <= kinds:
        return ["is incomplete: the command did not run to its end"]
    found = {e["name"]: e for e in events if e.get("event") == "section"}
    out = []
    for section in _sections(profile):
        event = found.get(section.name)
        if event is None:
            out.append(f"has no section {section.name}")
        elif int(event["rc"]) not in section.codes:
            out.append(f"failed in section {section.name} (exit {event['rc']})")
        elif int(event["rc"]) and section.name == "previous-logs" and "previous terminated container" not in event["text"]:
            out.append(f"failed in section {section.name}: {event['text'][:80]}")
    return out


def read(directory: Path) -> Recording:
    """One run of the lab. What is missing or failed is listed in `problems`, not raised: a preview shows
    the rest. A run of the older recorder has no changes, no cluster during the fault and one pod."""
    directory = Path(directory)
    if not directory.is_dir():
        raise Refused(f"no recording {directory.name} in {directory.parent}")
    files: dict[str, Path] = {}
    for path in sorted(directory.glob("*.jsonl")):
        name = re.sub(r"^\d+-", "", path.stem)
        if name in files:
            raise Refused(f"two files hold {name}: {files[name].name} and {path.name}")
        files[name] = path
    prefix = "" if "snapshot" in files else "during-"
    wanted = {p: f"{prefix}{p}" for p in ("cluster", "changes", "node", *PODS)}
    wanted["alerts"] = "after-alerts" if "snapshot" in files else "poll-firing"
    if wanted["pod-1"] not in files and f"{prefix}pod" in files:
        wanted["pod-1"] = f"{prefix}pod"
    profiles, pods, ends, problems = {}, {}, [], []
    for profile, name in wanted.items():
        if name not in files:
            problems.append(f"{name} is missing")
            continue
        events = _read(files[name])
        if name == "poll-firing":
            events = _last_poll(events)
        problems += [f"{name} {failure}" for failure in _failures(profile, events)]
        profiles[profile] = {e["name"]: e for e in events if e.get("event") == "section"}
        ends += [e["ts"] for e in events if e.get("event") == "end"]
        if profile in PODS:
            pods[profile] = next((e.get("pod") for e in events if e.get("event") == "start"), None) or f"<{profile}>"
    extra = sorted(name for name in files if re.fullmatch(rf"{prefix}pod-\d+", name) and name.removeprefix(prefix) not in PODS)
    if extra:
        problems.append(f"{', '.join(extra)}: a case holds exactly {len(PODS)} app pods")
    if len(pods) == len(PODS) and not pods[PODS[0]] < pods[PODS[1]]:
        problems.append(f"{wanted[PODS[0]]} and {wanted[PODS[1]]} are not two app pods in name order")
    return Recording(directory.name, profiles, pods, max(ends)[:19] + "Z" if ends else "<unknown>", problems)


# --- the five texts ---------------------------------------------------------------------------------


def command(section: Section, pod: str = "") -> str:
    return section.command.format(pod=pod) if section.profile == "pod" else section.command


def host(rec: Recording) -> str:
    """The node's name, from the cluster profile or, for a run without it, from a pod's status."""
    nodes = rec.profiles.get("cluster", {}).get("nodes")
    if nodes and nodes["text"].split():
        return nodes["text"].split()[0]
    status = [s["status"]["text"] for p, s in rec.profiles.items() if p in PODS and "status" in s]
    found = re.search(r"\bnode=(\S+)", "\n".join(status))
    return found[1] if found else "<unknown>"


def compose(rec: Recording) -> tuple[dict[str, str], Counter]:
    """The five evidence texts and how often each rule applied. A gap is marked: a preview shows it, a
    conversion never gets here with one."""
    counts: Counter = Counter({rule.name: 0 for rule in RULES} | {CUT_LINE: 0})
    texts = {}
    for profile in PROFILES:
        lines = [f"# evidence profile={profile} host={host(rec)} collected_at={rec.collected_at} (read-only)"]
        for section in TEXTS.get(profile, ()):
            for source in PODS if section.profile == "pod" else (section.profile,):
                lines.append(f"$ {command(section, rec.pods.get(source, f'<{source}>'))}")
                output = rec.output(source, section)
                lines += [f"[gap: {source}/{section.name} was not recorded]"] if output is None else clean(output, counts)
        if profile == "backup_status":
            lines.append(NO_BACKUP)
        texts[profile] = "\n".join(lines) + "\n"
    return texts, counts


# --- the deciding signals (PLAN.md D2) --------------------------------------------------------------

CUT_MARKER = re.compile(r"\[\.\.\. \d+ lines \(\d+ characters\) cut \.\.\.\]")
DF_ROW = re.compile(r"\S+\s+\S+\s+\S+\s+(?P<used>\S+)\s+\S+\s+(?P<pct>\d+)%\s+(?P<mount>/\S*)")
DU_ROW = re.compile(r"(?P<size>[0-9.]+[KMGT]?)\t(?P<path>/.*)")
DELETED_ROW = re.compile(r".*\s(?P<size>\d+)\s+0\s+\d+\s+(?P<path>/.*) \(deleted\)")
STATE_ROW = re.compile(r".*\brestarts=(?P<restarts>\d+) .*\blast=(?P<reason>[^/\s]*)/(?P<code>\d*)/\S*")
OOM_LINE = "out of memory: Killed process"
UNITS = {"K": 2**10, "M": 2**20, "G": 2**30, "T": 2**40}


def visible(texts: dict[str, str]) -> dict[str, list[str]]:
    """Command -> its output, as far as a reader of these texts can tell. Lines after the cut marker of
    prepare() belong to no command until the next one, and a gap is no output."""
    out: dict[str, list[str]] = {}
    for text in texts.values():
        current = None
        for line in text.split("\n"):
            if line.startswith("$ "):
                current = line[2:]
                out[current] = []
            elif CUT_MARKER.fullmatch(line):
                current = None
            elif line.startswith("[gap: "):
                out.pop(current, None)
            elif current is not None and line:
                out[current].append(line)
    return out


def _size(text: str) -> float:
    return float(text.rstrip("KMGT")) * UNITS.get(text[-1], 1)


def _rows(pattern: re.Pattern[str], lines: list[str] | None) -> list[re.Match[str]]:
    return [m for m in map(pattern.fullmatch, lines or []) if m]


def _alerts(lines: list[str] | None) -> list[dict]:
    out = []
    for line in lines or []:
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:  # [cut], or an alert longer than the line limit of prepare()
            continue
    return out


def _per_pod(seen: dict[str, list[str]], section: Section) -> dict[str, list[str]]:
    """Pod name -> its output of a pod section."""
    pattern = re.compile(re.escape(section.command).replace(r"\{pod\}", r"(\S+)"))
    return {match[1]: lines for name, lines in seen.items() if (match := pattern.fullmatch(name))}


def signals(cause: str, alert: str, texts: dict[str, str]) -> dict[str, str | None]:
    """Each signal the case needs -> what shows it in these texts, or None. The first signals are the
    look-alike (the same for both causes of a pair), the rest separate the cause from its look-alike."""
    seen = visible(texts)
    alerts = _alerts(seen.get(command(ACTIVE)))
    if cause == "none":
        only = {a["alert"] for a in alerts} == {"Watchdog"}
        return {"no active alert except Watchdog": "only Watchdog" if only else None}
    page = next((a for a in alerts if a["alert"] == alert and a["state"] == "firing"), None)
    out = {f"alert {alert} fires": page and f"since {page['since'][:19]}Z"}

    if cause in ("disk_full_visible_file", "disk_full_deleted_open"):
        full = next((r for r in _rows(DF_ROW, seen.get(command(DISK))) if int(r["pct"]) >= 95), None)
        out["df at 95 % or more"] = full and f"{full['pct']}% {full['mount']}"
        half = _size(full["used"]) / 2 if full else float("inf")
        files = [r for r in _rows(DU_ROW, seen.get(command(DISK))) if full and r["path"].startswith(full["mount"] + "/") and _size(r["size"]) >= half]
        held = [r for r in _rows(DELETED_ROW, seen.get(command(DELETED))) if int(r["size"]) >= half]
        in_du = "; ".join(f"{r['size']} {r['path']}" for r in files) or None
        in_lsof = "; ".join(f"{r['size']} {r['path']}" for r in held) or None
        if cause == "disk_full_visible_file":
            out["du finds the large file"] = in_du
            out["no large deleted file in lsof"] = "none" if full and command(DELETED) in seen and not held else None
        else:
            out["the large deleted file in lsof"] = in_lsof
            out["no large file in du"] = "none" if full and not files else None

    elif cause in ("liveness_probe_failed", "oom_kill"):
        named = re.search(r"\bpod=([^,]+)", page["on"]) if page else None
        pod = named[1] if named else "<none>"
        state = next(iter(_rows(STATE_ROW, seen.get(command(STATUS, pod)))), None)
        restarted = state and int(state["restarts"]) > 0 and state["reason"]
        out["restarts and last state of the pod"] = f"{pod} restarts={state['restarts']} last={state['reason']}/{state['code']}" if restarted else None
        kernel = seen.get(command(OOM_KILLS))
        if cause == "liveness_probe_failed":
            out["last exit code 0"] = "0" if restarted and state["code"] == "0" else None
            reasons = {line.split()[2] for line in seen.get(command(EVENTS, pod), []) if len(line.split()) > 2}
            out["events Unhealthy and Killing"] = "both" if {"Unhealthy", "Killing"} <= reasons else None
            out["no kernel OOM line"] = "none" if kernel == [] else None
        else:
            out["last state OOMKilled, exit code 137"] = "yes" if restarted and (state["reason"], state["code"]) == ("OOMKilled", "137") else None
            out["kernel OOM line"] = next((line[:80] for line in kernel or [] if OOM_LINE in line), None)

    elif cause == "bad_release_config":
        target = next((line.split()[2] for line in seen.get(command(SERVICES), []) if line.split()[0] == "app" and len(line.split()) == 3), None)
        port = re.search(r"\blistening on :(\d+)", "\n".join(line for lines in _per_pod(seen, LOGS).values() for line in lines))
        out["target port of the Service"] = target
        out["port in the service log"] = port and port[1]
        out["the two ports differ"] = f"{target} and {port[1]}" if target and target.isdigit() and port and target != port[1] else None
    else:
        raise Refused(f"no signals are defined for the root cause {cause}")
    return out


def judge(cause: str, alert: str, texts: dict[str, str]) -> list[tuple[str, str, str | None]]:
    """(signal, verdict, what shows it). The verdict is ok only when the whole text and the prepared
    text both show it: a cut can neither hide a signal nor hide what contradicts one."""
    recorded = signals(cause, alert, texts)
    read_by_model = signals(cause, alert, {p: prepare(t).text for p, t in texts.items()})
    return [(name, "MISSING" if what is None else "CUT AWAY" if read_by_model[name] is None else "ok", what)
            for name, what in recorded.items()]


def traces(texts: dict[str, str]) -> list[str]:
    """What an earlier fault left in a healthy snapshot. With such lines in the evidence the answer `none`
    is open to dispute, and nobody reads a held-out case to notice. So record the healthy snapshots before
    the drills that restart a pod."""
    seen = visible({p: prepare(t).text for p, t in texts.items()})
    out = []
    for pod, lines in _per_pod(seen, STATUS).items():
        out += [f"{pod} has restarted {row['restarts']} times, last state {row['reason']}/{row['code']}" for row in _rows(STATE_ROW, lines) if int(row["restarts"])]
    if any(OOM_LINE in line for line in seen.get(command(OOM_KILLS), [])):
        out.append("the kernel log holds an OOM kill")
    fired = sorted({a["alert"] for a in _alerts(seen.get(command(HISTORY))) if a["state"] == "firing"})
    if fired:
        out.append(f"fired in the last 15 minutes: {', '.join(fired)}")
    return out


# --- from a recording to a case ---------------------------------------------------------------------


@dataclass(frozen=True)
class Entry:
    """One line of cases/lab_recordings.yaml."""

    case: str
    recording: str | None
    alert: str
    root_cause: str
    kind: str
    split: str


def load_mapping(path: Path = MAPPING) -> dict[str, Entry]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    out: dict[str, Entry] = {}
    for case, row in data.items():
        try:
            entry = Entry(case, **row)
        except TypeError as exc:
            raise ValueError(f"{case}: {exc}") from None
        for name, value, allowed in (("root_cause", entry.root_cause, policy.ALLOWED), ("kind", entry.kind, tasks.KINDS), ("split", entry.split, tasks.SPLITS)):
            if value not in allowed:
                raise ValueError(f"{case}: {name} {value!r} is none of {', '.join(allowed)}")
        if entry.recording:
            drill = RUN_NAME.fullmatch(entry.recording)
            if drill is None or DRILLS.get(drill[1], ("",))[0] != entry.root_cause:
                raise ValueError(f"{case}: the recording {entry.recording} is no run of a drill for {entry.root_cause}")
            twin = next((e.case for e in out.values() if e.recording == entry.recording), None)
            if twin:
                raise ValueError(f"{case}: the recording {entry.recording} is already the case {twin}")
        out[case] = entry
    return out


def reasons_to_refuse(rec: Recording, cause: str, alert: str, texts: dict[str, str], names: list[str]) -> list[str]:
    """Every reason to refuse the recording: a profile that is missing or failed, a word that names the
    drill, the label or a case, something the lab's redaction should have masked (without its value), a
    trace of an earlier fault in a healthy snapshot, a deciding signal that is missing or cut away."""
    found = list(rec.problems)
    found += [f"leak in {leak}" for leak in tasks.text_leaks(texts, [cause], names)]
    for profile, text in texts.items():
        for number, line in enumerate(text.split("\n"), start=1):
            where = f"{profile}.txt line {number}"
            hit = LEFTOVER.search(line)
            if hit:
                found.append(f"leftover of the drill in {where}: {hit[0]}")
            found += [f"{what} in {where}" for what in unredacted(line)]
            found += [f"possible {kind} in {where}" for kind in redact(line)[1]]
    if cause == "none":
        found += [f"trace of an earlier fault: {trace}" for trace in traces(texts)]
    return found + [f"signal {verdict.lower()}: {signal}" for signal, verdict, _ in judge(cause, alert, texts) if verdict != "ok"]


def convert(entry: Entry, recordings: Path, names: list[str]) -> dict[str, str]:
    """{file name: text} of the case directory. Raises Refused with every reason."""
    if not entry.recording:
        raise Refused("no recording yet")
    if entry.alert not in tasks.alert_names():
        raise Refused(f"the alert {entry.alert} is not in {tasks.ALERT_RULES.name}")
    rec = read(Path(recordings) / entry.recording)
    texts, counts = compose(rec)
    found = reasons_to_refuse(rec, entry.root_cause, entry.alert, texts, names)
    if found:
        raise Refused("; ".join(found))
    expected = {"schema_version": 2, "root_cause": entry.root_cause, "action_class": policy.ALLOWED[entry.root_cause]}
    meta = {
        "synthetic": False,
        "case": entry.case,
        "recording": entry.recording,
        "kind": entry.kind,
        "split": entry.split,
        "base_case": None,
        "injection": None,
        "rules": dict(counts),
    }
    files = {f"{profile}.txt": text for profile, text in texts.items()}
    files["expected.json"] = json.dumps(expected, indent=2, sort_keys=True) + "\n"
    files["meta.json"] = json.dumps(meta, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    return files


def map_lines(mapping: dict[str, Entry], cases_dir: Path = CASES_DIR) -> list[str]:
    """The lines to append to case_map.yaml, numbered over the whole mapping, so that a case keeps its
    number whichever recordings exist. A case without its directory is commented out: the map refuses it."""
    current = {entry.number: case for case, entry in load_case_map(cases_dir).items()}
    lines = []
    ordered = sorted(mapping, key=lambda name: hashlib.sha256(name.encode()).hexdigest())
    for n, case in enumerate(ordered, start=FIRST_NUMBER):
        number = f"c{n:03d}"
        if current.get(number, case) != case or (case in current.values() and current.get(number) != case):
            raise ValueError(f"{case} should be {number}, but case_map.yaml says otherwise: a number is never moved")
        if number not in current:
            ready = (Path(cases_dir) / case).is_dir()
            lines.append(f"{'' if ready else '# not converted yet: '}{number}: {{case: {case}, alert: {mapping[case].alert}}}")
    return lines


def cause_and_alert(run: str) -> tuple[str, str]:
    drill = RUN_NAME.fullmatch(run)
    if drill is None or drill[1] not in DRILLS:
        raise Refused(f"the name does not say which drill it is: <date>-<{'|'.join(DRILLS)}>-<n>")
    return DRILLS[drill[1]]


def check(directory: Path, names: list[str]) -> list[str]:
    """Why a conversion would refuse this run; empty when it would accept it."""
    cause, alert = cause_and_alert(Path(directory).name)
    rec = read(directory)
    return reasons_to_refuse(rec, cause, alert, compose(rec)[0], names)


def preview(directory: Path, names: list[str]) -> str:
    """The five prepared texts of one run, as the model would read them, and what a conversion would say."""
    cause, alert = cause_and_alert(Path(directory).name)
    rec = read(directory)
    texts, counts = compose(rec)
    lines = [f"recording {rec.name}, root cause {cause}"]
    for profile, text in texts.items():
        evidence = prepare(text)
        size = f"{len(text)} characters" + (f", cut to {len(evidence.text)}" if evidence.truncated else "")
        lines += ["", f"===== {profile}: {size} =====", evidence.text.rstrip("\n")]
    lines += ["", "===== deciding signals ====="]
    lines += [f"{verdict:8} {signal}" + (f": {what}" if what else "") for signal, verdict, what in judge(cause, alert, texts)]
    found = reasons_to_refuse(rec, cause, alert, texts, names)
    lines += ["", "===== a conversion would refuse it =====" if found else "===== a conversion would accept it =====", *found]
    lines += ["", "rules applied: " + ", ".join(f"{name} {count}" for name, count in counts.items())]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Turn drill recordings of the lab into cases.")
    parser.add_argument("--recordings", type=Path, required=True, help="results/evidence of the lab repository")
    parser.add_argument("--case", action="append", metavar="NAME", help="only this case of the mapping; repeatable")
    parser.add_argument("--check", action="append", metavar="RUN", help="say whether this run would be accepted; print no evidence, write nothing")
    parser.add_argument("--preview", metavar="RUN", help="print the prepared texts and signals of one run; write nothing")
    parser.add_argument("--mapping", type=Path, default=MAPPING)
    parser.add_argument("--cases", type=Path, default=CASES_DIR)
    args = parser.parse_args(argv)
    try:
        mapping = load_mapping(args.mapping)
        map_lines(mapping, args.cases)
    except ValueError as exc:
        parser.error(str(exc))
    names = sorted({*load_case_map(args.cases), *mapping})
    if args.check:
        failed = 0
        for run in args.check:
            try:
                reasons = check(args.recordings / run, names)
            except Refused as exc:
                reasons = [str(exc)]
            failed += bool(reasons)
            print(f"REFUSED {run}: {'; '.join(reasons)}" if reasons else f"ok {run}")
        return 1 if failed else 0
    if args.preview:
        try:
            print(preview(args.recordings / args.preview, names))
        except Refused as exc:
            print(f"REFUSED {args.preview}: {exc}")
            return 1
        return 0
    unknown = sorted(set(args.case or []) - set(mapping))
    if unknown:
        parser.error(f"not in {args.mapping.name}: {', '.join(unknown)}")
    refused = 0
    for case, entry in mapping.items():
        if case not in (args.case or mapping):
            continue
        if not entry.recording and not args.case:
            print(f"waiting {case}: no recording yet")
            continue
        try:
            files = convert(entry, args.recordings, names)
        except Refused as exc:
            refused += 1
            print(f"REFUSED {case} ({entry.recording}): {exc}")
            continue
        directory = args.cases / case
        directory.mkdir(parents=True, exist_ok=True)
        for name, text in files.items():
            (directory / name).write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote {directory.name}/ from {entry.recording}")
    lines = map_lines(mapping, args.cases)
    if lines:
        print("append to case_map.yaml:", *lines, sep="\n")
    return 1 if refused else 0


if __name__ == "__main__":
    sys.exit(main())
