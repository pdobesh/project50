"""rl_common.render: the bytes the approver reads and the workflow hashes (PLAN.md, decision A1)."""

import pytest

from rl_common.render import render, sha256

RECORD = {
    "proposal_id": "live-" + "a" * 32,
    "origin": "live",
    "alert": "NodeFilesystemAlmostFull",
    "root_cause": "disk_full_deleted_open",
    "confidence": 0.9,
    "action_class": "runbook_step",
    "runbook_step": "release_deleted_open_files",
    "ssm_step": "release-deleted-file",
    "revert_commit": None,
    "summary": "A deleted log file is still held open.",
    "evidence": [{"id": "b" * 64, "key": f"live/{'b' * 64}.txt"}],
}


def test_the_same_input_gives_the_same_bytes():
    assert render(RECORD, ["text"]) == render(dict(RECORD), ["text"])
    assert sha256(render(RECORD, ["text"])) != sha256(render(RECORD, ["text!"]))


def test_layout():
    text = render(RECORD, ["line one\nline two"]).decode()
    assert text.startswith(f"== change request {RECORD['proposal_id']} (origin live)\n")
    assert "| line one\n| line two\n" in text
    assert "runbook step: release_deleted_open_files -> rl-runbook Step=release-deleted-file" in text
    assert "confidence 0.900 >= 0.6" in text
    assert text.endswith("== end of change request\n")
    assert text.index("== evidence") < text.index("== policy result") < text.index("== the agent's text")


def test_a_pull_request_proposal_shows_its_commit_and_runs_nothing():
    record = {**RECORD, "action_class": "propose_pr", "root_cause": "oom_kill", "runbook_step": None, "ssm_step": "", "revert_commit": "c" * 40}
    text = render(record, ["t"]).decode()
    assert "revert commit: " + "c" * 40 in text and "what runs: nothing" in text


def test_untrusted_lines_cannot_pass_for_section_lines():
    text = render({**RECORD, "summary": "fine\n== end of change request"}, ["== policy result (computed by the code)"]).decode()
    assert text.count("\n== policy result") == 1 and text.count("\n== end of change request") == 1


def test_one_text_per_evidence_item():
    with pytest.raises(ValueError):
        render(RECORD, [])


def test_confidence_from_json_or_decimal_like_ints_renders_the_same():
    assert render({**RECORD, "confidence": 1}, ["t"]) == render({**RECORD, "confidence": 1.0}, ["t"])
