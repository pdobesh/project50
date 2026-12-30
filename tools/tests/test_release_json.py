"""Tests of tools/release_json.py: the one description of agent/release.json."""

import json
from pathlib import Path

import pytest

from release_json import RELEASE_KEYS, validate, validate_committed
from tools import release_agent

FIXTURE = Path(__file__).resolve().parents[2] / "infra-agent" / "tests" / "fixtures" / "release.json"


def good():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_the_fixture_of_infra_agent_is_a_valid_release():
    release = good()
    assert tuple(sorted(release)) == tuple(sorted(RELEASE_KEYS))
    assert validate(release) == []


def test_the_committed_fixture_of_infra_agent_is_that_artifact_completed():
    """What `terraform test` of infra-agent reads: the shape `release_agent.py package` writes."""
    committed = json.loads(FIXTURE.with_name("release-committed.json").read_text(encoding="utf-8"))
    assert validate_committed(committed) == []
    assert {**{key: committed[key] for key in RELEASE_KEYS}, "version": committed["build"]} == good()


@pytest.mark.parametrize("key, value, expected", [
    ("version", "1.0.0", "version has an unexpected form"),
    ("git_sha", "abc", "git_sha has an unexpected form"),
    ("zip_sha256", "F" * 64, "zip_sha256 is not a SHA-256 in hex"),
    ("zip_sha256_base64", "AAAA", "not the base64 of a SHA-256"),
    ("s3_key", "other/agent.zip", "s3_key has an unexpected form"),
    ("s3_key", "agent/../x", "s3_key has an unexpected form"),
    ("s3_version_id", "has space", "s3_version_id has an unexpected form"),
    ("prompt_hash", "a" * 63, "prompt_hash is not a SHA-256 in hex"),
    ("model_id", "nova", "model_id has an unexpected form"),
    ("published_by_run", "run-1", "published_by_run has an unexpected form"),
    ("published_by_run", 5, "published_by_run is not a string"),
])
def test_each_field_is_checked(key, value, expected):
    release = good()
    release[key] = value
    assert any(expected in problem for problem in validate(release)), validate(release)


def test_missing_and_extra_keys_are_reported():
    release = good()
    del release["policy_hash"]
    release["bucket"] = "x"
    problems = validate(release)
    assert "missing key policy_hash" in problems and "unexpected key bucket" in problems


def test_the_two_forms_of_the_zip_hash_must_agree():
    release = good()
    release["zip_sha256"] = "0" * 64
    assert any("not the same hash" in problem for problem in validate(release))


def test_an_account_id_or_a_bucket_name_cannot_hide_in_a_field():
    release = good()
    release["s3_version_id"] = "v111122223333"
    assert any("12 digits" in problem for problem in validate(release))
    release = good()
    release["s3_version_id"] = "tfstate-x"
    assert any("names a bucket" in problem for problem in validate(release))


def test_not_an_object():
    assert validate([]) == ["release.json is not a JSON object"]


def committed():
    artifact = good()
    return {**artifact, "version": "1.0.0", "build": artifact["version"], "config_hash": "c" * 64,
            "results": "evals/results/cfg-" + "c" * 12 + "/2026-12-26-live.json"}


def test_the_committed_file_holds_the_fields_of_package():
    assert validate_committed(committed()) == []
    assert validate_committed({**committed(), "runtime_version": "4"}) == []
    assert validate(committed())  # it is not the artifact of the publish job


@pytest.mark.parametrize("change, expected", [
    ({"version": "2026.12.17-1"}, "version has an unexpected form"),
    ({"build": "1.0.0"}, "build has an unexpected form"),
    ({"config_hash": "cfg-" + "c" * 12}, "config_hash has an unexpected form"),
    ({"results": "evals/results/x/y-replay.json"}, "results has an unexpected form"),
    ({"runtime_version": 4}, "runtime_version has an unexpected form"),
    ({"s3_version_id": "tfstate-x"}, "names a bucket"),
    ({"bucket": "x"}, "unexpected key bucket"),
])
def test_each_field_of_the_committed_file_is_checked(change, expected):
    problems = validate_committed({**committed(), **change})
    assert any(expected in problem for problem in problems), problems


def test_the_release_tool_and_this_file_name_the_same_artifact_fields():
    assert set(release_agent.ARTIFACT) == set(RELEASE_KEYS)


def test_a_committed_release_json_is_valid():
    path = Path(__file__).resolve().parents[2] / "agent" / "release.json"
    if path.exists():
        assert validate_committed(json.loads(path.read_text(encoding="utf-8"))) == []
