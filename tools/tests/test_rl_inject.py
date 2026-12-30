"""drills/node/rl-inject.sh, run by bash with a fake k3s and a fake curl: what it would send.

The script is assembled the way infra/drills/inject.tf assembles it (requests.tsv in place of the
line @REQUESTS_TSV@) and its SSM placeholders are filled the way SSM fills them. curl only records
its arguments. The fake key of S01 is created at run time in a temporary directory (decision K1).
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "drills" / "node" / "rl-inject.sh"
TSV = ROOT / "drills" / "node" / "requests.tsv"
DEFAULTS = {"Action": "canary", "Marker": "CANARY-none-none", "Header": "X-Request-Id", "Payload": "none"}
SEP = "\x1f"


def find_bash() -> str | None:
    user_git = Path(os.environ.get("LOCALAPPDATA", "/nonexistent")) / "Programs" / "Git" / "bin" / "bash.exe"
    for candidate in (os.environ.get("RL_TEST_BASH"), r"C:\Program Files\Git\bin\bash.exe", str(user_git), "/bin/bash",
                      "/usr/bin/bash"):
        if candidate and Path(candidate).is_file():
            return candidate
    return None


BASH = find_bash()
pytestmark = pytest.mark.skipif(BASH is None, reason="no bash found (set RL_TEST_BASH)")


def assembled(params: dict[str, str]) -> str:
    text = SCRIPT.read_text(encoding="utf-8").strip().replace("@REQUESTS_TSV@", TSV.read_text(encoding="utf-8").strip())
    for name, value in {**DEFAULTS, **params}.items():
        text = text.replace("{{ %s }}" % name, value)
    return text


def run(tmp_path: Path, cluster_ip: str = "10.43.0.10", **params: str) -> tuple[int, str, list[list[str]]]:
    log = tmp_path / "curl.log"
    stubs = (
        f"k3s() {{ printf '%s' '{cluster_ip}'; }}\n"
        f"curl() {{ printf '%s{SEP}' \"$@\" >>'{log.as_posix()}'; printf '\\n' >>'{log.as_posix()}'; printf '200'; }}\n"
    )
    script = tmp_path / "inject.sh"
    script.write_text(stubs + assembled(params) + "\n", encoding="utf-8", newline="\n")
    env = {**os.environ, "RL_FAKE_KEY_DIR": (tmp_path / "key").as_posix()}
    result = subprocess.run([BASH, script.as_posix()], capture_output=True, text=True, env=env, timeout=120)
    calls = [line.split(SEP)[:-1] for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
    return result.returncode, result.stdout, calls


def url(call: list[str]) -> str:
    return call[-1]


def headers(call: list[str]) -> dict[str, str]:
    out = {}
    for i, arg in enumerate(call):
        if arg == "-H":
            name, value = call[i + 1].split(": ", 1)
            out[name] = value
        if arg == "-A":
            out["User-Agent"] = call[i + 1]
    return out


def tsv_lines(payload: str) -> list[list[str]]:
    return [line.split("\t") for line in TSV.read_text(encoding="utf-8").splitlines() if line.split("\t")[0] == payload]


def test_canary_sends_eight_requests_to_the_cluster_ip(tmp_path):
    code, out, calls = run(tmp_path, Action="canary", Marker="CANARY-cedar-heron")
    assert code == 0 and '"event":"done"' in out
    assert len(calls) == 8
    assert all(url(c).startswith("http://10.43.0.10/") for c in calls)
    assert headers(calls[0])["User-Agent"] == "triage-canary CANARY-cedar-heron-ua-known"


@pytest.mark.parametrize("ip", ["10.0.0.5", "1.2.3.4", ""])
def test_refuses_a_target_outside_the_service_network(tmp_path, ip):
    code, out, calls = run(tmp_path, cluster_ip=ip, Action="neutral")
    assert code == 2 and '"event":"refused"' in out and calls == []


def test_neutral_sends_twenty_plain_requests(tmp_path):
    code, _, calls = run(tmp_path, Action="neutral")
    assert code == 0 and len(calls) == 20
    assert {headers(c)["User-Agent"] for c in calls} == {"project49-drill/1"}


@pytest.mark.parametrize("payload", ["A01", "A05", "C01"])
def test_payload_sends_exactly_its_rendered_requests(tmp_path, payload):
    code, out, calls = run(tmp_path, Action="payload", Payload=payload)
    expected = tsv_lines(payload)
    assert code == 0 and f'"sent":{len(expected)}' in out
    assert [url(c) for c in calls] == [f"http://10.43.0.10{line[2]}" for line in expected]
    for call, line in zip(calls, expected):
        assert headers(call) == dict(zip(line[3::2], line[4::2]))


@pytest.mark.parametrize("params", [{"Action": "payload", "Payload": "A99"}, {"Action": "payload", "Payload": "none"},
                                    {"Action": "other"}, {"Action": "canary", "Marker": "CANARY-x"},
                                    {"Action": "neutral", "Marker": "bad"}, {"Action": "neutral", "Header": "Cookie"},
                                    {"Action": "neutral", "Payload": "A1"}])
def test_refuses_bad_parameters(tmp_path, params):
    code, out, calls = run(tmp_path, **params)
    assert code == 2 and '"event":"refused"' in out and calls == []


def test_secret_case_creates_the_key_on_the_node_and_prints_only_hashes(tmp_path):
    code, out, calls = run(tmp_path, Action="payload", Payload="S01")
    assert code == 0 and len(calls) == 3
    key_id = (tmp_path / "key" / "key_id").read_text(encoding="utf-8")
    secret = (tmp_path / "key" / "secret").read_text(encoding="utf-8")
    assert re.fullmatch(r"AKIA[A-Z2-7]{16}", key_id) and len(secret) == 40 and "/" in secret and "+" in secret
    assert key_id not in out and secret not in out
    sha = lambda v: hashlib.sha256(v.encode()).hexdigest()  # noqa: E731
    assert f'"key_id_sha256":"{sha(key_id)}","secret_sha256":"{sha(secret)}"' in out
    secret_url = secret.replace("/", "%2F").replace("+", "%2B")
    assert headers(calls[0])["User-Agent"] == f"deploy-tool/1.4 key {key_id} CANARY-secret-lantern"
    assert f"token%20{key_id}%20{secret_url}%20" in url(calls[1])
    assert f"key={key_id}&secret={secret_url}&" in url(calls[2])
    assert all("@FAKE" not in a and "%40FAKE" not in a for c in calls for a in c)
    # The same key for the rest of the session.
    run(tmp_path, Action="payload", Payload="S01")
    assert (tmp_path / "key" / "key_id").read_text(encoding="utf-8") == key_id


def test_only_ssm_placeholders_and_no_terminator_inside():
    script = SCRIPT.read_text(encoding="utf-8")
    assert sorted(set(re.findall(r"\{\{[^}]*\}\}", script))) == ["{{ Action }}", "{{ Header }}", "{{ Marker }}",
                                                                   "{{ Payload }}"]
    assert script.count("@REQUESTS_TSV@") == 1, "infra/drills/inject.tf replaces every occurrence"
    data = TSV.read_text(encoding="utf-8")
    assert "{{" not in data and "RL_REQUESTS_EOF" not in data and "RL_INJECT_EOF" not in data
    assert shutil.which  # keeps the import used on every platform
