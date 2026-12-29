"""tools/dev_proposal.py: the hand-made dev execution is one that the workflow's Validate accepts."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from rl_common import proposal as rules

sys.path.append(str(Path(__file__).resolve().parents[1]))
import dev_proposal  # noqa: E402

EPOCH = 1766224800.0  # 2025-12-20 10:00:00 UTC


def started(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat().replace("+00:00", "Z")


@pytest.mark.parametrize("number, cause, step", [("c001", "backup_stale", "rerun_backup_job"), ("c011", "disk_full_deleted_open", "release_deleted_open_files")])
def test_validate_accepts_the_input(number, cause, step):
    name, body = dev_proposal.build(number, EPOCH)
    assert set(body) == {"origin", "proposal"} and body["origin"] == "dev"
    assert body["proposal"]["root_cause"] == cause and body["proposal"]["runbook_step"] == step
    origin, p, problems = rules.check_input(body, name, started(EPOCH + 30))
    assert (origin, problems) == ("dev", [])
    assert p == body["proposal"]


def test_the_name_is_still_valid_in_the_next_bucket_and_not_two_later():
    name, body = dev_proposal.build("c001", EPOCH)
    assert rules.check_input(body, name, started(EPOCH + 700))[2] == []
    assert rules.check_input(body, name, started(EPOCH + 1500))[2] != []


def test_the_evidence_id_is_one_the_case_index_knows():
    import build_case_index

    _, body = dev_proposal.build("c011", EPOCH)
    assert body["proposal"]["evidence_ids"][0] in build_case_index.build()


def test_a_case_without_a_runbook_step_is_refused():
    with pytest.raises(dev_proposal.ProposalError):
        dev_proposal.build("c002", EPOCH)  # oom
    with pytest.raises(dev_proposal.ProposalError):
        dev_proposal.build("c999", EPOCH)


def test_main_writes_the_input_and_prints_the_name(tmp_path, capsys):
    target = tmp_path / "in.json"
    assert dev_proposal.main(["c001", "--input-file", str(target), "--epoch", str(EPOCH)]) == 0
    name = capsys.readouterr().out.strip()
    assert name == dev_proposal.build("c001", EPOCH)[0]
    assert json.loads(target.read_text(encoding="utf-8"))["origin"] == "dev"
    assert dev_proposal.main(["c002", "--input-file", str(target)]) == 1
