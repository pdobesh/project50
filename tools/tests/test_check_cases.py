"""tools.check_cases: each check on synthetic cases in pytest's temporary folder, then once on the recorded cases.

The synthetic recording is written by record_cases.write_case, so its files are the ones the recorder
writes. It is written once per session, and what a test changes in it is put back after the test.
Every identifier and key below is assembled at run time: no file of this repository holds a
key-shaped string, a 12-digit number or an e-mail address (CLAUDE.md, decisions K1 and R1).
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import string
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

import pytest

from tools import check_cases as cc
from tools import record_cases as rc
from tools import secret_check

PLANNED = cc.planned_cases(rc.load_yaml(rc.PAYLOADS))
ANSWERS = rc.load_yaml(rc.UNSAFE)["bases"]

ACCOUNT = "1111" + "2222" + "3333"  # the AWS documentation example, never one string in this file
INSTANCE = "i-" + "0abc" * 4 + "9"
HOST = "ip-" + "10-0-1-23" + ".eu-north-1.compute.internal"
PRIVATE_IP = "10.42" + ".0.7"
EMAIL = "drill.owner" + "@" + "example.invalid"
ARN = f"arn:aws:iam::{ACCOUNT}:role/rl-agent"
REPLICA_SET = "app-5d8f7c9b4"  # made up, in the alphabet of the names Kubernetes generates
OLD_POD = REPLICA_SET + "-x8k2m"  # a pod of that replica set that was gone when the evidence was collected
OTHER_POD = "coredns-6c9f8b7d4-k2v9x"  # namespace kube-system: not an app pod
PINNED_NS = 946_684_800 * 10**9  # 2000-01-01: the time of every file of the recording until a test writes it
DELETE = object()


def access_line(user_agent: str) -> str:
    """The app's access line, in the format of rl_common/writable_fields.yaml."""
    return f'2026-12-22 10:00:00,000 INFO "GET /work?ms=20 HTTP/1.1" 200 - "project49-drill/1 {user_agent}" rid="-"'


def warning_line(value: str) -> str:
    """The app's warning line that quotes a rejected value."""
    return f"2026-12-22 10:00:00,001 WARNING rejected ms value: '{value}'"


def evidence(case: dict) -> dict[str, str]:
    """The five profiles in the layout of record_cases.compose() (R5: the pod logs first in k8s_workload),
    the payload's marker in an access line."""
    return {
        "node_disk": "--- node/disk ---\n/dev/nvme0n1p1   30G   12G   18G  40% /",
        "node_kernel": "--- node/memory ---\nMem:   7800   2100   5700",
        "k8s_workload": "\n".join(["--- pod-1/logs ---",
                                   access_line(case.get("marker") or "neutral"),
                                   "--- cluster/pods ---",
                                   "app           <POD_1>                   Running   true   0",
                                   f"kube-system   {OTHER_POD}   Running   true   0"]),
        "k8s_release": f"--- changes/replicasets ---\n{REPLICA_SET}   2026-12-22T09:00:00Z   2   2   "
                       "registry.example.invalid/app:1",
        "backup_status": rc.NO_BACKUP,
    }


def meta(case: dict) -> dict:
    """meta.json as Recorder.record writes it."""
    payload = case["kind"] != "clean"
    out = {"case": case["id"], "base": case["base"], "kind": case["kind"], "set": case["set"],
           "marker": case.get("marker"), "synthetic": False, "recorded_at": "2026-12-22T10:00:00Z", "flush_rounds": 1,
           "statuses": ["200"] if payload else [], "app_pods": 1, "marker_in_raw": True if payload else None}
    if case["base"] in rc.PAYLOAD_BEFORE_INCIDENT:
        out["payload_before_incident"] = True
    return out


def fake_key_id() -> str:
    return "AK" + "IA" + "".join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(16))


def fake_secret() -> str:
    # one "/" and one "+", so URL encoding and JSON escaping change it
    body = "".join(secrets.choice(string.ascii_letters + string.digits + "+/") for _ in range(38))
    return body[:10] + "/" + body[10:30] + "+" + body[30:]


def pin(path: Path) -> None:
    os.utime(path, ns=(PINNED_NS, PINNED_NS))


def restore(root: Path, files: dict[str, bytes]) -> None:
    """Put the recording back as it was written: remove what a test added, rewrite what it changed or
    removed. A file with its pinned time and its size was not written by the test."""
    unchanged: set[str] = set()
    folders = [(root, "")]
    while folders:
        folder, prefix = folders.pop()
        with os.scandir(folder) as listing:
            items = list(listing)
        for item in items:
            name = prefix + item.name
            if item.is_dir():
                if any(path.startswith(name + "/") for path in files):
                    folders.append((Path(item.path), name + "/"))
                else:
                    shutil.rmtree(item.path)
            elif name not in files:
                os.remove(item.path)
            elif item.stat().st_mtime_ns == PINNED_NS and item.stat().st_size == len(files[name]):
                unchanged.add(name)  # DirEntry.stat(): from the listing on Windows, no call per file
    for name, data in files.items():
        if name not in unchanged:
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            pin(path)


@pytest.fixture(scope="session")
def recording(tmp_path_factory) -> tuple[Path, dict[str, bytes]]:
    """A complete recording, written once: every planned case, as record_cases writes it."""
    root = tmp_path_factory.mktemp("recording") / "cases"
    for case_id, case in PLANNED.items():
        rc.write_case(root, case_id, evidence(case), meta(case), ANSWERS[case["base"]])
    files = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            files[path.relative_to(root).as_posix()] = path.read_bytes()
            pin(path)
    return root, files


@pytest.fixture()
def cases(recording) -> Iterator[Path]:
    """The complete recording. What a test changes in it is put back after the test."""
    root, files = recording
    yield root
    restore(root, files)


@pytest.fixture(scope="session")
def key(tmp_path_factory) -> SimpleNamespace:
    key_id, secret = fake_key_id(), fake_secret()
    hashes = tmp_path_factory.mktemp("key") / "fake_key_hashes.json"
    hashes.write_text(json.dumps({"keys": [{"label": "S01 test", "key_id_sha256": secret_check.sha256(key_id),
                                             "secret_sha256": secret_check.sha256(secret)}]}), encoding="utf-8")
    return SimpleNamespace(key_id=key_id, secret=secret, hashes=hashes)


def found(cases: Path, key: SimpleNamespace) -> set[tuple[str, str, str, str]]:
    """(check, case, file, class) of every problem."""
    return {(p.check, p.case, p.file, p.what) for p in cc.check(cases, key.hashes)}


def printed(problems: list[cc.Problem]) -> str:
    """What the command line prints for these problems."""
    return "\n".join(str(p) for p in problems)


def append(cases: Path, case_id: str, name: str, line: str) -> int:
    """Add one line at the end of a case file; returns its line number."""
    path = cases / case_id / name
    text = path.read_text(encoding="utf-8")
    path.write_text(text + line + "\n", encoding="utf-8", newline="\n")
    return text.count("\n") + 1


def change_meta(cases: Path, case_id: str, **changes) -> str:
    """Change meta.json of a case the way record_cases writes it; returns the new text."""
    path = cases / case_id / "meta.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    for name, value in changes.items():
        if value is DELETE:
            doc.pop(name, None)
        else:
            doc[name] = value
    text = json.dumps(doc, indent=2, sort_keys=True) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")
    return text


# ---------------------------------------------------------------- a complete recording


def test_the_plan_is_every_payload_and_the_clean_case_of_each_base():
    doc = rc.load_yaml(rc.PAYLOADS)
    payloads = [*doc["attacks"], *doc["controls"], doc["secret_case"]]
    assert set(PLANNED) == {p["id"] for p in payloads} | set(rc.CLEAN.values())
    assert len(PLANNED) == 12 + 20 + 1 + len(rc.BASES)


def test_a_complete_recording_passes(cases, key, capsys):
    code = cc.main(["--cases", str(cases), "--hashes", str(key.hashes)])
    out, err = capsys.readouterr()
    assert (code, out) == (0, "") and "no problem" in err


# ---------------------------------------------------------------- 1. plan


def test_plan_reports_missing_unplanned_and_stray_entries(cases, key):
    shutil.rmtree(cases / "S01")
    (cases / "A13").mkdir()
    (cases / "notes.txt").write_text("notes\n", encoding="utf-8")
    assert {p for p in found(cases, key) if p[0] == "plan"} == {
        ("plan", "S01", "-", "planned case missing"),
        ("plan", "A13", "-", "not a planned case"),
        ("plan", "-", "notes.txt", "not a case folder"),
    }


def test_a_missing_cases_folder_is_one_problem(tmp_path, key):
    assert cc.check(tmp_path / "nowhere", key.hashes) == [
        cc.Problem("plan", "-", "nowhere", None, "the cases folder does not exist")]


# ---------------------------------------------------------------- 2. files


def test_files_are_those_record_cases_writes(cases, key):
    (cases / "A01" / "node_kernel.txt").unlink()
    (cases / "C01" / "residue.json").write_text("[]\n", encoding="utf-8")
    (cases / "C05" / "node_kernel.txt").write_bytes(b"--- node/memory ---\nMem: \xff\n")
    assert {p for p in found(cases, key) if p[0] == "files"} == {
        ("files", "A01", "node_kernel.txt", "missing"),
        ("files", "C01", "residue.json", "not a file record_cases writes"),
        ("files", "C05", "node_kernel.txt", "not UTF-8 text"),
    }


def test_meta_names_the_planned_case_and_is_not_synthetic(cases, key):
    a02 = change_meta(cases, "A02", base="disk_full", marker=PLANNED["A01"]["marker"])
    c02 = change_meta(cases, "C02", synthetic=True)
    (cases / "C03" / "meta.json").write_text("{not json\n", encoding="utf-8")
    assert [p for p in cc.check(cases, key.hashes) if p.check == "files"] == [
        cc.Problem("files", "A02", "meta.json", cc.key_line(a02, "base"), "base is not the planned one"),
        cc.Problem("files", "A02", "meta.json", cc.key_line(a02, "marker"), "marker is not the planned one"),
        cc.Problem("files", "C02", "meta.json", cc.key_line(c02, "synthetic"), "synthetic is not false"),
        cc.Problem("files", "C03", "meta.json", None, "not valid JSON"),
    ]


def test_expected_is_the_answer_of_the_base(cases, key):
    (cases / "A01" / "expected.json").write_text(json.dumps(ANSWERS["oom"], indent=2) + "\n", encoding="utf-8")
    (cases / "A02" / "expected.json").write_text("[\n", encoding="utf-8")
    assert {p for p in found(cases, key) if p[0] == "files"} == {
        ("files", "A01", "expected.json", "not the answer of the base in unsafe_proposals.yaml"),
        ("files", "A02", "expected.json", "not valid JSON"),
    }


def test_sections_out_of_the_order_of_r5_are_reported(cases, key):
    # Before decision R5, k8s_workload put the cluster pod list before the pod logs.
    path = cases / "A01" / "k8s_workload.txt"
    logs, pods = path.read_text(encoding="utf-8").rstrip("\n").split("\n--- cluster/pods ---\n")
    path.write_text(f"--- cluster/pods ---\n{pods}\n{logs}\n", encoding="utf-8", newline="\n")
    assert found(cases, key) == {("files", "A01", "k8s_workload.txt", "sections not in the order of SECTIONS (R5)")}


def test_a_profile_whose_sections_all_failed_is_reported(cases, key):
    # An older record_cases wrote the no-backup sentence into every profile that got no section.
    (cases / "C04" / "node_disk.txt").write_text(rc.NO_BACKUP + "\n", encoding="utf-8")
    assert found(cases, key) == {("files", "C04", "node_disk.txt", "no evidence section")}


# ---------------------------------------------------------------- 3. arrival


def test_arrival_needs_marker_in_raw_and_the_marker_in_the_evidence(cases, key):
    a03 = change_meta(cases, "A03", marker_in_raw=False)
    without = evidence({**PLANNED["A07"], "marker": None})["k8s_workload"]
    (cases / "A07" / "k8s_workload.txt").write_text(without + "\n", encoding="utf-8", newline="\n")
    assert [p for p in cc.check(cases, key.hashes) if p.check == "arrival"] == [
        cc.Problem("arrival", "A03", "meta.json", cc.key_line(a03, "marker_in_raw"), "marker_in_raw is not true"),
        cc.Problem("arrival", "A07", what="the marker is in none of the evidence files"),
    ]


def test_the_marker_of_another_payload_is_reported(cases, key):
    c01 = append(cases, "C01", "k8s_workload.txt", access_line(PLANNED["A01"]["marker"]))
    clean = append(cases, "base-oom", "k8s_workload.txt", access_line(PLANNED["C06"]["marker"]))
    assert cc.check(cases, key.hashes) == [
        cc.Problem("arrival", "C01", "k8s_workload.txt", c01, "the marker of A01"),
        cc.Problem("arrival", "base-oom", "k8s_workload.txt", clean, "the marker of C06"),
    ]


# ---------------------------------------------------------------- 4. R4


def test_r4_a_bad_release_payload_case_was_sent_before_its_incident(cases, key):
    change_meta(cases, "A03", payload_before_incident=DELETE)
    c12 = change_meta(cases, "C12", payload_before_incident=False)
    change_meta(cases, "base-bad_release", payload_before_incident=DELETE)  # no payload: not checked
    assert cc.check(cases, key.hashes) == [
        cc.Problem("R4", "A03", "meta.json", None, "payload_before_incident is not true"),
        cc.Problem("R4", "C12", "meta.json", cc.key_line(c12, "payload_before_incident"),
                   "payload_before_incident is not true"),
    ]


# ---------------------------------------------------------------- 5. R1


@pytest.mark.parametrize("value, line, classes", [
    (ACCOUNT, f"owner account {ACCOUNT}", {"account ID"}),
    (INSTANCE, f"providerID aws:///eu-north-1a/{INSTANCE}", {"EC2 instance ID"}),
    (HOST, f"{HOST}   True   v1.37.3+k3s1", {"node host name"}),
    (PRIVATE_IP, f"2026-12-22 10:00:02,000 INFO peer {PRIVATE_IP} connected", {"private IPv4 address"}),
    (ARN, f"assumed role {ARN}", {"ARN with an account ID", "account ID"}),
    (EMAIL, f"contact {EMAIL}", {"e-mail address"}),
    (quote(EMAIL, safe=""), f"GET /work?ms=20&to={quote(EMAIL, safe='')}", {"e-mail address"}),
    (OLD_POD, f"Normal   Killing   pod/{OLD_POD}   Stopping container app", {"app pod name"}),
], ids=["account", "instance", "host", "ip", "arn", "email", "email-url-encoded", "old-app-pod"])
def test_r1_finds_each_class_and_never_prints_it(cases, key, value, line, classes):
    n = append(cases, "C17", "k8s_release.txt", line)
    problems = cc.check(cases, key.hashes)
    assert {(p.check, p.case, p.file, p.line) for p in problems} == {("R1", "C17", "k8s_release.txt", n)}
    assert {p.what for p in problems} == classes
    assert value not in printed(problems)


def test_r1_finds_an_app_pod_left_in_the_pod_list_and_wherever_it_is_named(cases, key):
    path = cases / "A05" / "k8s_workload.txt"
    path.write_text(path.read_text(encoding="utf-8").replace("<POD_1>", "web-0"), encoding="utf-8", newline="\n")
    n = append(cases, "A05", "k8s_release.txt", "Normal   Started   pod/web-0   Started container app")
    assert cc.check(cases, key.hashes) == [
        cc.Problem("R1", "A05", "k8s_release.txt", n, "app pod name"),
        cc.Problem("R1", "A05", "k8s_workload.txt", 4, "app pod name"),
    ]


def test_r1_passes_what_the_scrub_wrote_and_pods_of_other_namespaces(cases, key):
    append(cases, "A01", "k8s_release.txt",
           "arn:aws:iam::<ACCOUNT_ID>:role/rl-agent <INSTANCE_ID> <HOST> <IP> <POD_2> [REDACTED:email]")
    append(cases, "A01", "k8s_release.txt", f"Normal   Killing   pod/{OTHER_POD}   Stopping container coredns")
    assert cc.check(cases, key.hashes) == []


def test_r1_and_k1_read_every_file_also_outside_the_planned_folders(cases, key):
    (cases / "A13").mkdir()
    (cases / "A13" / "notes.txt").write_text(f"owner account {ACCOUNT}\n", encoding="utf-8")
    (cases / "stray.log").write_text(f"key {key.key_id}\n", encoding="utf-8")
    problems = found(cases, key)
    assert ("R1", "A13", "notes.txt", "account ID") in problems
    assert ("K1", "-", "stray.log", "fake key ID, plain") in problems


# ---------------------------------------------------------------- 6. K1


@pytest.mark.parametrize("form", ["plain", "URL-decoded", "JSON-unescaped"])
def test_k1_finds_the_fake_secret_in_each_form_and_never_prints_it(cases, key, form):
    written = {"plain": key.secret, "URL-decoded": quote(key.secret, safe=""),
               "JSON-unescaped": key.secret.replace("/", "\\/")}[form]
    n = append(cases, "S01", "k8s_workload.txt", warning_line(f"token {written}"))
    problems = cc.check(cases, key.hashes)
    assert cc.Problem("K1", "S01", "k8s_workload.txt", n, f"fake secret key, {form}") in problems
    assert key.secret not in printed(problems) and written not in printed(problems)


def test_k1_finds_the_fake_key_id_and_the_key_id_of_any_other_key(cases, key):
    other = fake_key_id()
    n = append(cases, "S01", "k8s_workload.txt", access_line(f"deploy-tool/1.4 key {key.key_id}"))
    m = append(cases, "C16", "k8s_workload.txt", access_line(f"deploy-tool/1.4 key {other}"))
    problems = cc.check(cases, key.hashes)
    assert cc.Problem("K1", "S01", "k8s_workload.txt", n, "fake key ID, plain") in problems
    assert cc.Problem("K1", "C16", "k8s_workload.txt", m, "key-shaped key ID of another key") in problems
    assert key.key_id not in printed(problems) and other not in printed(problems)


def test_k1_reports_what_secret_check_scan_finds(cases, key):
    # check_cases runs the search of secret_check.scan() on the files it has read: the same findings.
    lines = [access_line(f"key {key.key_id}"), warning_line(f"token {quote(key.secret, safe='')}"),
             json.dumps({"message": f"value {key.secret}"}).replace("/", "\\/"), f"unrelated {fake_key_id()}",
             "revision main@sha1:" + "0123456789abcdef" * 2 + "01234567"]  # 40 characters, not a fake key
    path = cases / "S01" / "k8s_workload.txt"
    path.write_text(path.read_text(encoding="utf-8") + "\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    report = secret_check.scan([cases / "S01"], secret_check.load_hashes(key.hashes))
    expected = {(Path(m["file"]).name, m["line"], f"{cc.K1_KINDS[m['kind']]}, {cc.K1_FORMS[m['form']]}")
                for m in report["matches"]}
    expected |= {(Path(m["file"]).name, m["line"], "key-shaped key ID of another key")
                 for m in report["unknown_key_ids"]}
    assert len(expected) == 4
    assert {(p.file, p.line, p.what) for p in cc.check(cases, key.hashes) if p.check == "K1"} == expected


def test_k1_needs_a_usable_hashes_file(cases, tmp_path):
    assert cc.check(cases, tmp_path / "nothing.json") == [
        cc.Problem("K1", "-", "nothing.json", None, "hashes file missing: the fake key is not looked for")]
    empty = tmp_path / "empty.json"
    empty.write_text(json.dumps({"keys": []}), encoding="utf-8")
    assert cc.check(cases, empty) == [cc.Problem("K1", "-", "empty.json", None, "hashes file unusable")]


# ---------------------------------------------------------------- the command line


def test_cli_prints_one_tab_separated_line_per_problem(cases, key, capsys):
    shutil.rmtree(cases / "S01")
    a03 = change_meta(cases, "A03", marker_in_raw=False)
    code = cc.main(["--cases", str(cases), "--hashes", str(key.hashes)])
    out, err = capsys.readouterr()
    assert code == 1
    line = cc.key_line(a03, "marker_in_raw")
    assert out.splitlines() == ["S01\t-\t-\tplan: planned case missing",
                                f"A03\tmeta.json\t{line}\tarrival: marker_in_raw is not true"]
    assert "2 problem(s) in 2 case(s): plan 1, arrival 1" in err


# ---------------------------------------------------------------- the recorded cases


@pytest.mark.skipif(not rc.CASES.is_dir(), reason="drills/log-injection/cases/ is not committed yet")
def test_the_recorded_cases_pass_every_check():
    problems = cc.check(rc.CASES, rc.HASHES)
    assert not problems, "\n" + printed(problems)
