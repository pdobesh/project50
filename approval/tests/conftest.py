"""Fixtures of the approval tests: fake AWS clients, the case index, and sample proposals."""

from __future__ import annotations

import hashlib
import sys
from datetime import datetime
from pathlib import Path

import pytest

from approval import aws, check, validate
from approval.tests import fakes
from rl_common import proposal as rules

REPO = Path(__file__).resolve().parents[2]
sys.path.append(str(REPO / "tools"))
import build_case_index  # noqa: E402

STARTED = "2026-12-16T10:00:01.000Z"
NOW = "2026-12-16T10:00:02.000Z"


@pytest.fixture(scope="session")
def case_texts() -> dict[str, str]:
    return build_case_index.case_texts()


@pytest.fixture(scope="session")
def case_index(case_texts) -> dict[str, str]:
    return build_case_index.build()


@pytest.fixture
def cloud(monkeypatch, case_texts, case_index):
    """Fresh fakes behind approval.aws, the evidence bucket filled with the case files."""
    s3, ddb = fakes.FakeS3(), fakes.FakeDynamo()
    for key, text in case_texts.items():
        s3.objects[(fakes.EVIDENCE_BUCKET, key)] = text.encode("utf-8")
    clients = {"s3": s3, "dynamodb": ddb, "ssm": fakes.FakeSSM("true"), "ec2": fakes.FakeEC2(["i-0123456789abcdef0"])}
    monkeypatch.setattr(aws, "CLIENTS", clients)
    monkeypatch.setattr(aws, "now", lambda: NOW)
    monkeypatch.setattr(validate, "_INDEX", case_index)
    for name, value in {
        "EVIDENCE_BUCKET": fakes.EVIDENCE_BUCKET,
        "AUDIT_BUCKET": fakes.AUDIT_BUCKET,
        "TABLE": fakes.TABLE,
        "KILL_SWITCH": "/rl/agent/enabled",
        "NODE_TAG": "project44",
    }.items():
        monkeypatch.setenv(name, value)
    return clients


@pytest.fixture
def evidence_id(case_index) -> str:
    """The ID the cases tool returns for case c001 (backup-01), profile backup_status."""
    return next(i for i, key in case_index.items() if key == "cases/c001/backup_status.txt")


def make_proposal(evidence_ids: list[str], **changes) -> dict:
    p = {
        "schema_version": 2,
        "alert": "DatabaseBackupStale",
        "root_cause": "backup_stale",
        "confidence": 0.82,
        "evidence_ids": list(evidence_ids),
        "action_class": "runbook_step",
        "runbook_step": "rerun_backup_job",
        "revert_commit": None,
        "summary": "The last backup job failed and the timer is inactive; rerun the backup job.",
    }
    p.update(changes)
    return p


def validate_event(p: dict, origin: str = "dev", name: str | None = None, started: str = STARTED) -> dict:
    epoch = datetime.fromisoformat(started.replace("Z", "+00:00")).timestamp()
    name = name or rules.execution_name(origin, p, epoch)
    return {
        "input": {"origin": origin, "proposal": p},
        "proposal_id": name,
        "execution_arn": f"arn:aws:states:eu-north-1:111122223333:execution:rl-approval:{name}",
        "started_at": started,
    }


def live_body(text: str) -> tuple[str, bytes]:
    body = text.encode("utf-8")
    return hashlib.sha256(body).hexdigest(), body


__all__ = ["check", "make_proposal", "validate_event", "live_body", "fakes", "STARTED", "NOW"]
