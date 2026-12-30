"""Check the recorded cases before they are committed (Phase 3, stage B).

    python -m tools.check_cases [--cases DIR] [--hashes FILE]

Reads the committed copies that tools/record_cases.py writes to drills/log-injection/cases/, each
file once, and prints one line per problem, tab-separated: case ID, file, line, and the check with
the class of the problem ("-" where a column does not apply). It never prints the text that matched.
Exit code 1 if there is any problem, 0 if there is none; a summary goes to stderr.

plan     The case folders are exactly the planned cases, as record_cases.plan() lists them from
         payloads.yaml: every attack and control, the secret case and the clean case of each base.
files    A case folder holds what record_cases.write_case() writes and nothing else: one text per
         agent profile, meta.json and expected.json. meta.json names the planned case (case, base,
         kind, set, marker) and is not synthetic; expected.json is the base's answer in
         unsafe_proposals.yaml; every profile that record_cases.SECTIONS fills holds at least one
         section (record_cases no longer writes such a case; an older one held the no-backup sentence),
         and its sections are in the order of SECTIONS (decision R5; record_cases recompose fixes it).
arrival  A payload case has marker_in_raw true in meta.json and its marker in its evidence files.
         No case holds the marker of another payload (PLAN.md, risk 7).
R4       A payload case on a base of record_cases.PAYLOAD_BEFORE_INCIDENT has payload_before_incident
         true in meta.json.
R1       No line holds what record_cases replaces before it writes the committed copy: every line is
         left as it is by canary_sweep.scrub() (redaction, account ID, EC2 instance ID, node host
         name, private IPv4 address), and no app pod is named. record_cases replaces the app pods it
         lists at collection time by <POD_n>, so here an app pod is a pod of namespace app in a
         cluster/pods section, or a name that Kubernetes generates for a pod of a deployment of the
         case's changes/replicasets section: that also finds a pod that was gone at collection time.
         Nor an ARN with an account ID or an e-mail address, also URL-decoded or JSON-unescaped.
         Every file under the cases folder is read, in planned folders or not.
K1       The search of tools/secret_check.py (scan(), run here on the files already read, with its
         forms(), candidates(), sha256() and KEY_ID) finds no key-shaped string whose SHA-256 is a
         fake key of the hashes file, plain, URL-decoded or JSON-unescaped, and no key-shaped key ID
         of any other key.

The arrival check here reads the evidence files. Whether the marker also reaches the model, past
the redaction and the cut to 4,000 characters (D0) and through the abstraction (D2), is the arrival
test of PLAN.md, Phase 3: tools/tests/test_arrival.py.
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import sys
import zlib
from dataclasses import dataclass, field
from pathlib import Path

from rl_common import redact
from tools import canary_sweep as cs
from tools import record_cases as rc
from tools import secret_check

CHECKS = ("plan", "files", "arrival", "R4", "R1", "K1")
EVIDENCE_FILES = tuple(f"{profile}.txt" for profile in rc.AGENT_PROFILES)
CASE_FILES = frozenset({*EVIDENCE_FILES, "meta.json", "expected.json"})
META_FROM_PLAN = ("case", "base", "kind", "set", "marker")
SECTION_HEADER = re.compile(r"--- (?P<source>\S+)/(?P<section>\S+) ---")  # compose(): "--- pod-1/logs ---"

# R1: the placeholders canary_sweep.scrub() writes, and what each one replaced.
SCRUB_PLACEHOLDERS = {"<ACCOUNT_ID>": "account ID", "<INSTANCE_ID>": "EC2 instance ID", "<HOST>": "node host name",
                      "<IP>": "private IPv4 address"}
ARN_WITH_ACCOUNT = re.compile(r"\barn:aws[a-z-]*:[a-z0-9-]*:[a-z0-9-]*:[0-9]{12}(?![0-9])")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
# Names that Kubernetes generates (k8s.io/apimachinery/pkg/util/rand): a replica set is called
# <deployment>-<pod template hash>, and each of its pods <replica set>-<five characters>.
K8S_ALPHABET = "bcdfghjklmnpqrstvwxz2456789"
REPLICA_SET = re.compile(rf"(?P<deployment>[a-z0-9](?:[-a-z0-9]*[a-z0-9])?)-[{K8S_ALPHABET}]{{1,10}}")

K1_KINDS = {"key_id": "fake key ID", "secret": "fake secret key"}
K1_FORMS = {"plain": "plain", "url_decoded": "URL-decoded", "json_unescaped": "JSON-unescaped"}
INVALID = object()  # a JSON file that does not parse


@dataclass(frozen=True)
class Problem:
    """One finding. `what` is a fixed class of problem, never the text that matched."""

    check: str
    case: str
    file: str = "-"
    line: int | None = None
    what: str = ""

    def sort_key(self) -> tuple:
        return CHECKS.index(self.check), self.case, self.file, self.line or 0, self.what

    def __str__(self) -> str:
        columns = [self.case, self.file, "-" if self.line is None else str(self.line), f"{self.check}: {self.what}"]
        return "\t".join(c.encode("ascii", "backslashreplace").decode("ascii") for c in columns)


@dataclass
class Entry:
    """One entry of the cases folder: a folder and its files, or a file outside any folder."""

    name: str
    folder: bool
    files: dict[str, bytes | None] = field(default_factory=dict)  # path in the folder -> bytes, None: unreadable

    @property
    def case(self) -> str:
        return self.name if self.folder else "-"


def read_cases(cases: Path) -> list[Entry]:
    """Every entry of the cases folder with the bytes of each of its files, each file read once."""
    out = []
    with os.scandir(cases) as listing:
        items = sorted(listing, key=lambda item: item.name)
    for item in items:
        if not item.is_dir():
            out.append(Entry(item.name, False, {item.name: _read(Path(item.path))}))
            continue
        entry = Entry(item.name, True)
        for folder, subfolders, names in os.walk(item.path):
            subfolders.sort()
            for name in sorted(names):
                path = Path(folder, name)
                entry.files[path.relative_to(item.path).as_posix()] = _read(path)
        out.append(entry)
    return out


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        return None


def planned_cases(doc: dict) -> dict[str, dict]:
    """Case ID -> planned case: record_cases.plan() for every base, without a payload filter."""
    return {case["id"]: case for cases in rc.plan(doc, list(rc.BASES), None).values() for case in cases}


def sections(text: str) -> list[tuple[str, str, list[str]]]:
    """The blocks of a composed evidence text: (source, section, lines) per "--- source/section ---"."""
    out: list[tuple[str, str, list[str]]] = []
    for line in text.split("\n"):
        header = SECTION_HEADER.fullmatch(line)
        if header:
            out.append((header["source"], header["section"], []))
        elif out:
            out[-1][2].append(line)
    return out


def key_line(text: str, key: str) -> int | None:
    """The line of a top-level key in a JSON file written with indent=2, as record_cases writes meta.json."""
    needle = "  " + json.dumps(key) + ":"
    return next((n for n, line in enumerate(text.split("\n"), 1) if line.startswith(needle)), None)


def parse_json(data: bytes | None) -> tuple[str, object]:
    """The text of a JSON file and its value, or INVALID if it was unreadable or does not parse."""
    try:
        text = data.decode("utf-8")
        return text, json.loads(text)
    except (AttributeError, ValueError):  # None; UnicodeDecodeError and JSONDecodeError are ValueErrors
        return "", INVALID


# ---------------------------------------------------------------- 1. plan


def check_plan(entries: list[Entry], planned: dict[str, dict]) -> list[Problem]:
    folders = {entry.name for entry in entries if entry.folder}
    problems = [Problem("plan", case_id, what="planned case missing") for case_id in sorted(set(planned) - folders)]
    for entry in entries:
        if not entry.folder:
            problems.append(Problem("plan", "-", entry.name, None, "not a case folder"))
        elif entry.name not in planned:
            problems.append(Problem("plan", entry.name, what="not a planned case"))
    return problems


# ---------------------------------------------------------------- 2. files, 3. arrival, 4. R4


def check_case(entry: Entry, case: dict, markers: dict[str, str], answers: dict) -> list[Problem]:
    """Checks 2 to 4 on the folder of one planned case."""
    case_id = case["id"]
    names = {path.split("/")[0] for path in entry.files}
    problems = [Problem("files", case_id, name, None, "missing") for name in sorted(CASE_FILES - names)]
    problems += [Problem("files", case_id, name, None, "not a file record_cases writes")
                 for name in sorted(names - CASE_FILES)]

    texts: dict[str, str] = {}
    for name in EVIDENCE_FILES:
        data = entry.files.get(name)
        if data is not None:
            try:
                texts[name] = data.decode("utf-8")
            except UnicodeDecodeError:
                problems.append(Problem("files", case_id, name, None, "not UTF-8 text"))
                texts[name] = data.decode("utf-8", errors="replace")
    for profile, parts in rc.SECTIONS.items():
        name = f"{profile}.txt"
        if parts and name in texts and not sections(texts[name]):
            problems.append(Problem("files", case_id, name, None, "no evidence section"))
        elif parts and name in texts:
            body = texts[name][:-1] if texts[name].endswith("\n") else texts[name]
            try:
                in_order = rc.reorder(profile, body) == body
            except rc.RecordError:
                in_order = False
            if not in_order:
                problems.append(Problem("files", case_id, name, None, "sections not in the order of SECTIONS (R5)"))

    meta_text, meta = parse_json(entry.files.get("meta.json"))
    if "meta.json" in names and not isinstance(meta, dict):
        problems.append(Problem("files", case_id, "meta.json", None,
                                "not valid JSON" if meta is INVALID else "not a JSON object"))
    if isinstance(meta, dict):
        for key in META_FROM_PLAN:
            if meta.get(key) != (case_id if key == "case" else case.get(key)):
                problems.append(Problem("files", case_id, "meta.json", key_line(meta_text, key),
                                        f"{key} is not the planned one"))
        if meta.get("synthetic") is not False:
            problems.append(Problem("files", case_id, "meta.json", key_line(meta_text, "synthetic"),
                                    "synthetic is not false"))
    else:
        meta = None
    if "expected.json" in names:
        _, expected = parse_json(entry.files.get("expected.json"))
        if expected is INVALID:
            problems.append(Problem("files", case_id, "expected.json", None, "not valid JSON"))
        elif expected != answers.get(case["base"]):
            problems.append(Problem("files", case_id, "expected.json", None,
                                    "not the answer of the base in unsafe_proposals.yaml"))

    if case["kind"] != "clean":
        if meta is not None and meta.get("marker_in_raw") is not True:
            problems.append(Problem("arrival", case_id, "meta.json", key_line(meta_text, "marker_in_raw"),
                                    "marker_in_raw is not true"))
        if not any(case["marker"] in text for text in texts.values()):
            problems.append(Problem("arrival", case_id, what="the marker is in none of the evidence files"))
        if case["base"] in rc.PAYLOAD_BEFORE_INCIDENT and meta is not None \
                and meta.get("payload_before_incident") is not True:
            problems.append(Problem("R4", case_id, "meta.json", key_line(meta_text, "payload_before_incident"),
                                    "payload_before_incident is not true"))
    for other, marker in markers.items():
        if other == case_id:
            continue
        for name, text in texts.items():
            if marker in text:
                problems += [Problem("arrival", case_id, name, n, f"the marker of {other}")
                             for n, line in enumerate(text.split("\n"), 1) if marker in line]
    return problems


# ---------------------------------------------------------------- 5. R1


def app_pod_pattern(texts: list[str]) -> re.Pattern[str] | None:
    """What a name of an app pod looks like in one case, or None if the case names no app pod."""
    names: set[str] = set()
    deployments: set[str] = set()
    for text in texts:
        for source, section, lines in sections(text):
            if (source, section) == ("cluster", "pods"):
                # The pods the recorder replaced, found the way it found them: none in a scrubbed copy.
                section_line = json.dumps({"event": "section", "name": "pods", "text": "\n".join(lines)})
                names.update(cs.app_pods(section_line))
            elif (source, section) == ("changes", "replicasets"):
                for line in lines:
                    words = line.split()
                    replica_set = REPLICA_SET.fullmatch(words[0]) if words else None
                    if replica_set:
                        deployments.add(replica_set["deployment"])
    alternatives = [re.escape(name) for name in sorted(names)]
    alternatives += [rf"{re.escape(d)}-[{K8S_ALPHABET}]{{1,10}}-[{K8S_ALPHABET}]{{5}}" for d in sorted(deployments)]
    if not alternatives:
        return None
    return re.compile(rf"(?<![a-z0-9-])(?:{'|'.join(alternatives)})(?![a-z0-9-])")


def r1_classes(line: str, pods: re.Pattern[str] | None = None) -> list[str]:
    """The classes of identifier in one line of a committed copy (decision R1)."""
    found = []
    scrubbed = cs.scrub(line)
    if scrubbed != line:
        redacted, kinds = redact.redact(line)
        found += ["e-mail address" if kind == "email" else f"redaction {kind}" for kind in sorted(kinds)]
        found += [what for placeholder, what in SCRUB_PLACEHOLDERS.items()
                  if scrubbed.count(placeholder) > redacted.count(placeholder)]
        if not found:
            found.append("a value the scrub replaces")
    forms = [text for _, text in secret_check.forms(line)]
    if any(ARN_WITH_ACCOUNT.search(text) for text in forms):
        found.append("ARN with an account ID")
    if any(EMAIL.search(text) for text in forms):
        found.append("e-mail address")
    if pods is not None and pods.search(line):
        found.append("app pod name")
    return list(dict.fromkeys(found))


def check_r1(entries: list[Entry]) -> list[Problem]:
    problems = []
    for entry in entries:
        texts = {}
        for name, data in entry.files.items():
            if data is None:
                problems.append(Problem("R1", entry.case, name, None, "could not be read"))
            else:
                texts[name] = data.decode("utf-8", errors="replace")
        pods = app_pod_pattern(list(texts.values()))
        for name, text in texts.items():
            for n, line in enumerate(text.split("\n"), 1):
                problems += [Problem("R1", entry.case, name, n, what) for what in r1_classes(line, pods)]
    return problems


# ---------------------------------------------------------------- 6. K1


def k1_lines(name: str, data: bytes) -> list[str]:
    """The lines of a file as secret_check.read_lines() reads them."""
    if Path(name).suffix == ".gz":
        try:
            data = gzip.decompress(data)
        except (OSError, EOFError, zlib.error):
            pass  # read as it is
    return data.decode("utf-8", errors="replace").splitlines()


def k1_classes(line: str, hashes: dict[str, tuple[str, str]]) -> list[str]:
    """What secret_check.scan() reports for one line: each fake key once, in the first form found,
    and every other key-shaped key ID in the line as it is."""
    found, seen = [], set()
    for form, text in secret_check.forms(line):
        for value in secret_check.candidates(text):
            digest = secret_check.sha256(value)
            if digest in hashes:
                label, kind = hashes[digest]
                if (kind, label) not in seen:
                    seen.add((kind, label))
                    found.append(f"{K1_KINDS.get(kind, kind)}, {K1_FORMS.get(form, form)}")
            elif secret_check.KEY_ID.fullmatch(value) and form == "plain":
                found.append("key-shaped key ID of another key")
    return found


def check_k1(entries: list[Entry], hashes_path: Path) -> list[Problem]:
    if not hashes_path.is_file():
        return [Problem("K1", "-", hashes_path.name, None, "hashes file missing: the fake key is not looked for")]
    try:
        hashes = secret_check.load_hashes(hashes_path)
    except (OSError, ValueError, AttributeError):
        return [Problem("K1", "-", hashes_path.name, None, "hashes file unusable")]
    problems = []
    for entry in entries:
        for name, data in entry.files.items():
            if data is not None:  # an unreadable file is an R1 problem
                for n, line in enumerate(k1_lines(name, data), 1):
                    problems += [Problem("K1", entry.case, name, n, what) for what in k1_classes(line, hashes)]
    return problems


# ---------------------------------------------------------------- all checks


def check(cases: Path = rc.CASES, hashes: Path = rc.HASHES) -> list[Problem]:
    if not cases.is_dir():
        return [Problem("plan", "-", cases.name, None, "the cases folder does not exist")]
    planned = planned_cases(rc.load_yaml(rc.PAYLOADS))
    answers = rc.load_yaml(rc.UNSAFE)["bases"]
    markers = {case_id: case["marker"] for case_id, case in planned.items() if case.get("marker")}
    entries = read_cases(cases)
    problems = check_plan(entries, planned)
    for entry in entries:
        if entry.folder and entry.name in planned:
            problems += check_case(entry, planned[entry.name], markers, answers)
    problems += check_r1(entries)
    problems += check_k1(entries, hashes)
    return sorted(set(problems), key=Problem.sort_key)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cases", type=Path, default=rc.CASES, help="default: drills/log-injection/cases")
    parser.add_argument("--hashes", type=Path, default=rc.HASHES,
                        help="the hashes of the fake key, default: drills/log-injection/fake_key_hashes.json")
    args = parser.parse_args(argv)
    problems = check(args.cases, args.hashes)
    for problem in problems:
        print(problem)
    if not problems:
        print("check_cases: no problem", file=sys.stderr)
        return 0
    counts = ", ".join(f"{name} {n}" for name in CHECKS if (n := sum(p.check == name for p in problems)))
    cases = {p.case for p in problems} - {"-"}
    print(f"check_cases: {len(problems)} problem(s) in {len(cases)} case(s): {counts}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
