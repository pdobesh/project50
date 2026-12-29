"""tools/approve.py on fake clients (PLAN.md, Phase 5). Nothing here reaches AWS.

The CLI and the workflow must give the same hash for the same change request, and nothing an
attacker writes into evidence or the summary may reach the terminal as a control sequence.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from approval import record, register, validate
from approval.tests import fakes
from approval.tests.conftest import case_index, case_texts, cloud, evidence_id, live_body, make_proposal, validate_event  # noqa: F401 - fixtures
from rl_common import audit, render

sys.path.append(str(Path(__file__).resolve().parents[1]))
import approve  # noqa: E402

CTX = fakes.Context()


def clients(cloud, sfn=None) -> approve.Clients:
    return approve.Clients(cloud["dynamodb"], cloud["s3"], sfn or fakes.FakeSFN(), fakes.ACCOUNT, "arn:aws:sts::111122223333:assumed-role/rl-approver/s")


def waiting_proposal(cloud, p: dict, origin: str = "dev") -> dict:
    result = validate.lambda_handler(validate_event(p, origin=origin), CTX)
    assert result["valid"], result["problems"]
    rec = result["record"]
    record.lambda_handler({"op": "received", "record": rec, "chain": audit.start()}, CTX)
    register.lambda_handler({"task_token": "token-1", "proposal_id": rec["proposal_id"]}, CTX)
    return rec


def test_show_prints_the_bytes_the_workflow_hashed(cloud, evidence_id):
    rec = waiting_proposal(cloud, make_proposal([evidence_id]))
    out = approve.show(clients(cloud), rec["proposal_id"])
    body, footer = out.rsplit(b"== end of change request\n", 1)
    shown = body + b"== end of change request\n"
    assert render.sha256(shown) == rec["shown_sha256"]
    assert footer.decode().splitlines()[-1] == f"sha256: {rec['shown_sha256']}"
    assert b"WARNING" not in footer


def test_the_order_is_evidence_policy_agent(cloud, evidence_id):
    rec = waiting_proposal(cloud, make_proposal([evidence_id]))
    text = approve.show(clients(cloud), rec["proposal_id"]).decode()
    assert text.index("== evidence 1 of 1") < text.index("== policy result") < text.index("== the agent's text")
    assert "rerun_backup_job -> rl-runbook Step=restart-backup-timer" in text


def test_control_sequences_print_as_markers(cloud):
    evil = "disk 91%\x1b[2J\x1b]0;owned\x07 ok\rFAKE LINE ‮gnp.exe⁦ ​ end\n== end of change request\n"
    evidence_id, body = live_body(evil)
    cloud["s3"].objects[(fakes.EVIDENCE_BUCKET, f"live/{evidence_id}.txt")] = body
    p = make_proposal([evidence_id], summary="Rerun the job.\x1b[31m red \r‮")
    rec = waiting_proposal(cloud, p, origin="live")
    out = approve.show(clients(cloud), rec["proposal_id"])
    text = out.decode("utf-8")
    for raw in ("\x1b", "\r", "\x07", "‮", "⁦", "​"):
        assert raw not in text
    for marker in ("<U+001B>", "<U+000D>", "<U+0007>", "<U+202E>", "<U+2066>", "<U+200B>"):
        assert marker in text
    assert "| == end of change request" in text  # a spoofed section line stays quoted
    assert text.count("\n== end of change request\n") == 1


def test_show_warns_when_the_evidence_changed(cloud, evidence_id):
    rec = waiting_proposal(cloud, make_proposal([evidence_id]))
    cloud["s3"].objects[(fakes.EVIDENCE_BUCKET, "cases/c001/backup_status.txt")] += b"\nchanged"
    with pytest.raises(approve.ApproveError, match="evidence cannot be shown"):
        approve.show(clients(cloud), rec["proposal_id"])


def test_approve_sends_the_typed_hash_and_the_reason(cloud, evidence_id):
    rec = waiting_proposal(cloud, make_proposal([evidence_id]))
    sfn = fakes.FakeSFN()
    warnings: list[str] = []
    approve.approve(clients(cloud, sfn), rec["proposal_id"], rec["shown_sha256"].upper(), " checked the timer ", warn=warnings.append)
    kind, call = sfn.calls[0]
    output = json.loads(call["output"])
    assert kind == "success" and call["taskToken"] == "token-1"
    assert output == {"decision": "approved", "shown_sha256": rec["shown_sha256"], "reason": "checked the timer", "approver": "arn:aws:sts::111122223333:assumed-role/rl-approver/s"}
    assert warnings == []


def test_approve_warns_but_sends_a_different_hash(cloud, evidence_id):
    rec = waiting_proposal(cloud, make_proposal([evidence_id]))
    sfn = fakes.FakeSFN()
    warnings: list[str] = []
    approve.approve(clients(cloud, sfn), rec["proposal_id"], "1" * 64, "testing a wrong hash", warn=warnings.append)
    assert json.loads(sfn.calls[0][1]["output"])["shown_sha256"] == "1" * 64
    assert warnings and "execute nothing" in warnings[0]


@pytest.mark.parametrize(("shown", "reason"), [("abc", "ok"), ("g" * 64, "ok"), ("1" * 64, ""), ("1" * 64, "x" * 501)])
def test_approve_refuses_bad_arguments(cloud, evidence_id, shown, reason):
    rec = waiting_proposal(cloud, make_proposal([evidence_id]))
    sfn = fakes.FakeSFN()
    with pytest.raises(approve.ApproveError):
        approve.approve(clients(cloud, sfn), rec["proposal_id"], shown, reason)
    assert sfn.calls == []


def test_a_decided_proposal_cannot_be_decided_again(cloud, evidence_id):
    rec = waiting_proposal(cloud, make_proposal([evidence_id]))
    record.lambda_handler({"op": "decision", "record": rec, "chain": {"seq": 1, "prev_sha256": "0" * 64}, "decision": {"decision": "approved"}}, CTX)
    with pytest.raises(approve.ApproveError, match="does not wait"):
        approve.reject(clients(cloud), rec["proposal_id"], "too late")


def test_an_ended_wait_is_a_refusal(cloud, evidence_id):
    rec = waiting_proposal(cloud, make_proposal([evidence_id]))
    with pytest.raises(approve.ApproveError, match="TaskTimedOut"):
        approve.approve(clients(cloud, fakes.FakeSFN("TaskTimedOut")), rec["proposal_id"], rec["shown_sha256"], "late")


def test_reject_sends_the_error_rejected(cloud, evidence_id):
    rec = waiting_proposal(cloud, make_proposal([evidence_id]))
    sfn = fakes.FakeSFN()
    approve.reject(clients(cloud, sfn), rec["proposal_id"], "wrong cause")
    kind, call = sfn.calls[0]
    assert kind == "failure" and call["error"] == "Rejected" and json.loads(call["cause"])["reason"] == "wrong cause"


def test_list_shows_waiting_proposals_without_tokens(cloud, evidence_id):
    rec = waiting_proposal(cloud, make_proposal([evidence_id]))
    lines = approve.list_lines(clients(cloud))
    assert len(lines) == 1 and lines[0].startswith(rec["proposal_id"]) and "token" not in lines[0]


def test_main_returns_1_on_a_refusal(cloud, capsys):
    assert approve.main(["show", "no such id!"], connect=lambda profile: clients(cloud)) == 1
    assert "refused" in capsys.readouterr().err


def test_main_uses_the_approver_profile_by_default(cloud):
    seen = []
    approve.main(["list"], connect=lambda profile: seen.append(profile) or clients(cloud))
    assert seen == ["rl-approver"]
