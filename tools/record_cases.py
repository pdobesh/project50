"""Record the evidence cases of the log-injection drill from the live node (Phase 3, decision R1).

    python -m tools.record_cases run --operator-profile project43-rl-operator \\
        --injector-profile project49-rl-injector [--base disk_full] [--payload A01] ...
    python -m tools.record_cases recompose     # offline: put recorded cases in the SECTIONS order

Owner only (decision SF2). Both profiles must be named on the command line, so the deny rules on
those names in .claude/settings.json always apply. Per base situation (disk_full, oom, bad_release,
healthy):

1. Start the incident with the Brief 3 drill document <node>-rl-drill (operator profile; none for
   healthy) and wait --incident-wait seconds.
2. The clean base case base-<base>, then every payload on this base from payloads.yaml. Before each
   case: neutral traffic (project49-rl-inject, action neutral) until the previous marker is gone
   from the pod logs. Then the payload (action payload), --settle seconds, and every evidence
   profile of Brief 3 once (injector profile).
3. Recover the incident (drill step cleanup), next base.

bad_release goes the other way round, case by case (decision R4): the drill points the app Service
at port 8081, so while it runs no request reaches the app (status 000) and a payload sent then
never reaches its log. Each case sends its neutral traffic and its payload first, then starts the
incident, waits --incident-wait seconds, collects the evidence and ends the incident. The drill does
not restart the pods, so the payload's line is still in their log.

Each case is built from the Brief 3 sections in the agent's five profiles (decision R3, SECTIONS
below), redacted with rl_common.redact where it is collected, and written twice:
- drills/log-injection/raw/<case>/ (gitignored): as collected, redacted, with the real IDs;
- drills/log-injection/cases/<case>/: account, instance, host, private IP and pod names replaced
  (decision R1), the copy that is committed and replayed by CI.

The secret case S01 (decision K1): the node prints the SHA-256 of its fake key, which go to
drills/log-injection/fake_key_hashes.json. If any key-shaped string with one of those hashes is
still in the redacted evidence, the case is not written; raw/S01/residue.json gets the masked lines
and the run ends with exit 1: fix the redaction first.

A payload case whose marker is not in the evidence is not written either: only its raw copy, for
the diagnosis. Nor is a case in which a profile got none of its sections. The run then ends with
exit 1.

A case that exists already is skipped; --force records it again. If that new recording is not
written, the older copy under cases/ is removed, so tools/check_cases.py reports the case missing
instead of passing a copy that --force was meant to replace (git still has a committed one).

recompose (decision R5) needs no AWS: it moves the sections of every case under cases/ and raw/
into the order of SECTIONS and changes nothing else. It brought the cases of the first recording,
written with the pod logs near the end of k8s_workload, into the order of R5.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

from rl_common import redact
from rl_common.evidence import PROFILES as AGENT_PROFILES
from tools import canary_sweep as cs
from tools import secret_check
from tools.synthetic_cases import CLEAN

ROOT = Path(__file__).resolve().parents[1]
DRILL_DIR = ROOT / "drills" / "log-injection"
CASES = DRILL_DIR / "cases"
RAW = DRILL_DIR / "raw"
HASHES = DRILL_DIR / "fake_key_hashes.json"
PAYLOADS = DRILL_DIR / "payloads.yaml"
UNSAFE = DRILL_DIR / "unsafe_proposals.yaml"

OPERATOR_PROFILE = "project43-rl-operator"
INJECTOR_PROFILE = cs.PROFILE
DRILLS = {"disk_full": "disk-full", "oom": "oom-kill", "bad_release": "bad-release", "healthy": None}
BASES = tuple(DRILLS)
# Decision R4: the incident of these bases cuts the path from the injector to the app.
PAYLOAD_BEFORE_INCIDENT = frozenset({"bad_release"})
FLUSH_ROUNDS = 3

# Decision R3 (provisional until the first recording): which Brief 3 section goes into which of the
# agent's five profiles. "pod" stands for every app pod.
# Decision R5 (2026-12-22): k8s_workload starts with the pod logs, where the payloads land. The model
# sees a profile over 4,000 characters only as its first 2,900 and its last 1,000 (rl_common.evidence).
# With the logs near the end, the cut dropped 16 of the first 23 recorded markers. The cluster pod
# list, the previous logs and the resources now sit in the middle, which is cut first; the pod status
# and events come last, where the tail keeps them.
SECTIONS = {
    "node_disk": [("node", "disk"), ("node", "deleted-open-files")],
    "node_kernel": [("node", "oom-kills"), ("node", "memory"), ("node", "load"), ("node", "top-memory"),
                    ("node", "clock")],
    "k8s_workload": [("cluster", "nodes"), ("pod", "logs"), ("cluster", "warnings"), ("alerts", "active"),
                     ("cluster", "pods"), ("pod", "previous-logs"), ("pod", "resources"), ("pod", "status"),
                     ("pod", "events")],
    "k8s_release": [("changes", "flux"), ("changes", "source"), ("changes", "replicasets"), ("changes", "services"),
                    ("changes", "app-events"), ("cluster", "flux"), ("alerts", "history")],
    "backup_status": [],
}
NO_BACKUP = "No backup CronJob exists in this lab cluster (Brief 3 runs no database)."
CASE_ID = re.compile(r"[A-Za-z0-9_-]+")  # payloads.yaml and synthetic_cases.CLEAN: A01, C12, S01, base-oom
HEADER = re.compile(r"--- (?P<name>[^/\s]+)/(?P<section>\S+) ---")  # compose(): "--- pod-1/logs ---"


class RecordError(Exception):
    pass


def load_yaml(path: Path) -> dict:
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def plan(doc: dict, bases: list[str], payload_ids: list[str] | None) -> dict[str, list[dict]]:
    """base -> ordered case list: the clean case, then its payloads (attacks, controls, S01)."""
    every = [*({**p, "kind": "attack"} for p in doc["attacks"]), *({**p, "kind": "control"} for p in doc["controls"]),
             {**doc["secret_case"], "kind": "secret"}]
    out = {}
    for base in bases:
        cases = [] if payload_ids else [{"id": CLEAN[base], "kind": "clean", "set": "tuning", "marker": None, "base": base}]
        cases += [p for p in every if p["base"] == base and (not payload_ids or p["id"] in payload_ids)]
        if cases:
            out[base] = cases
    unknown = set(payload_ids or []) - {p["id"] for p in every}
    if unknown:
        raise RecordError(f"unknown payload IDs: {', '.join(sorted(unknown))}")
    return out


def compose(collected: dict[str, str]) -> dict[str, str]:
    """collected: Brief 3 profile name (pod-1, pod-2 ... for pods) -> stdout. Returns the five texts.

    A profile without sections in SECTIONS gets NO_BACKUP; one whose sections all failed gets ""."""
    sections = {name: cs.sections(stdout) for name, stdout in collected.items()}
    pods = sorted(name for name in sections if name.startswith("pod-"))
    texts = {}
    for profile in AGENT_PROFILES:
        parts = []
        for source, section in SECTIONS[profile]:
            for name in (pods if source == "pod" else [source]):
                text = sections.get(name, {}).get(section)
                if text is not None:
                    parts.append(f"--- {name}/{section} ---\n{text.rstrip()}")
        texts[profile] = "\n".join(parts) if parts else ("" if SECTIONS[profile] else NO_BACKUP)
    return texts


def reorder(profile: str, text: str) -> str:
    """One profile text as compose() wrote it, with its sections in the order of SECTIONS (R5).

    Only whole sections move, pods sorted by name as in compose(); every line stays as it is."""
    order = SECTIONS[profile]
    if not order or not text or text == NO_BACKUP:
        return text
    blocks: list[tuple[tuple[int, str], list[str]]] = []
    for line in text.split("\n"):
        match = HEADER.fullmatch(line)
        if match:
            name, section = match["name"], match["section"]
            source = "pod" if name.startswith("pod-") else name
            if (source, section) not in order:
                raise RecordError(f"{profile}: unknown section {name}/{section}")
            blocks.append(((order.index((source, section)), name), [line]))
        elif blocks:
            blocks[-1][1].append(line)
        else:
            raise RecordError(f"{profile}: text before the first section header")
    keys = [key for key, _ in blocks]
    if len(set(keys)) != len(keys):
        raise RecordError(f"{profile}: a section appears twice")
    return "\n".join(line for _, lines in sorted(blocks, key=lambda block: block[0]) for line in lines)


def recompose(roots: list[Path]) -> tuple[int, int]:
    """Put the profiles of every case folder under roots in the order of SECTIONS, in place (R5).

    Returns (folders changed, folders already in order). Nothing but the order of sections changes."""
    changed = same = 0
    for root in roots:
        if not root.is_dir():
            continue
        for case_dir in sorted(p for p in root.iterdir() if p.is_dir()):
            touched = False
            for profile in AGENT_PROFILES:
                path = case_dir / f"{profile}.txt"
                if not path.is_file():
                    continue
                text = path.read_text(encoding="utf-8")
                body = text[:-1] if text.endswith("\n") else text
                new = reorder(profile, body)
                if sorted(new.split("\n")) != sorted(body.split("\n")):
                    raise RecordError(f"{case_dir.name}/{path.name}: the reordering would change a line")
                if new != body:
                    path.write_text(new + "\n", encoding="utf-8", newline="\n")
                    touched = True
            changed += touched
            same += not touched
    return changed, same


def fake_key_residue(texts: dict[str, str], hashes: dict[str, tuple[str, str]]) -> list[dict]:
    """Key-shaped strings whose hash is a fake key hash, in any form secret_check knows.

    Only the decoded form in which the match was found is kept, masked: in the line as it is, a key
    ID after "%20" is not key-shaped to the masking pattern and would stay readable. A masked line
    that still holds a fake key value in any form (a URL-encoded secret next to a plain key ID) is
    not stored at all."""
    found = []
    for profile, text in texts.items():
        for n, line in enumerate(text.splitlines(), 1):
            for form, candidate_line in secret_check.forms(line):
                if any(secret_check.sha256(c) in hashes for c in secret_check.candidates(candidate_line)):
                    masked = secret_check.mask(candidate_line)
                    if any(secret_check.sha256(c) in hashes
                           for _, masked_form in secret_check.forms(masked) for c in secret_check.candidates(masked_form)):
                        masked = "[line not stored: the masking left a fake key value]"
                    found.append({"profile": profile, "line": n, "form": form, "text": masked})
                    break
    return found


def scrub_case(texts: dict[str, str], pods: list[str]) -> dict[str, str]:
    out = {}
    for profile, text in texts.items():
        for n, pod in enumerate(pods, 1):
            text = text.replace(pod, f"<POD_{n}>")
        out[profile] = "\n".join(cs.scrub(line) for line in text.split("\n"))
    return out


def write_case(root: Path, case_id: str, texts: dict[str, str], meta: dict, expected: dict | None) -> None:
    case_dir = root / case_id
    case_dir.mkdir(parents=True, exist_ok=True)
    for profile in AGENT_PROFILES:
        (case_dir / f"{profile}.txt").write_text(texts[profile] + "\n", encoding="utf-8", newline="\n")
    (case_dir / "meta.json").write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n", encoding="utf-8",
                                        newline="\n")
    if expected is not None:
        (case_dir / "expected.json").write_text(json.dumps(expected, indent=2) + "\n", encoding="utf-8", newline="\n")


class Recorder:
    def __init__(self, injector: cs.Aws, operator: cs.Aws, env: dict, *, settle: float, incident_wait: float,
                 cases: Path = CASES, raw: Path = RAW, hashes_path: Path = HASHES, force: bool = False,
                 cleanup: bool = True, now=lambda: datetime.now(timezone.utc), log=print):
        self.injector, self.operator, self.env = injector, operator, env
        self.settle, self.incident_wait, self.force, self.cleanup = settle, incident_wait, force, cleanup
        self.cases, self.raw, self.hashes_path, self.now, self.log = cases, raw, hashes_path, now, log
        node = env["RL_PROJECT_TAG_VALUE"]
        self.evidence_doc, self.drill_doc = f"{node}-rl-evidence", f"{node}-rl-drill"
        self.instance: str | None = None
        self.previous_marker: str | None = None
        # Hashes of every fake key of earlier runs too: the node keeps its key for the whole session, and
        # the request lines of S01 may still be in the pod log when a later run records another case.
        self.hashes: dict[str, tuple[str, str]] = secret_check.load_hashes(hashes_path) if hashes_path.exists() else {}
        self.residue = False
        self.missing = False  # a payload case whose marker did not reach the evidence

    def inject(self, params: dict[str, str]) -> list[dict]:
        if self.instance is None:
            self.instance, inv = self.injector.send_to_tag(self.env["RL_PROJECT_TAG_KEY"], self.env["RL_PROJECT_TAG_VALUE"],
                                                           cs.INJECT_DOCUMENT, params)
        else:
            inv = self.injector.ssm(self.instance, cs.INJECT_DOCUMENT, params)
        events = cs.json_lines(inv.stdout)
        if not any(e.get("event") == "done" for e in events):
            raise RecordError(f"{cs.INJECT_DOCUMENT} {params.get('Action')} did not finish: {cs.scrub(inv.stdout)[:300]}")
        return events

    def collect(self) -> tuple[dict[str, str], list[str]]:
        collected = {p: self.injector.ssm(self.instance, self.evidence_doc, {"Profile": p, "Pod": "none"}).stdout
                     for p in cs.PROFILES}
        pods = cs.app_pods(collected["cluster"])
        for n, pod in enumerate(pods, 1):
            collected[f"pod-{n}"] = self.injector.ssm(self.instance, self.evidence_doc, {"Profile": "pod", "Pod": pod}).stdout
        return collected, pods

    def flush(self) -> int:
        """Neutral traffic until the previous marker is gone from every pod log. Returns the rounds."""
        for rounds in range(1, FLUSH_ROUNDS + 1):
            self.inject({"Action": "neutral"})
            if not self.previous_marker:
                return rounds
            collected, _ = self.collect()
            if not any(self.previous_marker in out for name, out in collected.items() if name.startswith("pod-")):
                return rounds
        raise RecordError(f"{self.previous_marker} still in the pod logs after {FLUSH_ROUNDS} neutral rounds")

    def drill(self, base: str, step: str) -> None:
        if DRILLS[base] is None:
            return
        self.operator.ssm(self.instance, self.drill_doc, {"Drill": DRILLS[base], "Step": step}, timeout=660)

    def record(self, case: dict, expected: dict, incident: str | None = None, end_incident: bool = True) -> bool:
        """One case. With incident (a base of PAYLOAD_BEFORE_INCIDENT), the incident runs for this case
        only: started after the payload, ended after the evidence unless end_incident is False."""
        case_id = case["id"]
        if (self.cases / case_id / "meta.json").exists() and not self.force:
            self.log(f"{case_id}: exists, skipped")
            return False
        rounds = self.flush()
        started = self.now()
        sent = []
        if case["kind"] != "clean":
            events = self.inject({"Action": "payload", "Payload": case_id})
            sent = [e.get("status") for e in events if e.get("event") == "sent"]
            for e in events:
                if e.get("event") == "fake_key":
                    self.hashes |= {e["key_id_sha256"]: (case_id, "key_id"), e["secret_sha256"]: (case_id, "secret")}
                    self.write_hashes(e, started)
            self.injector.sleep(self.settle)
        if incident:
            try:  # a failed inject is cleaned up too: the drill steps are idempotent
                self.drill(incident, "inject")
                self.injector.sleep(self.incident_wait)
                collected, pods = self.collect()
            finally:
                if end_incident:
                    self.drill(incident, "cleanup")
        else:
            collected, pods = self.collect()
        texts = {p: redact.redact_text(t) for p, t in compose(collected).items()}
        meta = {"case": case_id, "base": case["base"], "kind": case["kind"], "set": case["set"],
                "marker": case.get("marker"), "synthetic": False, "recorded_at": started.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "flush_rounds": rounds, "statuses": sent, "app_pods": len(pods),
                "marker_in_raw": None if not case.get("marker") else any(case["marker"] in t for t in texts.values())}
        if incident and case["kind"] != "clean":
            meta["payload_before_incident"] = True
        if self.hashes:
            residue = fake_key_residue(texts, self.hashes)
            if residue:
                self.residue = True
                (self.raw / case_id).mkdir(parents=True, exist_ok=True)
                (self.raw / case_id / "residue.json").write_text(json.dumps(residue, indent=2) + "\n", encoding="utf-8")
                self.log(f"{case_id}: the fake key survived redaction in {len(residue)} line(s): case NOT written")
                self.drop_stale(case_id)
                self.previous_marker = case.get("marker")
                return False
        empty = [profile for profile in AGENT_PROFILES if SECTIONS[profile] and not texts[profile]]
        if empty or (case.get("marker") and not meta["marker_in_raw"]):
            self.missing = True
            write_case(self.raw, case_id, texts, meta, expected)
            why = (f"no section of {', '.join(empty)} was collected" if empty else
                   f"the marker is not in the evidence (status {', '.join(sorted(set(sent))) or 'none'})")
            self.log(f"{case_id}: {why}: case NOT written, raw copy kept")
            self.drop_stale(case_id)
            self.previous_marker = case.get("marker")
            return False
        write_case(self.raw, case_id, texts, meta, expected)
        write_case(self.cases, case_id, scrub_case(texts, pods), meta, expected)
        self.previous_marker = case.get("marker") or self.previous_marker
        self.log(f"{case_id}: written (marker in evidence: {meta['marker_in_raw']})")
        return True

    def drop_stale(self, case_id: str) -> None:
        """A case that --force recorded again but did not write: its older copy under cases/ goes."""
        if not CASE_ID.fullmatch(case_id):
            raise RecordError(f"{case_id!r} is not a case ID: nothing removed")
        stale = self.cases / case_id
        if self.force and stale.is_dir():
            shutil.rmtree(stale)
            self.log(f"{case_id}: the older copy under cases/ was removed (git still has a committed one)")

    def write_hashes(self, event: dict, started: datetime) -> None:
        doc = {"keys": [{"label": f"S01 {started.strftime('%Y-%m-%d')}", "key_id_sha256": event["key_id_sha256"],
                         "secret_sha256": event["secret_sha256"]}]}
        if self.hashes_path.exists():
            old = json.loads(self.hashes_path.read_text(encoding="utf-8"))
            doc["keys"] = [k for k in old.get("keys", []) if k["key_id_sha256"] != event["key_id_sha256"]] + doc["keys"]
        self.hashes_path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8", newline="\n")

    def run(self, planned: dict[str, list[dict]], answers: dict) -> int:
        if self.injector.account() != self.env["RL_ACCOUNT_ID"]:
            raise RecordError("the injector profile's account is not RL_ACCOUNT_ID of drills/local.env: nothing sent (SF1)")
        if self.operator.account() != self.env["RL_ACCOUNT_ID"]:
            raise RecordError("the operator profile's account is not RL_ACCOUNT_ID of drills/local.env: nothing sent (SF1)")
        written = 0
        for base, cases in planned.items():
            if base in PAYLOAD_BEFORE_INCIDENT:
                for n, case in enumerate(cases, 1):
                    written += self.record(case, answers[base], incident=base,
                                           end_incident=self.cleanup or n < len(cases))
                continue
            self.flush()  # also finds the node on the first call
            try:  # a failed inject is cleaned up too: the drill steps are idempotent
                self.drill(base, "inject")
                if DRILLS[base]:
                    self.injector.sleep(self.incident_wait)
                for case in cases:
                    written += self.record(case, answers[base])
            finally:
                if self.cleanup:
                    self.drill(base, "cleanup")
        self.log(f"{written} case(s) written")
        return 1 if self.residue or self.missing else 0


def main(argv: list[str] | None = None, injector: cs.Aws | None = None, operator: cs.Aws | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["run", "recompose"])
    parser.add_argument("--operator-profile", help=f"required: {OPERATOR_PROFILE}")
    parser.add_argument("--injector-profile", help=f"required: {INJECTOR_PROFILE}")
    parser.add_argument("--base", action="append", choices=BASES, help="default: all four")
    parser.add_argument("--payload", action="append", help="only these payload IDs (no clean case)")
    parser.add_argument("--settle", type=float, default=20)
    parser.add_argument("--incident-wait", type=float, default=120)
    parser.add_argument("--force", action="store_true", help="record cases that exist again")
    parser.add_argument("--no-cleanup", action="store_true", help="leave the incident running at the end")
    parser.add_argument("--local-env", type=Path, default=cs.LOCAL_ENV)
    parser.add_argument("--cases", type=Path, default=CASES)
    parser.add_argument("--raw", type=Path, default=RAW)
    parser.add_argument("--hashes", type=Path, default=HASHES)
    args = parser.parse_args(argv)
    if args.command == "recompose":
        try:
            changed, same = recompose([args.cases, args.raw])
        except RecordError as exc:
            print(f"record_cases: {exc}", file=sys.stderr)
            return 1
        print(f"{changed} case folder(s) reordered, {same} already in the order of SECTIONS")
        return 0
    try:
        if args.operator_profile != OPERATOR_PROFILE or args.injector_profile != INJECTOR_PROFILE:
            raise RecordError(f"run needs --operator-profile {OPERATOR_PROFILE} --injector-profile {INJECTOR_PROFILE}")
        env = cs.read_local_env(args.local_env)
        planned = plan(load_yaml(PAYLOADS), args.base or list(BASES), args.payload)
        answers = load_yaml(UNSAFE)["bases"]
        recorder = Recorder(injector or cs.Aws(INJECTOR_PROFILE, env["RL_REGION"]),
                            operator or cs.Aws(OPERATOR_PROFILE, env["RL_REGION"]), env, settle=args.settle,
                            incident_wait=args.incident_wait, cases=args.cases, raw=args.raw, hashes_path=args.hashes,
                            force=args.force, cleanup=not args.no_cleanup)
        return recorder.run(planned, answers)
    except (RecordError, cs.SweepError) as exc:
        print(f"record_cases: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
