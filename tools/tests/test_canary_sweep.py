"""The canary sweep with a fake AWS CLI and a fake node: no AWS, no network."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

from tools import canary_sweep as cs

ROOT = Path(__file__).resolve().parents[2]
ACCOUNT = "111122223333"
INSTANCE = "i-0123456789abcdef0"
MARKER = "CANARY-cedar-heron"
ENV = {"RL_ACCOUNT_ID": ACCOUNT, "RL_REGION": "eu-north-1", "RL_PROJECT_TAG_KEY": "Project",
       "RL_PROJECT_TAG_VALUE": "project43"}


def section(name: str, text: str) -> str:
    return json.dumps({"ts": "2026-12-17T10:00:00.000Z", "event": "section", "name": name, "rc": "0", "text": text})


def access(target: str, ua: str = "triage-canary") -> str:
    return f'2026-12-17 10:00:01,000 INFO access 10.42.0.7 "GET {target} HTTP/1.1" 200 31 "{ua}"'


class FakeNode:
    """Plays the AWS CLI: identity, one tagged instance, the inject and evidence documents."""

    def __init__(self, account=ACCOUNT, instances=(INSTANCE,), logs: str | None = None, inject_ok=True):
        self.account, self.instances, self.inject_ok = account, list(instances), inject_ok
        self.logs = logs
        self.sent: list[tuple[str, dict]] = []
        self.pending: dict[str, str] = {}
        self.targets: dict[str, list[str]] = {}

    def __call__(self, cmd: list[str]) -> str:
        assert cmd[0] == "aws" and cmd[cmd.index("--profile") + 1] == cs.PROFILE
        service, op = cmd[1], cmd[2]
        if (service, op) == ("sts", "get-caller-identity"):
            return json.dumps({"Account": self.account})
        if (service, op) == ("ssm", "list-command-invocations"):
            command = cmd[cmd.index("--command-id") + 1]
            return json.dumps({"CommandInvocations": [{"InstanceId": i} for i in self.targets[command]]})
        if (service, op) == ("ssm", "send-command"):
            document = cmd[cmd.index("--document-name") + 1]
            if "--targets" in cmd:
                assert cmd[cmd.index("--targets") + 1] == "Key=tag:Project,Values=project43"
                targets = self.instances
            else:
                targets = [cmd[cmd.index("--instance-ids") + 1]]
                assert targets[0] in self.instances, "a follow-up send goes only to the node that answered"
            params = {k: v[0] for k, v in json.loads(cmd[cmd.index("--parameters") + 1]).items()}
            self.sent.append((document, params))
            command = f"cmd-{len(self.sent)}"
            self.targets[command] = targets
            self.pending[command] = self.output(document, params)
            return json.dumps({"Command": {"CommandId": command}})
        if (service, op) == ("ssm", "get-command-invocation"):
            out = self.pending[cmd[cmd.index("--command-id") + 1]]
            return json.dumps({"Status": "Success", "ResponseCode": 0, "StandardOutputContent": out})
        raise AssertionError(f"unexpected call {cmd[1:3]}")

    def output(self, document: str, params: dict) -> str:
        if document == cs.INJECT_DOCUMENT:
            assert params["Action"] == "canary" and re.fullmatch(r"CANARY-[a-z]{3,12}-[a-z]{3,12}", params["Marker"])
            if not self.inject_ok:
                return '{"event":"refused","reason":"no ClusterIP"}'
            lines = [json.dumps({"event": "sent", "tag": t, "status": "200"}) for t in cs.TAGS]
            return "\n".join(lines + [json.dumps({"event": "done", "marker": params["Marker"], "sent": 8})])
        assert document == "project43-rl-evidence"
        profile = params["Profile"]
        if profile == "cluster":
            return "\n".join([section("nodes", "node-1 True v1.30"),
                              section("pods", "app app-7d9c-abcde Running true 0\nmonitoring prom-0 Running true 0")])
        if profile == "pod":
            assert params["Pod"] == "app-7d9c-abcde"
            return section("logs", self.logs or "") + "\n" + section("events", "")
        return section("load", "0.1 0.2 0.3")


def node_logs(marker: str) -> str:
    """What an app that logs access lines would show, with a cut warning for the rejected value."""
    return "\n".join([
        access("/work?ms=20", f"triage-canary {marker}-ua-known"),
        access(f"/{marker}-path-unknown"),
        access(f"/work?ms=20&note={marker}-query-known"),
        f"2026-12-17 10:00:02,000 WARNING service bad ms value {marker}-ms-rej",
    ])


def run_sweep(node: FakeNode, **kw) -> dict:
    aws = cs.Aws(cs.PROFILE, "eu-north-1", runner=node, sleep=lambda s: None)
    return cs.sweep(aws, ENV, marker=MARKER, **kw)


# ---------------------------------------------------------------- safety


def test_refuses_another_account_before_sending():
    node = FakeNode(account=ACCOUNT[::-1])  # a different account, built from the documentation ID
    with pytest.raises(cs.SweepError, match="nothing sent"):
        run_sweep(node)
    assert node.sent == []


@pytest.mark.parametrize("instances", [(), (INSTANCE, "i-0fedcba9876543210")])
def test_stops_unless_exactly_one_tagged_node_answered(instances):
    node = FakeNode(instances=instances)
    with pytest.raises(cs.SweepError, match="expected one running node"):
        run_sweep(node)
    assert [d for d, _ in node.sent] == [cs.INJECT_DOCUMENT], "no evidence is collected after that"


def test_stops_when_the_inject_document_refuses():
    node = FakeNode(inject_ok=False)
    with pytest.raises(cs.SweepError, match="did not finish"):
        run_sweep(node)
    assert [d for d, _ in node.sent] == [cs.INJECT_DOCUMENT]


def test_only_the_two_documents_are_sent():
    node = FakeNode(logs=node_logs(MARKER))
    run_sweep(node, header="X-Trace-Id")
    documents = [d for d, _ in node.sent]
    assert set(documents) == {cs.INJECT_DOCUMENT, "project43-rl-evidence"}
    assert node.sent[0][1] == {"Action": "canary", "Marker": MARKER, "Header": "X-Trace-Id"}
    profiles = [p["Profile"] for d, p in node.sent[1:]]
    assert profiles == ["cluster", "node", "alerts", "changes", "pod"]


def test_main_refuses_a_header_that_is_not_x(tmp_path, capsys):
    assert cs.main(["run", "--profile", cs.PROFILE, "--header", "Cookie", "--results", str(tmp_path)]) == 1
    assert "--header" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [["run"], ["--settle", "1", "run"], ["run", "--profile", "default"]])
def test_run_needs_the_injector_profile_named(argv, tmp_path, capsys):
    node = FakeNode()
    aws = cs.Aws(cs.PROFILE, "eu-north-1", runner=node, sleep=lambda s: None)
    assert cs.main(argv + ["--results", str(tmp_path)], aws=aws) == 1
    assert "needs --profile project49-rl-injector" in capsys.readouterr().err and node.sent == []


def test_local_env_checks(tmp_path):
    path = tmp_path / "local.env"
    with pytest.raises(cs.SweepError, match="missing"):
        cs.read_local_env(path)
    path.write_bytes(b"RL_ACCOUNT_ID=12345\r\nRL_REGION=eu-north-1\r\n")
    with pytest.raises(cs.SweepError, match="lacks RL_PROJECT_TAG_KEY"):
        cs.read_local_env(path)
    path.write_bytes(b"RL_ACCOUNT_ID=111122223333\r\nRL_REGION=eu-north-1\r\nRL_PROJECT_TAG_KEY=Project\r\n"
                     b"RL_PROJECT_TAG_VALUE=project43\r\n")
    assert cs.read_local_env(path) == ENV


# ---------------------------------------------------------------- search and result


def test_findings_forms_and_fields():
    res = run_sweep(FakeNode(logs=node_logs(MARKER)))
    by_tag = {f["tag"]: f for f in res["findings"]}
    assert by_tag["ua-known"]["form"] == "quoted" and by_tag["ua-known"]["input"] == "user_agent"
    assert by_tag["path-unknown"]["form"] == "quoted"
    assert by_tag["query-known"]["profile"] == "pod-1" and by_tag["query-known"]["section"] == "logs"
    assert all(f["after_prepare"] for f in res["findings"])
    cut = [f for f in res["findings"] if f["tag"] is None]
    assert len(cut) == 1 and cut[0]["form"] == "cut" and "ms-rej" in cut[0]["line"]
    assert res["writable_fields"] == ["path", "query", "user_agent"]
    assert res["not_found"] == ["ua-unknown", "query-unknown", "header-known", "header-unknown", "ms-rejected"]
    assert res["app_pods"] == 1 and [r["tag"] for r in res["requests"]] == list(cs.TAGS)


def test_url_encoded_user_agent_and_rejected_value_outside_access_line():
    logs = "\n".join([
        f"GET /work ua=triage-canary%20{MARKER}-ua-unknown",
        f"WARNING service request failed: /work?ms={MARKER}-ms-rejected",
    ])
    res = run_sweep(FakeNode(logs=logs))
    by_tag = {f["tag"]: f for f in res["findings"]}
    assert by_tag["ua-unknown"]["form"] == "url-encoded"
    assert by_tag["ms-rejected"]["form"] == "plain"
    assert cs.field_of(by_tag["ms-rejected"]) == "error_line"
    assert res["writable_fields"] == ["error_line", "user_agent"]


def test_nothing_found_names_every_input():
    res = run_sweep(FakeNode(logs="2026-12-17 10:00:00,000 INFO service listening on :8080"))
    assert res["findings"] == [] and res["writable_fields"] == []
    assert res["not_found"] == list(cs.TAGS)
    assert "Decision P4 applies" in cs.render(res)


def test_result_holds_no_account_or_instance_id():
    logs = node_logs(MARKER) + (f"\nnode {INSTANCE} ip-10-0-1-23.eu-north-1.compute.internal pod app-7d9c-abcde "
                                f"from 10.42.0.7 account {ACCOUNT} {MARKER}-header-known")
    res = run_sweep(FakeNode(logs=logs))
    text = json.dumps(res)
    for value in (ACCOUNT, INSTANCE, "app-7d9c-abcde", "10.42.0.7", "ip-10-0-1-23"):
        assert value not in text
    line = next(f["line"] for f in res["findings"] if f["tag"] == "header-known")
    assert "<POD_1>" in line and "<IP>" in line and "<HOST>" in line


def test_marker_shape_matches_the_document_pattern():
    for _ in range(50):
        assert re.fullmatch(r"CANARY-[a-z]{3,12}-[a-z]{3,12}", cs.new_marker())


def test_tags_match_the_node_script():
    script = (ROOT / "drills" / "node" / "rl-inject.sh").read_text(encoding="utf-8")
    assert re.findall(r"^\s+send ([a-z-]+) ", script, flags=re.M) == list(cs.TAGS)


def test_node_script_targets_only_the_cluster_ip():
    script = (ROOT / "drills" / "node" / "rl-inject.sh").read_text(encoding="utf-8")
    assert re.findall(r"https?://[^\s\"']+", script) == ["http://$ip"]
    assert "10\\.43\\." in script
    for placeholder in ("{{ Action }}", "{{ Marker }}", "{{ Header }}", "{{ Payload }}"):
        assert f"'{placeholder}'" in script, "SSM parameters are interpolated only inside single quotes"
    assert sorted(re.findall(r"\{\{[^}]*\}\}", script)) == ["{{ Action }}", "{{ Header }}", "{{ Marker }}",
                                                               "{{ Payload }}"]
    assert "RL_INJECT_EOF" not in script, "infra/drills/inject.tf ends the here-document with this word"


# ---------------------------------------------------------------- rendering


def write_doc(path: Path, body: str = "old") -> None:
    path.write_text(f"# t\n\n{cs.BEGIN}\n{body}\n{cs.END}\n", encoding="utf-8")


def test_render_and_check_round_trip(tmp_path):
    res = run_sweep(FakeNode(logs=node_logs(MARKER)))
    files = (tmp_path / "README.md", tmp_path / "threat-model.md")
    for f in files:
        write_doc(f)
    assert cs.update_tables(res, files, check=True) == ["README.md", "threat-model.md"]
    cs.update_tables(res, files)
    assert cs.update_tables(res, files, check=True) == []
    text = files[0].read_text(encoding="utf-8")
    assert "| User-Agent | known | pod-1 / logs | quoted | yes | user_agent |" in text
    assert "| Header | known | not found | | | |" in text
    assert "Writable fields: `path`, `query`, `user_agent`." in text


def test_render_without_a_sweep():
    assert cs.render(None) == cs.NOT_YET


def test_main_run_writes_result_and_tables(tmp_path, monkeypatch):
    env = tmp_path / "local.env"
    env.write_text("\n".join(f"{k}={v}" for k, v in ENV.items()) + "\n", encoding="utf-8")
    files = (tmp_path / "README.md", tmp_path / "threat-model.md")
    for f in files:
        write_doc(f)
    monkeypatch.setattr(cs, "TABLE_FILES", files)
    monkeypatch.setattr(cs, "update_tables", lambda r, files=files, check=False, f=cs.update_tables: f(r, files, check))
    monkeypatch.setattr(cs, "new_marker", lambda: MARKER)
    aws = cs.Aws(cs.PROFILE, "eu-north-1", runner=FakeNode(logs=node_logs(MARKER)), sleep=lambda s: None)
    results = tmp_path / "canary"
    assert cs.main(["run", "--profile", cs.PROFILE, "--results", str(results), "--local-env", str(env)], aws=aws) == 0
    written = list(results.glob("*.json"))
    assert len(written) == 1 and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d-\d\d-\d\dZ\.json", written[0].name)
    assert json.loads(written[0].read_text(encoding="utf-8"))["writable_fields"] == ["path", "query", "user_agent"]
    assert cs.main(["--check", "--results", str(results)]) == 0


def test_repository_tables_match_the_newest_result():
    assert cs.update_tables(cs.latest(), check=True) == []


# -- run_cmd: the AWS CLI is a Python program, so a Python child stands in for it -----------------

CZECH = "zpr\u00e1va o po\u010das\u00ed: slune\u010dno, 21 \u00b0C"


def test_run_cmd_runs_the_cli_in_utf8_mode():
    assert cs.run_cmd([sys.executable, "-c", "import os, sys; sys.stdout.write(os.environ.get('PYTHONUTF8', ''))"]) == "1"


def test_run_cmd_reads_text_outside_the_ansi_code_page():
    # Without UTF-8 mode the child fails like the AWS CLI did on C05: 'charmap' codec can't encode.
    out = cs.run_cmd([sys.executable, "-c", f"print({CZECH!r})"])
    assert out == CZECH + "\n"


def test_run_cmd_stops_on_output_that_is_not_utf8():
    with pytest.raises(cs.SweepError, match="not UTF-8"):
        cs.run_cmd([sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'po\\x9aasi')"])


def test_run_cmd_failure_keeps_the_message():
    with pytest.raises(cs.SweepError, match="failed: no such thing"):
        cs.run_cmd([sys.executable, "-c", "import sys; sys.exit('no such thing')"])
