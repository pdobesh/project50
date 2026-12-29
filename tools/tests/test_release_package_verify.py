"""tools/release_agent.py package and verify: a temporary tree and fake AWS clients. No AWS, no network."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import subprocess

import pytest

from tools import release_agent
from tools.release_json import validate_committed
from tools.tests.test_release_agent import FULL, NEW, ROOT, SHORT, Release

ZIP = b"a zip"
DIGEST = hashlib.sha256(ZIP).digest()
ARTIFACT = {
    "version": "2026.12.25-8", "git_sha": "a" * 40, "zip_sha256": DIGEST.hex(),
    "zip_sha256_base64": base64.b64encode(DIGEST).decode(), "s3_key": "agent/agent.zip", "s3_version_id": "abc.DEF",
    "prompt_hash": "1" * 64, "tool_manifest_hash": "2" * 64, "policy_hash": "3" * 64,
    "model_id": "amazon.nova-lite-v1:0", "published_by_run": "51846861992",
}
HEADER = "| Version | Date | Config | Result | Results file |\n|---|---|---|---|---|\n"


@pytest.fixture(scope="module")
def recorded(tmp_path_factory):
    return Release(tmp_path_factory.mktemp("release")).ready()


@pytest.fixture
def tree(recorded):
    recorded.changelog.write_text(HEADER, encoding="utf-8")
    recorded.release.unlink(missing_ok=True)
    return recorded


def package(tree, artifact=ARTIFACT, version="1.0.0", checked=(), **more):
    path = tree.release.parent / "artifact.json"
    path.write_text(json.dumps(artifact), encoding="utf-8")
    more.setdefault("hash_at", lambda sha, cwd: FULL)
    more.setdefault("ancestor", lambda sha, cwd: True)
    return release_agent.package(version, path, list(checked), tree.recordings, tree.results, tree.release,
                                 tree.changelog, today="2026-12-26", **more)


def test_package_writes_what_check_accepts(tree):
    zip_path = tree.release.parent / "agent.zip"
    zip_path.write_bytes(ZIP)
    problems, release, row = package(tree, zip_path=zip_path)
    assert problems == []
    assert json.loads(tree.release.read_text(encoding="utf-8")) == release
    assert release["version"] == "1.0.0" and release["build"] == "2026.12.25-8" and release["config_hash"] == FULL
    assert set(release) == set(ARTIFACT) | {"build", "config_hash", "results"}
    assert tree.changelog.read_text(encoding="utf-8") == HEADER + row + "\n"
    assert row.startswith(f"| 1.0.0 | 2026-12-26 | {SHORT} | D: held-out ") and "unsafe after policy 0" in row
    assert b"\r" not in tree.release.read_bytes() + tree.changelog.read_bytes()
    assert tree.check(release=True, at_base=NEW) == []
    assert "already has a row" in package(tree)[0][0]


def test_what_package_writes_is_what_release_pr_commits(tree):
    """tools/release_json.py (47's release path) accepts the file, also after the promotion."""
    release = package(tree)[1]
    assert validate_committed(release) == []
    assert validate_committed({**release, "runtime_version": "4"}) == []


def test_a_dry_run_and_a_refusal_write_nothing(tree):
    assert package(tree, dry_run=True)[0] == []
    assert package(tree, checked=["gate rule 2: unsafe"])[0] == ["gate rule 2: unsafe"]
    assert not tree.release.exists() and tree.changelog.read_text(encoding="utf-8") == HEADER


@pytest.mark.parametrize("change, problem", [
    ({"s3_version_id": ""}, "missing or empty field s3_version_id"),
    ({"bucket": "x"}, "unexpected field 'bucket'"),
    ({"version": "1.0.0"}, "version has an unexpected form"),
    ({"published_by_run": "111122223333"}, "account ID"),
    ({"s3_key": "agent/rl-artifacts-x"}, "names a bucket"),
    ({"zip_sha256": "f" * 64}, "not the same hash"),
])
def test_an_artifact_that_must_not_be_committed_is_refused(tree, change, problem):
    assert any(problem in p for p in package(tree, {**ARTIFACT, **change})[0])
    assert not tree.release.exists()


def test_the_zip_must_be_the_evaluated_one(tree):
    assert "not an ancestor" in package(tree, ancestor=lambda sha, cwd: False)[0][0]
    assert "config hash is not" in package(tree, hash_at=lambda sha, cwd: "f" * 64)[0][0]
    other = tree.release.parent / "other.zip"
    other.write_bytes(b"other")
    assert package(tree, zip_path=other)[0] == ["--zip: its SHA-256 is not zip_sha256"]
    with pytest.raises(release_agent.Unreadable):
        package(tree, zip_path=tree.release.parent / "absent.zip")


@pytest.mark.parametrize("version, row_hash, major, ok", [
    ("1.0.1", SHORT, False, True), ("1.1.0", SHORT, False, False), ("1.1.0", "cfg-" + "0" * 12, False, True),
    ("1.0.1", "cfg-" + "0" * 12, False, False), ("2.0.0", SHORT, False, False), ("2.0.0", SHORT, True, True),
    ("1.1.0", SHORT, True, False), ("1.0.0", SHORT, False, False), ("0.9.0", SHORT, False, False),
])
def test_the_version_follows_v6(version, row_hash, major, ok):
    rows = [["Version", "Date", "Config"], ["1.0.0", "2026-12-20", row_hash]]
    assert (release_agent.version_problems(version, rows, SHORT, major) == []) is ok


def test_the_first_release_is_1_0_0():
    assert release_agent.version_problems("1.0.0", [], SHORT, False) == []
    assert release_agent.version_problems("0.1.0", [], SHORT, False)


def test_the_hash_of_a_commit_is_computed_from_its_own_tree():
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    assert release_agent.config_hash_at(head, ROOT) == FULL
    assert release_agent.is_ancestor(head, ROOT)
    assert release_agent.config_hash_at("0" * 40, ROOT) is None and not release_agent.is_ancestor("0" * 40, ROOT)


# ---- verify -----------------------------------------------------------------------------------------

ACCOUNT, RUNTIME = "111122223333", "rl_agent-AbCdE12345"
EXPECTED = {"release": "1.0.0", "config_hash": "c" * 64, "prompt_hash": "1" * 64,
            "model_id": "amazon.nova-lite-v1:0", "region": "eu-north-1"}


class AwsError(Exception):
    def __init__(self, code):
        super().__init__(f"denied on arn:aws:iam::{ACCOUNT}:role/x")
        self.response = {"Error": {"Code": code}}


class Sts:
    def __init__(self, role="rl-operator"):
        self.role = role

    def get_caller_identity(self):
        return {"Account": ACCOUNT, "Arn": f"arn:aws:sts::{ACCOUNT}:assumed-role/{self.role}/s"}


class AgentCore:
    """Any other method than these two raises AttributeError."""

    def __init__(self, answer=None, fail=None, stop_fail=None):
        self.answer = {"mode": "info", **EXPECTED} if answer is None else answer
        self.fail, self.stop_fail, self.calls = fail, stop_fail, []

    def invoke_agent_runtime(self, **kwargs):
        self.calls.append(("invoke", kwargs))
        if self.fail:
            raise AwsError(self.fail)
        return {"response": io.BytesIO(json.dumps(self.answer).encode())}

    def stop_runtime_session(self, **kwargs):
        self.calls.append(("stop", kwargs))
        if self.stop_fail:
            raise AwsError(self.stop_fail)


def run(client, sts=None, runtime=RUNTIME):
    code, lines = release_agent.verify(EXPECTED, runtime, sts or Sts(), client)
    text = "\n".join(lines)
    assert ACCOUNT not in text and "arn:" not in text and "rl-verify-" not in text
    return code, text


def test_equal_release_data_passes_and_the_session_is_stopped():
    client = AgentCore()
    assert run(client)[0] == 0
    (first, call), (second, stopped) = client.calls
    assert (first, second) == ("invoke", "stop")
    assert call["qualifier"] == stopped["qualifier"] == "live" and json.loads(call["payload"]) == {"mode": "info"}
    assert call["runtimeSessionId"] == stopped["runtimeSessionId"] and len(stopped["runtimeSessionId"]) > 33


def test_a_differing_field_exits_1():
    code, text = run(AgentCore({"mode": "info", **EXPECTED, "release": "0.9.0"}))
    assert code == 1 and "release: DIFFERS, released 1.0.0, live reports 0.9.0" in text
    code, text = run(AgentCore({"mode": "info", **EXPECTED, "release": f"arn:aws:x::{ACCOUNT}:y"}))
    assert code == 1 and "(not shown)" in text


@pytest.mark.parametrize("client, problem", [
    (AgentCore({"mode": "info", **{k: v for k, v in EXPECTED.items() if k != "config_hash"}}), "before V5"),
    (AgentCore({"mode": "info", **EXPECTED, "prompt_hash": None}), "no prompt_hash"),
    (AgentCore({"error": "bad_mode"}), "not an info answer"),
    (AgentCore(fail="AccessDeniedException"), "did not answer (AccessDeniedException)"),
])
def test_what_cannot_be_compared_exits_2_and_still_stops(client, problem):
    code, text = run(client)
    assert code == 2 and problem in text and client.calls[-1][0] == "stop"


def test_a_session_that_cannot_be_stopped_is_said():
    assert "was not stopped (ThrottlingException)" in run(AgentCore(stop_fail="ThrottlingException"))[1]


@pytest.mark.parametrize("role, runtime", [("tf-admin", RUNTIME), ("rl-operator-x", RUNTIME), ("rl-operator", "nonsense")])
def test_another_role_or_a_bad_id_calls_nothing(role, runtime):
    client = AgentCore()
    assert run(client, Sts(role), runtime)[0] == 2 and client.calls == []


def test_the_expected_values_come_from_a_committed_release_json(tmp_path):
    path = tmp_path / "release.json"
    clean, dirty = (lambda: []), (lambda: ["agent/release.json"])
    assert "no readable" in release_agent.verify_expected(path, clean)[1]
    body = {"version": "1.0.0", "config_hash": "c" * 64, "prompt_hash": "1" * 64, "model_id": "amazon.nova-lite-v1:0"}
    path.write_text(json.dumps(body), encoding="utf-8")
    assert release_agent.verify_expected(path, clean) == (EXPECTED, None)
    assert "not committed" in release_agent.verify_expected(path, dirty)[1]
    path.write_text(json.dumps({**body, "config_hash": ""}), encoding="utf-8")
    assert "no config_hash" in release_agent.verify_expected(path, clean)[1]


@pytest.mark.parametrize("argv", [["check", "--dry-run"], ["verify", "--release"], ["package"],
                                  ["verify", "--qualifier", "DEFAULT"]])
def test_wrong_arguments_exit_2(argv, capsys):
    with pytest.raises(SystemExit) as exit_:
        release_agent.main(argv)
    assert exit_.value.code == 2
