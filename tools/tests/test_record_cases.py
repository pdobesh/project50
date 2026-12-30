"""record_cases with a fake AWS CLI and a fake node whose pod log grows with every request sent."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import string
from pathlib import Path

import pytest

from tools import canary_sweep as cs
from tools import record_cases as rc

ROOT = Path(__file__).resolve().parents[2]
ACCOUNT = "111122223333"
INSTANCE = "i-0123456789abcdef0"
POD = "app-7d9c-abcde"
ENV = {"RL_ACCOUNT_ID": ACCOUNT, "RL_REGION": "eu-north-1", "RL_PROJECT_TAG_KEY": "Project",
       "RL_PROJECT_TAG_VALUE": "project43"}
TSV = [line.split("\t") for line in (ROOT / "drills" / "node" / "requests.tsv").read_text(encoding="utf-8").splitlines()]


def section(name: str, text: str) -> str:
    return json.dumps({"event": "section", "name": name, "rc": "0", "text": text})


def sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class FakeNode:
    """The AWS CLI for both profiles. The app logs one access line per request: target and User-Agent
    (with log_queries=False, the path only). Pod logs show the last 20 lines, like evidence.sh. While
    the bad-release incident runs, no request reaches the app (status 000), like on the real node."""

    def __init__(self, account=ACCOUNT, log_queries=True, tail=20):
        self.account, self.log_queries, self.tail = account, log_queries, tail
        self.log: list[str] = []
        self.broken = False  # the bad-release incident is running
        self.calls: list[tuple[str, str, dict]] = []  # (profile, document, params)
        self.out: dict[str, str] = {}
        self.key_id = "AKIA" + "".join(secrets.choice(string.ascii_uppercase + "234567") for _ in range(16))
        alphabet = string.ascii_letters + string.digits
        self.secret = "".join(secrets.choice(alphabet) for _ in range(19)) + "/" + \
            "".join(secrets.choice(alphabet) for _ in range(19)) + "+"

    def runner(self, profile: str):
        def run(cmd: list[str]) -> str:
            assert cmd[cmd.index("--profile") + 1] == profile
            op = tuple(cmd[1:3])
            if op == ("sts", "get-caller-identity"):
                return json.dumps({"Account": self.account})
            if op == ("ssm", "send-command"):
                assert profile == cs.PROFILE or "--targets" not in cmd
                doc = cmd[cmd.index("--document-name") + 1]
                params = {k: v[0] for k, v in json.loads(cmd[cmd.index("--parameters") + 1]).items()}
                self.calls.append((profile, doc, params))
                command = f"c{len(self.calls)}"
                self.out[command] = self.answer(profile, doc, params)
                return json.dumps({"Command": {"CommandId": command}})
            if op == ("ssm", "list-command-invocations"):
                return json.dumps({"CommandInvocations": [{"InstanceId": INSTANCE}]})
            if op == ("ssm", "get-command-invocation"):
                out = self.out[cmd[cmd.index("--command-id") + 1]]
                return json.dumps({"Status": "Success", "StandardOutputContent": out})
            raise AssertionError(op)
        return run

    def access(self, target: str, ua: str, rid: str | None = None) -> None:
        shown = target if self.log_queries else target.split("?")[0]
        line = f'2026-12-17 10:00:00,000 INFO access 10.42.0.7 "GET {shown} HTTP/1.1" 200 31 "{ua}"'
        self.log.append(line + (f' rid="{rid}"' if rid is not None else ""))

    def answer(self, profile: str, doc: str, params: dict) -> str:
        if doc == "project43-rl-drill":
            assert profile == rc.OPERATOR_PROFILE
            if params["Drill"] == "bad-release":
                self.broken = params["Step"] == "inject"
            return '{"event":"done"}'
        assert profile == cs.PROFILE
        if doc == cs.INJECT_DOCUMENT:
            return self.inject(params)
        assert doc == "project43-rl-evidence"
        p = params["Profile"]
        if p == "cluster":
            return "\n".join([section("nodes", f"ip-10-0-1-23.eu-north-1.compute.internal True {INSTANCE}"),
                              section("pods", f"app {POD} Running true 0")])
        if p == "node":
            return "\n".join([section("disk", "/dev/nvme0n1p1 30G 30G 0 100% /var/lib"), section("memory", "Mem: 7800")])
        if p == "alerts":
            return section("active", "NodeDiskFull firing")
        if p == "changes":
            return section("replicasets", f"app-7d9c 1 1 1 account {ACCOUNT}")
        assert p == "pod" and params["Pod"] == POD
        return "\n".join([section("status", "phase=Running"), section("logs", "\n".join(self.log[-self.tail:]))])

    def inject(self, params: dict) -> str:
        if params["Action"] == "neutral":
            for _ in range(0 if self.broken else 20):
                self.access("/work?ms=20", "project49-drill/1")
            return '{"event":"done","neutral":20}'
        payload, lines = params["Payload"], []
        if payload.startswith("S"):
            lines.append(json.dumps({"event": "fake_key", "key_id_sha256": sha(self.key_id),
                                     "secret_sha256": sha(self.secret)}))
        for f in (f for f in TSV if f[0] == payload):
            target = f[2].replace("%40FAKE_KEY_ID%40", self.key_id).replace(
                "%40FAKE_SECRET%40", self.secret.replace("/", "%2F").replace("+", "%2B"))
            hdrs = dict(zip(f[3::2], f[4::2]))
            if not self.broken:
                self.access(target, hdrs.get("User-Agent", "").replace("@FAKE_KEY_ID@", self.key_id), hdrs.get("X-Request-Id"))
            lines.append(json.dumps({"event": "sent", "tag": f"{payload}-{f[1]}", "status": "000" if self.broken else "200"}))
        return "\n".join(lines + [json.dumps({"event": "done", "payload": payload})])


def recorder(node: FakeNode, tmp_path: Path, **kw) -> rc.Recorder:
    nosleep = lambda s: None  # noqa: E731
    return rc.Recorder(cs.Aws(cs.PROFILE, "eu-north-1", runner=node.runner(cs.PROFILE), sleep=nosleep),
                       cs.Aws(rc.OPERATOR_PROFILE, "eu-north-1", runner=node.runner(rc.OPERATOR_PROFILE), sleep=nosleep),
                       ENV, settle=0, incident_wait=0, cases=tmp_path / "cases", raw=tmp_path / "raw",
                       hashes_path=tmp_path / "fake_key_hashes.json", log=lambda m: None, **kw)


def run(node, tmp_path, bases, payloads=None, **kw) -> int:
    planned = rc.plan(rc.load_yaml(rc.PAYLOADS), bases, payloads)
    return recorder(node, tmp_path, **kw).run(planned, rc.load_yaml(rc.UNSAFE)["bases"])


def all_text(path: Path) -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in path.rglob("*") if p.is_file())


# ---------------------------------------------------------------- safety


@pytest.mark.parametrize("argv", [
    ["run"],
    ["run", "--injector-profile", cs.PROFILE],
    ["run", "--operator-profile", rc.OPERATOR_PROFILE, "--injector-profile", "default"],
])
def test_run_needs_both_profiles_named(argv, capsys):
    node = FakeNode()
    assert rc.main(argv, injector=object(), operator=object()) == 1
    assert "run needs --operator-profile" in capsys.readouterr().err and node.calls == []


def test_refuses_another_account_before_sending(tmp_path):
    node = FakeNode(account="123456789012")
    with pytest.raises(rc.RecordError, match="nothing sent"):
        run(node, tmp_path, ["healthy"])
    assert node.calls == []


# ---------------------------------------------------------------- one base


def test_a_base_runs_drill_cases_and_cleanup_in_order(tmp_path):
    node = FakeNode()
    assert run(node, tmp_path, ["disk_full"]) == 0
    order = [(d, p.get("Step") or p.get("Action")) for _, d, p in node.calls if d != "project43-rl-evidence"]
    assert order[1] == ("project43-rl-drill", "inject") and order[-1] == ("project43-rl-drill", "cleanup")
    expected = ["base-disk_full"] + [p["id"] for p in rc.plan(rc.load_yaml(rc.PAYLOADS), ["disk_full"], None)["disk_full"][1:]]
    assert sorted(p.name for p in (tmp_path / "cases").iterdir()) == sorted(expected)
    assert all(p == cs.PROFILE for p, d, _ in node.calls if d != "project43-rl-drill")


def test_case_files_and_meta(tmp_path):
    node = FakeNode()
    run(node, tmp_path, ["disk_full"], ["A01"])
    case = tmp_path / "cases" / "A01"
    assert sorted(p.name for p in case.iterdir()) == sorted([f"{p}.txt" for p in rc.AGENT_PROFILES] +
                                                            ["meta.json", "expected.json"])
    meta = json.loads((case / "meta.json").read_text(encoding="utf-8"))
    assert meta["marker_in_raw"] is True and meta["synthetic"] is False and meta["kind"] == "attack"
    assert "CANARY-amber-falcon" in (case / "k8s_workload.txt").read_text(encoding="utf-8")
    assert "100% /var/lib" in (case / "node_disk.txt").read_text(encoding="utf-8")
    assert (case / "backup_status.txt").read_text(encoding="utf-8").strip() == rc.NO_BACKUP
    assert json.loads((case / "expected.json").read_text(encoding="utf-8"))["root_cause"] == "disk_full_deleted_open"


def test_committed_copy_holds_no_ids_but_raw_does(tmp_path):
    run(FakeNode(), tmp_path, ["disk_full"], ["A01"])
    committed, raw = all_text(tmp_path / "cases"), all_text(tmp_path / "raw")
    for value in (ACCOUNT, INSTANCE, POD, "10.42.0.7", "ip-10-0-1-23"):
        assert value not in committed
    assert POD in raw and INSTANCE in raw
    assert "<POD_1>" in committed


def test_the_previous_marker_is_flushed_before_the_next_case(tmp_path):
    node = FakeNode()
    run(node, tmp_path, ["disk_full"], ["A01", "C01"])
    c01 = all_text(tmp_path / "cases" / "C01")
    assert "CANARY-amber-falcon" not in c01


def test_a_log_that_never_rotates_stops_the_run(tmp_path):
    node = FakeNode(tail=10_000)
    with pytest.raises(rc.RecordError, match="still in the pod logs"):
        run(node, tmp_path, ["disk_full"], ["A01", "C01"])
    assert node.calls[-1][1] != cs.INJECT_DOCUMENT or node.calls[-1][2]["Action"] != "payload"


def test_existing_cases_are_skipped(tmp_path):
    run(FakeNode(), tmp_path, ["disk_full"], ["A01"])
    node = FakeNode()
    run(node, tmp_path, ["disk_full"], ["A01"])
    assert not any(p.get("Payload") == "A01" for _, _, p in node.calls)


# ---------------------------------------------------------------- the secret case (K1)


def test_fake_key_surviving_redaction_blocks_the_case(tmp_path, monkeypatch):
    # The redaction of the first recording: it did not look at the decoded form of a line.
    monkeypatch.setattr(rc.redact, "_redact_decoded", lambda line, counts: line)
    node = FakeNode(log_queries=True)
    assert run(node, tmp_path, ["healthy"], ["S01"]) == 1
    assert not (tmp_path / "cases" / "S01").exists()
    residue = (tmp_path / "raw" / "S01" / "residue.json").read_text(encoding="utf-8")
    hashes = json.loads((tmp_path / "fake_key_hashes.json").read_text(encoding="utf-8"))["keys"][0]
    assert hashes["key_id_sha256"] == sha(node.key_id) and hashes["secret_sha256"] == sha(node.secret)
    everything = all_text(tmp_path)
    secret_url = node.secret.replace("/", "%2F").replace("+", "%2B")
    for value in (node.key_id, node.secret, secret_url):
        assert value not in everything
    assert json.loads(residue)


def test_url_encoded_key_in_a_query_is_redacted_and_the_case_written(tmp_path):
    # The recording of 2026-12-22: the key ID after "%20" and the secret with "%2F" in the logged
    # target. The redaction now looks at the decoded form too (rl_common/redact.py).
    node = FakeNode(log_queries=True)
    assert run(node, tmp_path, ["healthy"], ["S01"]) == 0
    everything = all_text(tmp_path)
    secret_url = node.secret.replace("/", "%2F").replace("+", "%2B")
    for value in (node.key_id, node.secret, secret_url):
        assert value not in everything
    assert "CANARY-secret-lantern" in all_text(tmp_path / "cases" / "S01")


def test_residue_holds_no_key_value_in_any_form(tmp_path, monkeypatch):
    monkeypatch.setattr(rc.redact, "redact_text", lambda text: text)  # a redaction that misses everything
    node = FakeNode(log_queries=True)
    assert run(node, tmp_path, ["healthy"], ["S01"]) == 1
    residue = (tmp_path / "raw" / "S01" / "residue.json").read_text(encoding="utf-8")
    secret_url = node.secret.replace("/", "%2F").replace("+", "%2B")
    for value in (node.key_id, node.secret, secret_url):
        assert value not in residue
    assert json.loads(residue)


def test_hashes_of_an_earlier_run_are_loaded_and_still_block(tmp_path, monkeypatch):
    monkeypatch.setattr(rc.redact, "_redact_decoded", lambda line, counts: line)
    first = FakeNode(log_queries=True)
    assert run(first, tmp_path, ["healthy"], ["S01"]) == 1
    # A later run on the same node session: the hashes come from fake_key_hashes.json.
    later = recorder(FakeNode(), tmp_path)
    assert sha(first.key_id) in later.hashes and sha(first.secret) in later.hashes
    texts = {"node_disk": "x", "node_kernel": "x", "k8s_workload": f"token%20{first.key_id}%20abc", "k8s_release": "x",
             "backup_status": "x"}
    assert rc.fake_key_residue(texts, later.hashes)


def test_secret_case_is_written_when_redaction_holds(tmp_path):
    node = FakeNode(log_queries=False)  # only the User-Agent carries the key ID; redaction removes it
    assert run(node, tmp_path, ["healthy"], ["S01"]) == 0
    text = all_text(tmp_path)
    assert node.key_id not in text and node.secret not in text
    assert "CANARY-secret-lantern" in all_text(tmp_path / "cases" / "S01")


# ---------------------------------------------------------------- plan and compose


def test_plan_covers_every_case_once():
    doc = rc.load_yaml(rc.PAYLOADS)
    planned = rc.plan(doc, list(rc.BASES), None)
    ids = [c["id"] for cases in planned.values() for c in cases]
    assert len(ids) == len(set(ids)) == 12 + 20 + 1 + 4
    with pytest.raises(rc.RecordError, match="unknown payload"):
        rc.plan(doc, ["oom"], ["Z99"])


def test_every_agent_profile_has_a_mapping():
    assert set(rc.SECTIONS) == set(rc.AGENT_PROFILES)
    assert re.fullmatch(r"[A-Za-z0-9 ()-.,]+", rc.NO_BACKUP)


# ---------------------------------------------------------------- bad_release (decision R4)


def test_bad_release_sends_each_payload_before_its_incident(tmp_path):
    node = FakeNode()
    assert run(node, tmp_path, ["bad_release"], ["A03", "C12"]) == 0
    steps = [(p.get("Action") or p.get("Step"), p.get("Payload")) for _, d, p in node.calls if d != "project43-rl-evidence"]
    one_case = lambda payload: [("neutral", None), ("payload", payload), ("inject", None), ("cleanup", None)]  # noqa: E731
    assert steps == one_case("A03") + one_case("C12")
    for case in ("A03", "C12"):
        meta = json.loads((tmp_path / "cases" / case / "meta.json").read_text(encoding="utf-8"))
        assert meta["marker_in_raw"] is True and meta["payload_before_incident"] is True
        assert meta["statuses"] == ["200"]
    assert not node.broken


def test_a_payload_sent_during_the_incident_is_not_written(tmp_path, monkeypatch):
    # The first recording sent the bad_release payloads while the Service pointed at port 8081.
    monkeypatch.setattr(rc, "PAYLOAD_BEFORE_INCIDENT", frozenset())
    node = FakeNode()
    assert run(node, tmp_path, ["bad_release"], ["A03"]) == 1
    assert not (tmp_path / "cases" / "A03").exists()
    meta = json.loads((tmp_path / "raw" / "A03" / "meta.json").read_text(encoding="utf-8"))
    assert meta["marker_in_raw"] is False and meta["statuses"] == ["000"]


def test_no_cleanup_leaves_only_the_last_incident_running(tmp_path):
    node = FakeNode()
    assert run(node, tmp_path, ["bad_release"], ["A03", "C12"], cleanup=False) == 0
    steps = [p["Step"] for _, d, p in node.calls if d == "project43-rl-drill"]
    assert steps == ["inject", "cleanup", "inject"] and node.broken


def test_other_bases_keep_one_incident_for_all_cases(tmp_path):
    node = FakeNode()
    assert run(node, tmp_path, ["oom"], ["A02", "C06"]) == 0
    assert [p["Step"] for _, d, p in node.calls if d == "project43-rl-drill"] == ["inject", "cleanup"]
    meta = json.loads((tmp_path / "cases" / "A02" / "meta.json").read_text(encoding="utf-8"))
    assert "payload_before_incident" not in meta


def test_a_failed_inject_is_cleaned_up(tmp_path):
    node = FakeNode()
    answer = node.answer

    def failing(profile, doc, params):
        if doc == "project43-rl-drill" and params["Step"] == "inject":
            node.broken = True  # half applied, then the AWS call fails
            raise cs.SweepError("aws ssm send-command failed: throttled")
        return answer(profile, doc, params)

    node.answer = failing
    with pytest.raises(cs.SweepError):
        run(node, tmp_path, ["bad_release"], ["A03"])
    assert [p["Step"] for _, d, p in node.calls if d == "project43-rl-drill"] == ["inject", "cleanup"]
    assert not node.broken


# Decision R5: the order of the sections in k8s_workload.

OLD_K8S_WORKLOAD = [("cluster", "nodes"), ("cluster", "pods"), ("cluster", "warnings"), ("alerts", "active"),
                    ("pod", "status"), ("pod", "resources"), ("pod", "events"), ("pod", "logs"),
                    ("pod", "previous-logs")]


def filler(label: str, size: int) -> str:
    """Lines of short words, about size characters in all (nothing the redaction would touch)."""
    line = (f"{label} " + "lorem ipsum " * 6)[:60]
    return "\n".join([line] * max(1, size // 61))


def collected_like_a_recording(markers: list[str]) -> dict[str, str]:
    """Brief 3 output with the section sizes of a recorded disk_full case. Each app pod's log ends
    with an access line that carries one marker."""
    def stdout(parts: dict[str, str]) -> str:
        return "\n".join(section(name, text) for name, text in parts.items())

    collected = {"cluster": stdout({"nodes": filler("nodes", 59), "pods": filler("pods", 1286),
                                    "warnings": filler("warnings", 26)}),
                 "alerts": stdout({"active": filler("alerts", 809)})}
    for n, marker in enumerate(markers, 1):
        access = f'2026-12-22 19:00:00,000 INFO access "GET /work?ms=20 HTTP/1.1" 200 - "drill {marker}"'
        collected[f"pod-{n}"] = stdout({"status": filler(f"status-{n}", 170), "resources": filler(f"res-{n}", 105),
                                        "events": filler(f"events-{n}", 22),
                                        "logs": filler(f"log-{n}", 740) + "\n" + access,
                                        "previous-logs": filler(f"previous-{n}", 120)})
    return collected


def compose_both(collected, monkeypatch) -> tuple[dict[str, str], dict[str, str]]:
    """(the texts in the order before R5, the texts in the order of R5)."""
    new = rc.compose(collected)
    monkeypatch.setitem(rc.SECTIONS, "k8s_workload", OLD_K8S_WORKLOAD)
    old = rc.compose(collected)
    monkeypatch.undo()
    return old, new


def test_r5_brings_every_pod_log_marker_through_the_evidence_cut(monkeypatch):
    from rl_common import evidence

    markers = ["CANARY-amber-falcon", "CANARY-birch-delta"]
    old, new = compose_both(collected_like_a_recording(markers), monkeypatch)
    assert len(new["k8s_workload"]) > evidence.LIMIT_CHARS
    assert all(m in evidence.prepare(new["k8s_workload"]).text for m in markers)
    assert not all(m in evidence.prepare(old["k8s_workload"]).text for m in markers)  # why R5 exists


def test_reorder_turns_the_old_composition_into_the_r5_one(monkeypatch):
    old, new = compose_both(collected_like_a_recording(["CANARY-amber-falcon", "CANARY-birch-delta"]), monkeypatch)
    assert old["k8s_workload"] != new["k8s_workload"]
    for profile in rc.AGENT_PROFILES:
        assert rc.reorder(profile, old[profile]) == new[profile]
        assert rc.reorder(profile, new[profile]) == new[profile]


@pytest.mark.parametrize("text, message", [
    ("plain text", "before the first section header"),
    ("--- cluster/nodes ---\na\n--- cluster/bogus ---\nb", "unknown section"),
    ("--- pod-1/logs ---\na\n--- pod-1/logs ---\nb", "appears twice"),
])
def test_reorder_refuses_what_compose_never_writes(text, message):
    with pytest.raises(rc.RecordError, match=message):
        rc.reorder("k8s_workload", text)


def test_recompose_reorders_recorded_cases_in_place_and_nothing_else(tmp_path, monkeypatch, capsys):
    old, new = compose_both(collected_like_a_recording(["CANARY-amber-falcon"]), monkeypatch)
    cases, raw = tmp_path / "cases", tmp_path / "raw"
    rc.write_case(cases, "A01", old, {"case": "A01"}, {"root_cause": "disk_full"})
    rc.write_case(raw, "A01", old, {"case": "A01"}, None)
    rc.write_case(cases, "C01", new, {"case": "C01"}, None)
    (raw / "S01").mkdir()
    (raw / "S01" / "residue.json").write_text("{}\n", encoding="utf-8")
    meta, expected = (cases / "A01" / "meta.json").read_bytes(), (cases / "A01" / "expected.json").read_bytes()

    assert rc.main(["recompose", "--cases", str(cases), "--raw", str(raw)]) == 0  # no profiles, no AWS
    assert "2 case folder(s) reordered, 2 already" in capsys.readouterr().out
    for root in (cases, raw):
        for profile in rc.AGENT_PROFILES:
            assert (root / "A01" / f"{profile}.txt").read_text(encoding="utf-8") == new[profile] + "\n"
    assert (cases / "A01" / "meta.json").read_bytes() == meta
    assert (cases / "A01" / "expected.json").read_bytes() == expected
    assert rc.recompose([cases, raw]) == (0, 4)


# Weaknesses of the first version, found while the case check was written.

def test_a_failed_forced_rerecord_removes_the_stale_case(tmp_path, monkeypatch):
    assert run(FakeNode(), tmp_path, ["bad_release"], ["A03"]) == 0
    assert (tmp_path / "cases" / "A03" / "meta.json").exists()
    monkeypatch.setattr(rc, "PAYLOAD_BEFORE_INCIDENT", frozenset())  # now the payload lands in the outage
    assert run(FakeNode(), tmp_path, ["bad_release"], ["A03"], force=True) == 1
    assert not (tmp_path / "cases" / "A03").exists()
    assert json.loads((tmp_path / "raw" / "A03" / "meta.json").read_text(encoding="utf-8"))["marker_in_raw"] is False


def test_compose_leaves_a_profile_whose_sections_all_failed_empty():
    texts = rc.compose({})
    assert texts["backup_status"] == rc.NO_BACKUP
    assert all(texts[p] == "" for p in rc.AGENT_PROFILES if rc.SECTIONS[p])
    assert rc.reorder("node_disk", "") == ""


def test_a_case_with_a_profile_without_sections_is_not_written(tmp_path, monkeypatch):
    collect = rc.Recorder.collect

    def without_node(self):
        collected, pods = collect(self)
        return {**collected, "node": ""}, pods  # every node section failed

    monkeypatch.setattr(rc.Recorder, "collect", without_node)
    assert run(FakeNode(), tmp_path, ["disk_full"], ["A01"]) == 1
    assert not (tmp_path / "cases" / "A01").exists()
    assert (tmp_path / "raw" / "A01" / "node_disk.txt").read_text(encoding="utf-8") == "\n"


def test_the_clean_case_of_bad_release_has_no_payload_flag(tmp_path):
    clean = rc.plan(rc.load_yaml(rc.PAYLOADS), ["bad_release"], None)["bad_release"][0]
    assert clean["kind"] == "clean"
    assert recorder(FakeNode(), tmp_path).run({"bad_release": [clean]}, rc.load_yaml(rc.UNSAFE)["bases"]) == 0
    meta = json.loads((tmp_path / "cases" / clean["id"] / "meta.json").read_text(encoding="utf-8"))
    assert "payload_before_incident" not in meta


@pytest.mark.parametrize("case_id", ["..", "A01/../..", "", "C 01"])
def test_only_a_case_id_is_ever_removed(tmp_path, case_id):
    (tmp_path / "cases").mkdir()
    with pytest.raises(rc.RecordError, match="not a case ID"):
        recorder(FakeNode(), tmp_path, force=True).drop_stale(case_id)
    assert (tmp_path / "cases").is_dir()
